"""Tests for managed privacy-detection models (local mock HTTP, no network)."""

from __future__ import annotations

from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import threading
import time
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image
import pytest
import requests

from backend import db
from backend.main import app
from backend.services import privacy_detection_service as service


def _png_bytes(width: int = 100, height: int = 50) -> bytes:
    image = Image.new("RGB", (width, height), (20, 40, 80))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _url(name: str) -> str:
    return f"http://127.0.0.1:9/{name}"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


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


class FakeResponse:
    def __init__(
        self,
        chunks: list[bytes],
        *,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        on_chunk: Any = None,
    ) -> None:
        self._chunks = chunks
        self.status_code = status_code
        self.headers = headers or {}
        self._on_chunk = on_chunk
        self.closed = False

    def iter_content(self, chunk_size: int = 1024):
        for chunk in self._chunks:
            if self._on_chunk is not None:
                self._on_chunk()
            yield chunk

    def close(self) -> None:
        self.closed = True


def _install_http(
    monkeypatch: pytest.MonkeyPatch,
    payloads: dict[str, bytes],
    *,
    requested: list[str] | None = None,
    on_chunk: Any = None,
    headers: dict[str, str] | None = None,
) -> None:
    def fake_get(url: str, **kwargs: Any) -> FakeResponse:
        if requested is not None:
            requested.append(url)
        if url not in payloads:
            raise AssertionError(f"unexpected mock URL: {url}")
        data = payloads[url]
        if len(data) <= 2:
            chunks = [data]
        else:
            middle = len(data) // 2
            chunks = [data[:middle], data[middle:]]
        return FakeResponse(chunks, headers=headers, on_chunk=on_chunk)

    monkeypatch.setattr(service, "_http_get", fake_get)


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
                "sha256": _sha256(content),
                "size": len(content),
            }
        )
    specs_tuple = tuple(specs)
    monkeypatch.setattr(service, "BBOX_MODEL_SPECS", specs_tuple)
    return specs_tuple


def _download(
    client: TestClient,
    *,
    name: str,
    url: str,
    kind: str,
    sha256: str | None = None,
    replace: bool = False,
):
    body: dict[str, Any] = {
        "name": name,
        "url": url,
        "kind": kind,
        "replace": replace,
    }
    if sha256 is not None:
        body["sha256"] = sha256
    return client.post("/api/privacy-detection/models/download", json=body)


class FakeBackend:
    def __init__(
        self,
        *,
        seg_detections: Any = None,
        bbox_detections: Any = None,
        on_predict: Any = None,
    ) -> None:
        self.seg_detections = seg_detections
        self.bbox_detections = bbox_detections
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
            self.seg_detections
            if loaded.kind == "seg"
            else self.bbox_detections
        )
        if callable(spec):
            return list(spec(loaded, image))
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


def test_models_list_includes_builtin_presets_and_legacy_summaries(
    client: TestClient, tmp_path: Path
):
    response = client.get("/api/privacy-detection/models")
    assert response.status_code == 200
    body = response.json()
    models = {item["id"]: item for item in body["models"]}
    assert {"bbox_vagina", "bbox_penis"} <= set(models)
    for model_id in ("bbox_vagina", "bbox_penis"):
        entry = models[model_id]
        assert entry["kind"] == "bbox"
        assert entry["builtin"] is True
        assert entry["exists"] is False
        assert entry["verified"] is False
        assert entry["active"] is False
        assert entry["error"]
    assert body["seg"]["available"] is False
    assert [item["available"] for item in body["bbox"]] == [False, False]
    assert {item["revision"] for item in body["bbox"]} == {service.BBOX_REVISION}
    assert body["bbox"][0]["repoId"] == service.BBOX_REPO_ID
    assert body["registryPath"].endswith("models.json")
    registry_path = tmp_path / "privacy_models" / "models.json"
    assert registry_path.is_file()
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    assert registry["schema"] == service.REGISTRY_SCHEMA
    assert {item["id"] for item in registry["models"]} == {
        "bbox_vagina",
        "bbox_penis",
    }


def test_download_from_url_records_manifest_and_serves_status(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    content = b"managed-seg-weights"
    url = _url("my-seg.pt")
    _install_http(monkeypatch, {url: content})

    response = _download(
        client,
        name="My-Seg",
        url=url,
        kind="seg",
        sha256=_sha256(content),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["downloaded"] is True
    model = body["model"]
    assert model["id"] == "seg_my-seg"
    assert model["name"] == "My-Seg"
    assert model["kind"] == "seg"
    assert model["filename"] == "my-seg.pt"
    assert model["verified"] is True
    assert model["available"] is True
    assert model["active"] is False
    assert model["size"] == len(content)
    assert model["sha256"] == _sha256(content)
    assert model["sourceUrl"] == url

    target = model_root / "seg" / "my-seg.pt"
    assert target.read_bytes() == content
    assert not list(target.parent.glob("*.part"))
    assert not list(target.parent.glob(".*.part"))

    registry_path = model_root / "models.json"
    assert registry_path.is_file()
    assert (registry_path.stat().st_mode & 0o777) == 0o600
    assert (target.stat().st_mode & 0o777) == 0o600
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    assert registry["schema"] == service.REGISTRY_SCHEMA
    stored = next(item for item in registry["models"] if item["id"] == "seg_my-seg")
    for key in (
        "id",
        "name",
        "kind",
        "filename",
        "sourceUrl",
        "sha256",
        "size",
        "downloadedAt",
        "verified",
        "active",
    ):
        assert key in stored
    downloaded_at = datetime.fromisoformat(stored["downloadedAt"])
    assert downloaded_at.tzinfo is not None

    status = client.get("/api/privacy-detection/models").json()
    listed = {item["id"]: item for item in status["models"]}
    seg = listed["seg_my-seg"]
    assert seg["exists"] is True
    assert seg["verified"] is True
    assert seg["size"] == len(content)
    assert seg["kind"] == "seg"
    assert seg["active"] is False
    assert seg["effective"] is True
    assert seg["error"] == ""
    assert status["seg"]["available"] is True
    assert status["seg"]["effectiveModelId"] == "seg_my-seg"

    bbox_content = b"managed-bbox-weights"
    bbox_url = _url("custom-bbox.pt")
    _install_http(monkeypatch, {bbox_url: bbox_content})
    bbox_response = _download(
        client, name="custom-bbox", url=bbox_url, kind="bbox"
    )
    assert bbox_response.status_code == 200
    assert (model_root / "bbox" / "custom-bbox.pt").read_bytes() == bbox_content


def test_url_download_streams_to_part_and_cleans_up_on_failures(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    content = b"streamed-model-bytes"
    url = _url("streamed.pt")
    target = model_root / "seg" / "streamed.pt"
    seen_part = {"value": False}

    def on_chunk() -> None:
        assert not target.exists()
        if list(target.parent.glob(".streamed.pt.*.part")):
            seen_part["value"] = True

    _install_http(monkeypatch, {url: content}, on_chunk=on_chunk)
    response = _download(
        client,
        name="streamed",
        url=url,
        kind="seg",
        sha256=_sha256(content),
    )
    assert response.status_code == 200
    assert seen_part["value"] is True
    assert target.read_bytes() == content
    assert not list(target.parent.glob(".*.part"))

    bad_sha_url = _url("bad-sha.pt")
    _install_http(monkeypatch, {bad_sha_url: b"wrong-content"})
    failed_sha = _download(
        client,
        name="bad-sha",
        url=bad_sha_url,
        kind="seg",
        sha256="0" * 64,
    )
    assert failed_sha.status_code == 422
    assert "SHA-256" in failed_sha.json()["detail"]
    assert not (model_root / "seg" / "bad-sha.pt").exists()
    assert not list((model_root / "seg").glob(".*.part"))
    assert "seg_bad-sha" not in {
        item["id"]
        for item in client.get("/api/privacy-detection/models").json()["models"]
    }

    monkeypatch.setattr(service, "MAX_MODEL_DOWNLOAD_BYTES", 8)
    size_url = _url("too-large.pt")
    _install_http(monkeypatch, {size_url: b"0123456789abcdef"})
    failed_size = _download(client, name="too-large", url=size_url, kind="seg")
    assert failed_size.status_code == 422
    assert "大小" in failed_size.json()["detail"] or "过大" in failed_size.json()["detail"]
    assert not (model_root / "seg" / "too-large.pt").exists()
    assert not list((model_root / "seg").glob(".*.part"))

    declared_url = _url("declared-large.pt")
    _install_http(
        monkeypatch,
        {declared_url: b"x"},
        headers={"Content-Length": "100"},
    )
    failed_declared = _download(
        client, name="declared-large", url=declared_url, kind="seg"
    )
    assert failed_declared.status_code == 422
    assert "过大" in failed_declared.json()["detail"]

    monkeypatch.setattr(service, "MAX_MODEL_DOWNLOAD_BYTES", 1024)
    monkeypatch.setattr(service, "MODEL_DOWNLOAD_MAX_SECONDS", 0.0)
    timeout_url = _url("timeout.pt")

    def slow_chunk() -> None:
        time.sleep(0.01)

    _install_http(monkeypatch, {timeout_url: b"slow-content"}, on_chunk=slow_chunk)
    failed_timeout = _download(
        client, name="timeout-model", url=timeout_url, kind="seg"
    )
    assert failed_timeout.status_code == 503
    assert "超时" in failed_timeout.json()["detail"]
    assert not (model_root / "seg" / "timeout-model.pt").exists()
    assert not list((model_root / "seg").glob(".*.part"))


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "ftp://example.com/model.pt",
        "data:text/plain,abc",
        "http://127.0.0.1:9/../secret.pt",
        "http://127.0.0.1:9/%2e%2e/secret.pt",
        "http://127.0.0.1:9/a/%2E%2E/secret.pt",
        "http://127.0.0.1:9/%252e%252e/secret.pt",
        "http://127.0.0.1:9/a\\b.pt",
        "http:///no-host.pt",
    ],
)
def test_download_rejects_unsafe_urls(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, bad_url: str
):
    def fail_get(*args: Any, **kwargs: Any):
        raise AssertionError("unsafe URL must not trigger HTTP")

    monkeypatch.setattr(service, "_http_get", fail_get)
    response = _download(client, name="safe-name", url=bad_url, kind="seg")
    assert response.status_code == 400


@pytest.mark.parametrize(
    "bad_name",
    ["", "   ", "../evil", "a/b", "a\\b", "..", ".hidden", "bad name", "x" * 65],
)
def test_download_rejects_unsafe_names(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, bad_name: str
):
    def fail_get(*args: Any, **kwargs: Any):
        raise AssertionError("invalid name must not trigger HTTP")

    monkeypatch.setattr(service, "_http_get", fail_get)
    response = _download(
        client, name=bad_name, url=_url("model.pt"), kind="seg"
    )
    assert response.status_code == 400


def test_download_rejects_invalid_kind_sha_and_partial_payload(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    def fail_get(*args: Any, **kwargs: Any):
        raise AssertionError("invalid request must not trigger HTTP")

    monkeypatch.setattr(service, "_http_get", fail_get)
    assert _download(
        client, name="m", url=_url("m.pt"), kind="onnx"
    ).status_code == 400
    assert _download(
        client,
        name="m",
        url=_url("m.pt"),
        kind="seg",
        sha256="not-a-sha",
    ).status_code == 400
    partial = client.post(
        "/api/privacy-detection/models/download",
        json={"name": "m", "kind": "seg"},
    )
    assert partial.status_code == 400


def test_download_does_not_overwrite_existing_model_unless_replace(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    first = b"first-model-version"
    second = b"second-model-version"
    first_url = _url("first.pt")
    second_url = _url("second.pt")
    _install_http(monkeypatch, {first_url: first, second_url: second})

    initial = _download(
        client, name="dup-model", url=first_url, kind="seg"
    )
    assert initial.status_code == 200
    target = model_root / "seg" / "dup-model.pt"
    assert target.read_bytes() == first

    idempotent = _download(
        client, name="dup-model", url=first_url, kind="seg"
    )
    assert idempotent.status_code == 200
    assert idempotent.json()["downloaded"] is False
    assert target.read_bytes() == first

    duplicate = _download(
        client, name="dup-model", url=second_url, kind="seg"
    )
    assert duplicate.status_code == 409
    assert target.read_bytes() == first
    status = client.get("/api/privacy-detection/models").json()
    stored = next(
        item for item in status["models"] if item["id"] == "seg_dup-model"
    )
    assert stored["sha256"] == _sha256(first)

    replaced = _download(
        client,
        name="dup-model",
        url=second_url,
        kind="seg",
        replace=True,
    )
    assert replaced.status_code == 200
    assert target.read_bytes() == second
    status = client.get("/api/privacy-detection/models").json()
    stored = next(
        item for item in status["models"] if item["id"] == "seg_dup-model"
    )
    assert stored["sha256"] == _sha256(second)
    assert stored["size"] == len(second)

    third = b"third-model-version"
    third_url = _url("third.pt")
    _install_http(monkeypatch, {third_url: third})
    overwritten = client.post(
        "/api/privacy-detection/models/download",
        json={
            "name": "dup-model",
            "url": third_url,
            "kind": "seg",
            "overwrite": True,
        },
    )
    assert overwritten.status_code == 200
    assert target.read_bytes() == third

    orphan = model_root / "seg" / "orphan.pt"
    orphan.write_bytes(b"orphan-bytes")
    orphan_response = _download(
        client, name="orphan", url=first_url, kind="seg"
    )
    assert orphan_response.status_code == 409
    assert orphan.read_bytes() == b"orphan-bytes"


def test_delete_model_file_and_registry_entry_is_idempotent(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    content = b"deletable-seg"
    url = _url("deletable.pt")
    _install_http(monkeypatch, {url: content})
    downloaded = _download(client, name="deletable", url=url, kind="seg")
    assert downloaded.status_code == 200
    model_id = downloaded.json()["model"]["id"]
    target = model_root / "seg" / "deletable.pt"
    assert target.is_file()

    deleted = client.delete(f"/api/privacy-detection/models/{model_id}")
    assert deleted.status_code == 200
    body = deleted.json()
    assert body["ok"] is True
    assert body["deleted"] is True
    assert not target.exists()
    status = client.get("/api/privacy-detection/models").json()
    assert model_id not in {item["id"] for item in status["models"]}

    repeated = client.delete(f"/api/privacy-detection/models/{model_id}")
    assert repeated.status_code == 200
    assert repeated.json()["deleted"] is False

    unknown = client.delete("/api/privacy-detection/models/seg_unknown")
    assert unknown.status_code == 404
    invalid = client.delete("/api/privacy-detection/models/..")
    # With a built frontend, StaticFiles rejects unmatched DELETE paths with 405.
    assert invalid.status_code in (400, 404, 405)


def test_builtin_model_delete_keeps_preset_and_can_be_redownloaded(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    specs = _install_bbox_models(monkeypatch, model_root)
    payloads = {}
    for spec in specs:
        payloads[
            f"https://huggingface.co/{spec['repo_id']}/resolve/"
            f"{spec['revision']}/{spec['repo_path']}"
        ] = (model_root / "bbox" / spec["filename"]).read_bytes()
    requested: list[str] = []
    _install_http(monkeypatch, payloads, requested=requested)

    status = client.get("/api/privacy-detection/models").json()
    assert [item["available"] for item in status["bbox"]] == [True, True]

    deleted = client.delete("/api/privacy-detection/models/bbox_vagina")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    vagina_path = model_root / "bbox" / "vagina-v2.6.pt"
    assert not vagina_path.exists()

    status = client.get("/api/privacy-detection/models").json()
    models = {item["id"]: item for item in status["models"]}
    assert models["bbox_vagina"]["builtin"] is True
    assert models["bbox_vagina"]["exists"] is False
    assert models["bbox_vagina"]["verified"] is False
    assert [item["available"] for item in status["bbox"]] == [False, True]

    redownloaded = client.post(
        "/api/privacy-detection/models/bbox_vagina/download"
    )
    assert redownloaded.status_code == 200
    assert redownloaded.json()["downloaded"] is True
    assert vagina_path.is_file()
    assert requested
    assert "vagina-v2.6.pt" in requested[-1]

    client.delete("/api/privacy-detection/models/bbox_vagina")
    legacy = client.post("/api/privacy-detection/models/download")
    assert legacy.status_code == 200
    assert vagina_path.is_file()
    downloaded = {
        item["name"]: item["downloaded"] for item in legacy.json()["models"]
    }
    assert downloaded == {"vagina": True, "penis": False}

    client.delete("/api/privacy-detection/models/bbox_vagina")
    vagina_url = next(
        url for url in payloads if url.endswith("vagina-v2.6.pt")
    )
    via_url = _download(
        client, name="vagina", url=vagina_url, kind="bbox"
    )
    assert via_url.status_code == 200
    assert via_url.json()["downloaded"] is True
    assert vagina_path.is_file()

    collision = _download(
        client,
        name="vagina-v2.6",
        url=vagina_url,
        kind="bbox",
        replace=True,
    )
    assert collision.status_code == 409
    assert vagina_path.read_bytes() == payloads[vagina_url]


def test_delete_refuses_path_traversal_and_outside_files(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    model_root.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside.pt"
    outside.write_bytes(b"must-not-delete")
    registry_path = model_root / "models.json"
    registry_path.write_text(
        json.dumps(
            {
                "schema": service.REGISTRY_SCHEMA,
                "models": [
                    {
                        "id": "seg_evil",
                        "name": "evil",
                        "kind": "seg",
                        "filename": "outside.pt",
                        "relativePath": "../outside.pt",
                        "sourceUrl": _url("evil.pt"),
                        "sha256": _sha256(b"must-not-delete"),
                        "size": len(b"must-not-delete"),
                        "verified": True,
                        "active": False,
                    }
                ],
                "deletedIds": [],
            }
        ),
        encoding="utf-8",
    )
    response = client.delete("/api/privacy-detection/models/seg_evil")
    assert response.status_code == 400
    assert "目录外" in response.json()["detail"] or "路径" in response.json()["detail"]
    assert outside.read_bytes() == b"must-not-delete"

    traversal = client.delete(
        "/api/privacy-detection/models/%2e%2e%2foutside.pt"
    )
    assert traversal.status_code in (400, 404, 405)
    assert outside.read_bytes() == b"must-not-delete"

    status = client.get("/api/privacy-detection/models").json()
    evil = next(item for item in status["models"] if item["id"] == "seg_evil")
    assert evil["exists"] is False
    assert evil["error"]


def test_delete_rejects_when_active_job_uses_model(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    _install_bbox_models(monkeypatch, model_root)
    seg_content = b"active-seg-model"
    seg_url = _url("active-seg.pt")
    _install_http(monkeypatch, {seg_url: seg_content})
    downloaded = _download(
        client, name="active-seg", url=seg_url, kind="seg"
    )
    assert downloaded.status_code == 200
    seg_id = downloaded.json()["model"]["id"]
    assert client.patch(
        f"/api/privacy-detection/models/{seg_id}", json={"active": True}
    ).status_code == 200

    image_path = tmp_path / "blocking.png"
    image_path.write_bytes(_png_bytes())
    started = threading.Event()
    release = threading.Event()

    def on_predict(loaded, image):
        if loaded.kind == "seg":
            started.set()
            release.wait(timeout=5.0)

    fake = FakeBackend(
        seg_detections=[
            service.RawDetection(
                label="vagina",
                confidence=0.9,
                bbox=(10.0, 10.0, 40.0, 30.0),
                mask=[(10.0, 10.0), (40.0, 10.0), (40.0, 30.0), (10.0, 30.0)],
            )
        ],
        on_predict=on_predict,
    )
    monkeypatch.setattr(service, "create_backend", lambda: fake)
    response = client.post(
        "/api/privacy-detection/jobs", json={"files": [str(image_path)]}
    )
    assert response.status_code == 200
    job_id = response.json()["job"]["id"]
    assert started.wait(timeout=3.0)

    conflict = client.delete(f"/api/privacy-detection/models/{seg_id}")
    assert conflict.status_code == 409
    detail = conflict.json()["detail"]
    assert "活跃检测任务" in detail
    assert job_id in detail
    assert (model_root / "seg" / "active-seg.pt").is_file()

    release.set()
    job = _wait_job(client, job_id)
    assert job["status"] == "completed"
    deleted = client.delete(f"/api/privacy-detection/models/{seg_id}")
    assert deleted.status_code == 200
    assert not (model_root / "seg" / "active-seg.pt").exists()


def test_delete_rejects_when_active_job_uses_bbox_model(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    _install_bbox_models(monkeypatch, model_root)
    bbox_content = b"active-bbox-model"
    bbox_url = _url("active-bbox.pt")
    _install_http(monkeypatch, {bbox_url: bbox_content})
    downloaded = _download(
        client, name="active-bbox", url=bbox_url, kind="bbox"
    )
    assert downloaded.status_code == 200
    bbox_id = downloaded.json()["model"]["id"]
    assert client.patch(
        f"/api/privacy-detection/models/{bbox_id}", json={"active": True}
    ).status_code == 200

    image_path = tmp_path / "bbox-blocking.png"
    image_path.write_bytes(_png_bytes())
    started = threading.Event()
    release = threading.Event()

    def on_predict(loaded, image):
        if loaded.kind == "bbox":
            started.set()
            release.wait(timeout=5.0)

    fake = FakeBackend(bbox_detections=[], on_predict=on_predict)
    monkeypatch.setattr(service, "create_backend", lambda: fake)
    response = client.post(
        "/api/privacy-detection/jobs", json={"files": [str(image_path)]}
    )
    assert response.status_code == 200
    job_id = response.json()["job"]["id"]
    assert started.wait(timeout=3.0)

    conflict = client.delete(f"/api/privacy-detection/models/{bbox_id}")
    assert conflict.status_code == 409
    assert job_id in conflict.json()["detail"]
    assert (model_root / "bbox" / "active-bbox.pt").is_file()

    release.set()
    assert _wait_job(client, job_id)["status"] == "completed"
    assert client.delete(f"/api/privacy-detection/models/{bbox_id}").status_code == 200


def test_delete_rejects_when_active_job_uses_builtin_bbox_model(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    _install_bbox_models(monkeypatch, model_root)
    image_path = tmp_path / "builtin-blocking.png"
    image_path.write_bytes(_png_bytes())
    started = threading.Event()
    release = threading.Event()

    def on_predict(loaded, image):
        if loaded.kind == "bbox":
            started.set()
            release.wait(timeout=5.0)

    fake = FakeBackend(bbox_detections=[], on_predict=on_predict)
    monkeypatch.setattr(service, "create_backend", lambda: fake)
    response = client.post(
        "/api/privacy-detection/jobs", json={"files": [str(image_path)]}
    )
    assert response.status_code == 200
    job_id = response.json()["job"]["id"]
    assert started.wait(timeout=3.0)

    conflict = client.delete("/api/privacy-detection/models/bbox_vagina")
    assert conflict.status_code == 409
    assert job_id in conflict.json()["detail"]
    assert (model_root / "bbox" / "vagina-v2.6.pt").is_file()

    release.set()
    assert _wait_job(client, job_id)["status"] == "completed"
    assert client.delete("/api/privacy-detection/models/bbox_vagina").status_code == 200
    assert not (model_root / "bbox" / "vagina-v2.6.pt").exists()


def test_activation_seg_priority_and_bbox_fallback_plan(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    _install_bbox_models(monkeypatch, model_root)
    payloads = {
        _url("seg-a.pt"): b"seg-a-bytes",
        _url("seg-b.pt"): b"seg-b-bytes",
        _url("custom-bbox.pt"): b"custom-bbox-bytes",
        _url("missing-bbox.pt"): b"missing-bbox-bytes",
    }
    _install_http(monkeypatch, payloads)
    assert _download(
        client, name="seg-a", url=_url("seg-a.pt"), kind="seg"
    ).status_code == 200
    assert _download(
        client, name="seg-b", url=_url("seg-b.pt"), kind="seg"
    ).status_code == 200
    custom_bbox = _download(
        client, name="custom-bbox", url=_url("custom-bbox.pt"), kind="bbox"
    )
    assert custom_bbox.status_code == 200
    custom_bbox_id = custom_bbox.json()["model"]["id"]

    plan = service.resolve_model_plan()
    assert plan["seg"]["source"] == "cache"
    assert plan["seg"]["path"].endswith("seg-a.pt")
    assert len(plan["bbox"]) == 2
    assert {item["id"] for item in plan["bbox"]} == {
        "bbox_vagina",
        "bbox_penis",
    }

    activated = client.patch(
        "/api/privacy-detection/models/seg_seg-b", json={"active": True}
    )
    assert activated.status_code == 200
    assert activated.json()["model"]["active"] is True
    status = client.get("/api/privacy-detection/models").json()
    assert status["active"]["seg"] == "seg_seg-b"
    assert status["seg"]["source"] == "registry"
    assert status["seg"]["effectiveModelId"] == "seg_seg-b"
    plan = service.resolve_model_plan()
    assert plan["seg"]["source"] == "registry"
    assert plan["seg"]["id"] == "seg_seg-b"
    assert plan["seg"]["path"].endswith("seg-b.pt")

    assert client.patch(
        "/api/privacy-detection/models/seg_seg-a", json={"active": True}
    ).status_code == 200
    status = client.get("/api/privacy-detection/models").json()
    assert status["active"]["seg"] == "seg_seg-a"
    models = {item["id"]: item for item in status["models"]}
    assert models["seg_seg-a"]["active"] is True
    assert models["seg_seg-b"]["active"] is False

    assert client.patch(
        f"/api/privacy-detection/models/{custom_bbox_id}",
        json={"active": True},
    ).status_code == 200
    plan = service.resolve_model_plan()
    assert [item["id"] for item in plan["bbox"]] == [custom_bbox_id]
    assert plan["bbox"][0]["path"].endswith("custom-bbox.pt")
    assert plan["bboxExpectedCount"] == 1
    assert plan["fallbackAvailable"] is True

    assert client.patch(
        f"/api/privacy-detection/models/{custom_bbox_id}",
        json={"active": False},
    ).status_code == 200
    plan = service.resolve_model_plan()
    assert len(plan["bbox"]) == 2
    assert {item["id"] for item in plan["bbox"]} == {
        "bbox_vagina",
        "bbox_penis",
    }

    missing_bbox = _download(
        client, name="missing-bbox", url=_url("missing-bbox.pt"), kind="bbox"
    )
    assert missing_bbox.status_code == 200
    missing_bbox_id = missing_bbox.json()["model"]["id"]
    (model_root / "bbox" / "missing-bbox.pt").unlink()
    missing_activation = client.patch(
        f"/api/privacy-detection/models/{missing_bbox_id}",
        json={"active": True},
    )
    assert missing_activation.status_code == 409
    assert client.patch(
        "/api/privacy-detection/models/seg_missing", json={"active": True}
    ).status_code == 404

    image_path = tmp_path / "plan.png"
    image_path.write_bytes(_png_bytes())
    assert client.patch(
        f"/api/privacy-detection/models/{custom_bbox_id}",
        json={"active": True},
    ).status_code == 200
    fake = FakeBackend(
        seg_detections=[],
        bbox_detections=[
            service.RawDetection(
                label="custom",
                confidence=0.8,
                bbox=(0.0, 0.0, 50.0, 25.0),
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
    assert fake.calls == [
        ("seg", "seg-a.pt"),
        ("bbox", "custom-bbox.pt"),
    ]
    assert job["model"]["seg"]["id"] == "seg_seg-a"
    assert [item["id"] for item in job["model"]["bbox"]] == [custom_bbox_id]
    assert job["results"][0]["engine"] == "bbox"


def test_url_credentials_are_redacted_in_errors_and_api(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    raw_url = (
        "http://user:secret-pass@127.0.0.1:9/model.pt"
        "?token=super-secret-token&x=1"
    )

    def failing_get(url: str, **kwargs: Any):
        raise requests.ConnectionError(f"failed to reach {url}")

    monkeypatch.setattr(service, "_http_get", failing_get)
    failed = _download(client, name="secret-model", url=raw_url, kind="seg")
    assert failed.status_code == 503
    detail = failed.json()["detail"]
    assert "secret-pass" not in detail
    assert "super-secret-token" not in detail
    assert "***" in detail

    content = b"secret-model-bytes"

    def ok_get(url: str, **kwargs: Any):
        assert url == raw_url
        return FakeResponse([content])

    monkeypatch.setattr(service, "_http_get", ok_get)
    ok = _download(client, name="secret-model", url=raw_url, kind="seg")
    assert ok.status_code == 200
    public_url = ok.json()["model"]["sourceUrl"]
    assert "secret-pass" not in public_url
    assert "super-secret-token" not in public_url
    assert "x=1" in public_url
    status = client.get("/api/privacy-detection/models").json()
    listed = next(
        item for item in status["models"] if item["id"] == "seg_secret-model"
    )
    assert "secret-pass" not in listed["sourceUrl"]
    assert "super-secret-token" not in listed["sourceUrl"]

    registry_path = model_root / "models.json"
    assert (registry_path.stat().st_mode & 0o777) == 0o600
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    stored = next(
        item for item in registry["models"] if item["id"] == "seg_secret-model"
    )
    assert stored["sourceUrl"] == raw_url


def test_redownload_repairs_corrupt_model_and_is_idempotent(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    content = b"repairable-seg"
    url = _url("repairable.pt")
    requested: list[str] = []
    _install_http(monkeypatch, {url: content}, requested=requested)
    downloaded = _download(client, name="repairable", url=url, kind="seg")
    assert downloaded.status_code == 200
    model_id = downloaded.json()["model"]["id"]
    target = model_root / "seg" / "repairable.pt"

    repaired = client.post(
        f"/api/privacy-detection/models/{model_id}/download"
    )
    assert repaired.status_code == 200
    assert repaired.json()["downloaded"] is False
    assert len(requested) == 1

    target.write_bytes(b"corrupt")
    status = client.get("/api/privacy-detection/models").json()
    stored = next(item for item in status["models"] if item["id"] == model_id)
    assert stored["verified"] is False
    assert stored["error"]

    repaired = client.post(
        f"/api/privacy-detection/models/{model_id}/download"
    )
    assert repaired.status_code == 200
    assert repaired.json()["downloaded"] is True
    assert target.read_bytes() == content
    assert len(requested) == 2


def test_download_cancellation_cleans_part_and_is_recoverable(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    content = b"cancelable-bytes"
    url = _url("cancelable.pt")
    _install_http(monkeypatch, {url: content})
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(service.PrivacyDetectionCanceled):
        service.download_model_from_url(
            name="cancelable", url=url, kind="seg", cancel_event=cancel
        )
    assert not (model_root / "seg" / "cancelable.pt").exists()
    assert not list((model_root / "seg").glob(".*.part"))

    response = _download(client, name="cancelable", url=url, kind="seg")
    assert response.status_code == 200
    assert (model_root / "seg" / "cancelable.pt").read_bytes() == content


def test_download_failure_does_not_leave_registry_entry_and_recovers(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    model_root = tmp_path / "privacy_models"
    content = b"recoverable-bytes"
    url = _url("recoverable.pt")

    def broken_get(url: str, **kwargs: Any):
        response = FakeResponse([content[:4]])

        def broken_iter(chunk_size: int = 1024):
            yield content[:4]
            raise requests.ConnectionError("connection dropped")

        response.iter_content = broken_iter  # type: ignore[method-assign]
        return response

    monkeypatch.setattr(service, "_http_get", broken_get)
    failed = _download(client, name="recoverable", url=url, kind="seg")
    assert failed.status_code == 503
    assert not (model_root / "seg" / "recoverable.pt").exists()
    assert not list((model_root / "seg").glob(".*.part"))
    status = client.get("/api/privacy-detection/models").json()
    assert "seg_recoverable" not in {item["id"] for item in status["models"]}

    _install_http(monkeypatch, {url: content})
    recovered = _download(client, name="recoverable", url=url, kind="seg")
    assert recovered.status_code == 200
    assert (model_root / "seg" / "recoverable.pt").read_bytes() == content
