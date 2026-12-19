"""Collection tree CRUD, dataset configuration, and ZIP export endpoints."""

from __future__ import annotations

import time
from typing import Any
import uuid

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from ..config import exports_dir
from ..db import (
    assert_not_merged_collection,
    fetch_collection_source_ids,
    fetch_collection_sources_map,
    get_conn,
    serialize_asset,
    serialize_collection,
    touch_collections_updated_at,
)
from ..events import event_bus
from ..schemas import (
    CollectionCreateIn,
    CollectionExportIn,
    CollectionFromSelectionIn,
    CollectionPatchIn,
    CollectionTransferIn,
)
from ..services import dataset_service, media_service

router = APIRouter(prefix="/api", tags=["collections"])


@router.get("/collections")
def list_collections() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM collections ORDER BY created_at ASC").fetchall()
        sources_map = fetch_collection_sources_map(conn)
        return [serialize_collection(r, source_ids=sources_map.get(str(r["id"]), [])) for r in rows]


@router.post("/collections")
def create_collection(body: CollectionCreateIn) -> dict[str, Any]:
    col_id = f"col-{uuid.uuid4().hex[:10]}"
    now_ms = int(time.time() * 1000)
    try:
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO collections (
                    id, name, parent_id, favorite, date_group, created_at, updated_at, trashed,
                    expanded, dataset_type, trigger_word, scheme, caption_mode
                ) VALUES (?, ?, ?, 0, '今天', ?, ?, 0, 1, ?, '', 'style', 'long')
                """,
                (col_id, body.name.strip() or "未命名的集合", body.parentId, now_ms, now_ms, body.datasetType),
            )
            source_ids: list[str] = []
            if body.sourceCollectionIds is not None:
                source_ids = dataset_service.validate_and_set_collection_sources(
                    conn, col_id, body.datasetType, body.sourceCollectionIds
                )
            row = conn.execute("SELECT * FROM collections WHERE id = ?", (col_id,)).fetchone()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    serialized = serialize_collection(row, source_ids=source_ids)
    event_bus.publish("collection.updated", {"collection": serialized})
    return serialized


@router.post("/collections/from-selection")
def create_collection_from_selection(body: CollectionFromSelectionIn) -> dict[str, Any]:
    col_id = f"col-{uuid.uuid4().hex[:10]}"
    now_ms = int(time.time() * 1000)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO collections (
                id, name, parent_id, favorite, date_group, created_at, updated_at, trashed,
                expanded, dataset_type, trigger_word, scheme, caption_mode
            ) VALUES (?, ?, ?, 0, '今天', ?, ?, 0, 1, ?, '', 'style', 'long')
            """,
            (col_id, body.name.strip() or "未命名的集合", body.parentId, now_ms, now_ms, body.datasetType),
        )
        moved_assets: list[dict[str, Any]] = []
        if body.assetIds:
            placeholders = ",".join("?" for _ in body.assetIds)
            conn.execute(
                f"UPDATE assets SET collection_id = ? WHERE id IN ({placeholders})",
                [col_id, *body.assetIds],
            )
            arows = conn.execute(
                f"SELECT * FROM assets WHERE id IN ({placeholders})",
                body.assetIds,
            ).fetchall()
            moved_assets = [serialize_asset(r) for r in arows]
        crow = conn.execute("SELECT * FROM collections WHERE id = ?", (col_id,)).fetchone()
    serialized_col = serialize_collection(crow)
    event_bus.publish("collection.updated", {"collection": serialized_col})
    for a in moved_assets:
        event_bus.publish("asset.updated", {"asset": a})
    return {"collection": serialized_col, "assets": moved_assets}


@router.patch("/collections/{collection_id}")
def patch_collection(collection_id: str, body: CollectionPatchIn) -> dict[str, Any]:
    payload = body.model_dump(exclude_unset=True)
    col_map = {
        "name": "name",
        "parentId": "parent_id",
        "favorite": "favorite",
        "expanded": "expanded",
        "datasetType": "dataset_type",
        "triggerWord": "trigger_word",
        "scheme": "scheme",
        "captionMode": "caption_mode",
    }
    sets: list[str] = []
    params: list[Any] = []
    for k, db_col in col_map.items():
        if k in payload:
            sets.append(f"{db_col} = ?")
            val = int(bool(payload[k])) if k in ("favorite", "expanded") else payload[k]
            params.append(val)

    try:
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM collections WHERE id = ?", (collection_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Collection not found")
            effective_type = str(
                payload.get("datasetType", row["dataset_type"] or "normal") or "normal"
            ).strip()
            if "sourceCollectionIds" in payload and payload["sourceCollectionIds"] is not None:
                source_ids = dataset_service.validate_and_set_collection_sources(
                    conn, collection_id, effective_type, list(payload["sourceCollectionIds"])
                )
            elif "datasetType" in payload:
                dataset_service.validate_existing_sources_for_type(
                    conn, collection_id, effective_type
                )
                source_ids = fetch_collection_source_ids(conn, collection_id)
            else:
                source_ids = fetch_collection_source_ids(conn, collection_id)
            if sets:
                params.append(collection_id)
                conn.execute(f"UPDATE collections SET {', '.join(sets)} WHERE id = ?", params)
            has_content_change = any(
                k not in ("favorite", "expanded") for k in payload.keys()
            )
            if has_content_change:
                touch_collections_updated_at(conn, [collection_id])
            upd = conn.execute("SELECT * FROM collections WHERE id = ?", (collection_id,)).fetchone()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    serialized = serialize_collection(upd, source_ids=source_ids)
    event_bus.publish("collection.updated", {"collection": serialized})
    return serialized


@router.delete("/collections/{collection_id}")
def delete_collection(collection_id: str) -> dict[str, Any]:
    now_ms = int(time.time() * 1000)
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM collections WHERE id = ?", (collection_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Collection not found")
        ids = dataset_service.get_descendant_collection_ids(conn, collection_id)
        placeholders = ",".join("?" for _ in ids)
        conn.execute(
            f"UPDATE collections SET trashed = 1 WHERE id IN ({placeholders})", ids
        )
        asset_rows = conn.execute(
            f"SELECT id FROM assets WHERE collection_id IN ({placeholders}) AND trashed = 0",
            ids,
        ).fetchall()
        asset_ids = [r["id"] for r in asset_rows]
        if asset_ids:
            conn.execute(
                f"UPDATE assets SET trashed = 1, trashed_at = ? WHERE collection_id IN ({placeholders}) AND trashed = 0",
                [now_ms, *ids],
            )
        sources_map = fetch_collection_sources_map(conn)
        trashed_rows = conn.execute(
            f"SELECT * FROM collections WHERE id IN ({placeholders})", ids
        ).fetchall()
        trashed_serialized = [
            serialize_collection(r, source_ids=sources_map.get(str(r["id"]), []))
            for r in trashed_rows
        ]
    for col_item in trashed_serialized:
        event_bus.publish("collection.updated", {"collection": col_item})
    return {"trashedIds": ids, "trashedAssetIds": asset_ids, "trashedAt": now_ms}


@router.post("/collections/{collection_id}/restore")
def restore_collection(collection_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM collections WHERE id = ?", (collection_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Collection not found")
        all_cols = conn.execute("SELECT id, parent_id, trashed FROM collections").fetchall()
        by_id = {r["id"]: r for r in all_cols}
        children_map: dict[str, list[str]] = {}
        for r in all_cols:
            pid = r["parent_id"]
            if pid:
                children_map.setdefault(pid, []).append(r["id"])

        restored_col_ids: list[str] = []
        # Restore ancestor chain if parent is trashed
        curr_pid = row["parent_id"]
        while curr_pid and curr_pid in by_id:
            if by_id[curr_pid]["trashed"]:
                restored_col_ids.append(curr_pid)
            curr_pid = by_id[curr_pid]["parent_id"]

        # Restore target collection and its trashed descendants
        queue = [collection_id]
        seen = set(restored_col_ids)
        while queue:
            cid = queue.pop(0)
            if cid in seen:
                continue
            seen.add(cid)
            restored_col_ids.append(cid)
            for child_id in children_map.get(cid, []):
                if by_id[child_id]["trashed"]:
                    queue.append(child_id)

        placeholders = ",".join("?" for _ in restored_col_ids)
        conn.execute(
            f"UPDATE collections SET trashed = 0 WHERE id IN ({placeholders})",
            restored_col_ids,
        )
        asset_rows = conn.execute(
            f"SELECT id FROM assets WHERE collection_id IN ({placeholders}) AND trashed = 1",
            restored_col_ids,
        ).fetchall()
        restored_asset_ids = [r["id"] for r in asset_rows]
        if restored_asset_ids:
            conn.execute(
                f"UPDATE assets SET trashed = 0, trashed_at = NULL WHERE collection_id IN ({placeholders}) AND trashed = 1",
                restored_col_ids,
            )
        sources_map = fetch_collection_sources_map(conn)
        restored_rows = conn.execute(
            f"SELECT * FROM collections WHERE id IN ({placeholders})", restored_col_ids
        ).fetchall()
        restored_serialized = [
            serialize_collection(r, source_ids=sources_map.get(str(r["id"]), []))
            for r in restored_rows
        ]
    for col_item in restored_serialized:
        event_bus.publish("collection.updated", {"collection": col_item})
    return {
        "restoredCollectionIds": restored_col_ids,
        "restoredAssetIds": restored_asset_ids,
    }


@router.post("/collections/{collection_id}/transfer")
def transfer_collection_assets(
    collection_id: str, body: CollectionTransferIn
) -> dict[str, Any]:
    if body.targetCollectionId is not None and body.targetCollectionId == collection_id:
        raise HTTPException(status_code=400, detail="源集合与目标集合不能相同")

    with get_conn() as conn:
        src_col = conn.execute(
            "SELECT id FROM collections WHERE id = ? AND trashed = 0",
            (collection_id,),
        ).fetchone()
        if not src_col:
            raise HTTPException(status_code=404, detail="Source collection not found")

        if body.targetCollectionId is not None:
            dst_col = conn.execute(
                "SELECT id FROM collections WHERE id = ? AND trashed = 0",
                (body.targetCollectionId,),
            ).fetchone()
            if not dst_col:
                raise HTTPException(status_code=404, detail="Target collection not found")
            try:
                assert_not_merged_collection(conn, body.targetCollectionId)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        source_ids = (
            dataset_service.get_descendant_collection_ids(conn, collection_id)
            if body.includeSubcollections
            else [collection_id]
        )
        if body.mode == "move" and body.targetCollectionId in source_ids:
            raise HTTPException(status_code=400, detail="不能将集合移动至自身的子集合")

        placeholders = ",".join("?" for _ in source_ids)
        asset_rows = conn.execute(
            f"""
            SELECT id FROM assets
            WHERE trashed = 0 AND collection_id IN ({placeholders})
            ORDER BY created_at ASC
            """,
            source_ids,
        ).fetchall()
        asset_ids = [r["id"] for r in asset_rows]

        if body.mode == "move":
            if not asset_ids:
                return {"assets": [], "skipped": 0, "mode": "move"}
            ap = ",".join("?" for _ in asset_ids)
            conn.execute(
                f"UPDATE assets SET collection_id = ? WHERE id IN ({ap})",
                [body.targetCollectionId, *asset_ids],
            )
            touch_collections_updated_at(conn, [*source_ids, body.targetCollectionId])
            upd_rows = conn.execute(
                f"SELECT * FROM assets WHERE id IN ({ap})", asset_ids
            ).fetchall()
            updated = [serialize_asset(r) for r in upd_rows]
            for a in updated:
                event_bus.publish("asset.updated", {"asset": a})
            return {"assets": updated, "skipped": 0, "mode": "move"}

    res = media_service.copy_assets_to_collection(asset_ids, body.targetCollectionId)
    return {**res, "mode": "copy"}


@router.post("/collections/{collection_id}/export")
def export_collection(collection_id: str, body: CollectionExportIn) -> dict[str, Any]:
    try:
        return dataset_service.export_collection_zip(
            collection_id, prepend_trigger=body.prependTrigger
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/exports/{filename}")
def download_export(filename: str):
    safe_name = filename.strip().replace("/", "").replace("\\", "")
    root = exports_dir().resolve()
    target = (root / safe_name).resolve()
    if target.parent != root or not target.exists():
        raise HTTPException(status_code=404, detail="Export archive not found")
    return FileResponse(target, filename=target.name, media_type="application/zip")
