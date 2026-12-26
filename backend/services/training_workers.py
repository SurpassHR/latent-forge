from __future__ import annotations

"""Training queue orchestration: schema helpers, job enqueueing/approval,
continue/stop/retry actions, remote-run adoption and the dispatch/continue/
reattach worker threads. Extracted from ``training_service.py`` without
behavior changes.
"""

import contextvars
import json
import re
import sqlite3
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ldp import hf_backup as _hf_backup
from ldp.fizgig import (
    FizgigClient,
    FizgigError,
    build_train_values,
    edit_kind_label,
    form_row,
    normalize_known_override,
    sample_size_for_megapixels,
)
from ldp.sample_prompts import ensure_trigger, normalise_prompts

from ..config import get_data_dir
from ..db import (
    _media_scope_query,
    fetch_collection_names,
    fetch_job_system_stats,
    get_conn,
    get_server_conn,
    is_merged_collection,
    serialize_training_job,
)
from ..events import event_bus
from . import colab_manager, modal_manager
from .dataset_service import (
    _ascii_slug,
    _compose_caption,
    export_collection_zip,
    get_descendant_collection_ids,
    get_effective_collection_ids,
    resolve_dataset_asset_rows,
    resolve_i2i_pair_rows,
)
from .training_common import (
    _ACTIVE_STOP_EVENTS,
    _DISPATCH_LOCK,
    _ENABLE_LIVE_DISPATCH,
    _POLL_INTERVAL,
    _ensure_job_log_state,
    _epoch_sec_to_ms,
    _fetch_fizgig_samples,
    _maybe_shutdown_linux_host_after_train,
    _parse_fizgig_run_metrics,
    _parse_int,
    _pick_training_server,
    _release_colab_if_idle,
    _release_modal_if_idle,
    _resolve_fizgig_client,
)
from .training_schema import (
    _resolve_sample_config,
    _sanitize_training_overrides,
)
from .training_telemetry import (
    _fetch_and_store_system_stats,
    _publish_log_update,
    _pull_job_logs_incremental_ex,
    _record_job_telemetry,
    _reset_job_log_state,
    _sync_job_loss_from_fizgig,
)
from .training_dataset_zip import (
    _build_fizgig_dataset_zips,
    _build_sample_refs_zip,
    _extract_uploaded_path,
    _pick_family_key,
    _pick_hf_resume_assets,
    _update_job,
    _upload_zip_if_changed,
)
from .training_hf_backup import get_hf_backup_config, upload_job_to_hf
from .training_jobs import _resolve_fizgig_run_id
from .training_telemetry import _maybe_upload_colab_checkpoints_to_hf

def _poll_fizgig_run(
    *,
    job_id: str,
    client: FizgigClient,
    server_id: str = "",
    output_dir: str = "",
    remote_dataset_path: str,
    lora_name: str,
    rank: int,
    target_epochs: int,
    stop_ev: threading.Event,
) -> None:
    last_output_dir = output_dir.strip()
    last_values: dict[str, Any] = {}
    last_heavy_at = 0.0
    last_heavy_epoch: int | None = None
    last_loss_sync_at = 0.0
    last_loss_sync_epoch: int | None = None
    while not stop_ev.is_set():
        try:
            run = client.run()
        except FizgigError:
            stop_ev.wait(_POLL_INTERVAL)
            continue

        state = str(run.get("state") or "").lower()
        cur_out = str(run.get("output_dir") or "").strip()
        if cur_out:
            last_output_dir = cur_out
        if isinstance(run.get("values"), dict) and run.get("values"):
            last_values = dict(run["values"])
        effective_values = (
            run["values"] if isinstance(run.get("values"), dict) and run.get("values") else last_values
        )

        metrics = _parse_fizgig_run_metrics(run)
        _record_job_telemetry(job_id, run, metrics)
        patch: dict[str, Any] = {}
        now_mono = time.monotonic()
        epoch_now = metrics.get("epoch")
        heavy_due = (
            now_mono - last_heavy_at >= 4.0
            or epoch_now != last_heavy_epoch
            or state in {"completed", "done", "finished", "idle", "stopped", "canceled", "error", "failed"}
        )
        if heavy_due:
            last_heavy_at = now_mono
            last_heavy_epoch = epoch_now

        log_st = _ensure_job_log_state(job_id)
        new_log_lines: list[dict[str, Any]] = []
        if state not in {"idle"}:
            _log_err, new_log_lines = _pull_job_logs_incremental_ex(job_id, client, wait=0.35)
            loss_changed = False
            if (
                last_loss_sync_at == 0.0
                or epoch_now != last_loss_sync_epoch
                or now_mono - last_loss_sync_at >= 30.0
                or bool(new_log_lines)
            ):
                rid_sync = str(run.get("history_id") or log_st.get("runId") or "").strip()
                if rid_sync:
                    loss_changed = _sync_job_loss_from_fizgig(
                        job_id,
                        client,
                        run_id=rid_sync,
                        is_running=state not in {"completed", "done", "finished", "idle"},
                    )
                    last_loss_sync_at = now_mono
                    last_loss_sync_epoch = epoch_now
            if new_log_lines or loss_changed:
                if new_log_lines:
                    norm_stats = _fetch_and_store_system_stats(job_id, client)
                    if norm_stats:
                        dev_name = str(norm_stats.get("deviceName") or "").strip()
                        if dev_name:
                            patch["gpu"] = dev_name
                            try:
                                with get_server_conn() as sconn:
                                    sconn.execute(
                                        "UPDATE servers SET gpu = ? WHERE id = ? AND kind = 'fizgig' AND (gpu IS NULL OR gpu = '' OR gpu != ?)",
                                        (dev_name, server_id, dev_name),
                                    )
                            except Exception:  # noqa: BLE001
                                pass
                # One refresh moment for training metrics + loss curve + logs.
                _publish_log_update(job_id, new_log_lines)

        if run.get("history_id"):
            patch["fizgig_run_id"] = str(run["history_id"])
        run_started_ms = _epoch_sec_to_ms(run.get("started_at"))
        if run_started_ms:
            patch["started_at"] = run_started_ms
        with _DISPATCH_LOCK:
            lp = log_st.get("latestLogPoint") if isinstance(log_st.get("latestLogPoint"), dict) else None
            log_epoch = int(log_st.get("lastEpoch") or 0)
            log_total = int(log_st.get("logTotalSteps") or 0)
            log_lr = str(log_st.get("lr") or "").strip()
            log_speed = str(log_st.get("speedText") or "").strip()
            log_eta = str(log_st.get("etaText") or "").strip()
        effective_epoch = int(patch.get("current_epoch") or log_epoch or metrics.get("epoch") or 0)
        # Run API only seeds missing/zero fields before logs provide them; once a
        # log line carries a value, the log stream stays the single source.
        if metrics.get("epoch") is not None and log_epoch <= 0:
            patch["current_epoch"] = int(metrics["epoch"])
        if metrics.get("step") is not None and lp is None:
            patch["step"] = int(metrics["step"])
        if metrics.get("total_steps") and metrics["total_steps"] > 0 and log_total <= 0:
            patch["total_steps"] = int(metrics["total_steps"])
        if metrics.get("loss") is not None and lp is None:
            patch["loss"] = float(metrics["loss"])
        if metrics.get("lr") and not log_lr:
            patch["lr"] = str(metrics["lr"])
        if metrics.get("speed_it_per_sec") is not None and not log_speed:
            patch["speed_it_per_sec"] = float(metrics["speed_it_per_sec"])
        if metrics.get("eta_sec") is not None and not log_eta:
            patch["eta_sec"] = max(0, int(metrics["eta_sec"]))

        if heavy_due:
            _maybe_upload_colab_checkpoints_to_hf(
                job_id,
                server_id,
                client,
                lora_name=lora_name,
                cur_epoch=effective_epoch,
                run=run,
            )

            formatted_samples = _fetch_fizgig_samples(
                client,
                server_id=server_id,
                output_dir=cur_out or last_output_dir,
                lora_name=str(run.get("lora") or lora_name),
                fallback_folder=remote_dataset_path,
                run_id=str(run.get("history_id") or ""),
                current_epoch=effective_epoch,
                sample_ref_dir=str(effective_values.get("SAMPLE_REFERENCE_DIR") or ""),
                sample_ref_file=str(effective_values.get("SAMPLE_REFERENCE") or ""),
                sample_pairing=str(effective_values.get("SAMPLE_PAIRING") or "one_to_one"),
            )
            if formatted_samples:
                patch["samples_json"] = json.dumps(formatted_samples, ensure_ascii=False)

        if state == "paused":
            prog = run.get("progress") if isinstance(run.get("progress"), dict) else {}
            p_ep = int(prog.get("epoch") or 0)
            p_step = int(prog.get("step") or 0)
            p_total = int(prog.get("total_steps") or 0)
            reached_paused_goal = (
                (target_epochs > 0 and p_ep >= target_epochs)
                or (p_total > 0 and p_step >= p_total)
            )
            if reached_paused_goal:
                try:
                    client.stop()
                except FizgigError:
                    pass
                state = "completed"
        if state in {"completed", "done", "finished", "idle"}:
            ended_ms = _epoch_sec_to_ms(run.get("ended_at")) or int(time.time() * 1000)
            hist_result = ""
            if state == "idle":
                hist_result = str(run.get("result") or "").strip().lower()
                rid_chk = str(patch.get("fizgig_run_id") or run.get("history_id") or "").strip()
                if not hist_result and rid_chk and callable(getattr(client, "runs", None)):
                    try:
                        rec_list = (client.runs() or {}).get("runs") or []
                        matched_rec = next(
                            (item for item in rec_list if isinstance(item, dict) and str(item.get("id") or "") == rid_chk),
                            None,
                        )
                        if matched_rec is not None:
                            hist_result = str(matched_rec.get("result") or "").strip().lower()
                    except FizgigError:
                        pass

                cur_ep = int(patch.get("current_epoch") or log_epoch or 0)
                cur_step = int(patch.get("step") or (int(lp["step"]) if lp else 0) or 0)
                cur_total = int(patch.get("total_steps") or log_total or 0)
                reached_goal = (
                    (target_epochs > 0 and cur_ep >= target_epochs)
                    or (cur_total > 0 and cur_step >= cur_total)
                )
                truly_finished = (
                    hist_result in {"finished", "completed", "done", "ok"}
                    or (hist_result == "" and reached_goal)
                )
                if not truly_finished:
                    if hist_result in {"stopped", "paused", "cancelled", "canceled", "aborted"}:
                        patch["phase"] = "stopped"
                        patch["error"] = f"训练已停止（Fizgig result={hist_result}，进度 {cur_step}/{cur_total}）"
                    else:
                        patch["phase"] = "failed"
                        patch["error"] = (
                            f"训练进程意外中断（Fizgig 返回 idle"
                            f"{f'，result={hist_result}' if hist_result else ''}，"
                            f"进度 {cur_step}/{cur_total}），未标记完成且已跳过自动归档 HF"
                        )
                    patch["eta_sec"] = 0
                    patch["ended_at"] = ended_ms
                    _update_job(job_id, patch)
                    event_bus.publish("toast", {"message": f"训练任务中断 ({job_id})：{patch['error']}"})
                    _schedule_queue_drain(server_id, delay=2.0)
                    break

            patch["phase"] = "completed"
            patch["eta_sec"] = 0
            patch["ended_at"] = ended_ms
            completed_total = int(patch.get("total_steps") or log_total or 0)
            if completed_total > 0:
                patch["step"] = completed_total
            patch["current_epoch"] = target_epochs
            patch["lora_filename"] = f"{lora_name}_r{rank}_e{target_epochs}.safetensors"
            _update_job(job_id, patch)
            event_bus.publish("toast", {"message": f"训练任务已完成 ({job_id})"})
            hf_started = False
            try:
                hf_cfg = get_hf_backup_config()
                if hf_cfg.get("enabled") and str(hf_cfg.get("repo") or "").strip():
                    upload_job_to_hf(job_id)
                    hf_started = True
            except Exception:  # noqa: BLE001
                pass
            if not hf_started:
                _release_modal_if_idle(server_id)
                _release_colab_if_idle(server_id, job_id)
                _maybe_shutdown_linux_host_after_train(job_id, server_id)
            _schedule_queue_drain(server_id, delay=2.0)
            break
        if state == "paused":
            patch["phase"] = "stopped"
            patch["error"] = "训练已暂停（Fizgig 已保存 state，可点击「继续完成」恢复）"
            patch["eta_sec"] = 0
            patch["ended_at"] = _epoch_sec_to_ms(run.get("ended_at")) or int(time.time() * 1000)
            _update_job(job_id, patch)
            event_bus.publish(
                "toast",
                {"message": f"训练已暂停 ({job_id})：可点击「继续完成」从 state 续跑"},
            )
            break
        if state in {"stopped", "canceled"}:
            patch["phase"] = "stopped"
            patch["eta_sec"] = 0
            patch["ended_at"] = _epoch_sec_to_ms(run.get("ended_at")) or int(time.time() * 1000)
            _update_job(job_id, patch)
            _release_modal_if_idle(server_id)
            _release_colab_if_idle(server_id, job_id)
            _schedule_queue_drain(server_id, delay=2.0)
            break
        if state in {"error", "failed"}:
            patch["phase"] = "failed"
            patch["error"] = str(run.get("error") or "Fizgig 训练异常终止")
            patch["eta_sec"] = 0
            patch["ended_at"] = _epoch_sec_to_ms(run.get("ended_at")) or int(time.time() * 1000)
            _update_job(job_id, patch)
            _release_modal_if_idle(server_id)
            _release_colab_if_idle(server_id, job_id)
            _schedule_queue_drain(server_id, delay=2.0)
            break
        if patch:
            _update_job(job_id, patch)

        stop_ev.wait(_POLL_INTERVAL)

def _start_continue_worker(job_id: str, *, target_epochs: int) -> None:
    if not _ENABLE_LIVE_DISPATCH:
        return
    with _DISPATCH_LOCK:
        prev = _ACTIVE_STOP_EVENTS.get(job_id)
        if prev is not None:
            prev.set()
        stop_ev = threading.Event()
        _ACTIVE_STOP_EVENTS[job_id] = stop_ev

    def _worker() -> None:
        server_id_for_queue = ""
        try:
            with get_conn() as conn:
                job_row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
                if not job_row:
                    return
                srv = _pick_training_server(conn, job_row["server_id"])
            if not srv:
                raise FizgigError("未找到目标训练服务器")
            server_id_for_queue = str(srv["id"] or "")

            client = _resolve_fizgig_client(srv, timeout=30.0, reason="dispatch")
            client._bootstrap()

            try:
                current = client.run()
            except FizgigError:
                current = {}
            if str(current.get("state") or "").lower() in {"starting", "running"}:
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "Fizgig 当前有任务占用 GPU，请等待其完成后再续训",
                    "eta_sec": 0,
                })
                return

            run_id = _resolve_fizgig_run_id(job_row, client, current)
            if not run_id:
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "找不到原训练的 Fizgig run ID，无法从 checkpoint 续训",
                    "eta_sec": 0,
                })
                return

            try:
                records = client.runs().get("runs") or []
            except FizgigError:
                records = []
            matched_rec = next(
                (item for item in records if isinstance(item, dict) and str(item.get("id") or "") == run_id),
                None,
            )
            if matched_rec is not None and not matched_rec.get("continue"):
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "Fizgig 未找到可续训的 checkpoint（可能原训练未保存 -state）",
                    "eta_sec": 0,
                })
                return

            result = client.continue_run(run_id, more_epochs=target_epochs)
            if result.get("error") or result.get("problems"):
                err_items = result.get("problems") or [result.get("error")]
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "; ".join(str(x) for x in err_items),
                    "eta_sec": 0,
                })
                return

            active_run_id = run_id
            post_run: dict[str, Any] = {}
            try:
                post_run = client.run()
                if post_run.get("history_id"):
                    active_run_id = str(post_run["history_id"])
            except FizgigError:
                pass

            _update_job(job_id, {
                "phase": "training",
                "fizgig_run_id": active_run_id,
                "error": "",
                "started_at": int(time.time() * 1000),
                "ended_at": None,
            })

            slug = _ascii_slug(str(job_row["dataset_name"] or "dataset"))
            remote_dataset_path = _extract_uploaded_path({}, slug, client)
            sample_prompts = json.loads(job_row["sample_prompts_json"] or "[]")
            try:
                sample_cfg = json.loads(job_row["sample_config_json"] or "{}")
            except (TypeError, ValueError):
                sample_cfg = {}
            if not isinstance(sample_cfg, dict):
                sample_cfg = {}
            saved_overrides = (
                sample_cfg.get("overrides")
                if isinstance(sample_cfg.get("overrides"), dict)
                else {}
            )
            explicit_sample_enabled = (
                saved_overrides.get("SAMPLE_ENABLED")
                if "SAMPLE_ENABLED" in saved_overrides
                else None
            )
            sampling_disabled = (
                explicit_sample_enabled is False
                if explicit_sample_enabled is not None
                else not bool(sample_cfg.get("sampleAtFirst", False))
                and int(sample_cfg.get("everyNEpochs") or 0) <= 0
            )
            if isinstance(sample_prompts, list) and sample_prompts and not sampling_disabled:
                run_values = post_run.get("values") if isinstance(post_run.get("values"), dict) else {}
                opts: dict[str, Any] = {}
                side = str(saved_overrides.get("SAMPLE_WIDTH") or "").strip() or sample_size_for_megapixels(
                    str(sample_cfg.get("megapixels") or run_values.get("DATASET_MEGAPIXELS") or "")
                )
                height = str(saved_overrides.get("SAMPLE_HEIGHT") or "").strip() or side
                if side:
                    opts["width"] = side
                if height:
                    opts["height"] = height
                for key, opt_key in (
                    ("SAMPLE_SEED", "seed"),
                    ("SAMPLE_STEPS", "steps"),
                    ("SAMPLE_CFG_SCALE", "cfg"),
                ):
                    val = saved_overrides.get(key, run_values.get(key))
                    if val not in (None, ""):
                        opts[opt_key] = val
                if str(run_values.get("FAMILY_TURBO_ON") or "").lower() in {"1", "true"}:
                    turbo = saved_overrides.get("FAMILY_TURBO_STRENGTH", run_values.get("FAMILY_TURBO_STRENGTH"))
                    if turbo not in (None, ""):
                        opts["turbo"] = turbo
                try:
                    client.set_sample_override([str(p) for p in sample_prompts if str(p).strip()], **opts)
                except FizgigError:
                    pass

            lora_name = str(job_row["lora_name"] or job_row["dataset_name"] or "lora")
            _poll_fizgig_run(
                job_id=job_id,
                client=client,
                server_id=str(srv["id"]),
                remote_dataset_path=remote_dataset_path,
                lora_name=lora_name,
                rank=int(job_row["rank"] or 16),
                target_epochs=target_epochs,
                stop_ev=stop_ev,
            )
        except Exception as exc:  # noqa: BLE001
            _update_job(job_id, {
                "phase": "failed",
                "error": str(exc),
                "eta_sec": 0,
                "ended_at": int(time.time() * 1000),
            })
            event_bus.publish("toast", {"message": f"续训调度失败：{exc}"})
        finally:
            with _DISPATCH_LOCK:
                if _ACTIVE_STOP_EVENTS.get(job_id) is stop_ev:
                    _ACTIVE_STOP_EVENTS.pop(job_id, None)

    ctx = contextvars.copy_context()
    thread = threading.Thread(target=ctx.run, args=(_worker,), name=f"train-continue-{job_id}", daemon=True)
    thread.start()


_QUEUE_DRAIN_TIMERS: dict[str, threading.Timer] = {}
_QUEUE_DRAIN_RUNNING: set[str] = set()
_BUSY_START_RE = re.compile(
    r"(a run is already going|run is already going|already going|already running|run is already running)",
    re.IGNORECASE,
)


def _is_busy_start_error(message: str) -> bool:
    return bool(message and _BUSY_START_RE.search(message))


def _schedule_queue_drain(server_id: str, *, delay: float = 2.0) -> None:
    """Start the next waiting job for ``server_id`` after a short delay."""
    if not _ENABLE_LIVE_DISPATCH or not server_id:
        return

    def _fire() -> None:
        with _DISPATCH_LOCK:
            if _QUEUE_DRAIN_TIMERS.get(server_id) is timer:
                _QUEUE_DRAIN_TIMERS.pop(server_id, None)
        try:
            _drain_queue_for_server(server_id)
        except Exception:  # noqa: BLE001
            pass

    with _DISPATCH_LOCK:
        existing = _QUEUE_DRAIN_TIMERS.get(server_id)
        if existing is not None and existing.is_alive():
            return
        timer = threading.Timer(delay, _fire)
        timer.daemon = True
        _QUEUE_DRAIN_TIMERS[server_id] = timer
        timer.start()


def _drain_queue_for_server(server_id: str) -> bool:
    """Dispatch the oldest waiting job on ``server_id`` if the node is idle."""
    if not _ENABLE_LIVE_DISPATCH or not server_id:
        return False
    with _DISPATCH_LOCK:
        if server_id in _QUEUE_DRAIN_RUNNING:
            return False
        _QUEUE_DRAIN_RUNNING.add(server_id)
    try:
        from .. import workspaces as ws_registry

        entries = ws_registry.list_workspaces()
        workspace_ids = [str(e.get("id") or "").strip() for e in entries if isinstance(e, dict)]
        workspace_ids = [wid for wid in workspace_ids if wid] or [None]
        active_found = False
        candidates: list[tuple[int, str, str | None]] = []
        for wid in workspace_ids:
            token = ws_registry.set_active_workspace(wid) if wid else None
            try:
                with get_conn() as conn:
                    active = conn.execute(
                        "SELECT 1 FROM training_jobs WHERE server_id = ? AND phase IN ('uploading','training','modal_starting') LIMIT 1",
                        (server_id,),
                    ).fetchone()
                    if active:
                        active_found = True
                        break
                    rows = conn.execute(
                        """
                        SELECT id, phase, error, created_at FROM training_jobs
                        WHERE server_id = ?
                          AND (phase = 'queued' OR (phase = 'blocked' AND lower(error) LIKE '%already going%'))
                        ORDER BY created_at ASC, id ASC
                        """,
                        (server_id,),
                    ).fetchall()
                    for r in rows:
                        candidates.append(
                            (int(r["created_at"] or 0), str(r["id"]), wid)
                        )
            finally:
                if wid:
                    ws_registry._active_workspace_id.reset(token)
        if active_found or not candidates:
            return False
        candidates.sort(key=lambda item: (item[0], item[1]))
        _, job_id, owner_wid = candidates[0]
        token = ws_registry.set_active_workspace(owner_wid) if owner_wid else None
        try:
            with get_conn() as conn:
                row = conn.execute(
                    "SELECT phase, error FROM training_jobs WHERE id = ?", (job_id,)
                ).fetchone()
                srv = _pick_training_server(conn, server_id)
            if not row or not srv or str(srv["status"]) != "online":
                if row and str(row["phase"]) == "blocked":
                    _update_job(job_id, {"phase": "queued", "error": ""})
                return False
            phase_now = str(row["phase"] or "")
            if phase_now == "blocked" and not _is_busy_start_error(str(row["error"] or "")):
                return False
            if str(srv["kind"] or "").lower() in {"fizgig", "colab"}:
                try:
                    client = _resolve_fizgig_client(srv, timeout=5.0, reason="queue_drain")
                    run = client.run()
                    state_now = str(run.get("state") or "").lower()
                    if state_now == "paused":
                        return False
                    if state_now in {"starting", "running", "stopping"}:
                        _schedule_queue_drain(server_id, delay=5.0)
                        return False
                except Exception:  # noqa: BLE001
                    _schedule_queue_drain(server_id, delay=5.0)
                    return False
            _update_job(job_id, {"phase": "uploading", "error": ""})
            _start_dispatch_worker(job_id)
            return True
        finally:
            if owner_wid:
                ws_registry._active_workspace_id.reset(token)
    finally:
        with _DISPATCH_LOCK:
            _QUEUE_DRAIN_RUNNING.discard(server_id)


def _recover_stuck_uploading_jobs() -> int:
    """Re-dispatch jobs left in ``uploading`` by a backend restart.

    The dispatch worker runs inside the API process, so a reload/restart while
    it builds or checks the dataset ZIP leaves the row stuck in ``uploading``
    with no worker. Re-dispatching goes through the upload cache and skips the
    upload when the dataset content is unchanged.
    """
    if not _ENABLE_LIVE_DISPATCH:
        return 0
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, server_id FROM training_jobs WHERE phase = 'uploading'"
        ).fetchall()
        busy_rows = conn.execute(
            "SELECT id, server_id FROM training_jobs WHERE phase = 'blocked' AND lower(error) LIKE '%already going%'"
        ).fetchall()
        for row in busy_rows:
            conn.execute(
                "UPDATE training_jobs SET phase = 'queued', error = '' WHERE id = ?",
                (row["id"],),
            )
        queued_servers = [
            str(r["server_id"])
            for r in conn.execute(
                "SELECT DISTINCT server_id FROM training_jobs WHERE phase = 'queued' AND server_id IS NOT NULL"
            ).fetchall()
            if r["server_id"]
        ]
    recovered = 0
    for row in rows:
        job_id = str(row["id"])
        with get_conn() as conn:
            srv = _pick_training_server(conn, row["server_id"])
        if srv and str(srv["status"]) == "online":
            _start_dispatch_worker(job_id)
            recovered += 1
        else:
            _update_job(job_id, {"phase": "queued"})
    for server_id in queued_servers:
        _schedule_queue_drain(server_id, delay=2.0)
    return recovered


def _start_dispatch_worker(job_id: str) -> None:
    if not _ENABLE_LIVE_DISPATCH:
        return
    with _DISPATCH_LOCK:
        prev = _ACTIVE_STOP_EVENTS.get(job_id)
        if prev is not None:
            prev.set()
        stop_ev = threading.Event()
        _ACTIVE_STOP_EVENTS[job_id] = stop_ev

    def _worker() -> None:
        server_id_for_queue = ""
        try:
            with get_conn() as conn:
                job_row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
                if not job_row:
                    return
                srv = _pick_training_server(conn, job_row["server_id"])
            if not srv:
                raise FizgigError("未找到目标训练服务器")
            server_id_for_queue = str(srv["id"] or "")

            client = _resolve_fizgig_client(srv, timeout=30.0, reason="dispatch")
            client._bootstrap()

            sample_cfg = json.loads(job_row["sample_config_json"] or "{}")
            sample_prompts = json.loads(job_row["sample_prompts_json"] or "[]")
            train_mode = str(job_row["train_mode"] or "t2i")
            lora_name = str(job_row["lora_name"] or job_row["dataset_name"] or "lora")

            _update_job(job_id, {"phase": "uploading", "error": ""})
            srv_url = str(srv["url"] or "")
            uploaded_count = 0
            reused_count = 0
            with tempfile.TemporaryDirectory(prefix="lf-train-") as td:
                tmp_dir = Path(td)
                target_zip, control_zip, slug, control_slug, sample_inst = _build_fizgig_dataset_zips(
                    job_row["dataset_id"], train_mode, True, tmp_dir
                )
                remote_dataset_path, reused_target = _upload_zip_if_changed(
                    client, srv_url, target_zip, slug
                )
                if reused_target:
                    reused_count += 1
                else:
                    uploaded_count += 1

                remote_control_path = ""
                if control_zip is not None and control_slug:
                    remote_control_path, reused_ctrl = _upload_zip_if_changed(
                        client, srv_url, control_zip, control_slug
                    )
                    if reused_ctrl:
                        reused_count += 1
                    else:
                        uploaded_count += 1

                ref_ids = list(sample_cfg.get("refAssetIds") or [])
                refs_zip, ref_names = _build_sample_refs_zip(ref_ids, tmp_dir)
                remote_refs_dir = ""
                if refs_zip is not None and ref_names:
                    remote_refs_dir, reused_refs = _upload_zip_if_changed(
                        client,
                        srv_url,
                        refs_zip,
                        f"sample_refs/{slug}",
                        nested=True,
                        fallback_remote_path=f"/mnt/fizgig/datasets/sample_refs/{slug}",
                    )
                    if reused_refs:
                        reused_count += 1
                    else:
                        uploaded_count += 1
            if reused_count > 0:
                msg = (
                    f"复用远端已有数据集（{reused_count} 包未变化，跳过重传）"
                    if uploaded_count == 0
                    else f"数据集已上传 {uploaded_count} 包，复用未变化 {reused_count} 包"
                )
                event_bus.publish("toast", {"message": msg})

            schema = client.schema()
            family_key = _pick_family_key(schema, str(job_row["family"] or ""), train_mode)
            target_epochs = max(1, int(job_row["epochs"] or 20))
            formal_mp = str(sample_cfg.get("megapixels") or "1.0").strip() or "1.0"
            megapixels = formal_mp
            sample_at_first = bool(sample_cfg.get("sampleAtFirst", False))

            saved_preset = str(sample_cfg.get("preset") or "").strip()
            saved_overrides = (
                sample_cfg.get("overrides")
                if isinstance(sample_cfg.get("overrides"), dict)
                else {}
            )
            effective_overrides: dict[str, Any] = dict(saved_overrides)
            effective_overrides["NETWORK_DIM"] = int(job_row["rank"] or 16)
            effective_overrides["SAMPLE_AT_FIRST"] = sample_at_first
            save_end_default = bool(saved_overrides.get("SAVE_STATE_ON_TRAIN_END", True))
            effective_overrides["SAVE_STATE_ON_TRAIN_END"] = save_end_default
            effective_overrides["SAVE_STATE"] = bool(
                saved_overrides.get("SAVE_STATE", save_end_default)
            )

            _fam, values = build_train_values(
                schema,
                family_key,
                lora_name=lora_name,
                epochs=target_epochs,
                megapixels=megapixels,
                preset=saved_preset,
                sample_prompt=sample_prompts,
                train_mode=train_mode,
                edit_instruction=sample_inst,
                edit_dir=remote_control_path,
                overrides=effective_overrides,
            )
            if remote_refs_dir:
                values["SAMPLE_REFERENCE_DIR"] = remote_refs_dir
                values["SAMPLE_PAIRING"] = str(sample_cfg.get("pairing") or "one_to_one")
                values["SAMPLE_MAX_OUTPUTS"] = str(int(sample_cfg.get("maxOutputs") or 6))
                values["SAMPLE_REFERENCE"] = f"{remote_refs_dir}/{ref_names[0]}"
                if train_mode == "i2i":
                    values["FAMILY_EDIT_REF"] = f"{remote_refs_dir}/{ref_names[0]}"
            every_n = int(sample_cfg.get("everyNEpochs") or 0)
            if every_n > 0 or "SAMPLE_EVERY_N_EPOCHS" not in saved_overrides:
                values["SAMPLE_EVERY_N_EPOCHS"] = every_n
            if "SAMPLE_ENABLED" not in saved_overrides:
                effective_every = int(values.get("SAMPLE_EVERY_N_EPOCHS") or 0)
                values["SAMPLE_ENABLED"] = bool(sample_at_first or effective_every > 0)

            plan = client.plan(family_key, values, remote_dataset_path)
            problems = plan.get("problems") or []
            if problems:
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "; ".join(str(p) for p in problems),
                })
                _schedule_queue_drain(server_id_for_queue, delay=1.0)
                return

            started = client.start(family_key, values, remote_dataset_path, anyway=True)
            if started.get("error") or started.get("problems"):
                err_items = started.get("problems") or [started.get("error")]
                err_text = "; ".join(str(x) for x in err_items if x)
                if _is_busy_start_error(err_text):
                    _update_job(job_id, {"phase": "queued", "error": ""})
                    event_bus.publish(
                        "toast",
                        {"message": f"训练节点正忙，任务 {job_id} 已排队，空闲后自动开始"},
                    )
                    _schedule_queue_drain(server_id_for_queue, delay=5.0)
                    return
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": err_text,
                })
                _schedule_queue_drain(server_id_for_queue, delay=1.0)
                return

            if remote_dataset_path or remote_control_path or remote_refs_dir:
                sample_cfg["remoteDatasetPath"] = remote_dataset_path
                if remote_control_path:
                    sample_cfg["remoteControlPath"] = remote_control_path
                if remote_refs_dir:
                    sample_cfg["remoteRefsDir"] = remote_refs_dir
            _update_job(job_id, {
                "phase": "training",
                "family": family_key,
                "sample_config_json": json.dumps(sample_cfg, ensure_ascii=False),
                "error": "",
                "started_at": int(time.time() * 1000),
                "ended_at": None,
            })

            _poll_fizgig_run(
                job_id=job_id,
                client=client,
                server_id=str(srv["id"]),
                remote_dataset_path=remote_dataset_path,
                lora_name=lora_name,
                rank=int(job_row["rank"] or 16),
                target_epochs=int(job_row["epochs"] or target_epochs),
                stop_ev=stop_ev,
            )
        except Exception as exc:  # noqa: BLE001
            _update_job(job_id, {
                "phase": "failed",
                "error": str(exc),
                "eta_sec": 0,
                "ended_at": int(time.time() * 1000),
            })
            event_bus.publish("toast", {"message": f"训练调度失败：{exc}"})
            if server_id_for_queue:
                _schedule_queue_drain(server_id_for_queue, delay=2.0)
        finally:
            with _DISPATCH_LOCK:
                if _ACTIVE_STOP_EVENTS.get(job_id) is stop_ev:
                    _ACTIVE_STOP_EVENTS.pop(job_id, None)

    ctx = contextvars.copy_context()
    thread = threading.Thread(target=ctx.run, args=(_worker,), name=f"train-dispatch-{job_id}", daemon=True)
    thread.start()

def _start_cross_machine_continue_worker(
    job_id: str,
    *,
    target_server_id: str,
    target_epochs: int,
    prev_epochs: int,
    hf_repo: str,
    state_repo_path: str,
    dataset_repo_paths: list[str],
) -> None:
    if not _ENABLE_LIVE_DISPATCH:
        return
    with _DISPATCH_LOCK:
        prev = _ACTIVE_STOP_EVENTS.get(job_id)
        if prev is not None:
            prev.set()
        stop_ev = threading.Event()
        _ACTIVE_STOP_EVENTS[job_id] = stop_ev

    def _worker() -> None:
        try:
            with get_conn() as conn:
                job_row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
                if not job_row:
                    return
                srv = _pick_training_server(conn, target_server_id)
            if not srv:
                raise FizgigError("未找到目标训练服务器")

            lora_name = str(job_row["lora_name"] or job_row["dataset_name"] or "lora").strip()
            family_key = str(job_row["family"] or "").strip()
            rank = int(job_row["rank"] or 16)
            run_id = str(job_row["fizgig_run_id"] or "").strip() or f"hf_{_ascii_slug(lora_name)}_{uuid.uuid4().hex[:6]}"
            try:
                sample_cfg = json.loads(job_row["sample_config_json"] or "{}")
            except (TypeError, ValueError):
                sample_cfg = {}
            if not isinstance(sample_cfg, dict):
                sample_cfg = {}

            restore_values: dict[str, Any] = dict(sample_cfg.get("overrides") or {}) if isinstance(sample_cfg.get("overrides"), dict) else {}
            restore_values["NETWORK_DIM"] = rank
            restore_values["MAX_TRAIN_EPOCHS"] = str(target_epochs)
            if sample_cfg.get("megapixels"):
                restore_values["DATASET_MEGAPIXELS"] = str(sample_cfg["megapixels"])
                restore_side = sample_size_for_megapixels(str(sample_cfg["megapixels"]))
                if restore_side:
                    restore_values.setdefault("SAMPLE_WIDTH", restore_side)
                    restore_values.setdefault("SAMPLE_HEIGHT", restore_side)

            client = _resolve_fizgig_client(srv, timeout=30.0, reason="dispatch")
            client._bootstrap()
            try:
                current = client.run()
            except FizgigError:
                current = {}
            if str(current.get("state") or "").lower() in {"starting", "running"}:
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "目标训练机当前有任务占用 GPU，请等待其完成后再跨机续训",
                    "eta_sec": 0,
                })
                return

            # Step 1: When target is Modal, download state & dataset on cheap CPU container first
            modal_srv = modal_manager.find_modal_server_for_training(target_server_id)
            did_modal_cpu_restore = False
            if modal_srv is not None:
                data_dir = get_data_dir()
                hf_cfg = _hf_backup.load(data_dir)
                hf_tok = _hf_backup.token(data_dir)
                modal_secret_name = str(hf_cfg.get("modal_secret_name") or "").strip()
                event_bus.publish(
                    "toast",
                    {"message": f"正在通过 Modal CPU 从 HF 恢复续训 State 与数据集 ({lora_name})…"},
                )
                cpu_res = modal_manager.run_modal_hf_restore(
                    modal_srv,
                    lora=lora_name,
                    repo=hf_repo,
                    state_repo_path=state_repo_path,
                    dataset_repo_paths=dataset_repo_paths,
                    run_id=run_id,
                    family=family_key,
                    values=restore_values,
                    image_folder=str(sample_cfg.get("remoteDatasetPath") or ""),
                    epochs=prev_epochs,
                    hf_token=hf_tok,
                    modal_secret_name=modal_secret_name,
                )
                if not cpu_res.get("ok"):
                    raise FizgigError(f"Modal CPU 恢复 HF 失败：{cpu_res.get('error') or '未知错误'}")
                did_modal_cpu_restore = True

            # Step 2: Register (or download directly on self-hosted host) via /api/runs/restore_hf
            try:
                start_res = client.restore_hf({
                    "lora": lora_name,
                    "run_id": run_id,
                    "repo": hf_repo,
                    "state_repo_path": state_repo_path,
                    "dataset_repo_paths": dataset_repo_paths,
                    "family": family_key,
                    "values": restore_values,
                    "image_folder": str(sample_cfg.get("remoteDatasetPath") or ""),
                    "epochs": prev_epochs,
                    "register_only": did_modal_cpu_restore,
                    "executor": "modal-cpu" if did_modal_cpu_restore else "fizgig-host",
                })
            except FizgigError as exc:
                msg = str(exc)
                if "404" in msg or "Not Found" in msg:
                    raise FizgigError(
                        "目标训练机 Fizgig 尚未安装跨机续训接口（缺少 /api/runs/restore_hf），请应用 patches/fizgig-hf-restore.patch 并重启"
                    ) from exc
                raise

            if start_res.get("error"):
                raise FizgigError(str(start_res["error"]))

            restored_state = str(start_res.get("state") or "").lower()
            restored_run_id = str(start_res.get("runId") or run_id).strip()
            if restored_state not in {"done", "error"}:
                deadline = time.time() + 1800
                while time.time() < deadline and not stop_ev.is_set():
                    time.sleep(3.0)
                    st_res = client.hf_restore_status(lora=lora_name, run_id=run_id)
                    restored_state = str(st_res.get("state") or "").lower()
                    if st_res.get("runId"):
                        restored_run_id = str(st_res["runId"]).strip()
                    if restored_state == "done":
                        start_res = st_res
                        break
                    if restored_state == "error":
                        raise FizgigError(str(st_res.get("error") or "目标训练机恢复 HF 失败"))
                else:
                    if stop_ev.is_set():
                        return
                    raise FizgigError("等待目标训练机从 HF 恢复续训包超时")
            elif restored_state == "error":
                raise FizgigError(str(start_res.get("error") or "目标训练机恢复 HF 失败"))

            if start_res.get("datasetDir"):
                sample_cfg["remoteDatasetPath"] = str(start_res["datasetDir"])
            if start_res.get("editDir"):
                sample_cfg["remoteControlPath"] = str(start_res["editDir"])
            if start_res.get("sampleRefDir"):
                sample_cfg["remoteRefsDir"] = str(start_res["sampleRefDir"])

            result = client.continue_run(restored_run_id, more_epochs=target_epochs)
            if result.get("error") or result.get("problems"):
                err_items = result.get("problems") or [result.get("error")]
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "; ".join(str(x) for x in err_items),
                    "eta_sec": 0,
                })
                return

            _update_job(job_id, {
                "phase": "training",
                "fizgig_run_id": restored_run_id,
                "sample_config_json": json.dumps(sample_cfg, ensure_ascii=False),
                "error": "",
                "started_at": int(time.time() * 1000),
                "ended_at": None,
            })
            _poll_fizgig_run(
                job_id=job_id,
                client=client,
                server_id=target_server_id,
                lora_name=lora_name,
                rank=rank,
                target_epochs=target_epochs,
                remote_dataset_path=str(sample_cfg.get("remoteDatasetPath") or ""),
                stop_ev=stop_ev,
            )
        except Exception as exc:  # noqa: BLE001
            _update_job(job_id, {
                "phase": "blocked",
                "error": f"跨机续训失败：{exc}",
                "eta_sec": 0,
            })
        finally:
            with _DISPATCH_LOCK:
                if _ACTIVE_STOP_EVENTS.get(job_id) is stop_ev:
                    _ACTIVE_STOP_EVENTS.pop(job_id, None)

    ctx = contextvars.copy_context()
    t = threading.Thread(target=ctx.run, args=(_worker,), name=f"fizgig-xcontinue-{job_id}", daemon=True)
    t.start()

def _list_unique_online_training_servers(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    # Servers live in the global registry; ``conn`` is kept for call-site compat.
    del conn
    with get_server_conn() as sconn:
        rows = sconn.execute(
            """
            SELECT * FROM servers
            WHERE kind IN ('fizgig', 'modal', 'colab') AND status = 'online'
            ORDER BY CASE WHEN kind = 'fizgig' THEN 0 WHEN kind = 'colab' THEN 1 ELSE 2 END, active DESC, created_at ASC
            """
        ).fetchall()
    seen_urls: set[str] = set()
    unique: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if str(item.get("kind") or "") == "colab":
            if not colab_manager.resolve_colab_config(item).get("fizgig_enabled"):
                continue
        norm_url = str(item.get("url") or "").strip().rstrip("/").lower()
        if not norm_url or norm_url in seen_urls:
            continue
        seen_urls.add(norm_url)
        unique.append(item)
    return unique
