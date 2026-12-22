"""Workspace hydration, preferences, reset, and health endpoints."""

from __future__ import annotations

from pathlib import Path
import shutil
from typing import Any

from fastapi import APIRouter, HTTPException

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
from ..schemas import (
    WorkspaceCreateIn,
    WorkspacePatchIn,
    WorkspacePrefsPatchIn,
)
from ..services import (
    colab_manager,
    modal_manager,
    ops_service,
    pairing_service,
    server_service,
    training_service,
)
from .. import workspaces as ws_registry

router = APIRouter(prefix="/api", tags=["workspace"])


def _normalize_sidebar_order(raw: Any) -> list[str]:
    # 训练队列 / 服务在线 are fixed global entries rendered above 收起, so they
    # are filtered out of the persisted (draggable) order here.
    valid = ("library", "pairing", "trash", "privacy", "mask")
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
    # 库 is pinned to the top: its position cannot be reordered.
    if "library" in order and order[0] != "library":
        order.remove("library")
        order.insert(0, "library")
    return order


def _normalize_workspaces(raw: Any) -> list[dict[str, Any]]:
    """Coerce the stored workspace list into a well-formed list of dicts."""
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        ws_id = item.get("id")
        name = item.get("name")
        if not isinstance(ws_id, str) or not ws_id.strip():
            continue
        if not isinstance(name, str) or not name.strip():
            continue
        if ws_id in seen_ids:
            continue
        seen_ids.add(ws_id)
        cover = item.get("coverAssetId")
        result.append(
            {
                "id": ws_id,
                "name": name,
                "coverAssetId": cover if isinstance(cover, str) else None,
                "pinned": bool(item.get("pinned", False)),
            }
        )
    return result


def _list_workspaces_for_snapshot() -> list[dict[str, Any]]:
    """Workspace list straight from the registry (source of truth)."""
    return ws_registry.list_workspaces()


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
        agent_sessions = serialize_agent_sessions(conn)
        i2i_pairs = pairing_service.list_pair_refs(conn)
        snapshot_kv = {
            "projectTitle": get_kv(conn, "projectTitle", "Latent Forge 工作区"),
            "projectCoverId": get_kv(conn, "projectCoverId", None),
            "sidebarOrder": _normalize_sidebar_order(get_kv(conn, "sidebarOrder", DEFAULT_SIDEBAR_ORDER)),
            "appSettings": get_kv(conn, "appSettings", DEFAULT_APP_SETTINGS),
            "promptSettings": get_kv(conn, "promptSettings", DEFAULT_PROMPT_SETTINGS),
            "agentConfig": get_kv(conn, "agentConfig", DEFAULT_AGENT_CONFIG),
            "workspaces": _list_workspaces_for_snapshot(),
            # The workspace the client is scoped to. null means "none selected",
            # which is what a fresh load should report so the home page stays on
            # top instead of dropping into some other workspace.
            "activeWorkspaceId": ws_registry.resolve_active_workspace_id(
                allow_fallback=False
            ),
        }

    # The queue is a top-level page, not a per-workspace view: ship every
    # workspace's jobs (each tagged with its origin) so switching workspaces
    # never hides another domain's runs.
    training_jobs = training_service.list_jobs(all_workspaces=True)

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


# ---------------------------------------------------------------------------
# Workspace registry endpoints (multi-workspace data isolation)
# ---------------------------------------------------------------------------


@router.get("/workspaces")
def list_workspaces() -> dict:
    # No primary fallback: the home page must be able to report "no workspace
    # selected" instead of silently inheriting the primary domain.
    active = ws_registry.resolve_active_workspace_id(allow_fallback=False)
    return {
        "workspaces": ws_registry.list_workspaces(),
        "activeWorkspaceId": active,
    }


def _pick_cover_asset_id(conn: Any) -> str | None:
    """Pick a representative asset id inside ONE workspace database.

    Mirrors the client's ``getCollectionCoverUrl`` preference order: i2i pair
    target first, then any live asset, so every workspace card shows its own
    artwork instead of the active workspace's first image.
    """
    try:
        row = conn.execute(
            """
            SELECT a.id
            FROM i2i_pairs p
            JOIN assets a ON a.id = p.end_asset_id
            JOIN collections c ON c.id = p.collection_id AND c.trashed = 0
            WHERE a.trashed = 0
            ORDER BY p.created_at DESC
            LIMIT 1
            """
        ).fetchone()
        if row:
            return str(row["id"])
        row = conn.execute(
            """
            SELECT a.id
            FROM assets a
            JOIN collections c ON c.id = a.collection_id AND c.trashed = 0
            WHERE a.trashed = 0 AND a.collection_id IS NOT NULL
            ORDER BY a.created_at DESC
            LIMIT 1
            """
        ).fetchone()
        if row:
            return str(row["id"])
        row = conn.execute(
            "SELECT id FROM assets WHERE trashed = 0 ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        return str(row["id"]) if row else None
    except Exception:
        return None


@router.get("/workspaces/summaries")
def list_workspace_summaries() -> dict:
    """Per-workspace storage summaries for the home page.

    Each workspace's counts come from its OWN database, so the home page can
    show real numbers even when a different (possibly empty) workspace is
    currently active.
    """
    from ..config import get_data_dir

    entries = ws_registry.list_workspaces()
    summaries: list[dict[str, Any]] = []
    for entry in entries:
        asset_count = 0
        collection_count = 0
        latest_at = 0
        cover_asset_id: str | None = None
        db_file = ws_registry.workspace_dir(entry["id"]) / "workspace.sqlite3"
        if db_file.exists():
            try:
                import sqlite3

                conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
                conn.row_factory = sqlite3.Row
                try:
                    asset_count = conn.execute(
                        "SELECT COUNT(*) FROM assets WHERE trashed = 0"
                    ).fetchone()[0]
                    collection_count = conn.execute(
                        "SELECT COUNT(*) FROM collections WHERE trashed = 0"
                    ).fetchone()[0]
                    latest_at = conn.execute(
                        "SELECT COALESCE(MAX(created_at), 0) FROM assets"
                    ).fetchone()[0]
                    cover_asset_id = _pick_cover_asset_id(conn)
                finally:
                    conn.close()
            except sqlite3.Error:
                pass
        summaries.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "pinned": entry["pinned"],
                "assetCount": asset_count,
                "collectionCount": collection_count,
                "updatedAt": latest_at,
                # The card grid covers every workspace at once, so the cover must
                # be resolved inside each workspace's OWN database; the client can
                # only resolve thumbnails for the workspace it has loaded.
                "coverAssetId": cover_asset_id,
            }
        )
    return {"summaries": summaries}


@router.post("/workspaces")
def create_workspace(body: WorkspaceCreateIn) -> dict:
    entry = ws_registry.add_workspace(body.name)
    return {"workspace": entry}


@router.patch("/workspaces/{workspace_id}")
def patch_workspace(workspace_id: str, body: WorkspacePatchIn) -> dict:
    entry = ws_registry.get_workspace(workspace_id)
    if not entry:
        raise HTTPException(status_code=404, detail=f"工作区不存在：{workspace_id}")
    if body.name is not None:
        updated = ws_registry.rename_workspace(workspace_id, body.name)
        entry = updated or entry
    if body.pinned is not None and entry.get("pinned") != body.pinned:
        # Toggle pin through the registry by rewriting the entry.
        entries = ws_registry.list_workspaces()
        for existing in entries:
            if existing["id"] == workspace_id:
                existing["pinned"] = body.pinned
        ws_registry._write_registry_raw({"workspaces": entries})
        entry = ws_registry.get_workspace(workspace_id) or entry
    return {"workspace": entry}


@router.delete("/workspaces/{workspace_id}")
def delete_workspace(workspace_id: str) -> dict:
    entry = ws_registry.get_workspace(workspace_id)
    if not entry:
        raise HTTPException(status_code=404, detail=f"工作区不存在：{workspace_id}")
    # Every workspace is a peer: any of them can be deleted, including the one
    # that happened to be created first.
    ws_registry.remove_workspace(workspace_id)
    return {"ok": True, "deleted": workspace_id}
