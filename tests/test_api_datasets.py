"""API tests for the dataset gallery CRUD endpoints (offline, temp data dir)."""

import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import server as server_mod
from tests.test_filters import make_png


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


@pytest.fixture
def dataset(tmp_path):
    """An existing dataset with 2 items (one captioned, one not)."""
    ds = tmp_path / "dataset" / "demo"
    ds.mkdir(parents=True)
    (ds / "0000.jpg").write_bytes(make_png(color=(10, 20, 30)))
    (ds / "0000.txt").write_text("miku, 1girl, hatsune miku, A teal haired girl.\n")
    (ds / "0001.png").write_bytes(make_png(color=(90, 90, 90)))
    (ds / "0001.txt").write_text("miku, sunset\n")
    (ds / "dataset_info.json").write_text(json.dumps(
        {"images": 2, "trigger": "miku", "captioned": 1, "uncaptioned": 1,
         "from": str(tmp_path / "raw_demo")}))
    (ds / "items.json").write_text(json.dumps([
        {"file": "0000.jpg", "src": "danbooru_1.jpg",
         "tags": ["1girl", "hatsune miku"], "caption": "A teal haired girl.",
         "captioned": True},
        {"file": "0001.png", "src": "bing_2.png",
         "tags": ["sunset"], "caption": "", "captioned": False},
    ]))
    return ds


class TestRead:
    def test_list_datasets(self, client, dataset):
        r = client.get("/api/datasets")
        assert r.status_code == 200
        data = r.json()
        assert len(data) == 1
        d = data[0]
        assert d["name"] == "demo"
        assert d["images"] == 2
        assert d["captioned"] == 1
        assert d["cover"].endswith("/data/dataset/demo/0000.jpg")

    def test_detail_items_have_captioned_flag(self, client, dataset):
        r = client.get("/api/datasets/demo")
        assert r.status_code == 200
        items = r.json()["items"]
        assert [i["captioned"] for i in items] == [True, False]
        assert items[1]["url"].endswith("0001.png")
        assert r.json()["trigger"] == "miku"

    def test_legacy_dataset_without_items_json(self, client, dataset):
        (dataset / "items.json").unlink()
        r = client.get("/api/datasets/demo")
        items = r.json()["items"]
        assert len(items) == 2
        assert all("captioned" in i for i in items)

    def test_unknown_dataset_404(self, client):
        assert client.get("/api/datasets/nope").status_code == 404

    def test_path_traversal_rejected(self, client, tmp_path):
        assert client.get("/api/datasets/..%2Fetc").status_code in (404, 422)


class TestUpdate:
    def test_patch_caption_rewrites_txt_and_manifest(self, client, dataset):
        r = client.patch("/api/datasets/demo/items/0001.png",
                         json={"caption": "A red sunset over mountains."})
        assert r.status_code == 200
        txt = (dataset / "0001.txt").read_text().strip()
        assert txt == "miku, sunset, A red sunset over mountains."
        items = json.loads((dataset / "items.json").read_text())
        assert items[1]["captioned"] is True

    def test_patch_unknown_file_404(self, client, dataset):
        assert client.patch("/api/datasets/demo/items/9999.jpg",
                            json={"caption": "x"}).status_code == 404


class TestDelete:
    def test_delete_item_removes_img_txt_and_manifest_entry(self, client, dataset):
        r = client.delete("/api/datasets/demo/items/0001.png")
        assert r.status_code == 200
        assert not (dataset / "0001.png").exists()
        assert not (dataset / "0001.txt").exists()
        items = json.loads((dataset / "items.json").read_text())
        assert [i["file"] for i in items] == ["0000.jpg"]

    def test_delete_whole_dataset(self, client, dataset):
        r = client.delete("/api/datasets/demo")
        assert r.status_code == 200
        assert not dataset.exists()
        assert client.get("/api/datasets/demo").status_code == 404


class TestCreate:
    def test_upload_valid_and_invalid(self, client, dataset):
        png = make_png()
        junk = b"<html>nope</html>"
        r = client.post("/api/datasets/demo/items",
                        files=[("files", ("a.png", png, "image/png")),
                               ("files", ("bad.png", junk, "image/png"))])
        assert r.status_code == 200
        body = r.json()
        assert len(body["created"]) == 1
        assert body["created"][0]["file"] == "0002.png"
        assert body["created"][0]["captioned"] is False
        assert len(body["failed"]) == 1 and "不是有效图片" in body["failed"][0]["reason"]
        assert (dataset / "0002.png").exists()
        assert (dataset / "0002.txt").read_text().strip() == "miku"

    def test_recaption_endpoint_wires_through(self, client, dataset, monkeypatch):
        def fake_recapture(d, item, items, mode="long"):
            item["caption"] = "stubbed caption"
            item["captioned"] = True
            server_mod._store_item(d, item, items, "miku")
            return item
        monkeypatch.setattr(server_mod, "_recapture_file", fake_recapture)
        r = client.post("/api/datasets/demo/items/0001.png/recaption")
        assert r.status_code == 200
        assert r.json()["caption"] == "stubbed caption"
        items = json.loads((dataset / "items.json").read_text())
        assert items[1]["captioned"] is True
        assert "stubbed caption" in (dataset / "0001.txt").read_text()


class TestRebuild:
    def test_rebuild_without_raw_dir_400(self, client, dataset):
        r = client.post("/api/datasets/demo/rebuild", json={})
        assert r.status_code == 400

    def test_rebuild_from_raw(self, client, dataset, tmp_path):
        raw = tmp_path / "raw_demo"
        raw.mkdir()
        (raw / "danbooru_1.jpg").write_bytes(make_png(color=(10, 20, 30)))
        (raw / "meta.jsonl").write_text(json.dumps(
            {"post_id": "d:1", "file": "danbooru_1.jpg", "tags": ["1girl"],
             "rating": "g", "md5": "a", "dhash": "0" * 16,
             "width": 640, "height": 480, "source": "danbooru"}) + "\n")
        r = client.post("/api/datasets/demo/rebuild", json={"trigger": "remiku"})
        assert r.status_code == 200
        assert r.json()["info"]["trigger"] == "remiku"
        assert (dataset / "0000.txt").read_text().startswith("remiku, 1girl")


class TestMisc:
    def test_version_endpoint(self, client):
        r = client.get("/api/version")
        assert r.status_code == 200
        assert r.json()["version"] == "0.2.0"
