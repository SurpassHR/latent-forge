"""Incremental raw→dataset sync for already assembled t2i datasets."""

import io
import json
import zipfile

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.build import build_dataset
from tests.test_filters import make_png


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def assembled(tmp_path, name="demo"):
    raw = tmp_path / "raw" / name
    raw.mkdir(parents=True)
    (raw / "a.jpg").write_bytes(make_png(color=(10, 20, 30)))
    (raw / "b.png").write_bytes(make_png(color=(90, 80, 70)))
    (raw / "captions.json").write_text(json.dumps({
        "a.jpg": {"caption": "first caption", "mode": "long"},
    }))
    (raw / "meta.jsonl").write_text("\n".join([
        json.dumps({"file": "a.jpg", "tags": ["1girl"]}),
        json.dumps({"file": "b.png", "tags": ["sunset"]}),
    ]) + "\n")
    out = tmp_path / "dataset" / name
    build_dataset(raw, out, trigger="miku")
    return raw, out


def add_raw(raw, name="new.png", color=(1, 2, 4)):
    (raw / name).write_bytes(make_png(color=color))


def add_derivative_dirs(raw):
    """Images that must never count as unsynced top-level raw files."""
    for sub in ("_rejected", "_original", "_hr", "_hr_src", "_norm"):
        folder = raw / sub
        folder.mkdir(exist_ok=True)
        (folder / "ghost.png").write_bytes(make_png(color=(3, 5, 7)))


class TestPendingSync:
    def test_detail_counts_only_new_top_level_raw_images(self, client, tmp_path):
        raw, _ = assembled(tmp_path)
        add_raw(raw)
        add_derivative_dirs(raw)

        detail = client.get("/api/datasets/demo").json()
        assert detail["pending_sync"] == {"count": 1, "files": ["new.png"]}
        assert detail["last_sync"]  # assembly timestamp is exposed

    def test_sync_appends_without_renumbering_or_touching_captions(self, client, tmp_path):
        raw, out = assembled(tmp_path)
        add_raw(raw)
        add_derivative_dirs(raw)
        before_items = json.loads((out / "items.json").read_text())
        before_txt = (out / "0000.txt").read_text()

        response = client.post("/api/datasets/demo/sync-pending")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["appended_count"] == 1
        assert body["appended"][0]["file"] == "0002.png"
        assert body["appended"][0]["src"] == "new.png"
        assert body["appended"][0]["captioned"] is False
        assert body["counts"] == {"images": 3, "captioned": 1, "uncaptioned": 2}
        assert body["images"] == 3 and body["pending_sync"]["count"] == 0
        assert body["last_sync"]

        items = json.loads((out / "items.json").read_text())
        assert items[:2] == before_items  # existing entries and numbering survive
        assert items[2]["file"] == "0002.png"
        assert (out / "0000.txt").read_text() == before_txt
        assert (out / "0002.txt").read_text() == "miku\n"  # no invented caption
        info = json.loads((out / "dataset_info.json").read_text())
        assert info["images"] == 3 and info["captioned"] == 1
        assert info["uncaptioned"] == 2 and info["last_sync"] == body["last_sync"]

    def test_repeated_and_concurrent_sync_is_idempotent(self, client, tmp_path):
        raw, out = assembled(tmp_path)
        add_raw(raw)

        def hit():
            return TestClient(server_mod.app).post("/api/datasets/demo/sync-pending")

        with ThreadPoolExecutor(max_workers=6) as pool:
            responses = list(pool.map(lambda _: hit(), range(6)))
        assert all(response.status_code == 200 for response in responses)
        assert sum(response.json()["appended_count"] for response in responses) == 1

        second = client.post("/api/datasets/demo/sync-pending")
        assert second.status_code == 200
        assert second.json()["appended"] == []
        assert second.json()["counts"]["images"] == 3
        items = json.loads((out / "items.json").read_text())
        assert len(items) == 3
        assert len({item["src"] for item in items}) == 3

    def test_concurrent_sync_and_duplicate_share_unique_numbering(self, client, tmp_path):
        raw, out = assembled(tmp_path)
        add_raw(raw)

        def sync():
            return TestClient(server_mod.app).post("/api/datasets/demo/sync-pending")

        def duplicate():
            return TestClient(server_mod.app).post(
                "/api/datasets/demo/items/0000.jpg/duplicate")

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = ([pool.submit(sync) for _ in range(4)]
                       + [pool.submit(duplicate) for _ in range(4)])
            responses = [future.result() for future in futures]
        assert all(response.status_code == 200 for response in responses), \
            [response.text for response in responses if response.status_code != 200]
        assert sum(response.json().get("appended_count", 0)
                   for response in responses) == 1

        items = json.loads((out / "items.json").read_text())
        info = json.loads((out / "dataset_info.json").read_text())
        assert len(items) == 7 == info["images"]
        assert len({item["file"] for item in items}) == 7
        assert [item["file"] for item in items[:2]] == ["0000.jpg", "0001.png"]
        assert all((out / item["file"]).is_file() for item in items)
        assert all((out / item["file"]).with_suffix(".txt").is_file()
                   for item in items)
        assert (info["captioned"], info["uncaptioned"]) == (5, 2)
        assert client.get("/api/datasets/demo").json()["pending_sync"]["count"] == 0
        assert not list(out.rglob("*.part"))

    def test_export_after_sync_contains_the_new_pair(self, client, tmp_path):
        raw, _ = assembled(tmp_path)
        add_raw(raw)
        assert client.post("/api/datasets/demo/sync-pending").status_code == 200

        response = client.get("/api/datasets/demo/export")
        assert response.status_code == 200
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            assert sorted(archive.namelist()) == [
                "0000.jpg", "0000.txt", "0001.png", "0001.txt",
                "0002.png", "0002.txt",
            ]
            assert archive.read("0002.txt").decode() == "miku\n"

    def test_full_rebuild_still_rebuilds_everything(self, client, tmp_path):
        raw, out = assembled(tmp_path)
        add_raw(raw)
        assert client.post("/api/datasets/demo/sync-pending").status_code == 200
        response = client.post("/api/datasets/demo/rebuild", json={})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["info"]["images"] == 3
        assert sorted(p.name for p in out.glob("*.png")) == [
            "0001.png", "0002.png",
        ]
        assert sorted(p.name for p in out.glob("*.jpg")) == ["0000.jpg"]

    def test_sync_refuses_i2i(self, client, tmp_path):
        raw = tmp_path / "raw" / "pairs"
        raw.mkdir(parents=True)
        (raw / "i2i.json").write_text(json.dumps({"schema": 1}))
        (tmp_path / "dataset" / "pairs").mkdir(parents=True)
        response = client.post("/api/datasets/pairs/sync-pending")
        assert response.status_code == 409
        assert "i2i" in response.json()["error"]

    def test_unknown_dataset_is_404(self, client):
        assert client.post("/api/datasets/nope/sync-pending").status_code == 404
