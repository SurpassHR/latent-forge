"""Upscale and AI captioning operation endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..db import get_conn
from ..events import event_bus
from ..schemas import BatchAssetIdsIn, CaptionOpsIn, UpscaleIn
from ..services import media_service, ops_service

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.post("/upscale")
def run_upscale(body: UpscaleIn) -> dict:
    try:
        return ops_service.upscale_assets(
            body.assetIds,
            scale=body.scale,
            allow_local_fallback=body.allowLocalFallback,
            quiet=body.quiet,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/upscale/jobs")
def start_upscale_job(body: UpscaleIn) -> dict:
    try:
        return ops_service.start_upscale_job(
            body.assetIds,
            scale=body.scale,
            allow_local_fallback=body.allowLocalFallback,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/upscale/jobs/current")
def get_current_upscale_job() -> dict:
    return {"job": ops_service.get_upscale_job()}


@router.post("/upscale/jobs/cancel")
def cancel_upscale_job() -> dict:
    return {"job": ops_service.cancel_upscale_job()}


@router.post("/caption")
def run_caption(body: CaptionOpsIn) -> dict:
    return ops_service.caption_assets(
        body.assetIds,
        model_name=body.modelName,
        mode=body.mode,
    )


@router.post("/auto-crop")
def run_auto_crop(body: BatchAssetIdsIn) -> dict:
    if not body.assetIds:
        return {"updated": [], "presets": {}, "message": "未选择图片"}
    with get_conn() as conn:
        valid_ids = [
            r["id"]
            for r in conn.execute(
                f"SELECT id FROM assets WHERE trashed = 0 AND kind = 'image' AND id IN ({','.join('?' for _ in body.assetIds)})",
                body.assetIds,
            ).fetchall()
        ]
    updated: list[dict] = []
    presets: dict[str, str] = {}
    for aid in valid_ids:
        try:
            asset_obj, preset_id = media_service.auto_crop_nearest(aid)
            updated.append(asset_obj)
            presets[aid] = preset_id
        except (KeyError, FileNotFoundError, ValueError):
            continue
    if not updated:
        return {"updated": [], "presets": {}, "message": "未找到可自动裁切的图片"}
    unique_presets = sorted(set(presets.values()))
    preset_summary = "、".join(unique_presets)
    msg = (
        f"已自动裁切 {len(updated)} 张图片至最接近比例 ({preset_summary})"
        if len(updated) > 1
        else f"已自动裁切至最接近比例 ({preset_summary})"
    )
    event_bus.publish("toast", {"message": msg})
    return {"updated": updated, "presets": presets, "message": msg}
