"""Training queue endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import RedirectResponse, StreamingResponse

from ldp.fizgig import FizgigError

from ..schemas import (
    HfBackupConfigPatchIn,
    HfSyncTokenIn,
    TrainingContinueIn,
    TrainingEnqueueIn,
    TrainingShutdownPatchIn,
    TrainingStopIn,
    TrainingTemplateIn,
    TrainingTemplatePatchIn,
    TrainingTemplateSaveFromJobIn,
    TrainingUploadHfIn,
)
from ..services import training_service, training_templates

router = APIRouter(prefix="/api/training", tags=["training"])


@router.get("/schema")
def get_training_schema(server_id: str | None = None) -> dict:
    return training_service.get_training_schema(server_id=server_id)


@router.get("/templates")
def list_training_templates() -> dict:
    return {"templates": training_templates.list_templates()}


@router.post("/templates")
def create_training_template(body: TrainingTemplateIn) -> dict:
    try:
        return training_templates.create_template(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/templates/{template_id}")
def update_training_template(template_id: str, body: TrainingTemplatePatchIn) -> dict:
    try:
        return training_templates.update_template(
            template_id, body.model_dump(exclude_none=True)
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/templates/{template_id}")
def delete_training_template(template_id: str) -> dict:
    try:
        return {"deleted": training_templates.delete_template(template_id)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/jobs")
def get_jobs(scope: str = Query("all", pattern="^(all|workspace)$")) -> list[dict]:
    """Training queue is a top-level page: it lists EVERY workspace by default.

    ``scope=workspace`` is the escape hatch for a per-workspace queue view.
    """
    return training_service.list_jobs(all_workspaces=scope != "workspace")


@router.post("/jobs")
def enqueue_job(body: TrainingEnqueueIn) -> dict:
    try:
        return training_service.enqueue_job(
            dataset_id=body.datasetId,
            train_mode=body.trainMode,
            family=body.family,
            lora_name=body.loraName,
            target_lora=body.targetLora,
            server_id=body.serverId,
            rank=body.rank,
            epochs=body.epochs,
            megapixels=body.megapixels,
            sample_at_first=body.sampleAtFirst,
            val_collection_id=body.valCollectionId,
            sample_prompts=body.samplePrompts,
            sample_ref_collection_id=body.sampleRefCollectionId,
            sample_ref_asset_ids=body.sampleRefAssetIds,
            sample_pairing=body.samplePairing,
            sample_max_outputs=body.sampleMaxOutputs,
            sample_every_n_epochs=body.sampleEveryNEpochs,
            preset=body.preset,
            overrides=body.overrides,
            shutdown_after_train=body.shutdownAfterTrain,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _run_job_action(job_id: str, action, *args, **kwargs):
    """Run a per-job action against the workspace that owns the job.

    The queue is global, so a request scoped to workspace A can act on a job of
    workspace B; without this the service would look the id up in A's database
    and answer 404.
    """
    with training_service.scoped_to_job_workspace(job_id):
        return action(job_id, *args, **kwargs)


@router.post("/jobs/{job_id}/save-template")
def save_job_as_template(
    job_id: str, body: TrainingTemplateSaveFromJobIn | None = None
) -> dict:
    payload = body or TrainingTemplateSaveFromJobIn()
    job = next(
        (
            item
            for item in training_service.list_jobs(all_workspaces=True)
            if str(item.get("id") or "") == job_id
        ),
        None,
    )
    if job is None:
        raise HTTPException(status_code=404, detail=f"Training job not found: {job_id}")
    try:
        return training_templates.save_template_from_job(
            job, name=payload.name, description=payload.description
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/continue")
def continue_job(job_id: str, body: TrainingContinueIn) -> dict:
    try:
        return _run_job_action(
            job_id,
            training_service.continue_job,
            body.extraEpochs,
            server_id=body.serverId,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/resume")
def resume_job(job_id: str) -> dict:
    try:
        return _run_job_action(job_id, training_service.resume_job)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/pause")
def pause_job(job_id: str) -> dict:
    try:
        return _run_job_action(job_id, training_service.pause_job)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/stop")
def stop_job(job_id: str, body: TrainingStopIn | None = None) -> dict:
    release_colab = body.releaseColab if body is not None else None
    try:
        return _run_job_action(job_id, training_service.stop_job, release_colab=release_colab)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.patch("/jobs/{job_id}/shutdown")
def patch_job_shutdown(job_id: str, body: TrainingShutdownPatchIn) -> dict:
    try:
        return _run_job_action(
            job_id, training_service.set_job_shutdown_after_train, body.enabled
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str) -> dict:
    try:
        return _run_job_action(job_id, training_service.retry_job)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/jobs/{job_id}")
def delete_job(job_id: str, delete_remote: bool = True) -> dict:
    with training_service.scoped_to_job_workspace(job_id):
        training_service.delete_job(job_id, delete_remote=delete_remote)
    return {"deleted": job_id}


@router.get("/remote-runs")
def get_remote_runs(include_history: bool = True, manual: bool = False) -> dict:
    return training_service.get_remote_runs(include_history=include_history, manual=manual)


@router.post("/remote-runs/{server_id}/stop")
def stop_remote_run(server_id: str, body: TrainingStopIn | None = None) -> dict:
    release_colab = body.releaseColab if body is not None else None
    try:
        return training_service.stop_remote_run(server_id, release_colab=release_colab)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except FizgigError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.delete("/remote-runs/{server_id}/{run_id}")
def delete_remote_run(server_id: str, run_id: str) -> dict:
    try:
        return training_service.delete_remote_run(server_id, run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FizgigError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/hf-config")
def get_hf_config() -> dict:
    return training_service.get_hf_backup_config()


@router.get("/hf-config/token")
def get_hf_config_token() -> dict:
    return {"token": training_service.get_hf_download_token()}


@router.patch("/hf-config")
def update_hf_config(body: HfBackupConfigPatchIn) -> dict:
    patch = body.model_dump(exclude_none=True)
    return training_service.update_hf_backup_config(patch)


@router.post("/hf-config/sync-token")
def sync_hf_token(body: HfSyncTokenIn | None = None) -> dict:
    payload = body or HfSyncTokenIn()
    try:
        return training_service.sync_hf_token_to_host(
            server_id=payload.serverId,
            ssh_host=payload.sshHost,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/jobs/{job_id}/upload-hf")
def upload_job_hf(job_id: str, body: TrainingUploadHfIn | None = None) -> dict:
    payload = body or TrainingUploadHfIn()
    try:
        return training_service.upload_job_to_hf(
            job_id,
            executor=payload.executor,
            delete_after_upload=payload.deleteAfterUpload,
            target_lora=payload.targetLora,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs/{job_id}/logs")
def get_job_logs(
    job_id: str,
    since: int = Query(0, ge=0),
    refresh: bool = Query(False),
) -> dict:
    try:
        with training_service.scoped_to_job_workspace(job_id):
            return training_service.get_job_logs(job_id, since=since, refresh=refresh)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/jobs/{job_id}/download")
def download_job_lora(job_id: str) -> Response:
    try:
        redirect_url, file_tuple = training_service.resolve_job_download(job_id)
        if redirect_url:
            return RedirectResponse(url=redirect_url, status_code=302)
        if file_tuple:
            stream_iter, filename, media_type, content_length = file_tuple
            headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
            if content_length and content_length > 0:
                headers["Content-Length"] = str(content_length)
            return StreamingResponse(
                stream_iter,
                media_type=media_type,
                headers=headers,
            )
        raise HTTPException(status_code=404, detail="未找到可下载文件")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FizgigError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/remote-media")
def get_remote_media(
    server_id: str = Query(...),
    path: str = Query(...),
) -> Response:
    try:
        data, media_type = training_service.fetch_remote_media(server_id, path)
        return Response(
            content=data,
            media_type=media_type,
            headers={"Cache-Control": "private, max-age=31536000, immutable"},
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FizgigError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
