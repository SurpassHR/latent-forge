"""Server instance status, probing, power control, and selection endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException

from ldp import colab_runtime, gpu_catalog
from ldp.colab_runtime import ColabRuntimeError
from ldp.modal_runtime import ModalRuntimeError

from ..schemas import ServerCreateIn, ServerPatchIn
from ..services import colab_manager, modal_bridge, server_service

router = APIRouter(prefix="/api/servers", tags=["servers"])


@router.get("/gpu-catalog")
def get_gpu_catalog() -> list[dict]:
    return gpu_catalog.catalog_payload()


@router.get("/colab-catalog")
def get_colab_catalog() -> list[dict]:
    return colab_runtime.accelerator_catalog_payload()


@router.get("/modal-bridge")
def get_modal_bridge_audit() -> dict:
    return modal_bridge.get_audit_snapshot()


@router.get("")
def get_servers() -> list[dict]:
    return server_service.list_servers()


@router.post("/sync-legacy")
def sync_legacy_servers() -> dict:
    return server_service.sync_legacy_servers()


@router.post("")
def create_server(body: ServerCreateIn) -> dict:
    return server_service.add_server(
        kind=body.kind,
        name=body.name,
        url=body.url,
        gpu=body.gpu,
        model_name=body.modelName,
        auto_stop_idle=body.autoStopIdle,
        token=body.token,
        password=body.password,
        activate=body.activate,
        config=body.config,
    )


@router.patch("/{server_id}")
def patch_server(server_id: str, body: ServerPatchIn) -> dict:
    try:
        return server_service.update_server(server_id, body.model_dump(exclude_unset=True))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{server_id}/test")
def test_server(server_id: str) -> dict:
    try:
        return server_service.test_server(server_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{server_id}/power")
def toggle_server_power(server_id: str) -> dict:
    try:
        return server_service.toggle_power(server_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ModalRuntimeError, ColabRuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{server_id}/release")
def release_server(server_id: str) -> dict:
    try:
        return server_service.release_server(server_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ModalRuntimeError, ColabRuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{server_id}/colab-sessions/refresh")
def refresh_colab_sessions(server_id: str) -> dict:
    try:
        return colab_manager.refresh_colab_sessions(server_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ColabRuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{server_id}/colab-sessions/adopt")
def adopt_colab_session(server_id: str, payload: dict = Body(...)) -> dict:
    endpoint = str((payload or {}).get("endpoint") or "").strip()
    if not endpoint:
        raise HTTPException(status_code=400, detail="endpoint is required")
    try:
        return colab_manager.adopt_colab_session(server_id, endpoint)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ColabRuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{server_id}/colab-sessions/stop")
def stop_colab_session(server_id: str, payload: dict = Body(...)) -> dict:
    endpoint = str((payload or {}).get("endpoint") or "").strip()
    if not endpoint:
        raise HTTPException(status_code=400, detail="endpoint is required")
    try:
        return colab_manager.stop_colab_session(server_id, endpoint)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ColabRuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{server_id}/drive-auth-confirm")
def confirm_colab_drive_auth(server_id: str) -> dict:
    try:
        return colab_manager.confirm_drive_auth(server_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ColabRuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{server_id}/runtime")
def get_server_runtime(server_id: str) -> dict:
    servers = server_service.list_servers()
    srv = next((item for item in servers if item.get("id") == server_id), None)
    if srv is None:
        raise HTTPException(status_code=404, detail=f"Server not found: {server_id}")
    return {"id": server_id, "runtime": srv.get("runtime")}


@router.post("/{server_id}/select")
def select_server(server_id: str) -> list[dict]:
    try:
        return server_service.select_server(server_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/{server_id}")
def delete_server(server_id: str) -> list[dict]:
    try:
        return server_service.delete_server(server_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
