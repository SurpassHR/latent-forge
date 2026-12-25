"""HTTP client for a running Latent Forge v2 FastAPI backend.

The MCP server uses ``StudioClient`` to drive the SQLite-backed FastAPI routes
under ``backend/routers/`` (collections, assets, batch ops, I2I pairing, server
nodes, training queue, and legacy offline-to-workspace import).
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

import requests

DEFAULT_STUDIO_URL = "http://127.0.0.1:8000"
START_HINT = (
    ".venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000"
    "（或执行 ./start.sh）"
)


class StudioError(RuntimeError):
    """A studio call that did not come back 2xx (the message is readable)."""


def _error_message(resp: requests.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        body = None
    if isinstance(body, dict) and body.get("detail"):
        return f"HTTP {resp.status_code}: {body['detail']}"
    if isinstance(body, dict) and body.get("error"):
        return f"HTTP {resp.status_code}: {body['error']}"
    text = (resp.text or "").strip().replace("\n", " ")
    return f"HTTP {resp.status_code}: {text[:400]}"


class StudioClient:
    """Thin HTTP client mapping 1:1 onto Latent Forge v2 FastAPI endpoints."""

    def __init__(self, base_url: str = DEFAULT_STUDIO_URL, *, timeout: float = 30.0):
        self.base_url = (base_url or DEFAULT_STUDIO_URL).rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()

    # -- transport -------------------------------------------------------
    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        files: Any = None,
        data: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Send an HTTP request to Studio and return parsed JSON or raise StudioError."""
        try:
            resp = self.session.request(
                method,
                f"{self.base_url}{path}",
                json=json_body,
                params=params,
                files=files,
                data=data,
                timeout=timeout or self.timeout,
            )
        except requests.RequestException as exc:
            raise StudioError(
                f"连不上 Studio（{self.base_url}）：{exc}。启动后重试：{START_HINT}"
            ) from exc
        if resp.status_code >= 400:
            raise StudioError(_error_message(resp))
        if not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError as exc:
            raise StudioError(
                f"Studio 返回的不是 JSON（HTTP {resp.status_code}）"
            ) from exc

    def _upload_multipart(
        self,
        path: str,
        file_paths: list[Path],
        *,
        data: dict[str, Any] | None = None,
        timeout: float = 300.0,
    ) -> Any:
        with contextlib.ExitStack() as stack:
            files = []
            for file_path in file_paths:
                p = Path(file_path)
                fh = stack.enter_context(p.open("rb"))
                files.append(("files", (p.name, fh)))
            return self.request("POST", path, files=files, data=data, timeout=timeout)

    def reachable(self, *, timeout: float = 1.5) -> tuple[bool, str]:
        """Is the web backend up? Returns (ok, human-readable detail)."""
        try:
            info = self.request("GET", "/api/health", timeout=timeout)
        except StudioError as exc:
            return False, str(exc)
        if not isinstance(info, dict) or info.get("ok") is not True:
            return False, f"Studio 健康检查异常：{info}"
        return (
            True,
            f"Latent Forge Studio v{info.get('version', '?')} ({info.get('api', 'v2')}) @ {self.base_url}",
        )

    # -- workspace & health ----------------------------------------------
    def health(self) -> dict[str, Any]:
        return self.request("GET", "/api/health")

    def workspace(self) -> dict[str, Any]:
        return self.request("GET", "/api/workspace")

    def patch_workspace_prefs(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.request("PATCH", "/api/workspace/prefs", json_body=body)

    # -- collections -----------------------------------------------------
    def list_collections(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/collections")

    def create_collection(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/collections", json_body=body)

    def create_collection_from_selection(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/collections/from-selection", json_body=body)

    def patch_collection(self, collection_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.request("PATCH", f"/api/collections/{collection_id}", json_body=body)

    def delete_collection(self, collection_id: str) -> dict[str, Any]:
        return self.request("DELETE", f"/api/collections/{collection_id}")

    def duplicate_collection(
        self, collection_id: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/collections/{collection_id}/duplicate",
            json_body=body or {},
        )

    def transfer_collection(self, collection_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.request(
            "POST", f"/api/collections/{collection_id}/transfer", json_body=body
        )

    def export_collection(
        self, collection_id: str, *, prepend_trigger: bool = True
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/collections/{collection_id}/export",
            json_body={"prependTrigger": bool(prepend_trigger)},
            timeout=600.0,
        )

    # -- assets ----------------------------------------------------------
    def list_assets(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/assets")

    def upload_assets(
        self, file_paths: list[Path], *, collection_id: str | None = None
    ) -> dict[str, Any]:
        data = {"collectionId": collection_id} if collection_id else None
        return self._upload_multipart(
            "/api/assets/upload", file_paths, data=data, timeout=300.0
        )

    def patch_asset(self, asset_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.request("PATCH", f"/api/assets/{asset_id}", json_body=body)

    def move_assets(
        self, asset_ids: list[str], collection_id: str | None
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            "/api/assets/move",
            json_body={"assetIds": list(asset_ids), "collectionId": collection_id},
        )

    def copy_assets(
        self, asset_ids: list[str], collection_id: str | None
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            "/api/assets/copy",
            json_body={"assetIds": list(asset_ids), "collectionId": collection_id},
        )

    def trash_assets(self, asset_ids: list[str]) -> dict[str, Any]:
        return self.request(
            "POST", "/api/assets/trash", json_body={"assetIds": list(asset_ids)}
        )

    def restore_assets(self, asset_ids: list[str]) -> dict[str, Any]:
        return self.request(
            "POST", "/api/assets/restore", json_body={"assetIds": list(asset_ids)}
        )

    def crop_asset(
        self, asset_id: str, x: float, y: float, w: float, h: float
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/assets/{asset_id}/crop",
            json_body={"x": x, "y": y, "w": w, "h": h},
        )

    def skip_crop_asset(self, asset_id: str) -> dict[str, Any]:
        return self.request("POST", f"/api/assets/{asset_id}/crop/skip")

    def restore_crop_asset(self, asset_id: str) -> dict[str, Any]:
        return self.request("POST", f"/api/assets/{asset_id}/crop/restore")

    # -- batch ops -------------------------------------------------------
    def upscale_assets(
        self,
        asset_ids: list[str],
        *,
        scale: str = "2x",
        allow_local_fallback: bool = True,
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            "/api/ops/upscale",
            json_body={
                "assetIds": list(asset_ids),
                "scale": scale,
                "allowLocalFallback": bool(allow_local_fallback),
            },
            timeout=600.0,
        )

    def caption_assets(
        self,
        asset_ids: list[str],
        *,
        model_name: str | None = None,
        mode: str = "long",
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            "/api/ops/caption",
            json_body={
                "assetIds": list(asset_ids),
                "modelName": model_name,
                "mode": mode,
            },
            timeout=600.0,
        )

    def auto_crop_assets(self, asset_ids: list[str]) -> dict[str, Any]:
        return self.request(
            "POST",
            "/api/ops/auto-crop",
            json_body={"assetIds": list(asset_ids)},
            timeout=300.0,
        )

    # -- privacy detection ----------------------------------------------
    def create_privacy_job(
        self,
        *,
        asset_ids: list[str] | None = None,
        collection_ids: list[str] | None = None,
        files: list[str] | None = None,
        confidence: float | None = None,
        device: str = "",
        include_subcollections: bool = True,
    ) -> dict[str, Any]:
        """Start a background privacy-region detection job (returns as soon as it is queued)."""
        body: dict[str, Any] = {
            "assetIds": [str(a) for a in (asset_ids or [])],
            "collectionIds": [str(c) for c in (collection_ids or [])],
            "files": [str(f) for f in (files or [])],
            "includeSubcollections": bool(include_subcollections),
        }
        if confidence is not None:
            body["confidence"] = float(confidence)
        if str(device or "").strip():
            body["device"] = str(device).strip()
        return self.request(
            "POST", "/api/privacy-detection/jobs", json_body=body, timeout=300.0
        )

    def privacy_job(self, job_id: str) -> dict[str, Any]:
        """One detection job in full (items + per-image results)."""
        return self.request("GET", f"/api/privacy-detection/jobs/{job_id}")

    def privacy_jobs(self, limit: int = 20) -> dict[str, Any]:
        """Recent detection job summaries (no per-image results)."""
        return self.request(
            "GET", "/api/privacy-detection/jobs", params={"limit": int(limit)}
        )

    def privacy_save(
        self,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist reviewed detections into a new or existing annotation dataset."""
        return self.request(
            "POST", "/api/privacy-detection/save", json_body=body, timeout=300.0
        )

    def privacy_models(self) -> dict[str, Any]:
        """Local privacy-model inventory: what is cached, verified and active."""
        return self.request("GET", "/api/privacy-detection/models")

    # -- mask desk (遮一下) ------------------------------------------------
    def mask_desk_collections(self) -> dict[str, Any]:
        """List active workspace collections available to Mask Desk."""
        return self.request("GET", "/api/mask-desk/collections")

    def mask_desk_open_collection(
        self,
        collection_id: str,
        *,
        max_dimension: int | None = None,
        max_images: int = 50,
        include_subcollections: bool = True,
        variant: str = "current",
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "collectionId": str(collection_id).strip(),
            "maxImages": int(max_images),
            "includeSubcollections": bool(include_subcollections),
            "variant": str(variant or "current"),
        }
        if max_dimension is not None:
            body["maxDimension"] = int(max_dimension)
        return self.request(
            "POST",
            "/api/mask-desk/sessions/open-collection",
            json_body=body,
            timeout=300.0,
        )

    def mask_desk_open_asset(
        self,
        asset_id: str,
        *,
        max_dimension: int | None = None,
        variant: str = "current",
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "assetId": str(asset_id).strip(),
            "variant": str(variant or "current"),
        }
        if max_dimension is not None:
            body["maxDimension"] = int(max_dimension)
        return self.request(
            "POST",
            "/api/mask-desk/sessions/open-asset",
            json_body=body,
            timeout=300.0,
        )

    def mask_desk_open_image(
        self, path: str, *, max_dimension: int | None = None
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"path": str(path)}
        if max_dimension is not None:
            body["maxDimension"] = int(max_dimension)
        return self.request(
            "POST",
            "/api/mask-desk/sessions/open-image",
            json_body=body,
            timeout=300.0,
        )

    def mask_desk_apply_masks(
        self,
        session_id: str,
        regions: list[dict[str, Any]],
        *,
        replace: bool = False,
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/mask-desk/sessions/{session_id}/masks",
            json_body={"regions": list(regions or []), "replace": bool(replace)},
            timeout=300.0,
        )

    def mask_desk_preview(self, session_id: str) -> dict[str, Any]:
        return self.request(
            "GET", f"/api/mask-desk/sessions/{session_id}/preview", timeout=300.0
        )

    def mask_desk_export_image(
        self,
        session_id: str,
        *,
        output_path: str | None = None,
        format: str = "png",
        quality: int = 90,
        overwrite_source: bool = False,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "format": str(format or "png"),
            "quality": int(quality),
            "overwriteSource": bool(overwrite_source),
        }
        if output_path:
            body["outputPath"] = str(output_path)
        return self.request(
            "POST",
            f"/api/mask-desk/sessions/{session_id}/export-image",
            json_body=body,
            timeout=300.0,
        )

    def mask_desk_export_workspace(
        self,
        *,
        session_ids: list[str] | None = None,
        target_collection_id: str = "",
        parent_id: str | None = None,
        parent_path: str = "",
        collection_name: str = "",
        dataset_type: str = "normal",
        format: str = "png",
        quality: int = 90,
        operation_id: str = "",
        force_new: bool = False,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "sessionIds": [str(s).strip() for s in (session_ids or []) if str(s).strip()],
            "targetCollectionId": str(target_collection_id or "").strip(),
            "parentId": str(parent_id).strip() or None if parent_id else None,
            "parentPath": str(parent_path or "").strip(),
            "collectionName": str(collection_name or "").strip(),
            "datasetType": str(dataset_type or "normal").strip().lower(),
            "format": str(format or "png").strip().lower(),
            "quality": int(quality),
            "operationId": str(operation_id or "").strip(),
            "forceNew": bool(force_new),
        }
        return self.request(
            "POST", "/api/mask-desk/export", json_body=body, timeout=600.0
        )

    def mask_desk_close(self, session_id: str) -> dict[str, Any]:
        return self.request("DELETE", f"/api/mask-desk/sessions/{session_id}")

    # -- i2i pairing -----------------------------------------------------
    def list_pairing_projects(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/pairing")

    def pairing_state(self, collection_id: str) -> dict[str, Any]:
        return self.request("GET", f"/api/pairing/{collection_id}")

    def pairing_add_pool_assets(
        self, collection_id: str, side: str, asset_ids: list[str]
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/pairing/{collection_id}/pool/assets",
            json_body={"side": side, "assetIds": list(asset_ids)},
        )

    def pairing_add_pool_collection(
        self, collection_id: str, side: str, source_collection_id: str
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/pairing/{collection_id}/pool/collection",
            json_body={"side": side, "sourceCollectionId": source_collection_id},
        )

    def pairing_upload_pool_files(
        self, collection_id: str, side: str, file_paths: list[Path]
    ) -> dict[str, Any]:
        return self._upload_multipart(
            f"/api/pairing/{collection_id}/pool/upload",
            file_paths,
            data={"side": side},
            timeout=300.0,
        )

    def pairing_remove_pool_asset(
        self, collection_id: str, side: str, asset_id: str
    ) -> dict[str, Any]:
        return self.request(
            "DELETE", f"/api/pairing/{collection_id}/pool/{side}/{asset_id}"
        )

    def pairing_create_pair(
        self,
        collection_id: str,
        start_asset_id: str,
        end_asset_id: str,
        *,
        instruction: str = "",
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/pairing/{collection_id}/pairs",
            json_body={
                "startAssetId": start_asset_id,
                "endAssetId": end_asset_id,
                "instruction": instruction,
            },
        )

    def pairing_update_pair(
        self, collection_id: str, pair_id: str, instruction: str
    ) -> dict[str, Any]:
        return self.request(
            "PATCH",
            f"/api/pairing/{collection_id}/pairs/{pair_id}",
            json_body={"instruction": instruction},
        )

    def pairing_delete_pair(self, collection_id: str, pair_id: str) -> dict[str, Any]:
        return self.request(
            "DELETE", f"/api/pairing/{collection_id}/pairs/{pair_id}"
        )

    # -- servers ---------------------------------------------------------
    def list_servers(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/servers")

    def gpu_catalog(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/servers/gpu-catalog")

    def create_server(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/api/servers", json_body=body)

    def patch_server(self, server_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self.request("PATCH", f"/api/servers/{server_id}", json_body=body)

    def test_server(self, server_id: str) -> dict[str, Any]:
        return self.request("POST", f"/api/servers/{server_id}/test")

    def toggle_server_power(self, server_id: str) -> dict[str, Any]:
        return self.request("POST", f"/api/servers/{server_id}/power")

    def select_server(self, server_id: str) -> list[dict[str, Any]]:
        return self.request("POST", f"/api/servers/{server_id}/select")

    def delete_server(self, server_id: str) -> list[dict[str, Any]]:
        return self.request("DELETE", f"/api/servers/{server_id}")

    # -- training queue --------------------------------------------------
    def list_training_jobs(self) -> list[dict[str, Any]]:
        return self.request("GET", "/api/training/jobs")

    def enqueue_training_job(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.request(
            "POST", "/api/training/jobs", json_body=body, timeout=600.0
        )

    def continue_training_job(
        self, job_id: str, extra_epochs: int = 10
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/training/jobs/{job_id}/continue",
            json_body={"extraEpochs": int(extra_epochs)},
        )

    def resume_training_job(self, job_id: str) -> dict[str, Any]:
        return self.request("POST", f"/api/training/jobs/{job_id}/resume")

    def stop_training_job(self, job_id: str) -> dict[str, Any]:
        return self.request("POST", f"/api/training/jobs/{job_id}/stop")

    def retry_training_job(self, job_id: str) -> dict[str, Any]:
        return self.request("POST", f"/api/training/jobs/{job_id}/retry")

    def delete_training_job(self, job_id: str) -> dict[str, Any]:
        return self.request("DELETE", f"/api/training/jobs/{job_id}")

    def save_training_template_from_job(
        self, job_id: str, *, name: str = "", description: str = ""
    ) -> dict[str, Any]:
        return self.request(
            "POST",
            f"/api/training/jobs/{job_id}/save-template",
            json_body={"name": name, "description": description},
        )

    # -- import bridge ---------------------------------------------------
    def scan_import_sources(self) -> dict[str, Any]:
        return self.request("GET", "/api/import/scan")

    def execute_import(self, body: dict[str, Any]) -> dict[str, Any]:
        return self.request(
            "POST", "/api/import/execute", json_body=body, timeout=600.0
        )
