"""Image-to-Image pairing workspace endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from ..db import assert_not_merged_collection, get_conn
from ..schemas import (
    PairingPairCreateIn,
    PairingPairPatchIn,
    PairingPairsPasteIn,
    PairingPoolAssetsIn,
    PairingPoolCollectionIn,
)
from ..services import media_service, pairing_service

router = APIRouter(prefix="/api/pairing", tags=["pairing"])


@router.get("")
def list_pairing_projects() -> list[dict[str, Any]]:
    return pairing_service.list_pairing_projects()


@router.get("/{collection_id}")
def get_pairing_state(collection_id: str) -> dict[str, Any]:
    try:
        return pairing_service.get_pairing_state(collection_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{collection_id}/pool/assets")
def add_pool_assets(collection_id: str, body: PairingPoolAssetsIn) -> dict[str, Any]:
    try:
        return pairing_service.add_pool_assets(collection_id, body.side, body.assetIds)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{collection_id}/pool/collection")
def add_pool_from_collection(
    collection_id: str, body: PairingPoolCollectionIn
) -> dict[str, Any]:
    try:
        return pairing_service.add_pool_from_collection(
            collection_id, body.side, body.sourceCollectionId
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{collection_id}/pool/upload")
async def upload_pool_files(
    collection_id: str,
    files: list[UploadFile] = File(...),
    side: str = Form(...),
) -> dict[str, Any]:
    if side not in pairing_service.SIDES:
        raise HTTPException(status_code=400, detail="side 只能是 start 或 end")
    with get_conn() as conn:
        col = conn.execute(
            "SELECT id FROM collections WHERE id = ? AND trashed = 0",
            (collection_id,),
        ).fetchone()
        if not col:
            raise HTTPException(status_code=404, detail=f"Collection not found: {collection_id}")
        try:
            assert_not_merged_collection(conn, collection_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        source_rows = conn.execute(
            """
            SELECT c.dataset_type
            FROM collection_sources cs
            JOIN collections c ON c.id = cs.source_collection_id
            WHERE cs.merged_collection_id = ?
            """,
            (collection_id,),
        ).fetchall()
        if len(source_rows) == 2 and all(
            (r["dataset_type"] or "normal") == "normal" for r in source_rows
        ):
            raise HTTPException(
                status_code=400,
                detail="该 I2I 数据集已关联 Start / End 普通数据集，请到对应源数据集添加图片",
            )

    created: list[dict[str, Any]] = []
    for f in files:
        raw = await f.read()
        try:
            item = media_service.save_uploaded_file(
                f.filename or "upload.png",
                raw,
                collection_id=collection_id,
                allow_i2i=True,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if item.get("kind") != "image":
            raise HTTPException(status_code=400, detail="图像配对池仅支持图片文件")
        created.append(item)

    state = pairing_service.add_pool_assets(
        collection_id, side, [a["id"] for a in created]
    )
    return {"uploaded": created, "state": state}


@router.delete("/{collection_id}/pool/{side}/{asset_id}")
def remove_pool_asset(collection_id: str, side: str, asset_id: str) -> dict[str, Any]:
    try:
        return pairing_service.remove_pool_asset(collection_id, side, asset_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{collection_id}/pairs")
def create_pair(collection_id: str, body: PairingPairCreateIn) -> dict[str, Any]:
    try:
        return pairing_service.create_pair(
            collection_id,
            body.startAssetId,
            body.endAssetId,
            instruction=body.instruction,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{collection_id}/paste-pairs")
def paste_pairs(collection_id: str, body: PairingPairsPasteIn) -> dict[str, Any]:
    try:
        return pairing_service.paste_pairs(
            collection_id, [p.model_dump() for p in body.pairs]
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/{collection_id}/pairs/{pair_id}")
def update_pair(
    collection_id: str, pair_id: str, body: PairingPairPatchIn
) -> dict[str, Any]:
    try:
        return pairing_service.update_pair(collection_id, pair_id, body.instruction)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{collection_id}/pairs/{pair_id}")
def delete_pair(collection_id: str, pair_id: str) -> dict[str, Any]:
    try:
        return pairing_service.delete_pair(collection_id, pair_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
