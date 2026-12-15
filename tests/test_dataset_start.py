"""Empty t2i datasets: create first, then collect or import inside the dataset."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import server as server_mod


def png(width=800, height=1000, color=(30, 60, 90)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def zip_upload(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for name, blob in entries.items():
            archive.writestr(name, blob)
    return buf.getvalue()


class FakeUpload:
    def __init__(self, filename: str, data: bytes):
        self.filename = filename
        self.data = data

    async def read(self) -> bytes:
        return self.data


def create_t2i(client, name: str = "fresh") -> None:
    response = client.post("/api/datasets", json={"name": name, "type": "t2i"})
    assert response.status_code == 200, response.text


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def test_create_empty_t2i_then_import_into_it(client):
    r = client.post("/api/datasets", json={"name": "fresh", "type": "t2i", "trigger": "miku"})
    assert r.status_code == 200, r.text
    created = r.json()
    assert created["type"] == "t2i" and created["empty"] is True
    assert (server_mod.DATA_DIR / "raw" / "fresh" / "t2i.json").is_file()

    cards = client.get("/api/datasets").json()
    card = next(item for item in cards if item["name"] == "fresh")
    assert card["type"] == "t2i" and card["empty"] is True

    files = [
        ("files", ("0000.png", png(), "image/png")),
        ("files", ("0000.txt", b"miku, a girl\n", "text/plain")),
    ]
    r = client.post("/api/datasets/fresh/import/upload", files=files)
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 1

    detail = client.get("/api/datasets/fresh").json()
    assert detail["type"] == "t2i"
    assert detail["built"] is True
    assert len(detail["items"]) == 1
    assert detail["items"][0]["captioned"] is True


def test_create_empty_t2i_rejects_duplicate(client):
    assert client.post("/api/datasets", json={"name": "fresh", "type": "t2i"}).status_code == 200
    assert client.post("/api/datasets", json={"name": "fresh", "type": "t2i"}).status_code == 409


def test_create_t2i_with_series_and_import_into_it_preserves_the_series(client):
    r = client.post("/api/datasets", json={
        "name": "fresh", "type": "t2i", "series": "  Miku Series  ",
    })
    assert r.status_code == 200, r.text
    assert r.json()["series"] == "Miku Series"
    cards = client.get("/api/datasets").json()
    assert cards[0]["series"] == "Miku Series"

    files = [
        ("files", ("0000.png", png(), "image/png")),
        ("files", ("0000.txt", b"girl\n", "text/plain")),
    ]
    r = client.post("/api/datasets/fresh/import/upload", files=files)
    assert r.status_code == 200, r.text
    assert client.get("/api/datasets/fresh").json()["series"] == "Miku Series"
    cards = client.get("/api/datasets").json()
    assert cards[0]["series"] == "Miku Series"


def test_create_i2i_with_series_reads_back(client):
    r = client.post("/api/datasets", json={
        "name": "paired", "type": "i2i", "series": "Pairs",
    })
    assert r.status_code == 200, r.text
    assert r.json()["series"] == "Pairs"
    assert client.get("/api/datasets/paired").json()["series"] == "Pairs"
    cards = client.get("/api/datasets").json()
    assert cards[0]["name"] == "paired" and cards[0]["series"] == "Pairs"


def test_delete_empty_t2i(client):
    assert client.post("/api/datasets", json={"name": "fresh", "type": "t2i"}).status_code == 200
    r = client.delete("/api/datasets/fresh")
    assert r.status_code == 200, r.text
    assert not (server_mod.DATA_DIR / "raw" / "fresh").exists()


def test_stage_upload_payload_flattens_zip_safely_and_cleans_up():
    image_one = png(color=(10, 20, 30))
    image_two = png(color=(40, 50, 60))
    blob = zip_upload({
        "pack/01.jpg": image_one,
        "pack/01.txt": b"first\n",
        "copy/01.jpg": png(color=(70, 80, 90)),
        "__MACOSX/pack/01.jpg": b"ignored",
        ".hidden.jpg": b"ignored",
        "pack/": b"",
        "win\\folder\\": b"",
        "../../escape/02.png": image_two,
        "C:\\outside\\03.png": png(color=(100, 110, 120)),
    })

    async def run():
        async with server_mod._stage_upload_payload([
            FakeUpload("bundle.zip", blob),
        ]) as staged:
            root = staged.root
            assert sorted(path.name for path in root.iterdir()) == ["01.jpg", "01.txt", "02.png", "03.png"]
            assert (root / "01.jpg").read_bytes() == image_one
            assert (root / "02.png").read_bytes() == image_two
            assert staged.origin == "zip:bundle.zip"
            assert staged.pre_skipped == {"duplicate_name": 1}
        assert not root.exists()

    asyncio.run(run())


def test_stage_upload_payload_folds_folder_paths_and_cleans_up(monkeypatch):
    image_one = png(color=(10, 20, 30))
    image_two = png(color=(40, 50, 60))
    created = []
    real_mkdtemp = server_mod.tempfile.mkdtemp

    def tracked_mkdtemp(**kwargs):
        path = Path(real_mkdtemp(**kwargs))
        created.append(path)
        return str(path)

    monkeypatch.setattr(server_mod.tempfile, "mkdtemp", tracked_mkdtemp)

    async def run():
        async with server_mod._stage_upload_payload([
            FakeUpload("pack/01.jpg", image_one),
            FakeUpload("pack/01.txt", b"caption\n"),
            FakeUpload("other/01.jpg", image_two),
            FakeUpload("pack/.DS_Store", b"ignored"),
            FakeUpload("../../escape/02.png", image_two),
        ]) as staged:
            root = staged.root
            assert sorted(path.name for path in root.iterdir()) == ["01.jpg", "01.txt", "02.png"]
            assert staged.origin == "upload:pack"
            assert staged.pre_skipped == {"duplicate_name": 1}
        assert not root.exists()

    asyncio.run(run())
    assert len(created) == 1 and not created[0].exists()


def test_stage_upload_payload_cleans_up_when_caller_fails():
    async def run():
        root = None
        with pytest.raises(RuntimeError):
            async with server_mod._stage_upload_payload([
                FakeUpload("pack/01.jpg", png()),
            ]) as staged:
                root = staged.root
                assert root.exists()
                raise RuntimeError("business failure")
        assert root is not None and not root.exists()

    asyncio.run(run())


@pytest.mark.parametrize(
    "files, message",
    [
        ([FakeUpload(".hidden.jpg", png())], "没有收到文件"),
        ([FakeUpload("notes.txt", b"no image")], "选中的内容里没有图片"),
        ([FakeUpload("broken.zip", b"not a zip")], "这个 .zip 打不开"),
    ],
)
def test_stage_upload_payload_rejects_invalid_payloads_and_removes_temp(
    monkeypatch, files, message,
):
    created = []
    real_mkdtemp = server_mod.tempfile.mkdtemp

    def tracked_mkdtemp(**kwargs):
        path = Path(real_mkdtemp(**kwargs))
        created.append(path)
        return str(path)

    monkeypatch.setattr(server_mod.tempfile, "mkdtemp", tracked_mkdtemp)

    async def run():
        with pytest.raises(server_mod._UploadStageError, match=message):
            async with server_mod._stage_upload_payload(files):
                pass

    asyncio.run(run())
    assert all(not path.exists() for path in created)


def test_new_dataset_zip_upload_flattens_duplicates_and_sets_origin(client):
    blob = zip_upload({
        "top/01.jpg": png(color=(10, 20, 30)),
        "top/01.txt": b"first caption\n",
        "other/01.jpg": png(color=(40, 50, 60)),
        "__MACOSX/top/01.jpg": b"ignored",
        ".hidden.jpg": b"ignored",
        "../../escape/02.png": png(color=(70, 80, 90)),
        "../../escape/02.txt": b"second caption\n",
    })

    response = client.post(
        "/api/datasets/import/upload",
        data={"trigger": "a2r"},
        files=[("files", ("bundle.zip", blob, "application/zip"))],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "bundle"
    assert body["imported"] == 2 and body["captioned"] == 2
    assert body["skipped"]["duplicate_name"] == 1
    raw = server_mod.DATA_DIR / "raw" / "bundle"
    rows = [json.loads(line) for line in (raw / "meta.jsonl").read_text().splitlines()]
    assert {row["file"] for row in rows} == {"01.jpg", "02.png"}
    assert all(row["origin"].startswith("zip:bundle.zip/") for row in rows)
    assert (server_mod.DATA_DIR / "dataset" / "bundle" / "0000.txt").read_text().strip() == "a2r, first caption"


def test_new_dataset_folder_upload_uses_root_origin_and_duplicate_count(client):
    response = client.post(
        "/api/datasets/import/upload",
        data={"name": "picked", "trigger": ""},
        files=[
            ("files", ("pack/01.jpg", png(color=(10, 20, 30)), "image/jpeg")),
            ("files", ("pack/01.txt", b"first\n", "text/plain")),
            ("files", ("other/01.jpg", png(color=(40, 50, 60)), "image/jpeg")),
        ],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 1 and body["skipped"]["duplicate_name"] == 1
    raw = server_mod.DATA_DIR / "raw" / "picked"
    row = json.loads((raw / "meta.jsonl").read_text().splitlines()[0])
    assert row["origin"] == "upload:pack/01.jpg"


def test_append_folder_upload_merges_and_uses_shared_origin(client):
    create_t2i(client, "fresh")
    response = client.post(
        "/api/datasets/fresh/import/upload",
        data={"trigger": "miku"},
        files=[
            ("files", ("pack/01.jpg", png(color=(10, 20, 30)), "image/jpeg")),
            ("files", ("pack/01.txt", b"first\n", "text/plain")),
            ("files", ("other/01.jpg", png(color=(40, 50, 60)), "image/jpeg")),
            ("files", ("pack/.hidden.png", b"ignored", "image/png")),
        ],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "fresh"
    assert body["imported"] == 1 and body["captioned"] == 1
    assert body["skipped"]["duplicate_name"] == 1
    raw = server_mod.DATA_DIR / "raw" / "fresh"
    row = json.loads((raw / "meta.jsonl").read_text().splitlines()[0])
    assert row["origin"] == "upload:pack/01.jpg"
    assert (server_mod.DATA_DIR / "dataset" / "fresh" / "0000.txt").read_text().strip() == "miku, first"


def test_append_zip_upload_uses_zip_origin_and_duplicate_count(client):
    create_t2i(client, "fresh")
    blob = zip_upload({
        "a/01.jpg": png(color=(10, 20, 30)),
        "a/01.txt": b"first\n",
        "b/01.jpg": png(color=(40, 50, 60)),
        "a/./02.png": png(color=(70, 80, 90)),
    })

    response = client.post(
        "/api/datasets/fresh/import/upload",
        files=[("files", ("pack.zip", blob, "application/zip"))],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 2 and body["skipped"]["duplicate_name"] == 1
    raw = server_mod.DATA_DIR / "raw" / "fresh"
    rows = [json.loads(line) for line in (raw / "meta.jsonl").read_text().splitlines()]
    assert {row["file"] for row in rows} == {"01.jpg", "02.png"}
    assert all(row["origin"].startswith("zip:pack.zip/") for row in rows)


def test_upload_endpoints_share_validation_errors_and_cleanup(client, monkeypatch):
    create_t2i(client, "fresh")
    created = []
    real_mkdtemp = server_mod.tempfile.mkdtemp

    def tracked_mkdtemp(**kwargs):
        path = Path(real_mkdtemp(**kwargs))
        created.append(path)
        return str(path)

    monkeypatch.setattr(server_mod.tempfile, "mkdtemp", tracked_mkdtemp)
    paths = ["/api/datasets/import/upload", "/api/datasets/fresh/import/upload"]
    payloads = [
        ([("files", (".hidden.jpg", png(), "image/jpeg"))], "没有收到文件"),
        ([("files", ("readme.txt", b"hello", "text/plain"))], "选中的内容里没有图片"),
        ([("files", ("broken.zip", b"not a zip", "application/zip"))], "这个 .zip 打不开"),
    ]

    for path in paths:
        for files, message in payloads:
            response = client.post(path, files=files)
            assert response.status_code == 400, (path, response.text)
            assert message in response.json()["error"]
    assert created and all(not path.exists() for path in created)

    missing = client.post(
        "/api/datasets/nope/import/upload",
        files=[("files", ("01.jpg", png(), "image/jpeg"))],
    )
    assert missing.status_code == 404
