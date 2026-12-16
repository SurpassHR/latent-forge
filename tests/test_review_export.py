"""Image-only review exports: selected zip downloads and directory copies."""

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from tests.test_filters import make_png
from tests.test_stages import (stub_caption, stub_fetch, stub_llama,  # noqa: F401
                               wait_status)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def start_review_job(client, name, count=3):
    r = client.post("/api/jobs", json={
        "name": name, "sources": [{"name": "danbooru", "tags": "miku"}],
        "limit": count})
    assert r.status_code == 200, r.text
    job = server_mod.manager.jobs[r.json()["id"]]
    wait_status(job, "review")
    raw = Path(server_mod.DATA_DIR) / "raw" / name
    names = sorted(p.name for p in raw.iterdir()
                   if p.is_file() and p.suffix.lower() in server_mod.fetch.MEDIA_EXTS)
    assert len(names) == count
    return job, raw, names


def test_review_zip_exports_only_selected_images(client, stub_fetch,  # noqa: F811
                                                 stub_caption, stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "review_zip")

    response = client.post("/api/review/review_zip/export.zip", json={
        "job_id": job.id,
        "files": [names[1], names[0], names[1]],
    })

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["x-review-export-count"] == "2"
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == [names[1], names[0]]
        assert archive.read(names[0]) == (raw / names[0]).read_bytes()
        assert archive.read(names[1]) == (raw / names[1]).read_bytes()

    alias = client.post(f"/api/jobs/{job.id}/review/export.zip", json={
        "files": [names[2]],
    })
    assert alias.status_code == 200, alias.text
    with zipfile.ZipFile(io.BytesIO(alias.content)) as archive:
        assert archive.namelist() == [names[2]]


def test_review_export_validates_round_and_image_type(client, stub_fetch,  # noqa: F811
                                                      stub_caption,
                                                      stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "review_export_validation")
    video = raw / "clip.webm"
    video.write_bytes(b"not-a-real-video")
    assert client.post("/api/jobs/{}/review/reject".format(job.id), json={
        "files": [names[0]],
    }).status_code == 200

    rejected = client.post("/api/review/review_export_validation/export.zip", json={
        "job_id": job.id, "files": [names[0]],
    })
    assert rejected.status_code == 409
    assert "已排除" in rejected.json()["error"]

    non_image = client.post("/api/review/review_export_validation/export.zip", json={
        "job_id": job.id, "files": [video.name],
    })
    assert non_image.status_code == 400
    assert "只支持导出图片" in non_image.json()["error"]

    job.review_files = names[2:]
    outside_round = client.post("/api/review/review_export_validation/export.zip", json={
        "job_id": job.id, "files": [names[1]],
    })
    # review_files no longer hides or blocks active raw images from export.
    assert outside_round.status_code == 200, outside_round.text
    with zipfile.ZipFile(io.BytesIO(outside_round.content)) as archive:
        assert archive.namelist() == [names[1]]


def test_directory_export_is_atomic_has_a_manifest_and_never_overwrites(
        client, tmp_path, stub_fetch, stub_caption, stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "review_directory", count=2)
    target = tmp_path / "review-output"

    response = client.post("/api/review/review_directory/export", json={
        "job_id": job.id,
        "files": names,
        "target_dir": str(target),
    })

    assert response.status_code == 200, response.text
    payload = response.json()
    exported = Path(payload["path"])
    assert payload["kind"] == "directory"
    assert payload["count"] == 2
    assert exported.is_dir() and exported.parent == target
    assert {path.name for path in exported.iterdir()} == {*names, "manifest.json"}
    for name in names:
        assert (exported / name).read_bytes() == (raw / name).read_bytes()

    manifest = json.loads((exported / "manifest.json").read_text())
    assert manifest["schema"] == 1
    assert manifest["kind"] == "review"
    assert manifest["dataset"] == "review_directory"
    assert manifest["job_id"] == job.id
    by_name = {entry["path"]: entry for entry in manifest["files"]}
    assert set(by_name) == set(names)
    for name in names:
        entry = by_name[name]
        assert entry["size"] == (raw / name).stat().st_size
        assert entry["sha256"] == hashlib.sha256(
            (raw / name).read_bytes()).hexdigest()
    assert not list(target.glob("*.part"))
    assert not list(target.glob(".*.part"))

    second = client.post(f"/api/jobs/{job.id}/review/export", json={
        "files": [names[0]],
        "target_dir": str(target),
    })
    assert second.status_code == 200, second.text
    assert second.json()["path"] != payload["path"]
    assert (exported / names[1]).is_file()
    assert (exported / "manifest.json").is_file()


def test_directory_export_supports_raw_review_mode(client, tmp_path):
    raw = tmp_path / "raw" / "raw_only"
    raw.mkdir(parents=True)
    image = raw / "0000.png"
    image.write_bytes(make_png(color=(40, 90, 130)))

    response = client.post("/api/review/raw_only/export", json={
        "files": ["0000.png"],
        "target_dir": str(tmp_path / "out"),
    })

    assert response.status_code == 200, response.text
    exported = Path(response.json()["path"])
    assert (exported / "0000.png").read_bytes() == image.read_bytes()
    assert (exported / "manifest.json").is_file()


def test_directory_export_is_loopback_only(client, tmp_path):
    raw = tmp_path / "raw" / "raw_only"
    raw.mkdir(parents=True)
    (raw / "0000.png").write_bytes(make_png())

    class RemoteRequest:
        client = type("Client", (), {"host": "10.0.0.8"})()

    response = server_mod.export_review_directory(
        "raw_only",
        server_mod.ReviewDirectoryExportBody(
            files=["0000.png"], target_dir=str(tmp_path / "blocked")),
        RemoteRequest(),  # type: ignore[arg-type]
    )

    assert response.status_code == 403
    assert not (tmp_path / "blocked").exists()
