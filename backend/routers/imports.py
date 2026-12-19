"""Read-only scan, preview, and selective import endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from ..schemas import ImportExecuteIn
from ..services import import_service
from .workspace import build_workspace_snapshot

router = APIRouter(prefix="/api/import", tags=["import"])


@router.get("/scan")
def scan_import_sources() -> dict:
    return import_service.scan_sources()


@router.get("/preview")
def preview_import_image(
    kind: str = Query(...),
    name: str = Query(...),
    file: str = Query(...),
):
    try:
        target = import_service.resolve_preview_path(kind, name, file)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(target)


@router.post("/execute")
def execute_import(body: ImportExecuteIn) -> dict:
    try:
        result = import_service.execute_import(
            sources=[s.model_dump() for s in body.sources],
            custom_folder_path=body.customFolderPath,
            custom_collection_name=body.customCollectionName,
            training_job_ids=body.trainingJobIds,
            server_ids=body.serverIds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        **result,
        "workspace": build_workspace_snapshot(),
    }
