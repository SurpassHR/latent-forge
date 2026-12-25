from __future__ import annotations

"""Incremental log pulling, loss-curve parsing, run telemetry, epoch helpers
and the Colab checkpoint auto-backup to HF.

Extracted from ``training_service.py`` without behavior changes.
"""

import contextvars
import json
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ldp import hf_backup as _hf_backup
from ldp.fizgig import FizgigClient, FizgigError

from ..config import get_data_dir
from ..db import get_conn, get_server_conn
from ..events import event_bus
from .dataset_service import _ascii_slug
from .training_common import (
    _ACTIVE_LOG_PHASES,
    _COLAB_CKPT_UPLOAD_DONE,
    _COLAB_CKPT_UPLOAD_INFLIGHT,
    _DISPATCH_LOCK,
    _JOB_LOG_CACHE,
    _LOG_SAVE_RE,
    _LOG_STEP_RE,
    _LOG_STEP_SIMPLE_RE,
    _LOG_EPOCH_RE,
    _LOG_EPOCH_INC_RE,
    _SAMPLE_LOG_RE,
    _TRAIN_LOG_RE,
    _MAX_LOG_LINES,
    _MAX_LOSS_POINTS,
    _SAFE_SSH_HOST_RE,
    _compact_loss_history,
    _parse_eta_seconds,
    _parse_speed_it_per_sec,
    _persist_job_log_state,
    _ensure_job_log_state,
    _pick_training_server,
    _resolve_fizgig_client,
)



def _reset_job_log_stream_cursor(job_id: str) -> None:
    """Rewind only the Fizgig stream cursor; keep existing logs and loss curve.

    Fizgig restarts its console line numbering on Continue/Resume, so the next
    pull must start at 0.  The previous run's console buffer, loss history and
    checkpoints belong to the same job and stay visible.
    """
    st = _ensure_job_log_state(job_id)
    with _DISPATCH_LOCK:
        st["cursor"] = 0
        st["next"] = 0
        st["resumePending"] = True
        st["updatedAt"] = int(time.time() * 1000)
    _persist_job_log_state(job_id, st)


def _reset_job_log_state(job_id: str) -> None:
    empty: dict[str, Any] = {
        "cursor": 0,
        "next": 0,
        "lines": [],
        "lossHistory": [],
        "latestLogPoint": None,
        "savedCheckpoints": [],
        "stage": "",
        "logPhase": "",
        "speedText": "",
        "etaText": "",
        "lr": "",
        "logStep": 0,
        "logTotalSteps": 0,
        "percent": 0.0,
        "lastEpoch": 0,
        "systemStats": None,
        "resumePending": False,
        "logLossHoldEpoch": 0,
        "updatedAt": int(time.time() * 1000),
    }
    with _DISPATCH_LOCK:
        _JOB_LOG_CACHE[job_id] = empty
        for key in [item for item in _COLAB_CKPT_UPLOAD_DONE if item[0] == job_id]:
            _COLAB_CKPT_UPLOAD_DONE.discard(key)
        for key in [item for item in _COLAB_CKPT_UPLOAD_INFLIGHT if item[0] == job_id]:
            _COLAB_CKPT_UPLOAD_INFLIGHT.discard(key)
    _persist_job_log_state(job_id, empty)


def _upsert_loss_point(st: dict[str, Any], step: int, epoch: int, loss: float) -> bool:
    if step <= 0 or loss <= 0:
        return False
    rounded = round(float(loss), 5)
    hist: list[dict[str, Any]] = st["lossHistory"]
    for idx in range(len(hist) - 1, -1, -1):
        cur_step = int(hist[idx].get("step") or 0)
        if cur_step == step:
            changed = hist[idx].get("loss") != rounded or (epoch > 0 and hist[idx].get("epoch") != epoch)
            if changed:
                hist[idx] = {
                    "step": step,
                    "epoch": epoch or int(hist[idx].get("epoch") or 0),
                    "loss": rounded,
                }
            return changed
        if cur_step < step:
            hist.insert(idx + 1, {"step": step, "epoch": epoch, "loss": rounded})
            _compact_loss_history(hist)
            return True
    hist.insert(0, {"step": step, "epoch": epoch, "loss": rounded})
    _compact_loss_history(hist)
    return True


def _normalize_log_step_state(
    st: dict[str, Any], step: int, epoch_val: int, loss: float
) -> None:
    if st.pop("awaitResumeHold", False):
        st["logLossHoldEpoch"] = epoch_val
    prev_log = st.get("latestLogPoint")
    prev_step = int(prev_log.get("step") or 0) if isinstance(prev_log, dict) else 0
    rewind = prev_step > 0 and step < prev_step
    if rewind:
        hist = st.get("lossHistory") or []
        if epoch_val > 0:
            st["lossHistory"] = [
                pt for pt in hist
                if int(pt.get("epoch") or 0) < epoch_val
            ]
        else:
            st["lossHistory"] = [
                pt for pt in hist
                if int(pt.get("step") or 0) <= step
            ]
        st["logLossHoldEpoch"] = epoch_val
    hold_epoch = int(st.get("logLossHoldEpoch") or 0)
    if not (hold_epoch and epoch_val == hold_epoch):
        _upsert_loss_point(st, step, epoch_val, loss)
    if rewind or not isinstance(prev_log, dict) or step >= prev_step:
        st["latestLogPoint"] = {
            "step": step,
            "epoch": epoch_val,
            "loss": round(loss, 5),
        }


def _parse_loss_from_log_line(st: dict[str, Any], text: str) -> bool:
    if text.strip().startswith("=== Fizgig run,"):
        st["lossHistory"] = []
        st["latestLogPoint"] = None
        st["lastEpoch"] = 0
        st["savedCheckpoints"] = []
        st["logPhase"] = ""
        st["speedText"] = ""
        st["etaText"] = ""
        st["lr"] = ""
        st["logStep"] = 0
        st["logTotalSteps"] = 0
        st["percent"] = 0.0
        st["logLossHoldEpoch"] = 0
        return True
    if _SAMPLE_LOG_RE.search(text):
        st["logPhase"] = "sampling"
    elif _TRAIN_LOG_RE.search(text):
        st["logPhase"] = "training"
    save_match = _LOG_SAVE_RE.search(text)
    if save_match:
        ckpt_path = save_match.group(1).strip()
        saved = st.setdefault("savedCheckpoints", [])
        if ckpt_path and ckpt_path not in saved:
            saved.append(ckpt_path)
    inc_match = _LOG_EPOCH_INC_RE.search(text)
    if inc_match:
        try:
            inc_epoch = int(inc_match.group("epoch"))
            st["lastEpoch"] = inc_epoch
            if st.pop("awaitResumeHold", False):
                st["logLossHoldEpoch"] = inc_epoch
            else:
                hold_epoch = int(st.get("logLossHoldEpoch") or 0)
                if hold_epoch and inc_epoch != hold_epoch:
                    st["logLossHoldEpoch"] = 0
        except ValueError:
            pass
    ep_match = _LOG_EPOCH_RE.search(text)
    if ep_match:
        try:
            st["lastEpoch"] = max(int(st.get("lastEpoch") or 0), int(ep_match.group("epoch")))
        except ValueError:
            pass
    m = _LOG_STEP_RE.search(text)
    if m:
        step = int(m.group("step"))
        total = int(m.group("total"))
        loss = float(m.group("loss"))
        speed = str(m.group("speed") or "").strip()
        eta = str(m.group("eta") or "").strip()
        lr_val = str(m.groupdict().get("lr") or "").strip()
        if speed:
            st["speedText"] = speed
        if eta:
            st["etaText"] = eta
        if lr_val:
            st["lr"] = lr_val
        st["logStep"] = step
        if total > 0:
            st["logTotalSteps"] = total
            st["percent"] = round((step / total) * 100.0, 2)
        epoch_val = int(st.get("lastEpoch") or 0)
        _normalize_log_step_state(st, step, epoch_val, loss)
        return True
    m2 = _LOG_STEP_SIMPLE_RE.search(text)
    if m2:
        step = int(m2.group("step"))
        total = int(m2.group("total"))
        loss = float(m2.group("loss"))
        epoch_val = int(st.get("lastEpoch") or 0)
        st["logStep"] = step
        if total > 0:
            st["logTotalSteps"] = total
            st["percent"] = round((step / total) * 100.0, 2)
        _normalize_log_step_state(st, step, epoch_val, loss)
        return True
    return False


def _latest_log_point(job_id: str) -> dict[str, Any] | None:
    st = _ensure_job_log_state(job_id)
    with _DISPATCH_LOCK:
        point = st.get("latestLogPoint")
        if isinstance(point, dict) and int(point.get("step") or 0) > 0 and float(point.get("loss") or 0) > 0:
            return {
                "step": int(point["step"]),
                "epoch": int(point.get("epoch") or 0),
                "loss": float(point["loss"]),
            }
    return None


def _record_job_telemetry(job_id: str, run: dict[str, Any], metrics: dict[str, Any]) -> None:
    """Record run stage only; training metrics/loss curve come from log lines."""
    st = _ensure_job_log_state(job_id)
    should_persist = False
    with _DISPATCH_LOCK:
        stage = str(run.get("stage") or "").strip()
        if stage and st.get("stage") != stage:
            st["stage"] = stage
            should_persist = True
    if should_persist:
        _persist_job_log_state(job_id, st)


_SSH_SENSOR_CACHE: dict[str, tuple[float, dict[str, float]]] = {}
_SSH_SENSOR_TTL = 5.0


def _safe_float(val: Any) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return 0.0
    if num != num:  # NaN
        return 0.0
    return max(0.0, round(num, 1))


def _pick_float(raw: dict[str, Any], *keys: str) -> float:
    for key in keys:
        if key in raw and raw.get(key) not in (None, ""):
            return _safe_float(raw.get(key))
    return 0.0


def _pick_cpu_temp(temps: Any) -> float:
    if not isinstance(temps, dict):
        return 0.0
    preferred_keys = (
        "coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal",
        "soc_thermal", "acpitz",
    )
    for key in preferred_keys:
        entries = temps.get(key)
        if not isinstance(entries, list) or not entries:
            continue
        parsed: list[tuple[str, float]] = []
        for item in entries:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                label = str(item[0] or "").lower()
                val = _safe_float(item[1])
                if val > 0:
                    parsed.append((label, val))
        if not parsed:
            continue
        for label, val in parsed:
            if any(tag in label for tag in ("package", "tctl", "tdie", "tccd")):
                return val
        return max(val for _, val in parsed)
    return 0.0


def _pick_fan_rpm(fans: Any) -> float:
    if not isinstance(fans, dict):
        return 0.0
    vals: list[float] = []
    for entries in fans.values():
        if not isinstance(entries, list):
            continue
        for item in entries:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                val = _safe_float(item[1])
                if val > 0:
                    vals.append(val)
    return max(vals) if vals else 0.0


def _fetch_ssh_sensor_metrics(host: str) -> dict[str, float]:
    now = time.monotonic()
    with _DISPATCH_LOCK:
        cached = _SSH_SENSOR_CACHE.get(host)
    if cached and now - cached[0] < _SSH_SENSOR_TTL:
        return dict(cached[1])
    remote = r"""
nvidia-smi --query-gpu=temperature.gpu,fan.speed,utilization.gpu,power.draw,power.limit --format=csv,noheader,nounits 2>/dev/null | head -n 1
python3 - <<'PY'
import json
try:
    import psutil
    temps = {
        k: [[str(e.label or ""), e.current] for e in v if getattr(e, "current", None) is not None]
        for k, v in (psutil.sensors_temperatures() or {}).items()
    }
    fans = {
        k: [[str(e.label or ""), e.current] for e in v if getattr(e, "current", None)]
        for k, v in (psutil.sensors_fans() or {}).items()
    }
    print("SENSORS_JSON=" + json.dumps({"temps": temps, "fans": fans}))
except Exception:
    print("SENSORS_JSON={}")
PY
"""
    metrics: dict[str, float] = {}
    try:
        proc = subprocess.run(
            [
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4",
                "-o", "StrictHostKeyChecking=accept-new", host, remote,
            ],
            capture_output=True, text=True, timeout=7, stdin=subprocess.DEVNULL,
        )
        if proc.returncode == 0:
            gpu_line = ""
            sensors: dict[str, Any] = {}
            for raw_line in (proc.stdout or "").splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                if line.startswith("SENSORS_JSON="):
                    try:
                        loaded = json.loads(line[len("SENSORS_JSON="):])
                        if isinstance(loaded, dict):
                            sensors = loaded
                    except (TypeError, ValueError):
                        pass
                elif not gpu_line:
                    gpu_line = line
            if gpu_line:
                parts = [part.strip() for part in gpu_line.split(",")]
                if len(parts) >= 5:
                    metrics["gpu_temp"] = _safe_float(parts[0])
                    metrics["gpu_fan"] = _safe_float(parts[1])
                    metrics["gpu_util"] = _safe_float(parts[2])
                    metrics["gpu_power"] = _safe_float(parts[3])
                    metrics["gpu_power_limit"] = _safe_float(parts[4])
            cpu_temp = _pick_cpu_temp(sensors.get("temps"))
            if cpu_temp > 0:
                metrics["cpu_temp"] = cpu_temp
            fan_rpm = _pick_fan_rpm(sensors.get("fans"))
            if fan_rpm > 0:
                metrics["fan_rpm"] = fan_rpm
    except (OSError, subprocess.SubprocessError):
        metrics = {}
    with _DISPATCH_LOCK:
        _SSH_SENSOR_CACHE[host] = (time.monotonic(), dict(metrics))
    return metrics


def _ssh_sensor_host_for_job(job_id: str) -> str:
    try:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT server_id FROM training_jobs WHERE id = ?", (job_id,)
            ).fetchone()
        if not row or not row["server_id"]:
            return ""
        with get_server_conn() as sconn:
            srv = sconn.execute(
                "SELECT name, kind, url, config_json FROM servers WHERE id = ?",
                (row["server_id"],),
            ).fetchone()
        if not srv or str(srv["kind"] or "").lower() != "fizgig":
            return ""
        try:
            cfg = json.loads(srv["config_json"] or "{}")
        except (TypeError, ValueError):
            cfg = {}
        if not isinstance(cfg, dict):
            return ""
        launcher_mode = str(cfg.get("launcher_mode") or "").lower()
        if launcher_mode != "ssh":
            return ""
        if ".modal.run" in str(srv["url"] or "").lower():
            return ""
        launcher = cfg.get("launcher") if isinstance(cfg.get("launcher"), dict) else {}
        host = str(launcher.get("host") or "").strip() or str(srv["name"] or "").strip()
        if not host or host.startswith("-") or not _SAFE_SSH_HOST_RE.match(host):
            return ""
        return host
    except Exception:  # noqa: BLE001
        return ""


def _ssh_sensor_metrics_for_job(job_id: str) -> dict[str, float]:
    host = _ssh_sensor_host_for_job(job_id)
    return _fetch_ssh_sensor_metrics(host) if host else {}


def _normalize_system_stats(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return None
    vram = raw.get("vram") if isinstance(raw.get("vram"), (list, tuple)) else []
    ram = raw.get("ram") if isinstance(raw.get("ram"), (list, tuple)) else []
    disk = raw.get("disk") if isinstance(raw.get("disk"), dict) else {}

    def _safe_int(val: Any) -> int:
        try:
            return max(0, int(val or 0))
        except (TypeError, ValueError):
            return 0

    vram_used = _safe_int(vram[0] if len(vram) >= 1 else 0)
    vram_total = _safe_int(vram[1] if len(vram) >= 2 else 0)
    ram_used = _safe_int(ram[0] if len(ram) >= 1 else 0)
    ram_total = _safe_int(ram[1] if len(ram) >= 2 else 0)
    disk_used = _safe_int(disk.get("used"))
    disk_total = _safe_int(disk.get("total"))
    disk_free = _safe_int(disk.get("free"))
    device_name = str(raw.get("device_name") or "").strip()
    if not (vram_total or ram_total or disk_total or disk_free or device_name):
        return None
    return {
        "deviceName": device_name,
        "vramUsed": vram_used,
        "vramTotal": vram_total,
        "vramPeak": _safe_int(raw.get("vram_peak")),
        "ramUsed": ram_used,
        "ramTotal": ram_total,
        "ramPeak": _safe_int(raw.get("ram_peak")),
        "diskUsed": disk_used,
        "diskTotal": disk_total,
        "diskFree": disk_free,
        "gpuTemp": _pick_float(raw, "gpu_temp", "gpuTemp", "temp"),
        "cpuTemp": _pick_float(raw, "cpu_temp", "cpuTemp"),
        "gpuFan": _pick_float(raw, "gpu_fan", "gpuFan", "fan"),
        "fanRpm": _pick_float(raw, "fan_rpm", "fanRpm", "fan_speed"),
        "gpuUtil": _pick_float(raw, "gpu_util", "gpuUtil", "util"),
        "gpuPower": _pick_float(raw, "gpu_power", "gpuPower", "power"),
        "gpuPowerLimit": _pick_float(raw, "gpu_power_limit", "gpuPowerLimit", "power_limit"),
        "updatedAt": int(time.time() * 1000),
    }

def _pull_job_logs_incremental_ex(
    job_id: str, client: FizgigClient, *, wait: float = 1.0
) -> tuple[str, list[dict[str, Any]]]:
    """Pull new Fizgig log lines incrementally from cursor and persist locally.

    Returns ``(error, new_lines)`` where ``new_lines`` contains only lines that
    were newly appended in this pull. Callers use a non-empty ``new_lines`` as
    the single trigger to publish the unified training/loss/log snapshot.
    """
    log_fn = getattr(client, "log_lines", None)
    if not callable(log_fn):
        return "", []
    st = _ensure_job_log_state(job_id)
    with _DISPATCH_LOCK:
        fetch_since = int(st.get("next") or 0)
    try:
        res = log_fn(since=fetch_since, wait=min(2.0, max(0.3, wait)))
    except FizgigError as exc:
        return str(exc), []

    raw_lines = res.get("lines") or []
    next_cursor = int(res.get("next") or fetch_since)
    changed = False
    new_lines: list[dict[str, Any]] = []
    # Fizgig's console log is shared across runs: a freshly dispatched job can
    # still read the previous run's lines before its own `=== Fizgig run` header
    # arrives. Drop everything before the newest header so a new job never
    # inherits the old run's steps or [save] lines (which previously made the
    # old LoRA's checkpoints get auto-uploaded under the new run's HF prefix).
    # A Continue/Resume restarts line numbering but belongs to the same job:
    # keep its prior console + loss curve and append with non-colliding lines.
    last_header_idx = -1
    last_clear_idx = -1
    continue_note_idx = -1
    for idx, item in enumerate(raw_lines):
        if not isinstance(item, dict):
            continue
        raw_text = item.get("text")
        if not isinstance(raw_text, str):
            continue
        text_s = raw_text.strip()
        if "\x00clear" in raw_text:
            last_clear_idx = idx
        if text_s.startswith("=== Fizgig run,"):
            last_header_idx = idx
    with _DISPATCH_LOCK:
        resume_pending = bool(st.get("resumePending"))
    scan_start = last_clear_idx + 1
    scan_end = last_header_idx if last_header_idx >= 0 else len(raw_lines)
    for idx in range(scan_start, scan_end):
        item = raw_lines[idx]
        if not isinstance(item, dict):
            continue
        text_s = str(item.get("text") or "").strip()
        if text_s.startswith("=== Continuing ") or text_s.startswith("=== Resuming "):
            continue_note_idx = idx
    is_resume_stream = continue_note_idx >= 0
    if resume_pending and not is_resume_stream:
        # Continue was requested but Fizgig has not written the fresh stream yet;
        # keep the rewind pending instead of re-appending the old buffer.
        return "", []
    if last_header_idx >= 0:
        raw_lines = raw_lines[last_header_idx:]
    elif is_resume_stream:
        raw_lines = raw_lines[scan_start:]
    with _DISPATCH_LOCK:
        if resume_pending and is_resume_stream:
            st["resumePending"] = False
            changed = True
        if is_resume_stream and last_header_idx >= 0:
            st["awaitResumeHold"] = True
        if last_header_idx >= 0 and not is_resume_stream:
            st["lines"] = []
            st["savedCheckpoints"] = []
            st["lossHistory"] = []
            st["latestLogPoint"] = None
            st["lastEpoch"] = 0
            st["speedText"] = ""
            st["etaText"] = ""
            st["lr"] = ""
            st["logStep"] = 0
            st["logTotalSteps"] = 0
            st["percent"] = 0.0
        buf: list[dict[str, Any]] = st["lines"]
        max_line = max((int(item.get("line") or 0) for item in buf), default=0)
        for item in raw_lines:
            if not isinstance(item, dict):
                continue
            raw_text = item.get("text")
            text = raw_text if isinstance(raw_text, str) else str(raw_text)
            if "\x00clear" in text:
                continue
            text = text.rstrip("\r\n")
            if text.startswith("\n"):
                text = text.lstrip("\r\n")
            if not (is_resume_stream and text.strip().startswith("=== Fizgig run,")):
                _parse_loss_from_log_line(st, text)
            raw_ln = int(item.get("line") or 0)
            if raw_ln > max_line:
                ln = raw_ln
            else:
                ln = max_line + 1
            max_line = max(max_line, ln)
            entry = {"line": ln, "text": text}
            buf.append(entry)
            new_lines.append(entry)
            changed = True
        if len(buf) > _MAX_LOG_LINES:
            del buf[:-_MAX_LOG_LINES]
        if next_cursor > int(st.get("next") or 0) and (raw_lines or not buf):
            st["next"] = next_cursor
            changed = True
        if changed:
            st["updatedAt"] = int(time.time() * 1000)
    if changed:
        _persist_job_log_state(job_id, st)
    return "", new_lines


def _pull_job_logs_incremental(job_id: str, client: FizgigClient, *, wait: float = 1.0) -> str:
    """Backward-compatible wrapper returning only the error string."""
    err, _ = _pull_job_logs_incremental_ex(job_id, client, wait=wait)
    return err


def _log_derived_job_patch(job_id: str) -> dict[str, Any]:
    """Build a training_jobs patch from log-derived state only."""
    st = _ensure_job_log_state(job_id)
    patch: dict[str, Any] = {}
    with _DISPATCH_LOCK:
        lp = st.get("latestLogPoint")
        if isinstance(lp, dict):
            if int(lp.get("step") or 0) > 0:
                patch["step"] = int(lp["step"])
            if float(lp.get("loss") or 0.0) > 0:
                patch["loss"] = float(lp["loss"])
        last_epoch = int(st.get("lastEpoch") or 0)
        if last_epoch > 0:
            patch["current_epoch"] = last_epoch
        lr_val = str(st.get("lr") or "").strip()
        if lr_val:
            patch["lr"] = lr_val
        speed_text = str(st.get("speedText") or "").strip()
        if speed_text:
            speed_val, _ = _parse_speed_it_per_sec(speed_text)
            if speed_val is not None and speed_val > 0:
                patch["speed_it_per_sec"] = float(speed_val)
        eta_text = str(st.get("etaText") or "").strip()
        if eta_text:
            eta_val = _parse_eta_seconds(eta_text)
            if eta_val is not None:
                patch["eta_sec"] = max(0, int(eta_val))
        total_steps = int(st.get("logTotalSteps") or 0)
        if total_steps > 0:
            patch["total_steps"] = total_steps
    return patch


def _apply_log_derived_job_patch(job_id: str) -> dict[str, Any] | None:
    patch = _log_derived_job_patch(job_id)
    if not patch:
        return None
    from .training_dataset_zip import _update_job

    return _update_job(job_id, patch)


def _fetch_and_store_system_stats(job_id: str, client: Any) -> dict[str, Any] | None:
    stats_fn = getattr(client, "stats", None)
    if not callable(stats_fn):
        return None
    try:
        raw = stats_fn()
    except FizgigError:
        return None
    if not isinstance(raw, dict):
        return None
    enriched = dict(raw)
    ssh_metrics = _ssh_sensor_metrics_for_job(job_id)
    for key, val in ssh_metrics.items():
        if val and not enriched.get(key):
            enriched[key] = val
    if not any(
        enriched.get(key)
        for key in ("gpu_temp", "gpuTemp", "temp", "gpu_util", "gpuUtil", "util")
    ):
        json_fn = getattr(client, "json", None)
        if callable(json_fn):
            try:
                prefs = json_fn("GET", "/api/prefs")
                gpus = prefs.get("gpus") if isinstance(prefs, dict) else None
                if isinstance(gpus, list) and gpus:
                    want = str(prefs.get("cuda_device") or "").strip()
                    gpu = next(
                        (
                            item for item in gpus
                            if isinstance(item, dict)
                            and want
                            and (str(item.get("uuid") or "") == want or str(item.get("index") or "") == want)
                        ),
                        None,
                    ) or next((item for item in gpus if isinstance(item, dict)), None)
                    if gpu:
                        for key, src in (
                            ("gpu_temp", "temp"),
                            ("gpu_fan", "fan"),
                            ("gpu_util", "util"),
                            ("gpu_power", "power"),
                            ("gpu_power_limit", "power_limit"),
                        ):
                            val = gpu.get(src)
                            if val not in (None, "") and not enriched.get(key):
                                enriched[key] = val
            except Exception:  # noqa: BLE001
                pass
    norm = _normalize_system_stats(enriched)
    if not norm:
        return None
    st = _ensure_job_log_state(job_id)
    with _DISPATCH_LOCK:
        st["systemStats"] = norm
    _persist_job_log_state(job_id, st)
    return norm


def _log_telemetry_snapshot(job_id: str, row: Any = None) -> dict[str, Any]:
    """Build the unified telemetry snapshot shared by /logs and SSE push."""
    if row is None:
        try:
            with get_conn() as conn:
                row = conn.execute(
                    "SELECT epochs, phase FROM training_jobs WHERE id = ?", (job_id,)
                ).fetchone()
        except Exception:  # noqa: BLE001
            row = None
    st = _ensure_job_log_state(job_id)
    with _DISPATCH_LOCK:
        lp = st.get("latestLogPoint") if isinstance(st.get("latestLogPoint"), dict) else {}
        speed_text = str(st.get("speedText") or "")
        eta_text = str(st.get("etaText") or "")
        speed_val: float | None = None
        if speed_text:
            speed_val, _ = _parse_speed_it_per_sec(speed_text)
        eta_val = _parse_eta_seconds(eta_text) if eta_text else None
        epochs = 0
        if row is not None:
            try:
                epochs = int(row["epochs"] or 0)
            except (KeyError, IndexError, TypeError, ValueError):
                epochs = 0
        stage = (
            "采样"
            if str(st.get("logPhase") or "") == "sampling"
            else "训练"
            if str(st.get("logPhase") or "") == "training"
            else "训练"
            if str(st.get("stage") or "").strip().lower() == "training"
            else str(st.get("stage") or "")
        )
        return {
            "stage": stage,
            "speedText": speed_text,
            "etaText": eta_text,
            "percent": float(st.get("percent") or 0.0),
            "lossHistory": list(st.get("lossHistory") or []),
            "systemStats": st.get("systemStats"),
            "updatedAt": int(st.get("updatedAt") or 0),
            "step": int(lp.get("step") or st.get("logStep") or 0),
            "totalSteps": int(st.get("logTotalSteps") or 0),
            "epoch": int(st.get("lastEpoch") or 0),
            "epochs": epochs,
            "loss": float(lp.get("loss") or 0.0),
            "lr": str(st.get("lr") or ""),
            "speedItPerSec": float(speed_val or 0.0),
            "etaSec": int(eta_val or 0),
        }


def _publish_log_update(
    job_id: str, new_lines: list[dict[str, Any]], *, row: Any = None
) -> dict[str, Any]:
    """Apply log-derived metrics to the job and broadcast one unified snapshot."""
    telemetry = _log_telemetry_snapshot(job_id, row)
    _apply_log_derived_job_patch(job_id)
    st = _ensure_job_log_state(job_id)
    with _DISPATCH_LOCK:
        lines_buf = list(st.get("lines") or [])
        next_cursor = max((int(item.get("line") or 0) for item in lines_buf), default=0)
        total_buffered = len(lines_buf)
    event_bus.publish(
        "training.log_updated",
        {
            "jobId": job_id,
            "lines": new_lines[-_MAX_LOG_LINES:],
            "next": next_cursor,
            "totalBuffered": total_buffered,
            "telemetry": telemetry,
        },
    )
    return telemetry

def _sync_job_loss_from_fizgig(
    job_id: str,
    client: FizgigClient,
    *,
    run_id: str = "",
    is_running: bool = False,
) -> bool:
    """Fetch per-run loss curve from Fizgig /api/runs/loss (isolated from other runs)."""
    if not run_id and not is_running:
        return False
    run_loss_fn = getattr(client, "run_loss", None)
    if not callable(run_loss_fn):
        return False
    try:
        data = run_loss_fn(run_id=run_id, live=is_running and not run_id)
    except FizgigError:
        return False
    if not isinstance(data, dict):
        return False

    raw_points = data.get("points") or []
    raw_avg = data.get("running_avg") or []
    epoch_by_step: dict[int, int] = {}
    fallback_pts: list[dict[str, Any]] = []
    for item in raw_points:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            continue
        try:
            s = int(item[0])
            ep = int(item[1])
            lv = float(item[2])
        except (TypeError, ValueError):
            continue
        if s > 0 and lv > 0:
            epoch_by_step[s] = ep
            fallback_pts.append({"step": s, "epoch": ep, "loss": round(lv, 5)})

    parsed: list[dict[str, Any]] = []
    for item in raw_avg:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        try:
            s = int(item[0])
            lv = float(item[1])
        except (TypeError, ValueError):
            continue
        if s > 0 and lv > 0:
            parsed.append({"step": s, "epoch": epoch_by_step.get(s, 0), "loss": round(lv, 5)})

    if not parsed:
        parsed = fallback_pts
    if not parsed:
        return False

    if len(parsed) > _MAX_LOSS_POINTS:
        stride = (len(parsed) - 1) / (_MAX_LOSS_POINTS - 1)
        sampled = [parsed[int(round(i * stride))] for i in range(_MAX_LOSS_POINTS - 1)]
        sampled.append(parsed[-1])
        parsed = sampled

    st = _ensure_job_log_state(job_id)
    with _DISPATCH_LOCK:
        run_id_changed = False
        if run_id:
            prev_run_id = str(st.get("runId") or "")
            if prev_run_id != run_id:
                st["runId"] = run_id
                if prev_run_id:
                    run_id_changed = True
                    st["lines"] = []
                    st["next"] = 0
                    st["cursor"] = 0
                    st["lossHistory"] = []
        existing_hist: list[dict[str, Any]] = [] if run_id_changed else list(st.get("lossHistory") or [])
        latest_log = st.get("latestLogPoint") if not run_id_changed else None
        if run_id_changed:
            st["latestLogPoint"] = None
        if isinstance(latest_log, dict) and int(latest_log.get("step") or 0) > 0:
            log_step = int(latest_log["step"])
            parsed = [pt for pt in parsed if int(pt.get("step") or 0) <= log_step]
            existing_hist = [pt for pt in existing_hist if int(pt.get("step") or 0) <= log_step]
        prev_hist = list(existing_hist)
        by_step: dict[int, dict[str, Any]] = {}
        for pt in existing_hist:
            step_key = int(pt.get("step") or 0)
            if step_key > 0:
                by_step[step_key] = pt
        for pt in parsed:
            step_key = int(pt.get("step") or 0)
            if step_key > 0:
                by_step[step_key] = pt
        if isinstance(latest_log, dict) and int(latest_log.get("step") or 0) > 0:
            log_step = int(latest_log["step"])
            hold_epoch = int(st.get("logLossHoldEpoch") or 0)
            log_epoch = int(latest_log.get("epoch") or 0)
            hold_log_point = bool(hold_epoch and log_epoch == hold_epoch)
            if log_step not in by_step and not hold_log_point:
                by_step[log_step] = {
                    "step": log_step,
                    "epoch": log_epoch,
                    "loss": round(float(latest_log.get("loss") or 0), 5),
                }
        merged = [by_step[k] for k in sorted(by_step)][-_MAX_LOSS_POINTS:]
        if not run_id_changed and prev_hist == merged:
            return False
        st["lossHistory"] = merged
        st["updatedAt"] = int(time.time() * 1000)
    _persist_job_log_state(job_id, st)
    return True

_HF_CKPT_EPOCH_RE = re.compile(r"-(\d+)(?:\.safetensors)?$")


def _hf_lora_sort_key(item: dict[str, Any]) -> tuple[int, int, str]:
    name = str(item.get("name") or "")
    match = _HF_CKPT_EPOCH_RE.search(name)
    if name.endswith(".safetensors") and match is None:
        return (1, 10**9, name)
    return (0, int(match.group(1)) if match else 0, name)


def _record_colab_checkpoint_hf_archive(
    job_id: str,
    *,
    repo: str,
    prefix: str,
    filename: str,
    repo_path: str,
    size: int,
    executor: str = "colab-auto",
) -> None:
    """Expose a Colab-auto-archived checkpoint on the training card.

    Colab runs push each freshly saved epoch checkpoint directly to Hugging
    Face, but previously never updated ``training_jobs.hf_backup_json``. The
    training card reads that column, so it stayed blank until the final upload.
    Merging every verified checkpoint into the same payload shape lets the card
    show and download newly archived LoRAs while training is still running.
    """
    clean_prefix = str(prefix or "").strip("/")
    tree_subpath = f"{clean_prefix}/loras" if clean_prefix else "loras"
    download_url = (
        f"https://huggingface.co/{repo}/resolve/main/{quote(repo_path, safe='/')}"
    )
    repo_url = f"https://huggingface.co/{repo}/tree/main/{quote(tree_subpath, safe='/')}"
    now_ms = int(time.time() * 1000)
    with _DISPATCH_LOCK:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT hf_backup_json FROM training_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if not row:
                return
            try:
                current = json.loads(row["hf_backup_json"] or "{}")
            except (TypeError, ValueError):
                current = {}
            if not isinstance(current, dict):
                current = {}
            merged = dict(current)
            raw_files = merged.get("files")
            files = (
                [dict(item) for item in raw_files if isinstance(item, dict)]
                if isinstance(raw_files, list)
                else []
            )
            entry = {
                "kind": "lora",
                "name": filename,
                "repoPath": repo_path,
                "size": int(size or 0),
                "downloadUrl": download_url,
            }
            for idx, item in enumerate(files):
                if str(item.get("repoPath") or "") == repo_path or (
                    item.get("kind") == "lora"
                    and str(item.get("name") or "") == filename
                ):
                    files[idx] = {**item, **entry}
                    break
            else:
                files.append(entry)

            merged["repo"] = str(merged.get("repo") or repo)
            merged["prefix"] = str(merged.get("prefix") or prefix)
            merged["repoUrl"] = str(merged.get("repoUrl") or repo_url)
            merged["files"] = files

            current_state = str(current.get("state") or "").lower()
            current_executor = str(current.get("executor") or "")
            full_upload_owns_state = (
                current_state == "running"
                or current_executor in {"fizgig-host", "modal-cpu"}
            )
            if not full_upload_owns_state:
                lora_files = sorted(
                    (item for item in files if item.get("kind") == "lora"),
                    key=_hf_lora_sort_key,
                )
                if len(lora_files) == len(files):
                    merged["files"] = lora_files
                latest = lora_files[-1] if lora_files else {}
                merged.update(
                    {
                        "ok": True,
                        "state": "done",
                        "executor": str(executor or "colab-auto"),
                        "finalDownloadUrl": str(latest.get("downloadUrl") or ""),
                        "done": len(lora_files),
                        "total": len(lora_files),
                        "bytes": sum(int(item.get("size") or 0) for item in lora_files),
                        "error": "",
                    }
                )
            merged["updatedAt"] = now_ms
            if merged == current:
                return
        from .training_dataset_zip import _update_job

        _update_job(
            job_id,
            {"hf_backup_json": json.dumps(merged, ensure_ascii=False)},
        )


def _maybe_upload_colab_checkpoints_to_hf(
    job_id: str,
    server_id: str,
    client: FizgigClient,
    *,
    lora_name: str,
    cur_epoch: int,
    run: dict[str, Any],
) -> None:
    """Auto-upload newly saved `.safetensors` checkpoints to HF on Colab and local Fizgig runs."""
    import tempfile

    with get_server_conn() as sconn:
        srv_row = sconn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
    with get_conn() as conn:
        job_row = conn.execute(
            "SELECT dataset_name, target_lora FROM training_jobs WHERE id = ?", (job_id,)
        ).fetchone()
    if not srv_row or not job_row:
        return
    try:
        srv_cfg = json.loads(srv_row["config_json"] or "{}")
    except (TypeError, ValueError):
        srv_cfg = {}
    kind = str(srv_row["kind"] or "").lower()
    launcher_mode = str(srv_cfg.get("launcher_mode") or "").lower() if isinstance(srv_cfg, dict) else ""
    is_colab = kind == "colab" or launcher_mode == "colab"
    srv_url = str(srv_row["url"] or "").strip().lower()
    is_local_fizgig = (
        kind == "fizgig"
        and launcher_mode == "ssh"
        and ".modal.run" not in srv_url
    )
    if not is_colab and not is_local_fizgig:
        return
    auto_executor = "colab-auto" if is_colab else "fizgig-auto"

    data_dir = get_data_dir()
    hf_cfg = _hf_backup.load(data_dir)
    hf_tok = _hf_backup.token(data_dir)
    if not hf_cfg.get("enabled") or not str(hf_cfg.get("repo") or "").strip() or not hf_tok:
        return

    st = _ensure_job_log_state(job_id)
    with _DISPATCH_LOCK:
        raw_candidates = list(st.get("savedCheckpoints") or [])
    # Only checkpoints saved by THIS run. The log stream is shared with the
    # previous run, so stale `[save]` lines can still sit in savedCheckpoints
    # for a moment; without this filter the previous LoRA's checkpoints were
    # uploaded under the new run's HF prefix.
    def _belongs_to_run(path: str) -> bool:
        name = Path(str(path)).name
        return name == f"{lora_name}.safetensors" or name.startswith(f"{lora_name}-")

    candidates = [p for p in raw_candidates if _belongs_to_run(p)]
    output_dir = str(run.get("output_dir") or "/content/fizgig/output_loras").strip().rstrip("/")
    if output_dir and lora_name and cur_epoch > 1:
        for ep in range(1, cur_epoch):
            ep_path = f"{output_dir}/{lora_name}-{ep:06d}.safetensors"
            if ep_path not in candidates:
                candidates.append(ep_path)

    pending: list[str] = []
    with _DISPATCH_LOCK:
        for p in candidates:
            key = (job_id, p)
            if key not in _COLAB_CKPT_UPLOAD_DONE and key not in _COLAB_CKPT_UPLOAD_INFLIGHT:
                _COLAB_CKPT_UPLOAD_INFLIGHT.add(key)
                pending.append(p)
    if not pending:
        return

    dataset = _ascii_slug(str(job_row["dataset_name"] or lora_name))
    stored_target = str(job_row["target_lora"] or "").strip()
    target, version = _hf_backup.split_target_and_version(lora_name, stored_target)
    resolved_repo, resolved_prefix = _hf_backup.repo_and_prefix(
        hf_cfg, dataset=dataset, lora=lora_name, target=target, version=version
    )
    private = bool(hf_cfg.get("private", True))

    def _mark_done(key: tuple[str, str]) -> None:
        with _DISPATCH_LOCK:
            _COLAB_CKPT_UPLOAD_DONE.add(key)

    def _publish_archived(filename: str, repo_path: str, size: int) -> None:
        try:
            _record_colab_checkpoint_hf_archive(
                job_id,
                repo=resolved_repo,
                prefix=resolved_prefix,
                filename=filename,
                repo_path=repo_path,
                size=size,
                executor=auto_executor,
            )
        except Exception:  # noqa: BLE001 - a card sync must never break uploads
            pass

    def _worker() -> None:
        try:
            from huggingface_hub import HfApi

            api = HfApi(token=hf_tok)
            api.create_repo(resolved_repo, repo_type="model", private=private, exist_ok=True)
            for remote_path in pending:
                key = (job_id, remote_path)
                filename = Path(remote_path).name
                repo_path = f"{resolved_prefix}/loras/{filename}"
                try:
                    existing_size = -1
                    try:
                        existing = api.get_paths_info(
                            resolved_repo, [repo_path], repo_type="model"
                        )
                        if existing:
                            existing_size = int(getattr(existing[0], "size", -1) or -1)
                    except Exception:  # noqa: BLE001 - nothing landed yet
                        existing_size = -1
                    with client.open_download(remote_path) as resp:
                        if resp.status_code == 404:
                            _mark_done(key)
                            continue
                        resp.raise_for_status()
                        declared_raw = None
                        headers = getattr(resp, "headers", None)
                        if headers is not None and hasattr(headers, "get"):
                            declared_raw = headers.get("Content-Length")
                        if (
                            existing_size > 0
                            and declared_raw is not None
                            and str(declared_raw).isdigit()
                            and int(declared_raw) == existing_size
                        ):
                            _mark_done(key)
                            _publish_archived(filename, repo_path, existing_size)
                            continue
                        with tempfile.TemporaryDirectory(prefix="lf-ckpt-") as tmpdir:
                            part_path = Path(tmpdir) / f"{filename}.part"
                            final_path = Path(tmpdir) / filename
                            size = 0
                            with part_path.open("wb") as fh:
                                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                                    if chunk:
                                        fh.write(chunk)
                                        size += len(chunk)
                            if size <= 0:
                                continue
                            part_path.rename(final_path)
                            if existing_size > 0 and existing_size == size:
                                _mark_done(key)
                                _publish_archived(filename, repo_path, size)
                                continue
                            api.upload_file(
                                path_or_fileobj=str(final_path),
                                path_in_repo=repo_path,
                                repo_id=resolved_repo,
                                repo_type="model",
                            )
                    _mark_done(key)
                    _publish_archived(filename, repo_path, size)
                    event_bus.publish(
                        "toast",
                        {"message": f"已自动备份检查点至 HF：{filename} → {resolved_repo}/{repo_path}"},
                    )
                except Exception as exc:  # noqa: BLE001
                    event_bus.publish(
                        "toast",
                        {"message": f"检查点 {filename} 自动备份 HF 失败：{exc}"},
                    )
                finally:
                    with _DISPATCH_LOCK:
                        _COLAB_CKPT_UPLOAD_INFLIGHT.discard(key)
        except Exception:  # noqa: BLE001
            with _DISPATCH_LOCK:
                for remote_path in pending:
                    _COLAB_CKPT_UPLOAD_INFLIGHT.discard((job_id, remote_path))

    ctx = contextvars.copy_context()
    threading.Thread(
        target=ctx.run,
        args=(_worker,),
        name=f"lf-colab-ckpt-hf-{job_id}",
        daemon=True,
    ).start()
