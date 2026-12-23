from __future__ import annotations

"""Training-queue listing helpers (single-workspace and cross-workspace).

Extracted from ``training_service.py`` without behavior changes.
"""

import sqlite3
from typing import Any

from ..db import (
    fetch_collection_names,
    fetch_job_system_stats,
    get_conn,
    serialize_training_job,
)

from ldp.fizgig import FizgigError

from .dataset_service import _ascii_slug
from .training_common import (
    _ACTIVE_LOG_PHASES,
    _DISPATCH_LOCK,
    _ensure_job_log_state,
    _pick_training_server,
    _resolve_fizgig_client,
)
from .training_telemetry import (
    _pull_job_logs_incremental,
    _sync_job_loss_from_fizgig,
)

def list_jobs(*, all_workspaces: bool = False) -> list[dict[str, Any]]:
    """List training jobs.

    The queue sits ABOVE the workspace layer (the sidebar entry lives outside any
    workspace), so by default it aggregates every workspace's ``training_jobs``
    table and tags each job with its origin. ``all_workspaces=False`` keeps the
    per-workspace view for callers that are scoped to one domain.
    """
    if all_workspaces:
        return _list_all_workspace_jobs()
    with get_conn() as conn:
        names = fetch_collection_names(conn)
        stats_map = fetch_job_system_stats(conn)
        rows = conn.execute(
            "SELECT * FROM training_jobs ORDER BY created_at DESC"
        ).fetchall()
        jobs = [
            serialize_training_job(
                r, collection_names=names, system_stats_map=stats_map
            )
            for r in rows
        ]
    active_ws = _active_workspace_id()
    for job in jobs:
        job["workspaceId"] = active_ws or ""
        job["workspaceName"] = _workspace_name(active_ws)
    return jobs


def _active_workspace_id() -> str:
    from .. import workspaces as ws_registry

    try:
        return str(ws_registry.resolve_active_workspace_id() or "")
    except Exception:
        return ""


def _workspace_name(workspace_id: str) -> str:
    if not workspace_id:
        return ""
    from .. import workspaces as ws_registry

    try:
        entry = ws_registry.get_workspace(workspace_id)
        return str((entry or {}).get("name") or "")
    except Exception:
        return ""


def _list_all_workspace_jobs() -> list[dict[str, Any]]:
    """Read every workspace's training_jobs table and merge them.

    Each workspace DB is opened read-only so this never contends with the
    request-scoped write connection, and a corrupted/locked workspace DB is
    skipped instead of failing the whole queue.
    """
    from .. import workspaces as ws_registry
    from ..config import get_data_dir

    jobs: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    try:
        entries = ws_registry.list_workspaces()
    except Exception:
        entries = []
    for entry in entries:
        ws_id = str(entry.get("id") or "")
        ws_name = str(entry.get("name") or "")
        db_file = ws_registry.workspace_dir(ws_id) / "workspace.sqlite3"
        if not db_file.exists():
            continue
        try:
            conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            try:
                names = fetch_collection_names(conn)
                stats_map = fetch_job_system_stats(conn)
                rows = conn.execute(
                    "SELECT * FROM training_jobs ORDER BY created_at DESC"
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            continue
        for r in rows:
            job = serialize_training_job(
                r, collection_names=names, system_stats_map=stats_map
            )
            # A workspace can legitimately reuse an id, so key on both.
            dedupe_key = f"{ws_id}:{job['id']}"
            if dedupe_key in seen_ids:
                continue
            seen_ids.add(dedupe_key)
            job["workspaceId"] = ws_id
            job["workspaceName"] = ws_name
            jobs.append(job)
    jobs.sort(key=lambda item: -(item.get("createdAt") or 0))
    return jobs


def get_job_logs(
    job_id: str,
    *,
    since: int = 0,
    wait: float = 1.2,
    refresh: bool = False,
) -> dict[str, Any]:
    """Return locally cached incremental Fizgig logs & telemetry instantaneously.

    By default this is a pure local read (0 remote HTTP calls) because the
    background training worker (_poll_fizgig_run) pulls logs incrementally.
    Only when refresh=True AND the job is actively running does it trigger an
    immediate backend pull.
    """
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        srv = _pick_training_server(conn, row["server_id"])

    phase = str(row["phase"] or "")
    is_running = phase in _ACTIVE_LOG_PHASES
    st = _ensure_job_log_state(job_id)
    req_since = max(0, int(since or 0))
    fetch_error = ""
    fizgig_run_id = str(row["fizgig_run_id"] or "").strip()

    if refresh and srv and str(srv["status"]) == "online":
        client = _resolve_fizgig_client(srv, timeout=8.0, reason="logs")
        if is_running:
            fetch_error = _pull_job_logs_incremental(job_id, client, wait=wait)
        _sync_job_loss_from_fizgig(
            job_id,
            client,
            run_id=fizgig_run_id,
            is_running=is_running,
        )
    elif refresh and is_running:
        fetch_error = "训练节点当前离线，暂无法拉取实时日志"
    elif not st.get("lossHistory") and srv and str(srv["status"]) == "online" and (fizgig_run_id or is_running):
        _sync_job_loss_from_fizgig(
            job_id,
            _resolve_fizgig_client(srv, timeout=8.0, reason="logs"),
            run_id=fizgig_run_id,
            is_running=is_running,
        )

    with _DISPATCH_LOCK:
        all_lines = list(st["lines"])
        cur_next = int(st.get("next") or 0)
        telemetry = {
            "stage": (
                "采样"
                if str(st.get("logPhase") or "") == "sampling"
                else "训练"
                if str(st.get("logPhase") or "") == "training"
                else "训练"
                if str(st.get("stage") or "").strip().lower() == "training"
                else str(st.get("stage") or "")
            ),
            "speedText": str(st.get("speedText") or ""),
            "etaText": str(st.get("etaText") or ""),
            "percent": float(st.get("percent") or 0.0),
            "lossHistory": list(st.get("lossHistory") or []),
            "systemStats": st.get("systemStats"),
            "updatedAt": int(st.get("updatedAt") or 0),
        }

    out_lines = [item for item in all_lines if int(item.get("line") or 0) > req_since] if req_since > 0 else all_lines
    return {
        "jobId": job_id,
        "phase": phase,
        "running": is_running,
        "blocked": not is_running,
        "reason": "" if is_running else "任务未在运行中，仅显示已缓存日志",
        "error": fetch_error,
        "lines": out_lines,
        "next": cur_next,
        "totalBuffered": len(all_lines),
        "telemetry": telemetry,
    }

def _resolve_fizgig_run_id(
    job_row: Any,
    client: FizgigClient,
    current_run: dict[str, Any] | None = None,
    *,
    allow_any_result: bool = False,
) -> str:
    recorded = str(job_row["fizgig_run_id"] or "").strip()
    if recorded:
        return recorded
    lora = str(job_row["lora_name"] or _ascii_slug(job_row["dataset_name"]) or "").strip()
    if current_run and current_run.get("history_id") and str(current_run.get("state") or "").lower() != "idle":
        cur_lora = str(current_run.get("lora") or "").strip()
        if not allow_any_result or (lora and cur_lora == lora):
            return str(current_run["history_id"])
    try:
        runs = client.runs().get("runs") or []
    except FizgigError:
        runs = []
    if allow_any_result and not lora:
        return ""
    candidates = [
        item for item in runs
        if isinstance(item, dict) and item.get("id")
        and (not lora or str(item.get("lora") or "").strip() == lora)
    ]
    for item in candidates:
        if item.get("continue") or str(item.get("result") or "").lower() in {"finished", "stopped", "paused"}:
            return str(item["id"])
    if allow_any_result and candidates:
        return str(candidates[0]["id"])
    return ""
