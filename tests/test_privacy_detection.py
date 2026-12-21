"""Tests for the privacy-region detection backend (no real weights or network)."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import threading
import time
from typing import Any

from fastapi.testclient import TestClient
import numpy as np
from PIL import Image
import pytest

from backend import db
from backend.main import app
from backend.services import privacy_detection_service as service


def _png_bytes(width: int = 100, height: int = 50, color=(20, 40, 80)) -> bytes:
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


def _install_bbox_models(
    monkeypatch: pytest.MonkeyPatch, model_root: Path
) -> tuple[dict[str, Any], ...]:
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
    specs_tuple = tuple(specs)
    monkeypatch.setattr(service, "BBOX_MODEL_SPECS", specs_tuple)
    return specs_tuple


def _install_seg_model(model_root: Path, content: bytes = b"fake-seg-model") -> Path:
    seg_dir = model_root / "seg"
    seg_dir.mkdir(parents=True, exist_ok=True)
    path = seg_dir / "privacy-seg.pt"
    path.write_bytes(content)
    return path


class FakeBackend:
    def __init__(
        self,
        *,
        seg_detections: Any = None,
        bbox_detections: Any = None,
        seg_unsupported: bool = False,
        fail_load_names: set[str] | None = None,
        on_predict: Any = None,
    ) -> None:
        self.seg_detections = seg_detections
        self.bbox_detections = bbox_detections
        self.seg_unsupported = seg_unsupported
        self.fail_load_names = fail_load_names or set()
        self.on_predict = on_predict
        self.calls: list[tuple[str, str]] = []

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
        if path.name in self.fail_load_names:
            raise service.PrivacyModelUnavailableError(f"加载失败：{path.name}")
        if kind == "seg" and self.seg_unsupported:
            raise service.UnsupportedPrivacyModelError(
                f"模型 {path.name} 不支持实例分割"
            )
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
        self.calls.append((loaded.kind, loaded.path.name))
        if self.on_predict is not None:
            self.on_predict(loaded, image)
        spec = (
            self.seg_detections if loaded.kind == "seg" else self.bbox_detections
        )
        if callable(spec):
            return list(spec(loaded, image))
        if isinstance(spec, dict):
            return list(spec.get(loaded.path.name, []))
        return list(spec or [])


def _wait_job(
    client: TestClient,
    job_id: str,
    statuses: tuple[str, ...] = (
        "completed",
        "partial",
        "failed",
        "canceled",
        "interrupted",
    ),
    timeout: float = 5.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        response = client.get(f"/api/privacy-detection/jobs/{job_id}")
        assert response.status_code == 200
        last = response.json()["job"]
        if last["status"] in statuses:
            return last
        time.sleep(0.02)
    raise AssertionError(f"job did not reach {statuses}: {last}")


def test_mask_to_polygon_and_mask_extraction():
    mask = np.zeros((20, 20), dtype=bool)
    mask[4:14, 5:15] = True
    polygon = service.mask_to_polygon(mask)
    assert len(polygon) == 4
    assert sorted({point[0] for point in polygon}) == [5.0, 15.0]
    assert sorted({point[1] for point in polygon}) == [4.0, 14.0]
    assert service.mask_to_polygon(np.zeros((10, 10), dtype=bool)) == []

    class FakeBoxes:
        xyxy = np.array([[10.0, 10.0, 40.0, 30.0]])
        conf = np.array([0.91])
        cls = np.array([0.0])

        def __len__(self) -> int:
            return 1

    class FakeMasks:
        xy = [
            np.array(
                [[10.0, 10.0], [40.0, 10.0], [40.0, 30.0], [10.0, 30.0]]
            )
        ]

    class FakeResult:
        boxes = FakeBoxes()
        masks = FakeMasks()
        names = {0: "vagina"}

    class FakeYOLO:
        def predict(self, **kwargs):
            return [FakeResult()]

    loaded = service.LoadedModel(
        kind="seg",
        path=Path("privacy-seg.pt"),
        version="fake-seg",
        device="cpu",
        raw=FakeYOLO(),
    )
    detections = service.UltralyticsBackend().predict(
        loaded, Image.new("RGB", (100, 50)), confidence=0.25
    )
    assert len(detections) == 1
    assert detections[0].label == "vagina"
    assert detections[0].confidence == pytest.approx(0.91)
    assert len(detections[0].mask or []) == 4

    class MaskData:
        data = np.zeros((1, 10, 20), dtype=np.float32)

    MaskData.data[0, 2:8, 4:16] = 1.0
    polygons = service._extract_mask_polygons(MaskData(), (100, 50))
    assert polygons is not None and polygons[0] is not None
    assert min(point[0] for point in polygons[0]) == pytest.approx(20.0)
    assert max(point[0] for point in polygons[0]) == pytest.approx(80.0)


def test_seg_model_preferred_over_bbox(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    _install_bbox_models(monkeypatch, model_root)
    _install_seg_model(model_root)
    image_path = tmp_path / "seg.png"
    image_path.write_bytes(_png_bytes(100, 50))

    fake = FakeBackend(
        seg_detections=[
            service.RawDetection(
                label="vagina",
                confidence=0.92,
                bbox=(10.0, 10.0, 40.0, 30.0),
                mask=[(10.0, 10.0), (40.0, 10.0), (40.0, 30.0), (10.0, 30.0)],
            )
        ],
        bbox_detections=[
            service.RawDetection(
                label="penis", confidence=0.5, bbox=(0.0, 0.0, 10.0, 10.0)
            )
        ],
    )
    monkeypatch.setattr(service, "create_backend", lambda: fake)

    response = client.post(
        "/api/privacy-detection/jobs",
        json={"files": [str(image_path)], "confidence": 0.3},
    )
    assert response.status_code == 200
    job_id = response.json()["job"]["id"]
    job = _wait_job(client, job_id)

    assert job["status"] == "completed"
    assert job["completed"] == 1
    assert job["processed"] == 1
    assert job["progress"] == 1.0
    assert job["percent"] == 100
    assert job["model"]["seg"]["supported"] is True
    assert len(job["model"]["bbox"]) == 2
    result = job["results"][0]
    assert result["status"] == "ok"
    assert result["engine"] == "seg"
    detection = result["detections"][0]
    assert detection["label"] == "vagina"
    assert detection["kind"] == "seg"
    assert detection["geometry"]["kind"] == "seg"
    assert detection["geometry"]["points"] == [
        [0.1, 0.2],
        [0.4, 0.2],
        [0.4, 0.6],
        [0.1, 0.6],
    ]
    assert detection["bbox"] == {
        "x": 0.1,
        "y": 0.2,
        "width": 0.3,
        "height": 0.4,
    }
    assert detection["model"] == "fake-seg:privacy-seg.pt"
    assert fake.calls == [("seg", "privacy-seg.pt")]


def test_bbox_fallback_when_seg_model_unsupported(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    _install_bbox_models(monkeypatch, model_root)
    _install_seg_model(model_root)
    image_path = tmp_path / "fallback.png"
    image_path.write_bytes(_png_bytes(100, 50))

    fake = FakeBackend(
        seg_unsupported=True,
        bbox_detections=[
            service.RawDetection(
                label="vagina", confidence=0.8, bbox=(0.0, 0.0, 50.0, 25.0)
            )
        ],
    )
    monkeypatch.setattr(service, "create_backend", lambda: fake)

    response = client.post(
        "/api/privacy-detection/jobs", json={"files": [str(image_path)]}
    )
    assert response.status_code == 200
    job = _wait_job(client, response.json()["job"]["id"])
    assert job["status"] == "completed"
    assert job["model"]["seg"]["supported"] is False
    assert any("不支持实例分割" in item for item in job["model"]["warnings"])
    result = job["results"][0]
    assert result["engine"] == "bbox"
    assert result["fallbackReason"]
    detection = result["detections"][0]
    assert detection["kind"] == "bbox"
    assert detection["geometry"] == {
        "kind": "bbox",
        "x": 0.0,
        "y": 0.0,
        "width": 0.5,
        "height": 0.5,
    }
    assert detection["model"].startswith("fake-bbox:")
    assert fake.calls[0][0] == "bbox"
    assert {name for kind, name in fake.calls if kind == "bbox"} == {
        "vagina-v2.6.pt",
        "penis.pt",
    }


def test_bbox_fallback_when_seg_returns_no_polygon(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    _install_bbox_models(monkeypatch, model_root)
    _install_seg_model(model_root)
    image_path = tmp_path / "empty-seg.png"
    image_path.write_bytes(_png_bytes(100, 50))

    fake = FakeBackend(
        seg_detections=[],
        bbox_detections=[
            service.RawDetection(
                label="penis", confidence=0.77, bbox=(10.0, 5.0, 60.0, 30.0)
            )
        ],
    )
    monkeypatch.setattr(service, "create_backend", lambda: fake)

    response = client.post(
        "/api/privacy-detection/jobs", json={"files": [str(image_path)]}
    )
    assert response.status_code == 200
    job = _wait_job(client, response.json()["job"]["id"])
    assert job["status"] == "completed"
    result = job["results"][0]
    assert result["engine"] == "bbox"
    assert "polygon" in result["fallbackReason"]
    assert result["detections"][0]["kind"] == "bbox"
    assert fake.calls[0] == ("seg", "privacy-seg.pt")
    assert ("bbox", "penis.pt") in fake.calls


def test_missing_models_returns_readable_error_without_crashing(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    image_path = tmp_path / "missing-models.png"
    image_path.write_bytes(_png_bytes())

    response = client.post(
        "/api/privacy-detection/jobs", json={"files": [str(image_path)]}
    )
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert "隐私检测模型缺失" in detail
    assert "models/download" in detail
    assert str(tmp_path / "privacy_models") in detail

    status = client.get("/api/privacy-detection/models")
    assert status.status_code == 200
    body = status.json()
    assert body["seg"]["available"] is False
    assert [item["available"] for item in body["bbox"]] == [False, False]
    assert {item["revision"] for item in body["bbox"]} == {service.BBOX_REVISION}
    assert "ultralytics" in body["dependencies"]
    assert client.get("/api/health").status_code == 200


def test_empty_result_corrupt_image_and_missing_file_do_not_block_batch(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    _install_bbox_models(monkeypatch, model_root)
    empty_path = tmp_path / "empty.png"
    empty_path.write_bytes(_png_bytes(60, 40))
    corrupt_path = tmp_path / "corrupt.jpg"
    corrupt_path.write_bytes(b"not-a-real-image")
    detected_path = tmp_path / "detected.png"
    detected_path.write_bytes(_png_bytes(100, 50))
    missing_path = tmp_path / "does-not-exist.png"

    def bbox_detections(loaded, image):
        if loaded.path.name == "vagina-v2.6.pt" and image.size == (100, 50):
            return [
                service.RawDetection(
                    label="vagina",
                    confidence=0.88,
                    bbox=(10.0, 10.0, 40.0, 30.0),
                )
            ]
        return []

    fake = FakeBackend(bbox_detections=bbox_detections)
    monkeypatch.setattr(service, "create_backend", lambda: fake)

    response = client.post(
        "/api/privacy-detection/jobs",
        json={
            "files": [
                str(empty_path),
                str(corrupt_path),
                str(detected_path),
                str(missing_path),
            ]
        },
    )
    assert response.status_code == 200
    job = _wait_job(client, response.json()["job"]["id"])
    assert job["status"] == "partial"
    assert job["total"] == 4
    assert job["processed"] == 4
    assert job["completed"] == 2
    assert job["failed"] == 2
    assert job["progress"] == 1.0
    assert job["percent"] == 100

    by_path = {
        result["source"]["path"]: result for result in job["results"]
    }
    assert by_path[str(empty_path)]["status"] == "empty"
    assert by_path[str(empty_path)]["detections"] == []
    assert by_path[str(empty_path)]["error"] is None
    assert by_path[str(corrupt_path)]["status"] == "error"
    assert "无法解码" in by_path[str(corrupt_path)]["error"]
    assert by_path[str(detected_path)]["status"] == "ok"
    assert len(by_path[str(detected_path)]["detections"]) == 1
    assert by_path[str(missing_path)]["status"] == "error"
    assert "文件不存在" in by_path[str(missing_path)]["error"]


def test_sources_assets_collections_and_files_are_resolved_and_deduped(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    _install_bbox_models(monkeypatch, model_root)

    collection = client.post(
        "/api/collections", json={"name": "privacy-batch"}
    ).json()
    collection_id = collection["id"]
    upload = client.post(
        "/api/assets/upload",
        files=[
            ("files", ("a.png", _png_bytes(64, 64), "image/png")),
            ("files", ("b.png", _png_bytes(64, 64, (90, 20, 20)), "image/png")),
        ],
        data={"collectionId": collection_id},
    )
    assert upload.status_code == 200
    assets = upload.json()["assets"]
    asset_ids = [asset["id"] for asset in assets]

    standalone = tmp_path / "standalone.png"
    standalone.write_bytes(_png_bytes(80, 60))

    fake = FakeBackend(bbox_detections=[])
    monkeypatch.setattr(service, "create_backend", lambda: fake)
    response = client.post(
        "/api/privacy-detection/jobs",
        json={
            "assetIds": [asset_ids[0], asset_ids[0]],
            "collectionIds": [collection_id],
            "files": [str(standalone)],
        },
    )
    assert response.status_code == 200
    job_id = response.json()["job"]["id"]
    job = _wait_job(client, job_id)
    assert job["status"] == "completed"
    assert job["total"] == 3
    kinds = [result["source"]["kind"] for result in job["results"]]
    assert kinds.count("asset") == 1
    assert kinds.count("collection") == 1
    assert kinds.count("file") == 1

    missing_collection = client.post(
        "/api/privacy-detection/jobs",
        json={"collectionIds": ["col-does-not-exist"]},
    )
    assert missing_collection.status_code == 400


def test_cancel_job_and_progress_events(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    _install_bbox_models(monkeypatch, model_root)
    paths = []
    for index in range(3):
        path = tmp_path / f"cancel-{index}.png"
        path.write_bytes(_png_bytes(100, 50))
        paths.append(path)

    events: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        service.event_bus,
        "publish",
        lambda event_type, payload=None: events.append((event_type, payload or {})),
    )

    second_started = threading.Event()
    release = threading.Event()
    call_count = {"value": 0}

    def on_predict(loaded, image):
        if loaded.kind != "bbox":
            return
        call_count["value"] += 1
        if call_count["value"] == 3:
            second_started.set()
            release.wait(timeout=5.0)

    fake = FakeBackend(bbox_detections=[], on_predict=on_predict)
    monkeypatch.setattr(service, "create_backend", lambda: fake)

    response = client.post(
        "/api/privacy-detection/jobs",
        json={"files": [str(path) for path in paths]},
    )
    assert response.status_code == 200
    job_id = response.json()["job"]["id"]
    assert second_started.wait(timeout=3.0)

    running = client.get(f"/api/privacy-detection/jobs/{job_id}").json()["job"]
    assert running["status"] == "running"
    assert running["processed"] == 1
    assert running["progress"] == pytest.approx(0.3333, abs=0.001)
    assert running["current"]["index"] == 1

    cancel_response = client.post(
        f"/api/privacy-detection/jobs/{job_id}/cancel"
    )
    assert cancel_response.status_code == 200
    assert cancel_response.json()["job"]["status"] == "canceling"
    release.set()

    final = _wait_job(client, job_id, statuses=("canceled",))
    assert final["status"] == "canceled"
    assert final["processed"] == 1
    assert final["progress"] < 1.0
    assert final["error"]
    assert final["finishedAt"] is not None

    progress_events = [
        payload["job"]
        for event_type, payload in events
        if event_type == "privacy_detection.progress"
    ]
    assert any(item["status"] == "queued" for item in progress_events)
    assert any(item["processed"] == 1 for item in progress_events)
    assert any(item["status"] == "canceled" for item in progress_events)

    assert client.post(
        "/api/privacy-detection/jobs/pd_unknown/cancel"
    ).status_code == 404


def test_job_state_marked_interrupted_after_restart(
    client: TestClient, tmp_path: Path
):
    jobs_dir = tmp_path / "workspace_data" / "ws-default" / "privacy_detection" / "jobs"
    jobs_dir.mkdir(parents=True, exist_ok=True)
    job_path = jobs_dir / "pd_restart0001.json"
    job_path.write_text(
        json.dumps(
            {
                "schema": service.JOB_SCHEMA,
                "id": "pd_restart0001",
                "status": "running",
                "stage": "detecting",
                "total": 2,
                "processed": 1,
                "completed": 1,
                "failed": 0,
                "progress": 0.5,
                "percent": 50,
                "items": [],
                "results": [
                    {
                        "index": 0,
                        "source": {"kind": "file", "path": "a.png"},
                        "status": "empty",
                        "detections": [],
                        "error": None,
                    }
                ],
                "createdAt": 1,
                "updatedAt": 1,
                "finishedAt": None,
            }
        ),
        encoding="utf-8",
    )

    service.sync_jobs_on_startup()
    job = client.get("/api/privacy-detection/jobs/pd_restart0001").json()["job"]
    assert job["status"] == "interrupted"
    assert "服务重启" in job["error"]
    assert job["processed"] == 1
    assert job["finishedAt"] is not None

    listed = client.get("/api/privacy-detection/jobs").json()["jobs"]
    assert any(item["id"] == "pd_restart0001" for item in listed)
    assert "results" not in listed[0]


class _FakeResponse:
    def __init__(self, chunks: list[bytes], status_code: int = 200) -> None:
        self._chunks = chunks
        self.status_code = status_code
        self.closed = False

    def iter_content(self, chunk_size: int = 1024):
        for chunk in self._chunks:
            yield chunk

    def close(self) -> None:
        self.closed = True


def test_download_bbox_models_atomic_verify_idempotent_and_recover(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    contents = {
        "vagina-v2.6.pt": b"pinned-vagina-weights",
        "penis.pt": b"pinned-penis-weights",
    }
    specs = []
    for name, filename in (("vagina", "vagina-v2.6.pt"), ("penis", "penis.pt")):
        content = contents[filename]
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

    requested_urls: list[str] = []

    def fake_get(url, **kwargs):
        requested_urls.append(url)
        filename = url.rsplit("/", 1)[-1]
        data = contents[filename]
        return _FakeResponse([data[:5], data[5:]])

    monkeypatch.setattr(service, "_http_get", fake_get)

    first = client.post("/api/privacy-detection/models/download")
    assert first.status_code == 200
    body = first.json()
    assert body["ok"] is True
    assert {item["downloaded"] for item in body["models"]} == {True}
    assert len(requested_urls) == 2
    for url in requested_urls:
        assert service.BBOX_REVISION in url
        assert "/resolve/" in url
    bbox_dir = model_root / "bbox"
    for filename, content in contents.items():
        assert (bbox_dir / filename).read_bytes() == content
    assert list(bbox_dir.glob("*.part")) == []
    assert list(bbox_dir.glob(".*.part")) == []

    second = client.post("/api/privacy-detection/models/download")
    assert second.status_code == 200
    assert {item["downloaded"] for item in second.json()["models"]} == {False}
    assert len(requested_urls) == 2

    # Corrupt cache entry is repaired by a verified re-download.
    (bbox_dir / "penis.pt").write_bytes(b"corrupt")
    third = client.post("/api/privacy-detection/models/download")
    assert third.status_code == 200
    downloaded = {
        item["name"]: item["downloaded"] for item in third.json()["models"]
    }
    assert downloaded == {"vagina": False, "penis": True}
    assert (bbox_dir / "penis.pt").read_bytes() == contents["penis.pt"]
    assert len(requested_urls) == 3

    status = client.get("/api/privacy-detection/models").json()
    assert [item["available"] for item in status["bbox"]] == [True, True]

    # Failed verification leaves no .part and no half-written target.
    (bbox_dir / "vagina-v2.6.pt").unlink()

    def bad_get(url, **kwargs):
        return _FakeResponse([b"wrong-bytes"])

    monkeypatch.setattr(service, "_http_get", bad_get)
    failed = client.post("/api/privacy-detection/models/download")
    assert failed.status_code == 503
    assert "SHA-256" in failed.json()["detail"] or "大小不匹配" in failed.json()["detail"]
    assert not (bbox_dir / "vagina-v2.6.pt").exists()
    assert list(bbox_dir.glob("*.part")) == []
    assert list(bbox_dir.glob(".*.part")) == []

    monkeypatch.setattr(service, "_http_get", fake_get)
    recovered = client.post("/api/privacy-detection/models/download")
    assert recovered.status_code == 200
    assert (bbox_dir / "vagina-v2.6.pt").read_bytes() == contents["vagina-v2.6.pt"]
