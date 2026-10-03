"""API tests for the dataset gallery CRUD endpoints (offline, temp data dir)."""

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import server as server_mod
from tests.test_filters import make_png


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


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

    def test_detail_reports_preset_from_dataset_info(self, client, dataset):
        info_path = dataset / "dataset_info.json"
        info = json.loads(info_path.read_text())
        info["cfg"] = {"preset": "sdxl"}
        info_path.write_text(json.dumps(info))
        r = client.get("/api/datasets/demo")
        assert r.status_code == 200
        assert r.json()["preset"] == "sdxl"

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
        assert txt == "miku, A red sunset over mountains."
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


class TestDeleteDatasetRegression:
    """Deleting an assembled dataset used to leave its raw fetch dir behind, so
    the same name popped straight back into the gallery as an "未登记" card and
    the delete looked broken."""

    @pytest.fixture
    def with_raw(self, dataset, tmp_path):
        raw = tmp_path / "raw" / "demo"
        raw.mkdir(parents=True)
        (raw / "danbooru_1.jpg").write_bytes(make_png())
        (raw / "meta.jsonl").write_text(json.dumps(
            {"file": "danbooru_1.jpg", "tags": ["1girl"], "source": "danbooru"}) + "\n")
        return raw

    def test_plain_delete_keeps_the_raw_record(self, client, with_raw, tmp_path):
        assert client.delete("/api/datasets/demo").json()["raw_removed"] is False
        assert not (tmp_path / "dataset" / "demo").exists()
        assert with_raw.is_dir()
        # documented behaviour: the raw collection stays visible as a record
        cards = client.get("/api/datasets").json()
        assert [c["name"] for c in cards] == ["demo"]
        assert cards[0].get("orphan") is True

    def test_delete_with_raw_removes_both_and_clears_the_gallery(self, client, with_raw, tmp_path):
        r = client.delete("/api/datasets/demo?raw=1")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True and body["raw_removed"] is True
        assert not (tmp_path / "dataset" / "demo").exists()
        assert not with_raw.exists()
        # the name is gone from the gallery: this is what "delete" must mean
        assert client.get("/api/datasets").json() == []
        assert client.get("/api/datasets/demo").status_code == 404

    def test_has_raw_flag_drives_the_extra_confirmation(self, client, dataset, with_raw, tmp_path):
        assert client.get("/api/datasets/demo").json()["has_raw"] is True
        client.delete("/api/datasets/demo?raw=1")
        assert client.get("/api/datasets/demo").status_code == 404
        # a dataset whose raw dir is already gone reports has_raw = false
        ds = tmp_path / "dataset" / "lonely"
        ds.mkdir(parents=True)
        (ds / "0000.jpg").write_bytes(make_png())
        (ds / "items.json").write_text(json.dumps(
            [{"file": "0000.jpg", "src": None, "tags": [], "caption": "",
              "captioned": False}]))
        assert client.get("/api/datasets/lonely").json()["has_raw"] is False
        assert client.delete("/api/datasets/lonely?raw=1").json()["raw_removed"] is False

    def test_delete_never_touches_a_foreign_raw_dir(self, client, dataset, tmp_path):
        # dataset_info.json["from"] may point anywhere; only the canonical
        # data/raw/<name> may ever be removed
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        (outside / "keep.jpg").write_bytes(make_png())
        info_path = dataset / "dataset_info.json"
        info = json.loads(info_path.read_text())
        info["from"] = str(outside)
        info_path.write_text(json.dumps(info))
        assert client.delete("/api/datasets/demo?raw=1").status_code == 200
        assert (outside / "keep.jpg").is_file()

    def test_delete_missing_dataset_is_404(self, client):
        assert client.delete("/api/datasets/nope").status_code == 404
        assert client.delete("/api/datasets/nope?raw=1").status_code == 404

    def test_cards_report_whether_a_dataset_is_assembled(self, client, dataset,
                                                         tmp_path):
        # built=True -> the card offers 重建 / 删除数据集
        assert client.get("/api/datasets").json()[0]["built"] is True
        # a raw collection with no dataset dir -> the card must offer 丢弃采集
        # (offering 删除数据集 there only ever produced a 404)
        raw = tmp_path / "raw" / "only_raw"
        raw.mkdir(parents=True)
        (raw / "danbooru_1.jpg").write_bytes(make_png())
        cards = {c["name"]: c for c in client.get("/api/datasets").json()}
        assert cards["only_raw"]["built"] is False
        assert cards["only_raw"]["orphan"] is True

    def test_delete_on_a_raw_only_name_explains_instead_of_plain_404(self, client, tmp_path):
        raw = tmp_path / "raw" / "only_raw"
        raw.mkdir(parents=True)
        (raw / "danbooru_1.jpg").write_bytes(make_png())
        r = client.delete("/api/datasets/only_raw?raw=1")
        assert r.status_code == 404
        assert "丢弃采集" in r.json()["error"]
        assert raw.is_dir()  # the refused call deleted nothing

    def test_gallery_list_reports_has_raw_for_the_ui_dialog(self, client, dataset,
                                                            tmp_path):
        # the card's delete dialog needs to know whether to offer removing the
        # raw collection as well
        assert client.get("/api/datasets").json()[0]["has_raw"] is False
        raw = tmp_path / "raw" / "demo"
        raw.mkdir(parents=True)
        (raw / "danbooru_1.jpg").write_bytes(make_png())
        assert client.get("/api/datasets").json()[0]["has_raw"] is True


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


    def test_patch_caption_keeps_search_tags_out(self, client, dataset):
        # "hatsune miku" is a fetched tag on 0000 and the trigger of the job:
        # the rewritten .txt is trigger + description, tags stay chips-only
        info_path = dataset / "dataset_info.json"
        info = json.loads(info_path.read_text())
        info["trigger"] = "hatsune miku"
        info_path.write_text(json.dumps(info))
        r = client.patch("/api/datasets/demo/items/0000.jpg",
                         json={"caption": "She sings."})
        assert r.status_code == 200
        assert (dataset / "0000.txt").read_text().strip() == "hatsune miku, She sings."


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
        txt = (dataset / "0000.txt").read_text().strip()
        assert txt.startswith("remiku")
        assert "1girl" not in txt  # search tags stay out of the caption


class TestExport:
    def test_export_zips_images_with_their_captions(self, client, dataset):
        r = client.get("/api/datasets/demo/export")
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/zip"
        assert "demo.zip" in r.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            assert sorted(z.namelist()) == ["0000.jpg", "0000.txt",
                                            "0001.png", "0001.txt"]
            # the payload really is the shipped pair set
            assert z.read("0000.jpg") == (dataset / "0000.jpg").read_bytes()

    def test_export_needs_an_assembled_dataset(self, client, tmp_path):
        assert client.get("/api/datasets/nope/export").status_code == 404
        assert client.get("/api/datasets/..%2Fetc/export").status_code in (404, 422)
        # a raw collection has no captions to pair: refuse with a hint instead
        # of shipping half a dataset
        raw = tmp_path / "raw" / "only_raw"
        raw.mkdir(parents=True)
        (raw / "danbooru_1.jpg").write_bytes(make_png())
        r = client.get("/api/datasets/only_raw/export")
        assert r.status_code == 400
        assert "尚未组装" in r.json()["error"]

    def test_export_of_an_imageless_dataset_is_refused(self, client, tmp_path):
        (tmp_path / "dataset" / "bare").mkdir(parents=True)
        r = client.get("/api/datasets/bare/export")
        assert r.status_code == 400
        assert "没有图片" in r.json()["error"]


class TestMisc:
    def test_version_endpoint(self, client):
        from ldp import __version__
        r = client.get("/api/version")
        assert r.status_code == 200
        assert r.json()["version"] == __version__

    def test_page_and_backend_versions_stay_in_sync(self, client):
        # the stale-page banner only works when web/app.js APP_VERSION == __version__
        import re
        from pathlib import Path
        js = Path(server_mod.ROOT, "web", "app.js").read_text()
        page = re.search(r'const APP_VERSION = "([^"]+)"', js).group(1)
        version = client.get("/api/version").json()["version"]
        assert page == version
        # the assets carry the same version as a cache buster: browsers keep
        # serving the old css/js after an update otherwise (which is exactly
        # what the stale-page banner then has to flag)
        html = Path(server_mod.ROOT, "web", "index.html").read_text()
        for asset in ("style.css", "dialog.js", "app.js"):
            assert f"/{asset}?v={version}" in html, f"{asset} is not cache-busted"


class TestSettings:
    def test_get_empty_by_default(self, client):
        assert client.get("/api/settings").json() == {}

    def test_put_then_get_roundtrip(self, client, tmp_path):
        r = client.put("/api/settings", json={
            "sources": ["danbooru", "bing", "bogus-source"],
            "sourceTags": {"danbooru": "hatsune_miku", "hacker": "x"},
            "limit": 20, "ratings": "g,s", "mode": "booru",
            "trigger": "miku", "name": "run_v1", "topupCount": 8,
        })
        assert r.status_code == 200
        data = client.get("/api/settings").json()
        assert data["sources"] == ["danbooru", "bing"]  # unknown source dropped
        assert data["sourceTags"] == {"danbooru": "hatsune_miku"}
        assert data["limit"] == 20 and data["ratings"] == "g,s"
        assert data["mode"] == "booru" and data["trigger"] == "miku"
        assert data["name"] == "run_v1" and data["topupCount"] == 8
        assert json.loads((tmp_path / "ui_settings.json").read_text()) == data

    def test_post_beacon_alias(self, client):
        r = client.post("/api/settings", json={"limit": 7})
        assert r.status_code == 200
        assert client.get("/api/settings").json()["limit"] == 7

    def test_partial_update_merges(self, client):
        client.put("/api/settings", json={"limit": 5, "mode": "sd"})
        client.put("/api/settings", json={"trigger": "miku"})
        data = client.get("/api/settings").json()
        assert data["limit"] == 5 and data["mode"] == "sd" and data["trigger"] == "miku"

    def test_invalid_values_422(self, client):
        assert client.put("/api/settings", json={"limit": 9999}).status_code == 422
        assert client.put("/api/settings", json={"limit": "ten"}).status_code == 422
        assert client.put("/api/settings", json={"sourceTags": "not-a-dict"}).status_code == 422

    def test_empty_sources_keeps_last_selection(self, client):
        client.put("/api/settings", json={"sources": ["danbooru"]})
        client.put("/api/settings", json={"sources": []})
        assert client.get("/api/settings").json()["sources"] == ["danbooru"]
