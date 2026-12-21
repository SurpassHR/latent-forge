from __future__ import annotations

"""Remote-run adoption and the reattach worker that keeps an adopted run in
sync with its local training-job row. Extracted from ``training_service.py``
without behavior changes.
"""

import json
import re
import threading
import time
import uuid
from typing import Any

from ..db import (
    fetch_collection_names,
    get_conn,
    get_server_conn,
    serialize_training_job,
)
from ..events import event_bus
from .dataset_service import _ascii_slug
from .training_common import (
    _ACTIVE_STOP_EVENTS,
    _DISPATCH_LOCK,
    _ENABLE_LIVE_DISPATCH,
    _POLL_INTERVAL,
    _parse_int,
    _resolve_fizgig_client,
)

def _start_reattach_worker(
    *,
    job_id: str,
    server_id: str,
    output_dir: str = "",
    remote_dataset_path: str,
    lora_name: str,
    rank: int,
    target_epochs: int,
    is_test_stage: bool,
    initial_delay: float = 0.0,
) -> None:
    from .training_workers import _poll_fizgig_run  # local import: training_workers imports this module

    if not _ENABLE_LIVE_DISPATCH:
        return
    with _DISPATCH_LOCK:
        if job_id in _ACTIVE_STOP_EVENTS:
            return
        stop_ev = threading.Event()
        _ACTIVE_STOP_EVENTS[job_id] = stop_ev

    def _worker() -> None:
        try:
            if initial_delay > 0 and stop_ev.wait(initial_delay):
                return
            with get_server_conn() as sconn:
                srv = sconn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
            if not srv:
                return
            client = _resolve_fizgig_client(srv, timeout=15.0, reason="active_job")
            _poll_fizgig_run(
                job_id=job_id,
                client=client,
                server_id=server_id,
                output_dir=output_dir,
                remote_dataset_path=remote_dataset_path,
                lora_name=lora_name,
                rank=rank,
                target_epochs=target_epochs,
                is_test_stage=is_test_stage,
                stop_ev=stop_ev,
            )
        except Exception:  # noqa: BLE001
            pass
        finally:
            with _DISPATCH_LOCK:
                if _ACTIVE_STOP_EVENTS.get(job_id) is stop_ev:
                    _ACTIVE_STOP_EVENTS.pop(job_id, None)

    thread = threading.Thread(target=_worker, name=f"train-reattach-{job_id}", daemon=True)
    thread.start()

def _adopt_remote_run(
    *,
    srv: dict[str, Any],
    run: dict[str, Any],
    values: dict[str, Any],
    metrics: dict[str, Any],
    history_id: str,
    lora: str,
    dataset_name: str,
    family: str,
    train_mode: str,
    rank: int,
    epochs: int,
    megapixels: str,
    samples: list[dict[str, Any]],
) -> dict[str, Any]:
    """Persist an active external Fizgig run as a first-class local Studio job."""
    with _DISPATCH_LOCK:
        with get_conn() as conn:
            if history_id:
                existing = conn.execute(
                    "SELECT * FROM training_jobs WHERE fizgig_run_id = ? LIMIT 1",
                    (history_id,),
                ).fetchone()
                if existing:
                    return dict(existing)

            dataset_id = f"col_remote_{_ascii_slug(dataset_name or lora or 'run')}"
            trigger_word = ""
            cols = conn.execute(
                "SELECT id, name, trigger_word FROM collections WHERE trashed = 0"
            ).fetchall()
            target_slug = _ascii_slug(dataset_name)
            for col in cols:
                c_name = str(col["name"] or "")
                if c_name == dataset_name or (target_slug and _ascii_slug(c_name) == target_slug):
                    dataset_id = str(col["id"])
                    trigger_word = str(col["trigger_word"] or "")
                    break

            clean_hist = re.sub(r"[^a-zA-Z0-9]", "", history_id)[:10] if history_id else ""
            cand_id = f"tq_{clean_hist}" if clean_hist else f"tq_{uuid.uuid4().hex[:10]}"
            if conn.execute("SELECT 1 FROM training_jobs WHERE id = ?", (cand_id,)).fetchone():
                cand_id = f"tq_{uuid.uuid4().hex[:10]}"

            prompts_raw = str(values.get("SAMPLE_PROMPT") or "").splitlines()
            sample_prompts = [p.strip() for p in prompts_raw if p.strip()]
            every_n = _parse_int(values.get("SAMPLE_EVERY_N_EPOCHS")) or 0
            sample_config = {
                "megapixels": megapixels,
                "sampleAtFirst": bool(values.get("SAMPLE_AT_FIRST", True)),
                "everyNEpochs": every_n,
                "pairing": str(values.get("SAMPLE_PAIRING") or "one_to_one"),
                "maxOutputs": _parse_int(values.get("SAMPLE_MAX_OUTPUTS")) or 6,
            }

            safe_epochs = max(1, int(epochs or 12))
            is_test = megapixels == "0.25" and safe_epochs <= 2
            phase = "testing" if is_test else "training"
            current_epoch = int(metrics.get("epoch") or 0)
            step = int(metrics.get("step") or 0)
            total_steps = int(metrics.get("total_steps") or 0) or max(24, safe_epochs * 24)
            loss_val = float(metrics["loss"]) if metrics.get("loss") is not None else 0.0
            lr_val = str(metrics.get("lr") or "1.0e-4")
            speed_val = (
                float(metrics["speed_it_per_sec"])
                if metrics.get("speed_it_per_sec") is not None
                else 0.0
            )
            eta_val = int(metrics["eta_sec"]) if metrics.get("eta_sec") is not None else 0
            started_raw = run.get("started_at")
            created_at = (
                int(float(started_raw) * 1000)
                if isinstance(started_raw, (int, float)) and started_raw > 0
                else int(time.time() * 1000)
            )
            effective_lora = lora or dataset_name or "unnamed_lora"
            gpu = str(srv.get("gpu") or "NVIDIA GPU")
            server_name = str(srv.get("name") or srv.get("id") or "Fizgig")

            conn.execute(
                """
                INSERT INTO training_jobs (
                    id, dataset_id, dataset_name, trigger_word, train_mode,
                    family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                    step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                    low_res_test_first, phase, sample_prompts_json, sample_config_json,
                    samples_json, output_dir, error, fizgig_run_id, started_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?)
                """,
                (
                    cand_id,
                    dataset_id,
                    dataset_name or effective_lora,
                    trigger_word,
                    train_mode,
                    family,
                    effective_lora,
                    str(srv["id"]),
                    server_name,
                    gpu,
                    max(1, int(rank or 16)),
                    safe_epochs,
                    current_epoch,
                    step,
                    total_steps,
                    loss_val,
                    lr_val,
                    speed_val,
                    eta_val,
                    int(is_test),
                    phase,
                    json.dumps(sample_prompts, ensure_ascii=False),
                    json.dumps(sample_config, ensure_ascii=False),
                    json.dumps(samples, ensure_ascii=False),
                    str(run.get("output_dir") or ""),
                    history_id,
                    created_at,
                    created_at,
                ),
            )
            inserted = conn.execute(
                "SELECT * FROM training_jobs WHERE id = ?", (cand_id,)
            ).fetchone()
            names = fetch_collection_names(conn) if inserted else {}
    if inserted:
        serialized = serialize_training_job(inserted, collection_names=names)
        event_bus.publish("training.updated", {"job": serialized})
    return dict(inserted) if inserted else {"id": cand_id, "phase": phase}
