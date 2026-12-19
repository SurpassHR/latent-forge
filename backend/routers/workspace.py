"""Workspace hydration, preferences, reset, and health endpoints."""

from __future__ import annotations

from pathlib import Path
import shutil
from typing import Any

from fastapi import APIRouter

from ldp import __version__

from ..config import blobs_dir, exports_dir, thumbs_dir
from ..db import (
    DEFAULT_AGENT_CONFIG,
    DEFAULT_APP_SETTINGS,
    DEFAULT_PROMPT_SETTINGS,
    DEFAULT_SIDEBAR_ORDER,
    fetch_collection_sources_map,
    fetch_job_system_stats,
    get_conn,
    get_kv,
    reset_db,
    serialize_agent_sessions,
    serialize_asset,
    serialize_collection,
    serialize_training_job,
    set_kv,
)
from ..events import event_bus
from ..schemas import WorkspacePrefsPatchIn
from ..services import colab_manager, modal_manager, ops_service, pairing_service, server_service

router = APIRouter(prefix="/api", tags=["workspace"])


def _normalize_sidebar_order(raw: Any) -> list[str]:
    valid = ("library", "pairing", "training", "servers")
    order: list[str] = []
    if isinstance(raw, list):
        for item in raw:
            if item in valid and item not in order:
                order.append(item)
    for item in DEFAULT_SIDEBAR_ORDER:
        if item not in order:
            if item == "pairing" and "library" in order:
                order.insert(order.index("library") + 1, item)
            else:
                order.append(item)
    return order


def build_workspace_snapshot() -> dict:
    with get_conn() as conn:
        assets = [
            serialize_asset(r)
            for r in conn.execute("SELECT * FROM assets ORDER BY created_at DESC").fetchall()
        ]
        sources_map = fetch_collection_sources_map(conn)
        collections = [
            serialize_collection(r, source_ids=sources_map.get(str(r["id"]), []))
            for r in conn.execute("SELECT * FROM collections ORDER BY created_at ASC").fetchall()
        ]
        collection_names = {c["id"]: c["name"] for c in collections}
        system_stats_map = fetch_job_system_stats(conn)
        training_jobs = [
            serialize_training_job(
                r,
                collection_names=collection_names,
                system_stats_map=system_stats_map,
            )
            for r in conn.execute("SELECT * FROM training_jobs ORDER BY created_at DESC").fetchall()
        ]
        agent_sessions = serialize_agent_sessions(conn)
        i2i_pairs = pairing_service.list_pair_refs(conn)
        snapshot_kv = {
            "projectTitle": get_kv(conn, "projectTitle", "Latent Forge 工作区"),
            "projectCoverId": get_kv(conn, "projectCoverId", None),
            "sidebarOrder": _normalize_sidebar_order(get_kv(conn, "sidebarOrder", DEFAULT_SIDEBAR_ORDER)),
            "appSettings": get_kv(conn, "appSettings", DEFAULT_APP_SETTINGS),
            "promptSettings": get_kv(conn, "promptSettings", DEFAULT_PROMPT_SETTINGS),
            "agentConfig": get_kv(conn, "agentConfig", DEFAULT_AGENT_CONFIG),
        }

    return {
        **snapshot_kv,
        "assets": assets,
        "collections": collections,
        "i2iPairs": i2i_pairs,
        "servers": server_service.list_servers(),
        "trainingJobs": training_jobs,
        "agentSessions": agent_sessions,
        "upscaleJob": ops_service.get_upscale_job(),
    }


@router.get("/health")
def health() -> dict:
    return {"ok": True, "version": __version__, "api": "v2"}


@router.get("/workspace")
def get_workspace() -> dict:
    return build_workspace_snapshot()


@router.patch("/workspace/prefs")
def patch_workspace_prefs(body: WorkspacePrefsPatchIn) -> dict:
    payload = body.model_dump(exclude_unset=True)
    with get_conn() as conn:
        for k, v in payload.items():
            set_kv(conn, k, v)
    return {"ok": True, "updated": list(payload.keys())}


@router.post("/workspace/reset")
def reset_workspace() -> dict:
    modal_manager.reset_all()
    colab_manager.reset_all()
    for d in (blobs_dir(), thumbs_dir(), exports_dir()):
        if Path(d).exists():
            shutil.rmtree(d, ignore_errors=True)
    reset_db()
    snapshot = build_workspace_snapshot()
    event_bus.publish("toast", {"message": "已重置工作区数据库与默认配置"})
    return snapshot
