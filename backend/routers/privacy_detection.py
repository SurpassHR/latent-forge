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


class PrivacyDetectionSaveIn(BaseModel):
    name: str = ""
    datasetId: str | None = None
    parentId: str | None = None
    sourceCollectionId: str | None = None
    model: str = ""
    sourceRun: str = ""
    jobId: str = ""
    assetIds: list[str] = Field(default_factory=list)
    detections: list[dict[str, Any]] = Field(default_factory=list)
    annotations: list[dict[str, Any]] = Field(default_factory=list)


class PrivacyModelDownloadIn(BaseModel):
    name: str | None = None
    url: str | None = None
    kind: str | None = None
    sha256: str | None = None
    replace: bool = False
    overwrite: bool = False


class PrivacyModelPatchIn(BaseModel):
    active: bool


def _save_detections(
    body: PrivacyDetectionSaveIn, *, job_id: str = ""
) -> dict[str, Any]:
    detections = [*(body.detections or []), *(body.annotations or [])]
    try:
        return service.save_detections(
            detections=detections,
            asset_ids=body.assetIds,
            name=body.name,
            dataset_id=body.datasetId,
            parent_id=body.parentId,
            source_collection_id=body.sourceCollectionId,
            model=body.model,
            source_run=body.sourceRun,
            job_id=body.jobId or job_id,
        )
    except service.PrivacyDetectionNameConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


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
def download_models(body: PrivacyModelDownloadIn | None = None) -> dict[str, Any]:
    try:
        if body is None or (
            body.name is None and body.url is None and body.kind is None
        ):
            return service.download_bbox_models()
        if not body.name or not body.url or not body.kind:
            raise service.PrivacyModelValidationError(
                "按链接下载模型需要同时提供 name、url、kind"
            )
        return service.download_model_from_url(
            name=body.name,
            url=body.url,
            kind=body.kind,
            sha256=body.sha256,
            replace=bool(body.replace or body.overwrite),
        )
    except service.PrivacyModelExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except service.PrivacyModelInUseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except service.PrivacyModelVerificationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except service.PrivacyModelUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except service.PrivacyModelValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except service.PrivacyDetectionCanceled as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/models/{model_id}/download")
def redownload_model(model_id: str) -> dict[str, Any]:
    try:
        return service.redownload_model(model_id)
    except service.PrivacyModelNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PrivacyModelExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except service.PrivacyModelInUseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except service.PrivacyModelVerificationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except service.PrivacyModelUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except service.PrivacyModelValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except service.PrivacyDetectionCanceled as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.patch("/models/{model_id}")
def patch_model(model_id: str, body: PrivacyModelPatchIn) -> dict[str, Any]:
    try:
        return service.set_model_active(model_id, active=body.active)
    except service.PrivacyModelNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PrivacyModelUnavailableError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except service.PrivacyModelValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/models/{model_id}")
def delete_model(model_id: str) -> dict[str, Any]:
    try:
        return service.delete_model(model_id)
    except service.PrivacyModelNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except service.PrivacyModelInUseError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except service.PrivacyModelUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except service.PrivacyModelValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/save")
def save_detections(body: PrivacyDetectionSaveIn) -> dict[str, Any]:
    return _save_detections(body)


@router.post("/jobs/{job_id}/save")
def save_job_detections(
    job_id: str, body: PrivacyDetectionSaveIn
) -> dict[str, Any]:
    return _save_detections(body, job_id=job_id)
