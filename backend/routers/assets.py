"""Asset CRUD, upload, prompt generation, crop, trash, and media serving."""

from __future__ import annotations

from pathlib import Path
import shutil
import time
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse

from ..config import blobs_dir
from ..db import (
    assert_collection_accepts_single_assets,
    assert_not_merged_collection,
    clear_dangling_collection_parents,
    fetch_collection_sources_map,
    reparent_children_of_deleted_collections,
    get_conn,
    serialize_asset,
    serialize_collection,
    touch_collections_updated_at,
)
from ..events import event_bus
from ..schemas import (
    AssetI2iInstructionIn,
    AssetPatchIn,
    BatchAssetIdsIn,
    CropBoxIn,
    MoveAssetsIn,
    PromptGenerateIn,
)
from ..schemas import PermanentDeleteIn
from ..services import media_service, pairing_service

router = APIRouter(tags=["assets"])


@router.get("/api/assets")
def list_assets() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM assets ORDER BY created_at DESC").fetchall()
        return [serialize_asset(r) for r in rows]


@router.post("/api/assets/upload")
async def upload_assets(
    files: list[UploadFile] = File(...),
    collectionId: str | None = Form(None),
    maskData: str | None = Form(None),
    maskBase: UploadFile | None = File(None),
) -> dict[str, Any]:
    target_col = collectionId or None
    if target_col:
        with get_conn() as conn:
            try:
                assert_not_merged_collection(conn, target_col)
                assert_collection_accepts_single_assets(conn, target_col)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        parsed_mask_data = (
            media_service.parse_mask_data(maskData) if maskData is not None else None
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    mask_base_bytes: bytes | None = None
    mask_base_filename: str | None = None
    if maskBase is not None:
        mask_base_bytes = await maskBase.read()
        mask_base_filename = maskBase.filename
    created: list[dict[str, Any]] = []
    for index, f in enumerate(files):
        raw = await f.read()
        try:
            item = media_service.save_uploaded_file(
                f.filename or "upload.png",
                raw,
                collection_id=collectionId or None,
                mask_data=parsed_mask_data if index == 0 else None,
                mask_base=mask_base_bytes if index == 0 else None,
                mask_base_filename=mask_base_filename if index == 0 else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        created.append(item)
    event_bus.publish("toast", {"message": f"已上传 {len(created)} 个素材文件"})
    return {"assets": created}


@router.post("/api/assets/generate")
def generate_assets(body: PromptGenerateIn) -> dict[str, Any]:
    if body.collectionId:
        with get_conn() as conn:
            try:
                assert_not_merged_collection(conn, body.collectionId)
                assert_collection_accepts_single_assets(conn, body.collectionId)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
    created = media_service.generate_prompt_assets(
        prompt=body.prompt,
        mode=body.mode,
        aspect_ratio=body.aspectRatio,
        model=body.model,
        resolution=body.resolution,
        thinking_level=body.thinkingLevel,
        count=body.count,
        collection_id=body.collectionId,
        ingredient_ids=body.ingredientIds,
    )
    event_bus.publish("toast", {"message": f"已生成 {len(created)} 项素材"})
    return {"assets": created}


@router.post("/api/assets/move")
def move_assets(body: MoveAssetsIn) -> dict[str, Any]:
    if not body.assetIds:
        return {"assets": []}
    placeholders = ",".join("?" for _ in body.assetIds)
    with get_conn() as conn:
        if body.collectionId is not None:
            col = conn.execute(
                "SELECT id FROM collections WHERE id = ? AND trashed = 0",
                (body.collectionId,),
            ).fetchone()
            if not col:
                raise HTTPException(status_code=404, detail="Target collection not found")
            try:
                assert_not_merged_collection(conn, body.collectionId)
                assert_collection_accepts_single_assets(conn, body.collectionId)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        old_col_rows = conn.execute(
            f"SELECT DISTINCT collection_id FROM assets WHERE id IN ({placeholders})",
            body.assetIds,
        ).fetchall()
        conn.execute(
            f"UPDATE assets SET collection_id = ? WHERE id IN ({placeholders})",
            [body.collectionId, *body.assetIds],
        )
        touch_collections_updated_at(
            conn, [*(r["collection_id"] for r in old_col_rows), body.collectionId]
        )
        rows = conn.execute(
            f"SELECT * FROM assets WHERE id IN ({placeholders})", body.assetIds
        ).fetchall()
    updated = [serialize_asset(r) for r in rows]
    for a in updated:
        event_bus.publish("asset.updated", {"asset": a})
    return {"assets": updated}


@router.post("/api/assets/copy")
def copy_assets(body: MoveAssetsIn) -> dict[str, Any]:
    if body.collectionId:
        with get_conn() as conn:
            try:
                assert_not_merged_collection(conn, body.collectionId)
                assert_collection_accepts_single_assets(conn, body.collectionId)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        return media_service.copy_assets_to_collection(body.assetIds, body.collectionId)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/assets/trash")
def trash_assets(body: BatchAssetIdsIn) -> dict[str, Any]:
    if not body.assetIds:
        return {"assets": []}
    now_ms = int(time.time() * 1000)
    placeholders = ",".join("?" for _ in body.assetIds)
    with get_conn() as conn:
        conn.execute(
            f"UPDATE assets SET trashed = 1, trashed_at = ? WHERE id IN ({placeholders})",
            [now_ms, *body.assetIds],
        )
        rows = conn.execute(
            f"SELECT * FROM assets WHERE id IN ({placeholders})", body.assetIds
        ).fetchall()
        touch_collections_updated_at(conn, [r["collection_id"] for r in rows], ts_ms=now_ms)
    updated = [serialize_asset(r) for r in rows]
    for a in updated:
        event_bus.publish("asset.updated", {"asset": a})
    return {"assets": updated}


@router.post("/api/assets/restore")
def restore_assets(body: BatchAssetIdsIn) -> dict[str, Any]:
    if not body.assetIds:
        return {"assets": [], "restoredCollectionIds": []}
    placeholders = ",".join("?" for _ in body.assetIds)
    with get_conn() as conn:
        conn.execute(
            f"UPDATE assets SET trashed = 0, trashed_at = NULL WHERE id IN ({placeholders})",
            body.assetIds,
        )
        rows = conn.execute(
            f"SELECT * FROM assets WHERE id IN ({placeholders})", body.assetIds
        ).fetchall()
        # If any restored asset belongs to a trashed collection, restore its collection & ancestors too
        col_rows = conn.execute("SELECT id, parent_id, trashed FROM collections").fetchall()
        by_id = {r["id"]: r for r in col_rows}
        restored_col_ids: list[str] = []
        seen_cols: set[str] = set()
        for r in rows:
            cid = r["collection_id"]
            seen_chain: set[str] = set()
            while cid and cid in by_id and cid not in seen_chain:
                seen_chain.add(cid)
                if by_id[cid]["trashed"] and cid not in seen_cols:
                    seen_cols.add(cid)
                    restored_col_ids.append(cid)
                cid = by_id[cid]["parent_id"]
        restored_col_rows = []
        if restored_col_ids:
            col_ph = ",".join("?" for _ in restored_col_ids)
            conn.execute(
                f"UPDATE collections SET trashed = 0 WHERE id IN ({col_ph})",
                restored_col_ids,
            )
            clear_dangling_collection_parents(conn, restored_col_ids)
            restored_col_rows = conn.execute(
                f"SELECT * FROM collections WHERE id IN ({col_ph})",
                restored_col_ids,
            ).fetchall()
        sources_map = fetch_collection_sources_map(conn) if restored_col_rows else {}
    updated = [serialize_asset(r) for r in rows]
    for a in updated:
        event_bus.publish("asset.updated", {"asset": a})
    for c in restored_col_rows:
        event_bus.publish(
            "collection.updated",
            {
                "collection": serialize_collection(
                    c, source_ids=sources_map.get(str(c["id"]), [])
                )
            },
        )
    return {"assets": updated, "restoredCollectionIds": restored_col_ids}


@router.post("/api/assets/restore-all")
def restore_all_trash() -> dict[str, Any]:
    with get_conn() as conn:
        conn.execute("UPDATE assets SET trashed = 0, trashed_at = NULL WHERE trashed = 1")
        conn.execute("UPDATE collections SET trashed = 0 WHERE trashed = 1")
        clear_dangling_collection_parents(conn)
        rows = conn.execute("SELECT * FROM assets ORDER BY created_at DESC").fetchall()
        col_rows = conn.execute("SELECT * FROM collections ORDER BY created_at ASC").fetchall()
        sources_map = fetch_collection_sources_map(conn)
    return {
        "assets": [serialize_asset(r) for r in rows],
        "collections": [
            serialize_collection(r, source_ids=sources_map.get(str(r["id"]), []))
            for r in col_rows
        ],
    }


@router.delete("/api/assets/trash")
def empty_trash() -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute("SELECT id FROM assets WHERE trashed = 1").fetchall()
        ids = [r["id"] for r in rows]
        conn.execute("DELETE FROM assets WHERE trashed = 1")
        col_rows = conn.execute("SELECT id FROM collections WHERE trashed = 1").fetchall()
        col_ids = [r["id"] for r in col_rows]
        if col_ids:
            reparent_children_of_deleted_collections(conn, {str(cid) for cid in col_ids})
            conn.execute("DELETE FROM collections WHERE trashed = 1")
            clear_dangling_collection_parents(conn)
    for aid in ids:
        shutil.rmtree(blobs_dir() / aid, ignore_errors=True)
    return {"deletedIds": ids, "deletedCollectionIds": col_ids}


@router.delete("/api/assets/permanent")
def permanent_delete(body: PermanentDeleteIn) -> dict[str, Any]:
    deleted_asset_ids: list[str] = []
    deleted_collection_ids: list[str] = []
    with get_conn() as conn:
        if body.assetIds:
            placeholders = ",".join("?" for _ in body.assetIds)
            rows = conn.execute(
                f"SELECT id FROM assets WHERE id IN ({placeholders})", body.assetIds
            ).fetchall()
            deleted_asset_ids = [r["id"] for r in rows]
            conn.execute(
                f"DELETE FROM assets WHERE id IN ({placeholders})", body.assetIds
            )
        if body.collectionIds:
            placeholders = ",".join("?" for _ in body.collectionIds)
            col_rows = conn.execute(
                f"SELECT id FROM collections WHERE id IN ({placeholders})",
                body.collectionIds,
            ).fetchall()
            deleted_collection_ids = [r["id"] for r in col_rows]
            reparent_children_of_deleted_collections(
                conn, {str(cid) for cid in deleted_collection_ids}
            )
            asset_rows = conn.execute(
                f"SELECT id FROM assets WHERE collection_id IN ({placeholders})",
                body.collectionIds,
            ).fetchall()
            child_asset_ids = [r["id"] for r in asset_rows]
            if child_asset_ids:
                child_ph = ",".join("?" for _ in child_asset_ids)
                conn.execute(f"DELETE FROM assets WHERE id IN ({child_ph})", child_asset_ids)
                deleted_asset_ids.extend(child_asset_ids)
            conn.execute(
                f"DELETE FROM collections WHERE id IN ({placeholders})",
                body.collectionIds,
            )
            clear_dangling_collection_parents(conn)
    all_blob_ids = set(deleted_asset_ids)
    for aid in all_blob_ids:
        shutil.rmtree(blobs_dir() / aid, ignore_errors=True)
    return {"deletedIds": deleted_asset_ids, "deletedCollectionIds": deleted_collection_ids}


@router.patch("/api/assets/{asset_id}")
def patch_asset(asset_id: str, body: AssetPatchIn) -> dict[str, Any]:
    payload = body.model_dump(exclude_unset=True)
    sets: list[str] = []
    params: list[Any] = []
    if "title" in payload:
        sets.append("title = ?")
        params.append(payload["title"])
    if "favorite" in payload:
        sets.append("favorite = ?")
        params.append(int(bool(payload["favorite"])))
    if "collectionId" in payload:
        sets.append("collection_id = ?")
        params.append(payload["collectionId"])
    if "caption" in payload:
        cap = payload["caption"] or ""
        sets.extend(["caption = ?", "caption_status = ?", "caption_model = COALESCE(caption_model, '人工编辑')"])
        params.extend([cap, "done" if cap.strip() else "none"])
    if "description" in payload:
        desc = payload["description"] or ""
        sets.extend(["description = ?", "caption_status = ?", "caption_model = COALESCE(caption_model, '人工编辑')"])
        params.extend([desc, "done" if desc.strip() else "none"])

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Asset not found")
        if "collectionId" in payload and payload["collectionId"]:
            try:
                assert_not_merged_collection(conn, payload["collectionId"])
                assert_collection_accepts_single_assets(conn, payload["collectionId"])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        if sets:
            params.append(asset_id)
            conn.execute(f"UPDATE assets SET {', '.join(sets)} WHERE id = ?", params)
        upd = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if any(k in payload for k in ("title", "collectionId", "caption", "description")):
            touch_collections_updated_at(conn, [row["collection_id"], upd["collection_id"]])
    serialized = serialize_asset(upd)
    event_bus.publish("asset.updated", {"asset": serialized})
    return serialized


@router.get("/api/assets/{asset_id}/i2i-instructions")
def get_asset_i2i_instructions(asset_id: str) -> dict[str, Any]:
    try:
        return pairing_service.list_asset_i2i_instructions(asset_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/api/assets/{asset_id}/i2i-instructions")
def update_asset_i2i_instruction(
    asset_id: str, body: AssetI2iInstructionIn
) -> dict[str, Any]:
    try:
        return pairing_service.update_asset_i2i_instruction(
            asset_id, body.collectionId, body.instruction
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/assets/{asset_id}/mask")
async def update_asset_mask(
    asset_id: str,
    image: UploadFile = File(...),
    maskData: str = Form("[]"),
    maskBase: UploadFile | None = File(None),
) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Asset not found")
        try:
            assert_not_merged_collection(conn, row["collection_id"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        parsed_mask_data = media_service.parse_mask_data(maskData)
        raw = await image.read()
        base_raw = await maskBase.read() if maskBase is not None else None
        return media_service.update_asset_mask(
            asset_id,
            image.filename or "masked.png",
            raw,
            mask_data=parsed_mask_data,
            mask_base=base_raw,
            mask_base_filename=maskBase.filename if maskBase is not None else None,
        )
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/assets/{asset_id}/duplicate")
def duplicate_asset(asset_id: str) -> dict[str, Any]:
    try:
        return media_service.duplicate_asset(asset_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/assets/{asset_id}/crop")
def crop_asset(asset_id: str, body: CropBoxIn) -> dict[str, Any]:
    try:
        return media_service.apply_crop(asset_id, body.x, body.y, body.w, body.h)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/assets/{asset_id}/crop/skip")
def skip_crop_asset(asset_id: str) -> dict[str, Any]:
    try:
        return media_service.skip_crop(asset_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/assets/{asset_id}/crop/restore")
def restore_crop_asset(asset_id: str) -> dict[str, Any]:
    try:
        return media_service.restore_crop(asset_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/media/{asset_id}")
def serve_media(asset_id: str):
    try:
        path = media_service.resolve_media_path(asset_id, "current")
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(Path(path))


@router.get("/media/{asset_id}/orig")
def serve_media_orig(asset_id: str):
    try:
        path = media_service.resolve_media_path(asset_id, "orig")
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(Path(path))


@router.get("/media/{asset_id}/mask-base")
def serve_media_mask_base(asset_id: str):
    try:
        path = media_service.resolve_media_path(asset_id, "mask-base")
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(Path(path))


@router.get("/media/{asset_id}/thumb")
def serve_media_thumb(asset_id: str):
    try:
        path = media_service.resolve_media_path(asset_id, "thumb")
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(Path(path))
