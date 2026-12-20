"""Privacy-region detection batch endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..services import privacy_detection_service as service

router = APIRouter(prefix="/api/privacy-detection", tags=["privacy-detection"])


class PrivacyDetectionJobIn(BaseModel):
    assetIds: list[str] = Field(default_factory=list)
    collectionIds: list[str] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1)
    device: str | None = None
    includeSubcollections: bool = True


@router.post("/jobs")
def create_detection_job(body: PrivacyDetectionJobIn) -> dict[str, Any]:
    try:
        job = service.create_job(
            asset_ids=body.assetIds,
            collection_ids=body.collectionIds,
            files=body.files,
            confidence=body.confidence,
            device=body.device,
            include_subcollections=body.includeSubcollections,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except service.PrivacyModelUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"job": job}


@router.get("/jobs")
def list_detection_jobs(limit: int = 50) -> dict[str, Any]:
    return {"jobs": service.list_jobs(limit)}


@router.get("/jobs/{job_id}")
def get_detection_job(job_id: str) -> dict[str, Any]:
    job = service.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"检测任务不存在：{job_id}")
    return {"job": job}


@router.post("/jobs/{job_id}/cancel")
def cancel_detection_job(job_id: str) -> dict[str, Any]:
    job = service.cancel_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"检测任务不存在：{job_id}")
    return {"job": job}


@router.get("/models")
def get_model_status() -> dict[str, Any]:
    return service.model_status()


@router.post("/models/download")
def download_models() -> dict[str, Any]:
    try:
        return service.download_bbox_models()
    except service.PrivacyModelUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
