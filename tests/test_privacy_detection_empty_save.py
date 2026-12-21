"""Regression tests for saving images with zero privacy detections."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
import time
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend import db
from backend.main import app
from backend.services import privacy_detection_service as service


def _png_bytes(width: int = 96, height: int = 64, color=(30, 70, 120)) -> bytes:
    image = Image.new("RGB", (width, height), color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_root = tmp_path / "workspace_data"
    model_root = tmp_path / "privacy_models"
    monkeypatch.setenv("LATENT_FORGE_DATA_DIR", str(data_root))
    monkeypatch.setenv("LATENT_FORGE_PRIVACY_MODEL_DIR", str(model_root))
    monkeypatch.setenv("LATENT_FORGE_PRIVACY_AUTO_DOWNLOAD", "0")
    monkeypatch.setenv("LATENT_FORGE_PRIVACY_DEVICE", "cpu")
    monkeypatch.delenv("LATENT_FORGE_PRIVACY_SEG_MODEL", raising=False)
    db._INITIALIZED_PATH = None
    with TestClient(app) as tc:
        yield tc
    db._INITIALIZED_PATH = None


def _create_collection_with_images(
    client: TestClient, name: str, count: int
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    collection = client.post(
        "/api/collections", json={"name": name, "datasetType": "normal"}
    ).json()
    upload = client.post(
        "/api/assets/upload",
        files=[
            (
                "files",
                (
                    f"{name}-{index}.png",
                    _png_bytes(96, 64, (30 + index * 20, 70, 120)),
                    "image/png",
                ),
            )
            for index in range(count)
        ],
        data={"collectionId": collection["id"]},
    )
    assert upload.status_code == 200, upload.text
    return collection, upload.json()["assets"]


def _source_path(tmp_path: Path, asset_id: str) -> Path:
    # Data lives inside the primary workspace folder (multi-workspace layout).
    return tmp_path / "workspace_data" / "ws-default" / "blobs" / asset_id / "orig.png"


def _install_fake_bbox_models(
    monkeypatch: pytest.MonkeyPatch, model_root: Path
) -> None:
    bbox_dir = model_root / "bbox"
    bbox_dir.mkdir(parents=True, exist_ok=True)
    specs: list[dict[str, Any]] = []
    for name, filename in (("vagina", "vagina-v2.6.pt"), ("penis", "penis.pt")):
        content = f"fake-{name}-model".encode()
        (bbox_dir / filename).write_bytes(content)
        specs.append(
            {
                "name": name,
                "label": name,
                "repo_id": service.BBOX_REPO_ID,
                "revision": service.BBOX_REVISION,
                "repo_path": f"bbox/{filename}",
                "filename": filename,
                "sha256": hashlib.sha256(content).hexdigest(),
                "size": len(content),
            }
        )
    monkeypatch.setattr(service, "BBOX_MODEL_SPECS", tuple(specs))


class _EmptyBackend:
    def resolve_device(self, requested: str | None) -> str:
        return "cpu"

    def load(
        self,
        path: Path,
        *,
        kind: str,
        device: str,
        label: str = "",
    ) -> service.LoadedModel:
        return service.LoadedModel(
            kind=kind,
            path=path,
            version=f"fake-{kind}:{path.name}",
            device=device,
            label=label,
        )

    def predict(
        self,
        loaded: service.LoadedModel,
        image: Image.Image,
        *,
        confidence: float,
    ) -> list[service.RawDetection]:
        return []


def _wait_job(client: TestClient, job_id: str, timeout: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        response = client.get(f"/api/privacy-detection/jobs/{job_id}")
        assert response.status_code == 200
        last = response.json()["job"]
        if last["status"] in (
            "completed",
            "partial",
            "failed",
            "canceled",
            "interrupted",
        ):
            return last
        time.sleep(0.02)
    raise AssertionError(f"job did not finish: {last}")


def test_save_zero_annotation_images_creates_dataset_and_allows_manual_annotation(
    client: TestClient, tmp_path: Path
):
    source, assets = _create_collection_with_images(client, "privacy_zero_source", 2)
    zero_asset, detected_asset = assets
    before = {
        asset["id"]: _source_path(tmp_path, asset["id"]).read_bytes()
        for asset in assets
    }

    response = client.post(
        "/api/privacy-detection/save",
        json={
            "name": "privacy_zero_annotations",
            "sourceCollectionId": source["id"],
            "assetIds": [
                zero_asset["id"],
                detected_asset["id"],
                zero_asset["id"],
            ],
            "detections": [
                {
                    "assetId": detected_asset["id"],
                    "label": "face",
                    "geometry": {
                        "kind": "bbox",
                        "x": 0.1,
                        "y": 0.2,
                        "w": 0.3,
                        "h": 0.4,
                    },
                    "confidence": 0.9,
                    "reviewed": True,
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    dataset_id = body["dataset"]["collectionId"]
    assert body["addedAssets"] == 2
    assert body["addedAnnotations"] == 1
    assert body["totalAssets"] == 2
    assert body["totalAnnotations"] == 1
    assert body["dataset"]["assetCount"] == 2
    assert body["dataset"]["annotationCount"] == 1

    detail = client.get(f"/api/annotation-datasets/{dataset_id}").json()
    by_source = {asset["sourceAssetId"]: asset for asset in detail["assets"]}
    assert set(by_source) == {zero_asset["id"], detected_asset["id"]}
    assert by_source[zero_asset["id"]]["annotationCount"] == 0
    assert by_source[zero_asset["id"]]["annotations"] == []
    assert by_source[detected_asset["id"]]["annotationCount"] == 1

    workspace = client.get("/api/workspace").json()
    source_assets = [
        asset
        for asset in workspace["assets"]
        if asset["collectionId"] == source["id"]
    ]
    assert len(source_assets) == 2
    for asset in assets:
        assert _source_path(tmp_path, asset["id"]).read_bytes() == before[asset["id"]]

    manual = client.post(
        f"/api/annotation-datasets/{dataset_id}/annotations",
        json={
            "assetId": zero_asset["id"],
            "label": "manual_face",
            "geometry": {
                "kind": "bbox",
                "x": 0.2,
                "y": 0.2,
                "w": 0.2,
                "h": 0.2,
            },
            "reviewed": True,
        },
    )
    assert manual.status_code == 200, manual.text
    refreshed = client.get(f"/api/annotation-datasets/{dataset_id}").json()
    refreshed_by_source = {
        asset["sourceAssetId"]: asset for asset in refreshed["assets"]
    }
    assert refreshed_by_source[zero_asset["id"]]["annotationCount"] == 1
    assert refreshed["annotationCount"] == 2


def test_append_zero_annotation_images_dedupes_links_and_is_idempotent(
    client: TestClient,
):
    _, first_assets = _create_collection_with_images(client, "privacy_first_zero", 1)
    _, second_assets = _create_collection_with_images(client, "privacy_second_zero", 2)
    first_asset = first_assets[0]
    new_a, new_b = second_assets

    created = client.post(
        "/api/privacy-detection/save",
        json={
            "name": "privacy_append_zero",
            "assetIds": [first_asset["id"]],
            "detections": [],
        },
    )
    assert created.status_code == 200, created.text
    dataset_id = created.json()["dataset"]["collectionId"]
    assert created.json()["addedAssets"] == 1
    assert created.json()["addedAnnotations"] == 0

    append_payload = {
        "datasetId": dataset_id,
        "assetIds": [
            first_asset["id"],
            new_a["id"],
            new_b["id"],
            new_a["id"],
        ],
        "detections": [],
    }
    appended = client.post("/api/privacy-detection/save", json=append_payload)
    assert appended.status_code == 200, appended.text
    assert appended.json()["addedAssets"] == 2
    assert appended.json()["addedAnnotations"] == 0
    assert appended.json()["totalAssets"] == 3
    assert appended.json()["totalAnnotations"] == 0

    again = client.post("/api/privacy-detection/save", json=append_payload)
    assert again.status_code == 200, again.text
    assert again.json()["addedAssets"] == 0
    assert again.json()["addedAnnotations"] == 0
    assert again.json()["totalAssets"] == 3

    detail = client.get(f"/api/annotation-datasets/{dataset_id}").json()
    assert len(detail["assets"]) == 3
    assert all(asset["annotationCount"] == 0 for asset in detail["assets"])

    annotated = client.post(
        "/api/privacy-detection/save",
        json={
            "datasetId": dataset_id,
            "assetIds": [new_a["id"]],
            "detections": [
                {
                    "assetId": new_a["id"],
                    "label": "face",
                    "geometry": {
                        "kind": "seg",
                        "points": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4]],
                    },
                    "reviewed": True,
                }
            ],
        },
    )
    assert annotated.status_code == 200, annotated.text
    assert annotated.json()["addedAssets"] == 0
    assert annotated.json()["addedAnnotations"] == 1
    assert annotated.json()["totalAssets"] == 3
    assert annotated.json()["totalAnnotations"] == 1


def test_save_validates_every_asset_and_rejects_empty_payload(
    client: TestClient, tmp_path: Path
):
    _, assets = _create_collection_with_images(client, "privacy_invalid_source", 3)
    valid_asset, trashed_asset, missing_file_asset = assets

    empty = client.post(
        "/api/privacy-detection/save",
        json={"name": "privacy_empty_payload", "detections": [], "assetIds": []},
    )
    assert empty.status_code == 400
    assert client.get("/api/annotation-datasets").json() == []

    created = client.post(
        "/api/privacy-detection/save",
        json={
            "name": "privacy_valid_target",
            "assetIds": [valid_asset["id"]],
            "detections": [],
        },
    )
    assert created.status_code == 200, created.text
    dataset_id = created.json()["dataset"]["collectionId"]

    trash = client.post(
        "/api/assets/trash", json={"assetIds": [trashed_asset["id"]]}
    )
    assert trash.status_code == 200, trash.text
    _source_path(tmp_path, missing_file_asset["id"]).unlink()
    video = client.post(
        "/api/assets/generate",
        json={"prompt": "privacy video", "mode": "video"},
    ).json()["assets"][0]

    for asset_ids in (
        ["ast_missing"],
        [trashed_asset["id"]],
        [missing_file_asset["id"]],
        [video["id"]],
    ):
        response = client.post(
            "/api/privacy-detection/save",
            json={"datasetId": dataset_id, "assetIds": asset_ids, "detections": []},
        )
        assert response.status_code == 400, response.text

    detail = client.get(f"/api/annotation-datasets/{dataset_id}").json()
    assert detail["assetCount"] == 1
    assert {asset["sourceAssetId"] for asset in detail["assets"]} == {
        valid_asset["id"]
    }


def test_detection_batch_with_empty_results_saves_zero_annotation_images(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _install_fake_bbox_models(monkeypatch, tmp_path / "privacy_models")
    monkeypatch.setattr(service, "create_backend", lambda: _EmptyBackend())
    source, assets = _create_collection_with_images(client, "privacy_empty_batch", 2)

    job_response = client.post(
        "/api/privacy-detection/jobs",
        json={"collectionIds": [source["id"]]},
    )
    assert job_response.status_code == 200, job_response.text
    job = _wait_job(client, job_response.json()["job"]["id"])
    assert job["status"] == "completed"
    assert len(job["results"]) == 2
    assert all(result["status"] == "empty" for result in job["results"])
    assert all(result["detections"] == [] for result in job["results"])

    asset_ids = [result["source"]["assetId"] for result in job["results"]]
    saved = client.post(
        "/api/privacy-detection/save",
        json={
            "name": "privacy_empty_batch_saved",
            "jobId": job["id"],
            "assetIds": asset_ids,
            "detections": [],
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["addedAssets"] == 2
    assert body["addedAnnotations"] == 0
    assert body["totalAssets"] == 2
    assert body["totalAnnotations"] == 0
    detail = client.get(
        f"/api/annotation-datasets/{body['dataset']['collectionId']}"
    ).json()
    assert {asset["sourceAssetId"] for asset in detail["assets"]} == {
        asset["id"] for asset in assets
    }
    assert all(asset["annotationCount"] == 0 for asset in detail["assets"])
