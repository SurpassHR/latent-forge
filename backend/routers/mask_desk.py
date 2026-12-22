"""Mask Desk (遮一下) HTTP API: masking sessions and workspace export."""

from __future__ import annotations

import base64
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..services import mask_desk_service
from ..services.mask_desk_service import DEFAULT_MAX_DIMENSION

service = mask_desk_service.service

router = APIRouter(prefix="/api/mask-desk", tags=["mask-desk"])


class OpenCollectionIn(BaseModel):
    collectionId: str
    maxDimension: int | None = None
    maxImages: int = Field(default=50, ge=1, le=100)
    includeSubcollections: bool = True
    variant: str = "current"


class OpenAssetIn(BaseModel):
    assetId: str
    maxDimension: int | None = None
    variant: str = "current"


class OpenImageIn(BaseModel):
    path: str
    maxDimension: int | None = None


class MaskApplyIn(BaseModel):
    regions: list[dict[str, Any]] = Field(default_factory=list)
    replace: bool = False


class ExportImageIn(BaseModel):
    outputPath: str | None = None
    format: str = "png"
    quality: int = 90
    overwriteSource: bool = False


class ExportWorkspaceIn(BaseModel):
    sessionIds: list[str] = Field(default_factory=list)
    sessionId: str | None = None
    targetCollectionId: str = ""
    parentId: str | None = None
    parentPath: str = ""
    collectionName: str = ""
    datasetType: str = "normal"
    format: str = "png"
    quality: int = 90
    operationId: str = ""
    forceNew: bool = False


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _raise_http(exc: BaseException) -> None:
    if isinstance(exc, (KeyError, FileNotFoundError)):
        raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    raise exc


@router.get("/collections")
def list_mask_desk_collections() -> dict[str, Any]:
    return service.list_collections()


@router.post("/sessions/open-collection")
def open_collection(body: OpenCollectionIn) -> dict[str, Any]:
    try:
        result = service.open_collection(
            body.collectionId,
            max_dimension=body.maxDimension or DEFAULT_MAX_DIMENSION,
            max_images=body.maxImages,
            include_subcollections=body.includeSubcollections,
            variant=body.variant,
        )
    except (KeyError, FileNotFoundError, ValueError) as exc:
        _raise_http(exc)
    return {
        **result,
        "images": [
            {
                "assetId": image["assetId"],
                "title": image["title"],
                "dimensions": image["dimensions"],
                "sessionId": image["sessionId"],
                "info": image["info"],
                "previewBase64": _b64(image["previewBuffer"]),
            }
            for image in result["images"]
        ],
    }


@router.post("/sessions/open-asset")
def open_asset(body: OpenAssetIn) -> dict[str, Any]:
    try:
        _, preview, info = service.open_asset(
            body.assetId,
            max_dimension=body.maxDimension or DEFAULT_MAX_DIMENSION,
            variant=body.variant,
        )
    except (KeyError, FileNotFoundError, ValueError) as exc:
        _raise_http(exc)
    return {**info, "previewBase64": _b64(preview)}


@router.post("/sessions/open-image")
def open_image(body: OpenImageIn) -> dict[str, Any]:
    try:
        _, preview, info = service.open_image(
            body.path,
            max_dimension=body.maxDimension or DEFAULT_MAX_DIMENSION,
        )
    except (KeyError, FileNotFoundError, ValueError) as exc:
        _raise_http(exc)
    return {**info, "previewBase64": _b64(preview)}


@router.post("/sessions/{session_id}/masks")
def apply_masks(session_id: str, body: MaskApplyIn) -> dict[str, Any]:
    try:
        _, preview, info, added = service.apply_masks(
            session_id, body.regions, replace=body.replace
        )
    except (KeyError, FileNotFoundError, ValueError) as exc:
        _raise_http(exc)
    return {
        **info,
        "addedMasks": added,
        "addedMaskIds": [mask["id"] for mask in added],
        "previewBase64": _b64(preview),
    }


@router.get("/sessions/{session_id}/preview")
def render_preview(session_id: str) -> dict[str, Any]:
    try:
        _, preview, info = service.render_preview(session_id)
    except (KeyError, FileNotFoundError, ValueError) as exc:
        _raise_http(exc)
    return {**info, "previewBase64": _b64(preview)}


@router.post("/sessions/{session_id}/export-image")
def export_image(session_id: str, body: ExportImageIn) -> dict[str, Any]:
    try:
        return service.export_image(
            session_id,
            output_path=body.outputPath,
            format=body.format,
            quality=body.quality,
            overwrite_source=body.overwriteSource,
        )
    except (KeyError, FileNotFoundError, ValueError) as exc:
        _raise_http(exc)


@router.post("/export")
def export_workspace(body: ExportWorkspaceIn) -> dict[str, Any]:
    session_ids = list(body.sessionIds)
    if body.sessionId:
        session_ids.append(body.sessionId)
    try:
        return service.export_sessions(
            session_ids,
            target_collection_id=body.targetCollectionId,
            parent_id=body.parentId,
            parent_path=body.parentPath,
            collection_name=body.collectionName,
            dataset_type=body.datasetType,
            format=body.format,
            quality=body.quality,
            operation_id=body.operationId,
            force_new=body.forceNew,
        )
    except (KeyError, FileNotFoundError, ValueError) as exc:
        _raise_http(exc)


@router.delete("/sessions/{session_id}")
def close_session(session_id: str) -> dict[str, Any]:
    try:
        return service.close_session(session_id)
    except (KeyError, FileNotFoundError, ValueError) as exc:
        _raise_http(exc)
