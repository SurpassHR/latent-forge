"""Collection tree CRUD, dataset configuration, and ZIP export endpoints."""

from __future__ import annotations

import time
from typing import Any
import uuid

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from ..config import exports_dir
from ..db import (
    I2I_SINGLE_ASSET_ERROR,
    assert_collection_accepts_single_assets,
    assert_not_merged_collection,
    clear_dangling_collection_parents,
    fetch_collection_source_ids,
    fetch_collection_sources_map,
    get_conn,
    serialize_asset,
    serialize_collection,
    touch_collections_updated_at,
)
from ..events import event_bus
from ..schemas import (
    AnnotationCreateIn,
    AnnotationDatasetCreateIn,
    AnnotationExportIn,
    AnnotationMigrationIn,
    AnnotationPatchIn,
    CollectionCreateIn,
    CollectionDuplicateIn,
    CollectionExportIn,
    CollectionFromSelectionIn,
    CollectionPatchIn,
    CollectionTransferIn,
)
from ..services import annotation_service, collection_service, dataset_service, media_service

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
            if body.datasetType == "annotation":
                conn.execute(
                    """
                    INSERT INTO annotation_datasets (
                        collection_id, source_collection_id, model, source_run,
                        coordinate_space, storage_mode, created_at, updated_at
                    ) VALUES (?, NULL, '', '', ?, 'linked', ?, ?)
                    """,
                    (col_id, annotation_service.COORDINATE_SPACE_ID, now_ms, now_ms),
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
    if body.datasetType == "annotation":
        raise HTTPException(
            status_code=400,
            detail="标注数据集不能直接移动既有素材，请通过标注数据集创建接口从检测结果创建",
        )
    if body.datasetType == "i2i" and body.assetIds:
        raise HTTPException(status_code=400, detail=I2I_SINGLE_ASSET_ERROR)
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
            current_type = str(row["dataset_type"] or "normal").strip()
            if effective_type == "annotation" and current_type != "annotation":
                raise ValueError(
                    "标注数据集只能由检测结果创建，不能将已有集合直接转换为标注数据集"
                )
            if current_type == "annotation" and effective_type != "annotation":
                raise ValueError(
                    "标注数据集不能直接切换为其他类型，请新建独立集合"
                )
            if effective_type == "annotation" and str(payload.get("triggerWord") or "").strip():
                raise ValueError("标注数据集不支持触发词")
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
        seen_ancestors: set[str] = set()
        while curr_pid and curr_pid in by_id and curr_pid not in seen_ancestors:
            seen_ancestors.add(curr_pid)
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

        # If the old parent was permanently deleted, detach to root so the
        # restored collection is reachable in the library tree.
        clear_dangling_collection_parents(conn, restored_col_ids)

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


@router.post("/collections/{collection_id}/duplicate")
def duplicate_collection(
    collection_id: str, body: CollectionDuplicateIn | None = None
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if body is not None:
        payload = body.model_dump(exclude_unset=True)
        if "parentId" in payload:
            kwargs["parent_id"] = payload["parentId"]
        if "name" in payload and payload["name"] is not None:
            kwargs["name"] = payload["name"]
        if "includeSubcollections" in payload:
            kwargs["include_subcollections"] = bool(payload["includeSubcollections"])
    try:
        return collection_service.duplicate_collection(collection_id, **kwargs)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/collections/{collection_id}/transfer")
def transfer_collection_assets(
    collection_id: str, body: CollectionTransferIn
) -> dict[str, Any]:
    if body.targetCollectionId is not None and body.targetCollectionId == collection_id:
        raise HTTPException(status_code=400, detail="源集合与目标集合不能相同")

    with get_conn() as conn:
        src_col = conn.execute(
            "SELECT id, dataset_type FROM collections WHERE id = ? AND trashed = 0",
            (collection_id,),
        ).fetchone()
        if not src_col:
            raise HTTPException(status_code=404, detail="Source collection not found")
        if (src_col["dataset_type"] or "") == "annotation":
            raise HTTPException(
                status_code=400,
                detail="标注数据集不支持直接移出或复制素材，请通过标注接口维护源图引用",
            )

        if body.targetCollectionId is not None:
            dst_col = conn.execute(
                "SELECT id, dataset_type FROM collections WHERE id = ? AND trashed = 0",
                (body.targetCollectionId,),
            ).fetchone()
            if not dst_col:
                raise HTTPException(status_code=404, detail="Target collection not found")
            if (dst_col["dataset_type"] or "") == "annotation":
                raise HTTPException(
                    status_code=400,
                    detail="标注数据集不支持直接移入或复制素材，请通过标注接口维护源图引用",
                )
            if (dst_col["dataset_type"] or "") == "i2i":
                raise HTTPException(status_code=400, detail=I2I_SINGLE_ASSET_ERROR)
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
def export_collection(
    collection_id: str,
    body: CollectionExportIn,
    includeImages: bool = False,
) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT dataset_type FROM collections WHERE id = ? AND trashed = 0",
            (collection_id,),
        ).fetchone()
    if row and (row["dataset_type"] or "") == "annotation":
        try:
            return annotation_service.export_annotation_collection_zip(
                collection_id,
                include_images=bool(body.includeImages or includeImages),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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


# ---------------------------------------------------------------------------
# Annotation datasets (independent collections; never T2I/I2I training inputs)
# ---------------------------------------------------------------------------


@router.get("/annotation-datasets")
def list_annotation_datasets(includeTrashed: bool = False) -> list[dict[str, Any]]:
    return annotation_service.list_annotation_datasets(include_trashed=includeTrashed)


@router.post("/annotation-datasets")
def create_annotation_dataset(body: AnnotationDatasetCreateIn) -> dict[str, Any]:
    try:
        return annotation_service.create_annotation_dataset(body)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/annotation-datasets/{collection_id}")
def get_annotation_dataset(collection_id: str) -> dict[str, Any]:
    try:
        return annotation_service.get_annotation_dataset(collection_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/annotation-datasets/{collection_id}/annotations")
def list_annotations(
    collection_id: str, assetId: str | None = None
) -> list[dict[str, Any]]:
    try:
        return annotation_service.list_annotations(collection_id, asset_id=assetId)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/annotation-datasets/{collection_id}/annotations")
def create_annotation(
    collection_id: str, body: AnnotationCreateIn
) -> dict[str, Any]:
    try:
        return annotation_service.create_annotation(collection_id, body)
    except annotation_service.AnnotationConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/annotation-datasets/{collection_id}/annotations/{annotation_id}")
def update_annotation(
    collection_id: str,
    annotation_id: str,
    body: AnnotationPatchIn,
    expectedUpdatedAt: int | None = None,
) -> dict[str, Any]:
    try:
        return annotation_service.update_annotation(
            collection_id,
            annotation_id,
            body,
            expected_updated_at=expectedUpdatedAt,
        )
    except annotation_service.AnnotationConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/annotation-datasets/{collection_id}/annotations/{annotation_id}")
def delete_annotation(collection_id: str, annotation_id: str) -> dict[str, Any]:
    try:
        return annotation_service.delete_annotation(collection_id, annotation_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/annotation-datasets/{collection_id}/export")
def export_annotation_dataset(
    collection_id: str,
    includeImages: bool = False,
    body: AnnotationExportIn | None = None,
) -> dict[str, Any]:
    try:
        return annotation_service.export_annotation_collection_zip(
            collection_id,
            include_images=bool(includeImages or (body and body.includeImages)),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/annotation-datasets/migrate")
def migrate_annotation_datasets(
    dryRun: bool | None = None,
    body: AnnotationMigrationIn | None = None,
) -> dict[str, Any]:
    effective_dry_run = (
        body.dryRun if body is not None else (True if dryRun is None else dryRun)
    )
    try:
        return annotation_service.migrate_legacy_annotation_datasets(
            dry_run=effective_dry_run
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/collections/{collection_id}/annotations")
def list_collection_annotations(
    collection_id: str, assetId: str | None = None
) -> list[dict[str, Any]]:
    try:
        return annotation_service.list_annotations(collection_id, asset_id=assetId)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/collections/{collection_id}/annotations")
def create_collection_annotation(
    collection_id: str, body: AnnotationCreateIn
) -> dict[str, Any]:
    try:
        return annotation_service.create_annotation(collection_id, body)
    except annotation_service.AnnotationConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/collections/{collection_id}/annotations/{annotation_id}")
def update_collection_annotation(
    collection_id: str,
    annotation_id: str,
    body: AnnotationPatchIn,
    expectedUpdatedAt: int | None = None,
) -> dict[str, Any]:
    try:
        return annotation_service.update_annotation(
            collection_id,
            annotation_id,
            body,
            expected_updated_at=expectedUpdatedAt,
        )
    except annotation_service.AnnotationConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/collections/{collection_id}/annotations/{annotation_id}")
def delete_collection_annotation(
    collection_id: str, annotation_id: str
) -> dict[str, Any]:
    try:
        return annotation_service.delete_annotation(collection_id, annotation_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
