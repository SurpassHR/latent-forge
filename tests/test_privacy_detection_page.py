"""Privacy-detection page contract, save API, and routing tests."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path
import re
import time
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend import db
from backend.main import app
from backend.services import privacy_detection_service as service


ROOT = Path(__file__).resolve().parents[1]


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


def _install_fake_models(
    monkeypatch: pytest.MonkeyPatch, model_root: Path
) -> None:
    bbox_dir = model_root / "bbox"
    seg_dir = model_root / "seg"
    bbox_dir.mkdir(parents=True, exist_ok=True)
    seg_dir.mkdir(parents=True, exist_ok=True)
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
    (seg_dir / "privacy-seg.pt").write_bytes(b"fake-seg-model")


class FakeBackend:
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
        if loaded.kind == "seg":
            return [
                service.RawDetection(
                    label="vagina",
                    confidence=0.93,
                    bbox=(8.0, 10.0, 40.0, 34.0),
                    mask=[
                        (8.0, 10.0),
                        (40.0, 10.0),
                        (40.0, 34.0),
                        (8.0, 34.0),
                    ],
                )
            ]
        return [
            service.RawDetection(
                label="penis",
                confidence=0.61,
                bbox=(12.0, 6.0, 30.0, 20.0),
            )
        ]


def _wait_job(
    client: TestClient,
    job_id: str,
    timeout: float = 5.0,
) -> dict[str, Any]:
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


def _create_collection_with_images(
    client: TestClient, name: str, count: int = 1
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


def _job_to_save_detections(job: dict[str, Any]) -> list[dict[str, Any]]:
    detections: list[dict[str, Any]] = []
    for result in job["results"]:
        source = result["source"]
        asset_id = source.get("assetId") or source.get("id") or ""
        for detection in result["detections"]:
            geometry = detection["geometry"]
            if geometry["kind"] == "seg":
                normalized = {"kind": "seg", "points": geometry["points"]}
            else:
                normalized = {
                    "kind": "bbox",
                    "x": geometry["x"],
                    "y": geometry["y"],
                    "w": geometry["width"],
                    "h": geometry["height"],
                }
            detections.append(
                {
                    "assetId": asset_id,
                    "label": detection["label"],
                    "geometry": normalized,
                    "confidence": detection["confidence"],
                    "model": detection["model"],
                    "reviewed": True,
                }
            )
    return detections


def test_save_detections_creates_annotation_dataset_and_rejects_conflicts(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _install_fake_models(monkeypatch, tmp_path / "privacy_models")
    monkeypatch.setattr(service, "create_backend", lambda: FakeBackend())
    source, assets = _create_collection_with_images(client, "privacy_source", 2)

    job_response = client.post(
        "/api/privacy-detection/jobs",
        json={"collectionIds": [source["id"]]},
    )
    assert job_response.status_code == 200, job_response.text
    job = _wait_job(client, job_response.json()["job"]["id"])
    assert job["status"] == "completed"
    assert len(job["results"]) == 2
    detections = _job_to_save_detections(job)
    assert len(detections) == 2
    assert all(item["geometry"]["kind"] == "seg" for item in detections)

    saved = client.post(
        "/api/privacy-detection/save",
        json={
            "name": "privacy_review_page",
            "sourceCollectionId": source["id"],
            "jobId": job["id"],
            "model": "fake-seg:privacy-seg.pt",
            "detections": detections,
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    dataset = body["dataset"]
    dataset_id = dataset["collectionId"]
    assert body["target"] == {
        "collectionId": dataset_id,
        "name": "privacy_review_page",
    }
    assert dataset["datasetType"] == "annotation"
    assert dataset["annotationCount"] == 2
    assert dataset["reviewedCount"] == 2
    assert dataset["assetCount"] == 2
    assert dataset["sourceRun"] == job["id"]
    assert body["addedAnnotations"] == 2
    assert body["addedAssets"] == 2
    assert body["totalAnnotations"] == 2

    detail = client.get(f"/api/annotation-datasets/{dataset_id}").json()
    assert detail["datasetType"] == "annotation"
    assert len(detail["annotations"]) == 2
    assert {item["sourceAssetId"] for item in detail["annotations"]} == {
        asset["id"] for asset in assets
    }
    assert all(item["reviewed"] for item in detail["annotations"])
    assert all(item["geometry"]["kind"] == "seg" for item in detail["annotations"])

    workspace = client.get("/api/workspace").json()
    annotation_col = next(
        item for item in workspace["collections"] if item["id"] == dataset_id
    )
    assert annotation_col["datasetType"] == "annotation"
    source_col = next(
        item for item in workspace["collections"] if item["id"] == source["id"]
    )
    assert source_col["datasetType"] == "normal"
    assert len(
        [asset for asset in workspace["assets"] if asset["collectionId"] == source["id"]]
    ) == 2

    conflict = client.post(
        "/api/privacy-detection/save",
        json={"name": "privacy_review_page", "detections": detections},
    )
    assert conflict.status_code == 409
    assert "同名" in conflict.json()["detail"]
    assert "不会覆盖" in conflict.json()["detail"]
    assert len(client.get("/api/annotation-datasets").json()) == 1
    assert client.get(f"/api/annotation-datasets/{dataset_id}").json()[
        "annotationCount"
    ] == 2

    empty = client.post(
        "/api/privacy-detection/save",
        json={"name": "empty_review", "detections": []},
    )
    assert empty.status_code == 400
    invalid = client.post(
        "/api/privacy-detection/save",
        json={
            "name": "invalid_review",
            "detections": [
                {
                    "assetId": assets[0]["id"],
                    "label": "bad",
                    "geometry": {"kind": "bbox", "x": 0.8, "y": 0.8, "w": 0.5, "h": 0.5},
                }
            ],
        },
    )
    assert invalid.status_code == 400


def test_save_detections_appends_to_existing_dataset_and_accepts_job_alias(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _install_fake_models(monkeypatch, tmp_path / "privacy_models")
    monkeypatch.setattr(service, "create_backend", lambda: FakeBackend())
    first_col, first_assets = _create_collection_with_images(client, "privacy_first", 1)
    second_col, second_assets = _create_collection_with_images(
        client, "privacy_second", 1
    )

    first_job = _wait_job(
        client,
        client.post(
            "/api/privacy-detection/jobs",
            json={"collectionIds": [first_col["id"]]},
        ).json()["job"]["id"],
    )
    first_detections = _job_to_save_detections(first_job)
    created = client.post(
        "/api/privacy-detection/save",
        json={"name": "privacy_existing_target", "detections": first_detections},
    ).json()
    dataset_id = created["dataset"]["collectionId"]

    second_job = _wait_job(
        client,
        client.post(
            "/api/privacy-detection/jobs",
            json={"collectionIds": [second_col["id"]]},
        ).json()["job"]["id"],
    )
    second_detections = _job_to_save_detections(second_job)
    # Raw job geometry uses width/height; the save contract normalizes to w/h.
    second_detections.append(
        {
            "assetId": second_assets[0]["id"],
            "label": "bbox_fallback",
            "geometry": {
                "kind": "bbox",
                "x": 0.1,
                "y": 0.2,
                "width": 0.3,
                "height": 0.4,
            },
            "confidence": 0.55,
            "reviewed": False,
        }
    )

    appended = client.post(
        f"/api/privacy-detection/jobs/{second_job['id']}/save",
        json={"datasetId": dataset_id, "detections": second_detections},
    )
    assert appended.status_code == 200, appended.text
    body = appended.json()
    assert body["target"]["collectionId"] == dataset_id
    assert body["addedAssets"] == 1
    assert body["addedAnnotations"] == 2
    assert body["totalAnnotations"] == 3
    detail = client.get(f"/api/annotation-datasets/{dataset_id}").json()
    assert detail["assetCount"] == 2
    assert detail["annotationCount"] == 3
    assert {item["sourceAssetId"] for item in detail["annotations"]} == {
        first_assets[0]["id"],
        second_assets[0]["id"],
    }
    bbox_ann = next(
        item for item in detail["annotations"] if item["label"] == "bbox_fallback"
    )
    assert bbox_ann["geometry"] == {
        "kind": "bbox",
        "x": 0.1,
        "y": 0.2,
        "w": 0.3,
        "h": 0.4,
    }
    assert bbox_ann["reviewed"] is False
    assert bbox_ann["sourceRun"] == second_job["id"]

    # Adding another annotation for an already-referenced source image does not
    # duplicate annotation assets.
    again = client.post(
        "/api/privacy-detection/save",
        json={
            "datasetId": dataset_id,
            "detections": [
                {
                    "assetId": first_assets[0]["id"],
                    "label": "manual_add",
                    "geometry": {
                        "kind": "seg",
                        "points": [[0.1, 0.1], [0.4, 0.1], [0.4, 0.4]],
                    },
                    "confidence": 0.8,
                    "reviewed": True,
                }
            ],
        },
    )
    assert again.status_code == 200, again.text
    assert again.json()["addedAssets"] == 0
    assert again.json()["addedAnnotations"] == 1
    assert again.json()["totalAnnotations"] == 4

    missing = client.post(
        "/api/privacy-detection/save",
        json={
            "datasetId": "col-does-not-exist",
            "detections": first_detections,
        },
    )
    assert missing.status_code == 404


def test_privacy_page_routing_and_sidebar_entry():
    flow_types = (ROOT / "frontend/src/types/flow.ts").read_text(encoding="utf-8")
    sidebar = (ROOT / "frontend/src/components/LeftSidebar.tsx").read_text(
        encoding="utf-8"
    )
    store = (ROOT / "frontend/src/hooks/useFlowStore.ts").read_text(encoding="utf-8")
    app_source = (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    api_client = (ROOT / "frontend/src/services/apiClient.ts").read_text(
        encoding="utf-8"
    )
    styles = (ROOT / "frontend/src/styles/flow.css").read_text(encoding="utf-8")

    assert re.search(r"export type ActiveRoute =[\s\S]*?'privacy'", flow_types)
    # 隐私检测 is a draggable sidebar nav item now ('privacy' is part of the id union).
    assert re.search(r"export type SidebarNavItemId =[\s\S]*?'privacy'", flow_types)
    assert "'privacy'" in re.search(
        r"const DEFAULT_SIDEBAR_ORDER: SidebarNavItemId\[\] = \[([^\]]*)\]",
        store,
    ).group(1)
    assert re.search(
        r"const VALID_ACTIVE_ROUTES = new Set<ActiveRoute>\(\[[\s\S]*?'privacy'",
        store,
    )

    assert "onOpenPrivacy" in sidebar
    assert "privacy-nav-entry" in sidebar
    # The privacy entry renders inside the draggable sidebarOrder map now, so it
    # carries a drag handle; it appears in the source before the map call site
    # because renderSortableBlock is defined above the JSX return.
    privacy_entry_pos = sidebar.find("privacy-nav-entry")
    sortable_pos = sidebar.find("sidebarOrder.map((itemId) => renderSortableBlock(itemId))")
    assert sortable_pos != -1 and privacy_entry_pos != -1
    assert privacy_entry_pos < sortable_pos
    entry_block = sidebar[privacy_entry_pos - 900 : privacy_entry_pos + 600]
    assert "data-sidebar-item-id" in entry_block
    assert "onOpenPrivacy" in entry_block

    assert "PrivacyDetectionPage" in app_source
    assert "store.route === 'privacy'" in app_source
    assert "onOpenPrivacy={() => store.setRoute('privacy')}" in app_source
    assert "onRefreshWorkspace={store.refreshWorkspace}" in app_source
    assert "store.route === 'privacy'" in app_source[
        app_source.find("onDrop={(e) =>") : app_source.find("onDrop={(e) =>") + 500
    ]

    for endpoint in (
        "/api/privacy-detection/jobs",
        "/api/privacy-detection/models",
        "/api/privacy-detection/save",
        "/api/annotation-datasets",
    ):
        assert endpoint in api_client
    assert "privacy_detection.progress" in api_client
    assert "privacy_detection.result" in api_client

    assert ".privacy-page" in styles
    assert ".privacy-nav-entry" in styles
    assert ".sidenav-section-divider" in styles
    assert ".privacy-overlay-shape" in styles
    assert ".privacy-canvas-stage" in styles


def test_privacy_page_overlay_keyboard_and_recovery_contracts():
    # The page was split into PrivacyDetectionPage.tsx + privacy/* subcomponents +
    # privacy hooks; the contracts below are checked against their union.
    page_files = [
        ROOT / "frontend/src/components/PrivacyDetectionPage.tsx",
        *sorted((ROOT / "frontend/src/components/privacy").glob("*.ts*")),
        ROOT / "frontend/src/hooks/usePrivacyDetectionJobs.ts",
        ROOT / "frontend/src/hooks/usePrivacyModels.ts",
        ROOT / "frontend/src/hooks/useSavedAnnotationDatasets.ts",
    ]
    page = "\n".join(
        path.read_text(encoding="utf-8") for path in page_files if path.is_file()
    )
    backend_router = (
        ROOT / "backend/routers/privacy_detection.py"
    ).read_text(encoding="utf-8")

    # Seg polygon priority with bbox fallback, normalized overlay coordinates.
    assert 'viewBox="0 0 1 1"' in page
    assert 'preserveAspectRatio="none"' in page
    assert "privacy-overlay-shape" in page
    assert "polygon" in page and "<rect" in page
    assert "geometry.kind === 'seg'" in page
    assert "bbox 回退" in page
    assert "seg polygon" in page
    assert "loadedUrl === imageUrl" in page

    # Annotation-dataset asset copies are excluded from detection sources.
    assert "annotationCollectionIds" in page
    assert "datasetType === 'annotation'" in page

    # Delete/Backspace support with editable-element protection.
    assert "event.key !== 'Delete' && event.key !== 'Backspace'" in page
    assert "isEditableElement(event.target)" in page
    assert "isEditableElement(document.activeElement)" in page
    assert "TEXTAREA" in page
    assert "INPUT" in page
    assert "isContentEditable" in page
    assert "contenteditable" in page
    assert "deleteDetection(selectedDetectionKey)" in page

    # Recovery, restore, cancellation, partial failure, and no-detection states.
    for marker in (
        "getPrivacyDetectionJob",
        "listPrivacyDetectionJobs",
        "localStorage",
        "cancelPrivacyDetectionJob",
        "privacy_detection.progress",
        "privacy_detection.result",
        "interrupted",
        "canceled",
        "partial",
        "未检测到隐私部位",
        "部分图片失败",
        "服务重启导致任务中断",
        "模型缺失",
        "重试失败项",
        "重新检测",
    ):
        assert marker in page, marker

    # Save target summary, conflict message, no overwrite, saved annotation restore.
    for marker in (
        "savePrivacyDetectionAnnotations",
        "将保存标注",
        "目标数据集",
        "不会覆盖",
        "getAnnotationDataset",
        "已保存标注",
        "onRefreshWorkspace",
        "onOpenCollection",
        "标注数据集不参与训练",
    ):
        assert marker in page, marker

    # No sensitive image/result logging in the page.
    assert "console.log" not in page
    assert "console.debug" not in page
    assert "console.info" not in page
    assert "telemetry" not in page.lower()

    # Save API contract endpoints exist.
    assert '@router.post("/save")' in backend_router
    assert '@router.post("/jobs/{job_id}/save")' in backend_router
