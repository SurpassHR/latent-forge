from __future__ import annotations

"""Shared state, small public helpers and client wiring for the training modules.

Extracted from ``training_service.py`` without behavior changes. Symbols keep
their original names; ``training_service`` re-exports them so existing call
sites and tests keep working.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any
from urllib.parse import quote

from ldp.fizgig import (
    FizgigClient,
    FizgigError,
)

from ..config import get_data_dir, train_samples_dir
from .dataset_service import _ascii_slug
from ..db import (
    fetch_collection_names,
    fetch_job_system_stats,
    get_conn,
    get_server_conn,
    serialize_training_job,
)
from ..events import event_bus
from . import colab_manager, modal_bridge, modal_manager

_DISPATCH_LOCK = threading.RLock()
_ACTIVE_STOP_EVENTS: dict[str, threading.Event] = {}
_JOB_LOG_CACHE: dict[str, dict[str, Any]] = {}
_SCHEMA_CACHE: dict[str, list[dict[str, Any]]] = {}
_ACTIVE_LOG_PHASES = {"training"}
_MAX_LOG_LINES = 800
_MAX_LOSS_POINTS = 2000


def _compact_loss_history(hist: list[dict[str, Any]]) -> None:
    """Keep the full step range when the point budget is exceeded.

    Halving resolution instead of dropping the oldest points preserves the
    entire run curve (from the first step through the latest point).
    """
    if len(hist) <= _MAX_LOSS_POINTS:
        return
    latest = hist[-1]
    pruned = hist[:-1:2]
    if not pruned or int(pruned[-1].get("step") or 0) != int(latest.get("step") or 0):
        pruned.append(latest)
    hist[:] = pruned
_UPLOAD_CACHE_KV_KEY = "fizgig_dataset_upload_cache_v1"
_LOG_STEP_RE = re.compile(
    r"(?P<step>\d+)/(?P<total>\d+)\s*\[[^\]<]+<(?P<eta>[^\],]+),\s*(?P<speed>[0-9.]+\s*(?:s/it|it/s))[^\]]*?"
    r"(?:avr_loss|loss)=(?P<loss>[0-9.]+)(?:[^\]]*?\blr=(?P<lr>[0-9.eE+-]+))?",
    re.IGNORECASE,
)
_LOG_STEP_SIMPLE_RE = re.compile(
    r"steps:[^\n]*?(?P<step>\d+)/(?P<total>\d+)[^\n]*?(?:avr_loss|loss)=(?P<loss>[0-9.]+)",
    re.IGNORECASE,
)
_LOG_EPOCH_RE = re.compile(r"\bepoch\s+(?P<epoch>\d+)(?:/\d+)?\b", re.IGNORECASE)
_LOG_EPOCH_INC_RE = re.compile(
    r"\bepoch\s+incremented:\s*\d+\s*(?:->|→)\s*(?P<epoch>\d+)\b", re.IGNORECASE
)
_SAMPLE_LOG_RE = re.compile(
    r"\[(?:sample(?:\s+override)?|preview-vram|thumbnail)\]", re.IGNORECASE
)
_TRAIN_LOG_RE = re.compile(
    r"(?:^steps:\s|epoch incremented:|\bepoch\s+\d+/\d+\b|"
    r"\[(?:warm-up|resume|save|state|ema|precision|compile)\]|"
    r"^LoRA rank |^optimizer:|^Loading |MOSS-Image:)",
    re.IGNORECASE,
)
_ENABLE_LIVE_DISPATCH = True
_POLL_INTERVAL = 1.0

def _release_modal_if_idle(server_id: str | None) -> bool:
    """Stop the associated Modal app immediately when no active Modal jobs remain."""
    if not _ENABLE_LIVE_DISPATCH or not server_id:
        return False
    modal_srv = modal_manager.find_modal_server_for_training(server_id)
    if not modal_srv:
        return False
    modal_id = str(modal_srv["id"])
    cfg = modal_manager.resolve_modal_config(modal_srv)
    if not cfg.get("auto_stop", True) or not cfg.get("cli_resolved"):
        return False

    is_up = (
        modal_manager.is_running_or_starting(modal_id)
        or str(modal_srv.get("status") or "").lower() in {"online", "starting"}
    )
    if not is_up:
        return False

    with get_conn() as conn:
        active_rows = conn.execute(
            "SELECT id, server_id, phase, hf_backup_json FROM training_jobs"
        ).fetchall()
    for r in active_rows:
        phase = str(r["phase"] or "")
        hf_running = False
        raw_hf = str(r["hf_backup_json"] or "").strip()
        if raw_hf:
            try:
                hf_obj = json.loads(raw_hf)
                hf_running = isinstance(hf_obj, dict) and str(hf_obj.get("state") or "").lower() == "running"
            except (TypeError, ValueError):
                pass
        if phase not in {"uploading", "training"} and not hf_running:
            continue
        other_modal = modal_manager.find_modal_server_for_training(r["server_id"])
        if other_modal and str(other_modal["id"]) == modal_id:
            return False

    try:
        modal_manager.stop_modal(modal_id)
        return True
    except Exception:  # noqa: BLE001
        return False


def _release_colab_if_idle(
    server_id: str | None, job_id: str | None = None, *, force: bool = False
) -> bool:
    """Stop the associated Colab VM immediately when no active Colab jobs or HF uploads remain."""
    if not _ENABLE_LIVE_DISPATCH or not server_id:
        return False
    colab_srv = colab_manager.find_colab_server_for_training(server_id)
    if not colab_srv:
        return False
    colab_id = str(colab_srv["id"])
    cfg = colab_manager.resolve_colab_config(colab_srv)

    job_wants_shutdown = False
    if job_id:
        with get_conn() as conn:
            job_row = conn.execute(
                "SELECT sample_config_json FROM training_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
        if job_row:
            try:
                sc = json.loads(job_row["sample_config_json"] or "{}")
            except (TypeError, ValueError):
                sc = {}
            job_wants_shutdown = isinstance(sc, dict) and bool(sc.get("shutdownAfterTrain"))

    rt_status: dict[str, Any] = {}
    try:
        rt_status = colab_manager.get_runtime(colab_id).status()
    except Exception:  # noqa: BLE001
        rt_status = {}
    if not force:
        if bool(rt_status.get("keepalive")) or bool(rt_status.get("auto_release_blocked")):
            return False
        if not job_wants_shutdown and not cfg.get("auto_stop_after_train", True):
            return False
        if not cfg.get("auto_stop", True):
            return False
    if not cfg.get("cli_resolved"):
        return False

    is_up = (
        colab_manager.is_running_or_starting(colab_id)
        or str(colab_srv.get("status") or "").lower() in {"online", "starting", "stopping"}
        or bool(rt_status.get("active_sessions"))
        or bool(rt_status.get("tunnel_active"))
    )
    if not is_up:
        return False

    with get_conn() as conn:
        # Jobs are stored under the Fizgig server id (``server_id``), while
        # ``colab_id`` is only the linked Colab launcher. Matching on the
        # Colab id alone found zero rows, so the idle guard never fired and
        # stopping one job released the VM out from under every other job.
        ids = [str(colab_id or ""), str(server_id or "")]
        ids = [item for item in dict.fromkeys(ids) if item]
        placeholders = ", ".join("?" for _ in ids)
        active_rows = conn.execute(
            f"SELECT id, server_id, phase, hf_backup_json FROM training_jobs "
            f"WHERE server_id IN ({placeholders})",
            ids,
        ).fetchall()
    for r in active_rows:
        phase = str(r["phase"] or "")
        hf_running = False
        raw_hf = str(r["hf_backup_json"] or "").strip()
        if raw_hf:
            try:
                hf_obj = json.loads(raw_hf)
                hf_running = isinstance(hf_obj, dict) and str(hf_obj.get("state") or "").lower() == "running"
            except (TypeError, ValueError):
                pass
        if phase in {"uploading", "training"} or hf_running:
            return False

    try:
        colab_manager.stop_colab(colab_id)
        return True
    except Exception:  # noqa: BLE001
        return False


def _maybe_shutdown_linux_host_after_train(job_id: str, server_id: str | None) -> bool:
    """Power off a self-hosted Linux training machine via SSH after job (and HF upload) completes."""
    import subprocess

    if not _ENABLE_LIVE_DISPATCH or not server_id:
        return False
    with get_conn() as conn:
        job_row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not job_row:
            return False
        try:
            sc = json.loads(job_row["sample_config_json"] or "{}")
        except (TypeError, ValueError):
            sc = {}
        if not isinstance(sc, dict) or not bool(sc.get("shutdownAfterTrain")):
            return False
    with get_server_conn() as sconn:
        srv_row = sconn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
    if not srv_row:
        return False
    with get_conn() as conn:
        srv_kind = str(srv_row["kind"] or "").lower()
        srv_url = str(srv_row["url"] or "").lower()
        if srv_kind == "modal" or ".modal.run" in srv_url:
            return False

        # Ensure no other active or uploading jobs remain on this server
        other_rows = conn.execute(
            "SELECT id, phase, error, hf_backup_json FROM training_jobs WHERE server_id = ? AND id != ?",
            (server_id, job_id),
        ).fetchall()
        for r in other_rows:
            ph = str(r["phase"] or "")
            if ph in {"uploading", "training", "queued"}:
                return False
            if ph == "blocked" and "already going" in str(r["error"] or "").lower():
                return False
            raw_hf = str(r["hf_backup_json"] or "").strip()
            if raw_hf:
                try:
                    hf_obj = json.loads(raw_hf)
                    if isinstance(hf_obj, dict) and str(hf_obj.get("state") or "").lower() == "running":
                        return False
                except (TypeError, ValueError):
                    pass

    try:
        cfg = json.loads(srv_row["config_json"] or "{}")
    except (TypeError, ValueError):
        cfg = {}
    if isinstance(cfg, dict) and str(cfg.get("launcher_mode") or "").lower() == "colab":
        return False
    launcher = cfg.get("launcher") if isinstance(cfg, dict) and isinstance(cfg.get("launcher"), dict) else {}
    host = str(launcher.get("host") or "").strip() or str(srv_row["name"] or "").strip()
    if not host or host.startswith("-") or not _SAFE_SSH_HOST_RE.match(host):
        event_bus.publish("toast", {"message": f"未能关闭训练机：无效的 SSH 主机名 ({host or '未配置'})"})
        return False

    shutdown_cmd = str(launcher.get("shutdown_command") or "").strip() or "sudo -n shutdown -h now || systemctl poweroff -i"
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", host, shutdown_cmd],
            capture_output=True,
            text=True,
            timeout=12,
        )
        if proc.returncode == 0 or "closed by remote host" in (proc.stderr or "").lower():
            event_bus.publish("toast", {"message": f"训练已完成，已发送关机指令到 {srv_row['name']} ({host})"})
            return True
        detail = ((proc.stderr or proc.stdout or "").strip().splitlines() or [f"exit {proc.returncode}"])[-1]
        event_bus.publish("toast", {"message": f"训练机 {srv_row['name']} 自动关机失败：{detail}"})
        return False
    except Exception as exc:  # noqa: BLE001
        event_bus.publish("toast", {"message": f"训练机 {srv_row['name']} 自动关机异常：{exc}"})
        return False


def set_job_shutdown_after_train(job_id: str, enabled: bool) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        try:
            sc = json.loads(row["sample_config_json"] or "{}")
        except (TypeError, ValueError):
            sc = {}
        if not isinstance(sc, dict):
            sc = {}
        sc["shutdownAfterTrain"] = bool(enabled)
        conn.execute(
            "UPDATE training_jobs SET sample_config_json = ? WHERE id = ?",
            (json.dumps(sc, ensure_ascii=False), job_id),
        )
        upd = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        names = fetch_collection_names(conn)
    serialized = serialize_training_job(upd, collection_names=names)
    event_bus.publish("training.updated", {"job": serialized})
    event_bus.publish(
        "toast",
        {"message": "已开启训练结束后自动关机" if enabled else "已取消训练结束后自动关机"},
    )
    return serialized


def _pick_training_server(conn: sqlite3.Connection, server_id: str | None) -> Any:
    # Servers live in the global registry, not the per-workspace DB, so this
    # ignores the caller's workspace conn and reads the global one instead.
    # ``conn`` is kept for call-site compatibility.
    del conn
    with get_server_conn() as sconn:
        if server_id:
            srv = sconn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
            if srv:
                return srv
        return sconn.execute(
            "SELECT * FROM servers WHERE kind IN ('fizgig', 'modal', 'colab') ORDER BY active DESC, created_at ASC LIMIT 1"
        ).fetchone()


def _resolve_fizgig_client(
    srv: Any, *, timeout: float = 15.0, reason: str = "active_job"
) -> FizgigClient:
    return modal_bridge.build_fizgig_client(
        srv,
        reason=reason,
        timeout=timeout,
        client_cls=FizgigClient,
    )

_SPEED_RE = re.compile(r"^([0-9]+(?:\.[0-9]+)?)\s*(s/it|it/s)$", re.IGNORECASE)
_ALLOWED_REMOTE_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
_SAMPLE_REF_RE = re.compile(r"_r(\d+)_")
_REMOTE_REF_DIR_CACHE: dict[tuple[str, str], tuple[float, list[tuple[str, str]]]] = {}
_REMOTE_REF_CACHE_TTL = 60.0

def _parse_int(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return int(raw)
    text = str(raw).strip()
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _parse_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_eta_seconds(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return max(0, int(raw))
    text = str(raw).strip()
    if not text:
        return None
    if ":" in text:
        parts = text.split(":")
        if len(parts) in {2, 3}:
            try:
                nums = [int(p.strip()) for p in parts]
                if len(nums) == 2:
                    return max(0, nums[0] * 60 + nums[1])
                return max(0, nums[0] * 3600 + nums[1] * 60 + nums[2])
            except ValueError:
                return None
    num = _parse_float(text)
    return max(0, int(num)) if num is not None else None


def _parse_speed_it_per_sec(raw: Any) -> tuple[float | None, str]:
    if raw is None or isinstance(raw, bool):
        return None, ""
    if isinstance(raw, (int, float)):
        val = round(max(0.0, float(raw)), 6)
        return val, (f"{round(val, 2)} it/s" if val > 0 else "")
    text = str(raw).strip()
    if not text:
        return None, ""
    m = _SPEED_RE.match(text)
    if m:
        num = float(m.group(1))
        unit = m.group(2).lower()
        if unit == "s/it":
            return (round(1.0 / num, 6) if num > 0 else 0.0), text
        return round(num, 6), text
    num = _parse_float(text)
    if num is not None:
        val = round(max(0.0, num), 6)
        return val, f"{round(val, 2)} it/s"
    return None, text


def _parse_fizgig_run_metrics(run: dict[str, Any]) -> dict[str, Any]:
    prog = run.get("progress") if isinstance(run.get("progress"), dict) else {}
    epoch = _parse_int(prog["epoch"] if "epoch" in prog else run.get("epoch"))
    total_epochs = _parse_int(
        prog["total_epochs"] if "total_epochs" in prog else run.get("total_epochs")
    )
    step = _parse_int(prog["step"] if "step" in prog else run.get("step"))
    total_steps = _parse_int(
        prog["total_steps"] if "total_steps" in prog else run.get("total_steps")
    )
    loss = _parse_float(prog["loss"] if "loss" in prog else run.get("loss"))
    lr = str(prog.get("lr") if prog.get("lr") is not None else (run.get("lr") or "")).strip()
    speed_raw = prog.get("speed") if prog.get("speed") is not None else run.get("speed")
    speed_it, speed_text = _parse_speed_it_per_sec(speed_raw)
    if prog.get("eta") is not None:
        eta_raw = prog.get("eta")
    elif run.get("eta_seconds") is not None:
        eta_raw = run.get("eta_seconds")
    else:
        eta_raw = run.get("eta")
    eta_sec = _parse_eta_seconds(eta_raw)
    eta_text = str(prog.get("eta") or "").strip()
    percent = _parse_float(prog["percent"] if "percent" in prog else run.get("percent"))
    if percent is None and step is not None and total_steps and total_steps > 0:
        percent = round(min(100.0, max(0.0, (step * 100.0) / total_steps)), 1)
    return {
        "epoch": epoch,
        "total_epochs": total_epochs,
        "step": step,
        "total_steps": total_steps,
        "loss": round(loss, 4) if loss is not None else None,
        "lr": lr,
        "speed_it_per_sec": speed_it,
        "speed_text": speed_text,
        "eta_sec": eta_sec,
        "eta_text": eta_text,
        "percent": percent,
    }

def _resolve_remote_ref_list(
    client: FizgigClient,
    server_id: str,
    sample_ref_dir: str,
    sample_ref_file: str,
) -> list[tuple[str, str]]:
    clean_dir = sample_ref_dir.strip()
    clean_file = sample_ref_file.strip()
    if clean_dir:
        cache_key = (server_id, clean_dir)
        now = time.monotonic()
        with _DISPATCH_LOCK:
            cached = _REMOTE_REF_DIR_CACHE.get(cache_key)
            if cached and (now - cached[0]) < _REMOTE_REF_CACHE_TTL:
                return list(cached[1])
        try:
            res = client.samples(clean_dir, "")
            items = res.get("items")
            if not isinstance(items, list):
                items = res.get("samples")
            refs: list[tuple[str, str]] = []
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    r_path = str(item.get("path") or "").strip()
                    if not r_path:
                        continue
                    r_name = str(item.get("name") or Path(r_path).name).strip()
                    refs.append((r_name, r_path))
            refs.sort(key=lambda pair: pair[0])
            with _DISPATCH_LOCK:
                _REMOTE_REF_DIR_CACHE[cache_key] = (now, refs)
            return list(refs)
        except FizgigError:
            if clean_file:
                return [(Path(clean_file).name, clean_file)]
            return []
    if clean_file:
        return [(Path(clean_file).name, clean_file)]
    return []

def _remote_media_cache_path(server_id: str, remote_path: str) -> Path:
    clean_path = str(remote_path or "").strip()
    ext = Path(clean_path).suffix.lower()
    if ext not in _ALLOWED_REMOTE_IMAGE_EXTS:
        ext = ".png"
    digest = hashlib.sha256(f"{server_id}|{clean_path}".encode("utf-8")).hexdigest()
    return train_samples_dir() / "_remote_cache" / f"{digest}{ext}"


def _write_media_cache(cache_path: Path, data: bytes) -> None:
    if not data:
        return
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_name(cache_path.name + ".part")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, cache_path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _ensure_remote_media_cached(client: FizgigClient, server_id: str, remote_path: str) -> None:
    """Download a sample/ref image once to local disk while the training worker is already active."""
    if not server_id or not remote_path or not remote_path.startswith("/"):
        return
    cache_path = _remote_media_cache_path(server_id, remote_path)
    if cache_path.is_file() and cache_path.stat().st_size > 0:
        return
    try:
        resp = client.media(remote_path)
        try:
            data = resp.content
        finally:
            resp.close()
        _write_media_cache(cache_path, data)
    except FizgigError:
        pass

def _fetch_fizgig_samples(
    client: FizgigClient,
    *,
    server_id: str,
    output_dir: str,
    lora_name: str,
    fallback_folder: str = "",
    run_id: str = "",
    current_epoch: int = 0,
    sample_ref_dir: str = "",
    sample_ref_file: str = "",
    sample_pairing: str = "one_to_one",
) -> list[dict[str, Any]]:
    folder = f"{output_dir.rstrip('/')}/sample" if output_dir.strip() else fallback_folder.strip()
    if not folder:
        return []
    run_arg = lora_name.strip() if output_dir.strip() else (run_id.strip() or lora_name.strip())
    try:
        smp_res = client.samples(folder, run_arg)
    except FizgigError:
        return []
    raw_items = smp_res.get("items")
    if not isinstance(raw_items, list):
        raw_items = smp_res.get("samples")
    if not isinstance(raw_items, list) or not raw_items:
        return []

    ref_list: list[tuple[str, str]] = []
    if server_id and (sample_ref_dir.strip() or sample_ref_file.strip()):
        ref_list = _resolve_remote_ref_list(
            client, server_id, sample_ref_dir, sample_ref_file
        )
    pairing_mode = (sample_pairing or "one_to_one").strip().lower()

    formatted: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items[:24]):
        if not isinstance(item, dict):
            continue
        remote_path = str(item.get("path") or "").strip()
        if remote_path and server_id:
            _ensure_remote_media_cached(client, server_id, remote_path)
            thumb = (
                f"/api/training/remote-media?server_id={quote(server_id, safe='')}"
                f"&path={quote(remote_path, safe='')}"
            )
        else:
            thumb = str(item.get("url") or item.get("thumbnailUrl") or "").strip()
        if not thumb:
            continue

        sample_name = str(item.get("name") or f"smp_{idx}")
        epoch_val = _parse_int(item.get("epoch"))
        idx_val = _parse_int(item.get("idx"))

        ref_idx: int | None = None
        ref_match = _SAMPLE_REF_RE.search(sample_name)
        if ref_match:
            ref_idx = max(0, int(ref_match.group(1)) - 1)
        elif pairing_mode == "first_only" and ref_list:
            ref_idx = 0
        elif idx_val is not None:
            ref_idx = idx_val

        entry: dict[str, Any] = {
            "id": sample_name,
            "epoch": epoch_val if epoch_val is not None else current_epoch,
            "prompt": str(item.get("prompt") or ""),
            "thumbnailUrl": thumb,
        }
        if idx_val is not None:
            entry["idx"] = idx_val
        if ref_list and ref_idx is not None and 0 <= ref_idx < len(ref_list):
            ref_name, ref_path = ref_list[ref_idx]
            _ensure_remote_media_cached(client, server_id, ref_path)
            entry["refTitle"] = ref_name
            entry["refUrl"] = (
                f"/api/training/remote-media?server_id={quote(server_id, safe='')}"
                f"&path={quote(ref_path, safe='')}"
            )
        formatted.append(entry)
    return formatted

def _epoch_sec_to_ms(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value > 0:
        num = float(value)
        return int(num if num > 1e12 else num * 1000)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            num = float(raw)
        except ValueError:
            return None
        if num > 0:
            return int(num if num > 1e12 else num * 1000)
    return None

def _log_kv_key(job_id: str) -> str:
    return f"train_telemetry_v1:{job_id}"


def _persist_job_log_state(job_id: str, st: dict[str, Any]) -> None:
    payload = {
        "lines": list(st.get("lines") or [])[-_MAX_LOG_LINES:],
        "next": int(st.get("next") or 0),
        "stage": str(st.get("stage") or ""),
        "logPhase": str(st.get("logPhase") or ""),
        "speedText": str(st.get("speedText") or ""),
        "etaText": str(st.get("etaText") or ""),
        "lr": str(st.get("lr") or ""),
        "logStep": int(st.get("logStep") or 0),
        "logTotalSteps": int(st.get("logTotalSteps") or 0),
        "percent": float(st.get("percent") or 0.0),
        "lossHistory": list(st.get("lossHistory") or [])[-_MAX_LOSS_POINTS:],
        "latestLogPoint": st.get("latestLogPoint"),
        "savedCheckpoints": list(st.get("savedCheckpoints") or []),
        "lastEpoch": int(st.get("lastEpoch") or 0),
        "systemStats": st.get("systemStats"),
        "resumePending": bool(st.get("resumePending")),
        "logLossHoldEpoch": int(st.get("logLossHoldEpoch") or 0),
        "updatedAt": int(st.get("updatedAt") or 0),
    }
    try:
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO kv_store (key, value_json)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                """,
                (_log_kv_key(job_id), json.dumps(payload, ensure_ascii=False)),
            )
    except Exception:  # noqa: BLE001
        pass


def _ensure_job_log_state(job_id: str) -> dict[str, Any]:
    with _DISPATCH_LOCK:
        st = _JOB_LOG_CACHE.get(job_id)
        if st is not None:
            return st
    persisted: dict[str, Any] = {}
    try:
        with get_conn() as conn:
            nrow = conn.execute(
                "SELECT value_json FROM kv_store WHERE key = ?",
                (_log_kv_key(job_id),),
            ).fetchone()
        if nrow and nrow["value_json"]:
            cand = json.loads(nrow["value_json"])
            if isinstance(cand, dict):
                persisted = cand
    except Exception:  # noqa: BLE001
        persisted = {}
    with _DISPATCH_LOCK:
        existing = _JOB_LOG_CACHE.get(job_id)
        if existing is not None:
            return existing
        st = {
            "lines": list(persisted.get("lines") or [])[-_MAX_LOG_LINES:],
            "next": int(persisted.get("next") or 0),
            "stage": str(persisted.get("stage") or ""),
            "logPhase": str(persisted.get("logPhase") or ""),
            "speedText": str(persisted.get("speedText") or ""),
            "etaText": str(persisted.get("etaText") or ""),
            "lr": str(persisted.get("lr") or ""),
            "logStep": int(persisted.get("logStep") or 0),
            "logTotalSteps": int(persisted.get("logTotalSteps") or 0),
            "percent": float(persisted.get("percent") or 0.0),
            "lossHistory": list(persisted.get("lossHistory") or [])[-_MAX_LOSS_POINTS:],
            "latestLogPoint": (
                persisted.get("latestLogPoint")
                if isinstance(persisted.get("latestLogPoint"), dict)
                else None
            ),
            "savedCheckpoints": list(persisted.get("savedCheckpoints") or []),
            "lastEpoch": int(persisted.get("lastEpoch") or 0),
            "systemStats": (
                persisted.get("systemStats")
                if isinstance(persisted.get("systemStats"), dict)
                else None
            ),
            "resumePending": bool(persisted.get("resumePending")),
            "logLossHoldEpoch": int(persisted.get("logLossHoldEpoch") or 0),
            "updatedAt": int(persisted.get("updatedAt") or 0),
        }
        lines_buf = st.get("lines") or []
        # Backfill log-derived metrics and epoch labels from buffered lines when
        # loading older persisted state or after a process restart.
        if lines_buf:
            cur_epoch = 0
            hold_epoch = 0
            epoch_by_step: dict[int, int] = {}
            line_points_by_step: dict[int, dict[str, Any]] = {}
            last_step = 0
            last_total = 0
            last_lr = ""
            last_speed = ""
            last_eta = ""
            last_loss_val = 0.0
            last_epoch = 0
            for entry in lines_buf:
                text = str(entry.get("text") or "")
                inc_match = _LOG_EPOCH_INC_RE.search(text)
                if inc_match:
                    try:
                        cur_epoch = int(inc_match.group("epoch"))
                        if hold_epoch and cur_epoch != hold_epoch:
                            hold_epoch = 0
                    except ValueError:
                        pass
                ep_match = _LOG_EPOCH_RE.search(text)
                if ep_match:
                    try:
                        cur_epoch = max(cur_epoch, int(ep_match.group("epoch")))
                    except ValueError:
                        pass
                match = _LOG_STEP_RE.search(text) or _LOG_STEP_SIMPLE_RE.search(text)
                if not match:
                    continue
                try:
                    step_val = int(match.group("step"))
                    total_val = int(match.group("total"))
                except (ValueError, IndexError):
                    continue
                if last_step > 0 and step_val < last_step:
                    line_points_by_step = {
                        key: pt for key, pt in line_points_by_step.items() if key <= step_val
                    }
                    epoch_by_step = {
                        key: ep for key, ep in epoch_by_step.items() if key <= step_val
                    }
                    hold_epoch = cur_epoch
                last_step, last_total = step_val, total_val
                last_epoch = cur_epoch
                if cur_epoch > 0:
                    epoch_by_step[step_val] = cur_epoch
                groups = match.groupdict()
                if groups.get("lr"):
                    last_lr = str(groups["lr"]).strip()
                if groups.get("speed"):
                    last_speed = str(groups["speed"]).strip()
                if groups.get("eta"):
                    last_eta = str(groups["eta"]).strip()
                try:
                    loss_val = float(match.group("loss"))
                except (ValueError, IndexError):
                    loss_val = 0.0
                if loss_val > 0:
                    last_loss_val = loss_val
                    if not (hold_epoch and cur_epoch == hold_epoch):
                        line_points_by_step[step_val] = {
                            "step": step_val,
                            "epoch": cur_epoch,
                            "loss": round(loss_val, 5),
                        }
            if last_step > 0:
                st["logStep"] = last_step
                st["lossHistory"] = [
                    pt for pt in (st.get("lossHistory") or [])
                    if int(pt.get("step") or 0) <= last_step
                ]
                if hold_epoch > 0:
                    st["lossHistory"] = [
                        pt for pt in st["lossHistory"]
                        if int(pt.get("epoch") or 0) < hold_epoch
                    ]
            if last_total > 0:
                st["logTotalSteps"] = last_total
            if last_lr:
                st["lr"] = last_lr
            if last_speed:
                st["speedText"] = last_speed
            if last_eta:
                st["etaText"] = last_eta
            if cur_epoch > 0:
                st["lastEpoch"] = cur_epoch
            st["logLossHoldEpoch"] = hold_epoch
            if last_step > 0 and last_loss_val > 0:
                st["latestLogPoint"] = {
                    "step": last_step,
                    "epoch": epoch_by_step.get(last_step, last_epoch),
                    "loss": round(last_loss_val, 5),
                }
            if epoch_by_step:
                for pt in st.get("lossHistory") or []:
                    if isinstance(pt, dict):
                        ep = epoch_by_step.get(int(pt.get("step") or 0))
                        if ep and int(pt.get("epoch") or 0) != ep:
                            pt["epoch"] = ep
                if isinstance(st.get("latestLogPoint"), dict):
                    ep = epoch_by_step.get(int(st["latestLogPoint"].get("step") or 0))
                    if ep:
                        st["latestLogPoint"]["epoch"] = ep
            if line_points_by_step:
                by_step: dict[int, dict[str, Any]] = {}
                for pt in st.get("lossHistory") or []:
                    if isinstance(pt, dict) and int(pt.get("step") or 0) > 0:
                        by_step[int(pt["step"])] = dict(pt)
                for step_val, pt in line_points_by_step.items():
                    by_step[step_val] = pt
                merged_hist = [by_step[k] for k in sorted(by_step)]
                _compact_loss_history(merged_hist)
                st["lossHistory"] = merged_hist
        if not isinstance(st.get("latestLogPoint"), dict):
            for idx in range(len(lines_buf) - 1, -1, -1):
                text = str(lines_buf[idx].get("text") or "")
                match = _LOG_STEP_RE.search(text) or _LOG_STEP_SIMPLE_RE.search(text)
                if not match:
                    continue
                ep_val = 0
                for back in range(idx, -1, -1):
                    back_text = str(lines_buf[back].get("text") or "")
                    inc_match = _LOG_EPOCH_INC_RE.search(back_text)
                    ep_match = inc_match or _LOG_EPOCH_RE.search(back_text)
                    if ep_match:
                        try:
                            ep_val = int(ep_match.group("epoch"))
                        except ValueError:
                            ep_val = 0
                        break
                try:
                    st["latestLogPoint"] = {
                        "step": int(match.group("step")),
                        "epoch": ep_val,
                        "loss": round(float(match.group("loss")), 5),
                    }
                except ValueError:
                    pass
                break
        _JOB_LOG_CACHE[job_id] = st
        return st

_LOG_SAVE_RE = re.compile(r"\[save\]\s+(/[^\s]+\.safetensors)\s*$")
_COLAB_CKPT_UPLOAD_INFLIGHT: set[tuple[str, str]] = set()
_COLAB_CKPT_UPLOAD_DONE: set[tuple[str, str]] = set()

def find_job_workspace(job_id: str) -> str | None:
    """Return the id of the workspace whose database owns ``job_id``.

    The training queue is a global page, so an action on one job must run
    against THAT job's workspace even while the request is scoped to another.
    """
    from .. import workspaces as ws_registry

    try:
        entries = ws_registry.list_workspaces()
    except Exception:
        return None
    for entry in entries:
        ws_id = str(entry.get("id") or "")
        db_file = ws_registry.workspace_dir(ws_id) / "workspace.sqlite3"
        if not db_file.exists():
            continue
        try:
            conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
            try:
                row = conn.execute(
                    "SELECT 1 FROM training_jobs WHERE id = ?", (job_id,)
                ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            continue
        if row:
            return ws_id
    return None


@contextmanager
def scoped_to_job_workspace(job_id: str):
    """Run a block against the workspace that owns ``job_id``.

    Every path helper (db_path/blobs_dir/train_samples_dir) resolves through the
    active-workspace context var, so temporarily switching it makes all the
    existing job code operate on the right domain without threading an id
    through dozens of functions.
    """
    from .. import workspaces as ws_registry

    owner = find_job_workspace(job_id)
    if not owner:
        yield
        return
    token = ws_registry.set_active_workspace(owner)
    try:
        yield owner
    finally:
        ws_registry._active_workspace_id.reset(token)


def _norm_url(raw: Any) -> str:
    return str(raw or "").strip().rstrip("/").lower()


def _is_modal_like_server(srv: dict[str, Any], modal_urls: set[str]) -> bool:
    if str(srv.get("kind") or "").lower() == "modal":
        return True
    norm = _norm_url(srv.get("url"))
    if not norm:
        return False
    return ".modal.run" in norm or norm in modal_urls


def _active_job_server_targets(
    local_jobs: list[dict[str, Any]],
    all_server_urls: dict[str, str],
) -> tuple[set[str], set[str]]:
    active_ids: set[str] = set()
    active_urls: set[str] = set()
    active_phases = {"modal_starting", "uploading", "training"}
    for job in local_jobs:
        if str(job.get("phase") or "") not in active_phases:
            continue
        sid = str(job.get("server_id") or "").strip()
        if sid:
            active_ids.add(sid)
            u = all_server_urls.get(sid, "")
            if u:
                active_urls.add(u)
    return active_ids, active_urls

def _infer_fizgig_run_mode(run_obj: dict[str, Any], values: dict[str, Any]) -> str:
    family_kind = str(values.get("FAMILY_KIND") or "").lower()
    if (
        values.get("FAMILY_EDIT")
        or "edit" in family_kind
        or str(values.get("FAMILY_EDIT_DIR") or "").strip()
        or "edit" in str(run_obj.get("family") or "").lower()
    ):
        return "i2i"
    return "t2i"

_HF_TOKEN_SYNC_KV_KEY = "hf_token_sync_status_v1"
_SAFE_SSH_HOST_RE = re.compile(r"^[A-Za-z0-9._@-]+$")

def _read_hf_token_sync_status() -> dict[str, Any] | None:
    try:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT value_json FROM kv_store WHERE key = ?",
                (_HF_TOKEN_SYNC_KV_KEY,),
            ).fetchone()
        if row and row["value_json"]:
            data = json.loads(row["value_json"])
            return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        pass
    return None


def _write_hf_token_sync_status(payload: dict[str, Any]) -> None:
    try:
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO kv_store (key, value_json)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                """,
                (_HF_TOKEN_SYNC_KV_KEY, json.dumps(payload, ensure_ascii=False)),
            )
    except Exception:  # noqa: BLE001
        pass
