"""API tests for the dataset gallery CRUD endpoints (offline, temp data dir)."""

import io
import json
import os
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import server as server_mod
from tests.test_filters import make_png


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def write_pairs(folder, count=2, size=(800, 1000)):
    """A handed-over kohya folder: 01.jpg + 01.txt, 02.jpg + 02.txt, …"""
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        img = Image.effect_noise(size, 64).convert("RGB")
        img.save(folder / f"{i + 1:02d}.jpg", quality=95)
        (folder / f"{i + 1:02d}.txt").write_text(f"caption {i + 1}\n")
    return folder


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
        assert r.json()["built"] is True
        assert r.json()["mtime"] > 0

    def test_detail_reports_preset_from_dataset_info(self, client, dataset):
        info_path = dataset / "dataset_info.json"
        info = json.loads(info_path.read_text())
        info["cfg"] = {"preset": "sdxl"}
        info_path.write_text(json.dumps(info))
        r = client.get("/api/datasets/demo")
        assert r.status_code == 200
        assert r.json()["preset"] == "sdxl"

    def test_thumbnails_are_small_cached_webp(self, client, dataset, tmp_path):
        r = client.get("/api/thumb", params={"path": "dataset/demo/0000.jpg", "w": 200})
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("image/webp")
        with Image.open(io.BytesIO(r.content)) as thumb:
            assert max(thumb.size) <= 200
        first = r.headers["etag"]
        cached = client.get("/api/thumb", params={"path": "dataset/demo/0000.jpg", "w": 200})
        assert cached.status_code == 200 and cached.headers["etag"] == first
        assert any((tmp_path / ".thumbs").iterdir())

    def test_thumbnail_rejects_paths_outside_data(self, client):
        assert client.get("/api/thumb", params={"path": "../etc/passwd"}).status_code == 404
        assert client.get("/api/thumb", params={"path": "dataset/demo/nope.jpg"}).status_code == 404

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


class TestDatasetConfig:
    def test_changes_trigger_and_rewrites_captions(self, client, dataset):
        response = client.patch("/api/datasets/demo/config", json={"trigger": "scream"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["trigger"] == "scream" and body["trigger_changed"] is True
        assert body["captions_updated"] == 2
        assert (dataset / "0000.txt").read_text().startswith("scream, 1girl")
        assert (dataset / "0001.txt").read_text().startswith("scream, ")
        info = json.loads((dataset / "dataset_info.json").read_text())
        assert info["trigger"] == "scream" and info["cfg"]["trigger"] == "scream"
        detail = client.get("/api/datasets/demo").json()
        assert detail["trigger"] == "scream"

    def test_renames_the_dataset_directory(self, client, dataset, tmp_path):
        response = client.patch("/api/datasets/demo/config", json={"name": "renamed"})
        assert response.status_code == 200, response.text
        assert response.json()["renamed"] is True
        assert not dataset.exists()
        renamed = tmp_path / "dataset" / "renamed"
        assert (renamed / "items.json").is_file()
        info = json.loads((renamed / "dataset_info.json").read_text())
        assert info["cfg"]["name"] == "renamed"
        assert client.get("/api/datasets/demo").status_code == 404
        assert client.get("/api/datasets/renamed").json()["trigger"] == "miku"

    def test_rejects_a_name_in_use(self, client, dataset, tmp_path):
        (tmp_path / "dataset" / "other").mkdir()
        response = client.patch("/api/datasets/demo/config", json={"name": "other"})
        assert response.status_code == 409

    def test_rejects_commas_in_the_trigger(self, client, dataset):
        response = client.patch("/api/datasets/demo/config", json={"trigger": "one, two"})
        assert response.status_code == 400


class TestSeries:
    def test_config_sets_and_clears_series_without_moving_paths(self, client, dataset, tmp_path):
        raw = tmp_path / "raw" / "demo"
        raw.mkdir(parents=True)
        (raw / "danbooru_1.jpg").write_bytes(make_png())

        r = client.patch("/api/datasets/demo/config", json={"series": "  Miku Stage  "})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["series"] == "Miku Stage" and body["series_changed"] is True
        assert body["renamed"] is False and body["trigger_changed"] is False
        assert dataset.is_dir() and raw.is_dir()
        assert client.get("/api/datasets").json()[0]["series"] == "Miku Stage"
        assert client.get("/api/datasets/demo").json()["series"] == "Miku Stage"
        info = json.loads((dataset / "dataset_info.json").read_text())
        assert info["series"] == "Miku Stage"

        r = client.patch("/api/datasets/demo/config", json={"series": "   "})
        assert r.status_code == 200, r.text
        assert r.json()["series"] == "" and r.json()["series_changed"] is True
        assert client.get("/api/datasets").json()[0]["series"] == ""
        assert client.get("/api/datasets/demo").json()["series"] == ""
        info = json.loads((dataset / "dataset_info.json").read_text())
        assert "series" not in info

    @pytest.mark.parametrize("value", [
        "a/b", "a\\b", "a..b", "line\nbreak", "tab\there", "bell\x07", "x" * 65,
    ])
    def test_config_rejects_invalid_series(self, client, dataset, value):
        r = client.patch("/api/datasets/demo/config", json={"series": value})
        assert r.status_code == 400, r.text
        assert client.get("/api/datasets").json()[0]["series"] == ""

    def test_series_only_change_is_allowed_while_busy(self, client, dataset):
        cfg = server_mod.JobConfig(
            name="demo", sources=[{"name": "bing", "tags": "portrait"}],
        )
        job = server_mod.Job("busy-series", cfg, kind="pipeline")
        job.status = "running"
        server_mod.manager.jobs[job.id] = job

        # The config modal submits every field; unchanged values must not look
        # like a real config edit that the busy gate should reject.
        r = client.patch("/api/datasets/demo/config", json={
            "name": "demo", "trigger": "miku", "scheme": "",
            "edit_instruction": "", "caption_mode": "long", "series": "Busy Group",
        })
        assert r.status_code == 200, r.text
        assert r.json()["series"] == "Busy Group"
        assert job.cfg.series == "Busy Group"
        assert client.get("/api/datasets/demo").json()["series"] == "Busy Group"

        blocked = client.patch("/api/datasets/demo/config", json={
            "trigger": "changed", "series": "Busy Group",
        })
        assert blocked.status_code == 409
        blocked_name = client.patch("/api/datasets/demo/config", json={
            "name": "renamed_while_busy",
        })
        assert blocked_name.status_code == 409

        cleared = client.patch("/api/datasets/demo/config", json={"series": ""})
        assert cleared.status_code == 200, cleared.text
        assert cleared.json()["series"] == ""

    def test_rename_preserves_series_and_delete_removes_it(self, client, dataset, tmp_path):
        assert client.patch("/api/datasets/demo/config",
                            json={"series": "Miku"}).status_code == 200
        r = client.patch("/api/datasets/demo/config", json={"name": "renamed"})
        assert r.status_code == 200, r.text
        assert r.json()["series"] == "Miku"
        cards = client.get("/api/datasets").json()
        assert [(c["name"], c["series"]) for c in cards] == [("renamed", "Miku")]
        assert client.get("/api/datasets/renamed").json()["series"] == "Miku"

        assert client.delete("/api/datasets/renamed").status_code == 200
        assert client.get("/api/datasets").json() == []

    def test_delete_with_remaining_raw_clears_the_series_membership(self, client, dataset, tmp_path):
        raw = tmp_path / "raw" / "demo"
        raw.mkdir(parents=True)
        (raw / "danbooru_1.jpg").write_bytes(make_png())
        client.patch("/api/datasets/demo/config", json={"series": "Miku"})
        assert client.delete("/api/datasets/demo").status_code == 200
        cards = client.get("/api/datasets").json()
        assert [c["name"] for c in cards] == ["demo"]
        assert cards[0]["series"] == ""

    def test_list_and_detail_return_series_across_gallery_branches(self, client, dataset, tmp_path):
        # assembled dataset
        assert client.patch("/api/datasets/demo/config",
                            json={"series": "Assembled"}).status_code == 200

        # live job card without an assembled dataset
        live_cfg = server_mod.JobConfig(
            name="live_demo", sources=[{"name": "bing", "tags": "portrait"}],
            series="Live Series",
        )
        live_job = server_mod.Job("live-series", live_cfg, kind="pipeline")
        live_job.status = "running"
        server_mod.manager.jobs[live_job.id] = live_job

        # raw-only orphan t2i collection
        orphan = tmp_path / "raw" / "orphan_demo"
        orphan.mkdir(parents=True)
        (orphan / "01.jpg").write_bytes(make_png())
        (orphan / "job.json").write_text(json.dumps({
            "name": "orphan_demo", "status": "canceled",
            "cfg": {"name": "orphan_demo", "trigger": "t", "series": "Orphan Series"},
        }))

        # raw-only i2i and empty t2i cards through the create endpoints
        r = client.post("/api/datasets", json={
            "name": "i2i_raw", "type": "i2i", "series": "I2I Series",
        })
        assert r.status_code == 200, r.text
        assert r.json()["series"] == "I2I Series"
        r = client.post("/api/datasets", json={
            "name": "t2i_empty", "type": "t2i", "series": "Empty Series",
        })
        assert r.status_code == 200, r.text
        assert r.json()["series"] == "Empty Series"

        # plain raw-only directory with no job/marker, grouped via config PATCH
        plain = tmp_path / "raw" / "plain_raw"
        plain.mkdir(parents=True)
        (plain / "01.jpg").write_bytes(make_png())
        r = client.patch("/api/datasets/plain_raw/config", json={"series": "Plain Series"})
        assert r.status_code == 200, r.text

        cards = {c["name"]: c for c in client.get("/api/datasets").json()}
        assert cards["demo"]["series"] == "Assembled"
        assert cards["live_demo"]["series"] == "Live Series"
        assert cards["orphan_demo"]["series"] == "Orphan Series"
        assert cards["i2i_raw"]["series"] == "I2I Series"
        assert cards["t2i_empty"]["series"] == "Empty Series" and cards["t2i_empty"]["empty"] is True
        assert cards["plain_raw"]["series"] == "Plain Series"
        assert client.get("/api/datasets/orphan_demo").json()["series"] == "Orphan Series"
        assert client.get("/api/datasets/plain_raw").json()["series"] == "Plain Series"

    def test_rebuild_and_recover_preserve_series(self, client, dataset, tmp_path, monkeypatch):
        assert client.patch("/api/datasets/demo/config",
                            json={"series": "Persisted"}).status_code == 200
        raw = tmp_path / "raw" / "demo"
        raw.mkdir(parents=True)
        (raw / "0000.jpg").write_bytes(make_png(color=(10, 20, 30)))
        (raw / "0000.txt").write_text("miku, rebuilt\n")
        info_path = dataset / "dataset_info.json"
        info = json.loads(info_path.read_text())
        info["from"] = str(raw)
        info_path.write_text(json.dumps(info))
        assert client.post("/api/datasets/demo/rebuild", json={}).status_code == 200
        assert client.get("/api/datasets/demo").json()["series"] == "Persisted"

        recovery_raw = tmp_path / "raw" / "recover_demo"
        recovery_raw.mkdir(parents=True)
        (recovery_raw / "01.jpg").write_bytes(make_png())
        (recovery_raw / "captions.json").write_text(json.dumps({
            "01.jpg": {"caption": "recovered caption"},
        }))
        (recovery_raw / "t2i.json").write_text(json.dumps({
            "type": "t2i", "trigger": "", "series": "Recovered",
        }))
        job = server_mod.Job("recover-series", None, kind="recover", params={
            "name": "recover_demo", "trigger": "", "mode": "long",
            "derivatives_ready": True,
        })
        job.crop_done = True
        monkeypatch.setattr(server_mod.manager, "ensure_server",
                            lambda emit=None: "http://stub/v1")
        monkeypatch.setattr(server_mod.manager, "release_server", lambda: None)
        monkeypatch.setattr(server_mod.manager, "_caption_with_fresh_retry",
                            lambda *args, **kwargs: "http://stub/v1")
        server_mod.manager._finish_recover(job)
        assert client.get("/api/datasets/recover_demo").json()["series"] == "Recovered"
        cards = {c["name"]: c for c in client.get("/api/datasets").json()}
        assert cards["recover_demo"]["series"] == "Recovered"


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


class TestAtomicManifestPublication:
    def test_store_item_restores_caption_and_items_when_manifest_publish_fails(
            self, client, dataset, monkeypatch):
        items = server_mod._load_items(dataset)
        item = items[1]
        item["caption"] = "new caption"
        item["captioned"] = True
        before_items = (dataset / "items.json").read_bytes()
        before_txt = (dataset / "0001.txt").read_bytes()
        before_info = (dataset / "dataset_info.json").read_bytes()
        real_replace = server_mod.os.replace
        failed = False

        def fail_items_publish(src, dst):
            nonlocal failed
            if Path(dst).name == "items.json" and not failed:
                failed = True
                raise OSError("injected manifest publish failure")
            return real_replace(src, dst)

        monkeypatch.setattr(server_mod.os, "replace", fail_items_publish)
        with pytest.raises(OSError, match="injected manifest publish failure"):
            server_mod._store_item(dataset, item, items, "miku")

        assert (dataset / "items.json").read_bytes() == before_items
        assert (dataset / "0001.txt").read_bytes() == before_txt
        assert (dataset / "dataset_info.json").read_bytes() == before_info
        assert not list(dataset.rglob("*.part"))

    def test_store_item_removes_new_caption_when_manifest_publish_fails(
            self, client, dataset, monkeypatch):
        (dataset / "0002.jpg").write_bytes(make_png(color=(4, 5, 6)))
        items = server_mod._load_items(dataset)
        item = {"file": "0002.jpg", "src": None, "tags": [],
                "caption": "fresh caption", "captioned": True}
        items.append(item)
        before_items = (dataset / "items.json").read_bytes()
        real_replace = server_mod.os.replace

        def fail_every_items_publish(src, dst):
            if Path(dst).name == "items.json":
                raise OSError("items.json unavailable")
            return real_replace(src, dst)

        monkeypatch.setattr(server_mod.os, "replace", fail_every_items_publish)
        with pytest.raises(OSError, match="items.json unavailable"):
            server_mod._store_item(dataset, item, items, "miku")

        assert not (dataset / "0002.txt").exists()
        assert (dataset / "items.json").read_bytes() == before_items
        assert not list(dataset.rglob("*.part"))

    def test_save_items_publish_failure_keeps_old_manifest_without_parts(
            self, client, dataset, monkeypatch):
        before_items = (dataset / "items.json").read_bytes()
        real_replace = server_mod.os.replace
        failed = False

        def fail_save(src, dst):
            nonlocal failed
            if Path(dst).name == "items.json" and not failed:
                failed = True
                raise OSError("save failed")
            return real_replace(src, dst)

        monkeypatch.setattr(server_mod.os, "replace", fail_save)
        with pytest.raises(OSError, match="save failed"):
            server_mod._save_items(dataset, [])

        assert (dataset / "items.json").read_bytes() == before_items
        assert not list(dataset.rglob("*.part"))

    def test_store_item_rolls_back_caption_when_save_items_raises(
            self, client, dataset, monkeypatch):
        items = server_mod._load_items(dataset)
        item = items[1]
        item["caption"] = "must not leak"
        item["captioned"] = True
        before_items = (dataset / "items.json").read_bytes()
        before_txt = (dataset / "0001.txt").read_bytes()

        def fail_save_items(_d, _items):
            raise OSError("injected _save_items failure")

        monkeypatch.setattr(server_mod, "_save_items", fail_save_items)
        with pytest.raises(OSError, match="injected _save_items failure"):
            server_mod._store_item(dataset, item, items, "miku")

        assert (dataset / "0001.txt").read_bytes() == before_txt
        assert (dataset / "items.json").read_bytes() == before_items
        assert not list(dataset.rglob("*.part"))

    def test_concurrent_caption_updates_keep_manifests_consistent(self, client, dataset):
        before_info = (dataset / "dataset_info.json").read_bytes()

        def patch(index):
            file = "0000.jpg" if index % 2 == 0 else "0001.png"
            response = TestClient(server_mod.app).patch(
                f"/api/datasets/demo/items/{file}",
                json={"caption": f"concurrent caption {index}"})
            return response

        with ThreadPoolExecutor(max_workers=8) as pool:
            responses = list(pool.map(patch, range(12)))
        assert all(response.status_code == 200 for response in responses), \
            [response.text for response in responses if response.status_code != 200]

        items = json.loads((dataset / "items.json").read_text())
        assert [item["file"] for item in items] == ["0000.jpg", "0001.png"]
        assert (dataset / "dataset_info.json").read_bytes() == before_info
        for item in items:
            txt = (dataset / item["file"]).with_suffix(".txt").read_text().strip()
            assert txt == f"miku, {item['caption']}"
        assert not list(dataset.rglob("*.part"))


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

    def _raw_record(self, tmp_path, name):
        raw = tmp_path / "raw" / name
        raw.mkdir(parents=True)
        (raw / "danbooru_1.jpg").write_bytes(make_png())
        (raw / "meta.jsonl").write_text(json.dumps({
            "file": "danbooru_1.jpg", "tags": ["1girl"], "source": "danbooru",
        }) + "\n")
        return raw

    def _job(self, name, status, *, dormant=False, parked=False, stage="fetch"):
        job = server_mod.Job(f"job_{name}", None, kind="pipeline",
                             params={"name": name, "count": 1})
        job.status = status
        job.stage = stage
        job.dormant = dormant
        job.parked = parked
        server_mod.manager.jobs[job.id] = job
        job.save()
        return job

    def test_raw_only_delete_removes_raw_and_forgets_terminal_job(self, client, tmp_path):
        raw = self._raw_record(tmp_path, "raw_only")
        job = self._job("raw_only", "canceled")
        r = client.delete("/api/raw/raw_only")
        assert r.status_code == 200, r.text
        assert not raw.exists()
        assert client.get("/api/datasets").json() == []
        assert job.id not in server_mod.manager.jobs
        assert client.get("/api/jobs").json() == []

    @pytest.mark.parametrize("parked", [False, True])
    def test_raw_only_review_discard_cancels_then_removes(self, client, tmp_path, parked):
        name = "review_parked" if parked else "review_dormant"
        raw = self._raw_record(tmp_path, name)
        job = self._job(name, "review", dormant=True, parked=parked)
        card = next(c for c in client.get("/api/datasets").json() if c["name"] == name)
        assert card["built"] is False and card["has_raw"] is True
        assert card["stage_status"] == "review" and card["dormant"] is True

        refused = client.delete(f"/api/raw/{name}")
        assert refused.status_code == 400
        assert "审核" in refused.json()["error"]
        assert raw.is_dir() and job.status == "review"

        r = client.delete(f"/api/raw/{name}?cancel_review=1")
        assert r.status_code == 200, r.text
        assert job.status == "canceled" and job.dormant is False and job.parked is False
        assert not raw.exists()
        assert job.id not in server_mod.manager.jobs
        assert all(c["name"] != name for c in client.get("/api/datasets").json())
        assert all(j["id"] != job.id for j in client.get("/api/jobs").json())

    @pytest.mark.parametrize("status", ["queued", "running"])
    def test_raw_only_delete_never_bypasses_running_protection(self, client, tmp_path, status):
        name = f"raw_{status}"
        raw = self._raw_record(tmp_path, name)
        job = self._job(name, status)
        r = client.delete(f"/api/raw/{name}?cancel_review=1")
        assert r.status_code == 400
        assert "等待完成或先停止" in r.json()["error"]
        assert raw.is_dir()
        assert job.status == status and job.id in server_mod.manager.jobs

    def test_bulk_delete_mixed_types_reports_per_item_results(self, client, tmp_path):
        built = tmp_path / "dataset" / "built_one"
        built.mkdir(parents=True)
        (built / "0000.jpg").write_bytes(make_png())
        (built / "0000.txt").write_text("caption\n")
        (built / "items.json").write_text(json.dumps([{
            "file": "0000.jpg", "src": None, "tags": [],
            "caption": "caption", "captioned": True,
        }]))
        (built / "dataset_info.json").write_text(json.dumps({"trigger": "miku"}))
        self._raw_record(tmp_path, "built_one")
        self._raw_record(tmp_path, "raw_only")
        self._raw_record(tmp_path, "review_dormant")
        review_job = self._job("review_dormant", "review", dormant=True)
        self._raw_record(tmp_path, "review_parked")
        parked_job = self._job("review_parked", "review", dormant=True, parked=True)
        self._raw_record(tmp_path, "raw_running")
        running_job = self._job("raw_running", "running")
        self._raw_record(tmp_path, "raw_queued")
        queued_job = self._job("raw_queued", "queued", stage="fetch")
        assert client.post("/api/datasets", json={
            "name": "empty_t2i", "type": "t2i",
        }).status_code == 200
        assert client.post("/api/datasets", json={
            "name": "raw_i2i", "type": "i2i",
        }).status_code == 200

        names = [
            "built_one", "raw_only", "review_dormant", "review_parked",
            "empty_t2i", "raw_i2i", "raw_running", "raw_queued", "missing",
        ]
        r = client.post("/api/datasets/bulk-delete", json={
            "names": names, "raw": True, "cancel_review": True,
        })
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["deleted"] == [
            "built_one", "raw_only", "review_dormant", "review_parked",
            "empty_t2i", "raw_i2i",
        ]
        assert [item["name"] for item in body["failed"]] == [
            "raw_running", "raw_queued", "missing",
        ]
        assert all("等待完成或先停止" in item["error"]
                   for item in body["failed"][:2])
        assert not (tmp_path / "dataset" / "built_one").exists()
        assert not (tmp_path / "raw" / "built_one").exists()
        for removed in ("raw_only", "review_dormant", "review_parked",
                        "empty_t2i", "raw_i2i"):
            assert not (tmp_path / "raw" / removed).exists()
        assert review_job.status == "canceled" and parked_job.status == "canceled"
        assert review_job.id not in server_mod.manager.jobs
        assert parked_job.id not in server_mod.manager.jobs
        # running/queued work is protected, not killed or deleted.
        assert (tmp_path / "raw" / "raw_running").is_dir()
        assert (tmp_path / "raw" / "raw_queued").is_dir()
        assert running_job.status == "running" and queued_job.status == "queued"
        assert server_mod._active_job_for("raw_running") is running_job
        assert server_mod._active_job_for("raw_queued") is queued_job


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

    def test_export_can_prepend_a_trigger_word(self, client, dataset):
        r = client.get("/api/datasets/demo/export", params={"trigger": "remiku"})
        assert r.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            assert z.read("0000.txt").decode() == \
                "remiku, miku, 1girl, hatsune miku, A teal haired girl.\n"
            assert z.read("0001.txt").decode() == "remiku, miku, sunset\n"
        # the re-heading happens in the zip stream: the dataset on disk keeps
        # its own captions byte for byte
        assert (dataset / "0000.txt").read_text() == \
            "miku, 1girl, hatsune miku, A teal haired girl.\n"

    def test_export_trigger_that_already_leads_is_not_doubled(self, client, dataset):
        r = client.get("/api/datasets/demo/export", params={"trigger": "MIKU"})
        assert r.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            # case-insensitive lead match: moved over, not added twice, and
            # the tag inside the description is left alone
            assert z.read("0000.txt").decode() == \
                "MIKU, 1girl, hatsune miku, A teal haired girl.\n"
            assert z.read("0001.txt").decode() == "MIKU, sunset\n"

    def test_export_blank_trigger_changes_nothing(self, client, dataset):
        base = client.get("/api/datasets/demo/export")
        blank = client.get("/api/datasets/demo/export", params={"trigger": "   "})
        assert blank.status_code == 200
        with zipfile.ZipFile(io.BytesIO(base.content)) as a, \
                zipfile.ZipFile(io.BytesIO(blank.content)) as b:
            assert a.namelist() == b.namelist()
            for entry in a.namelist():
                assert a.read(entry) == b.read(entry)

    def test_export_trigger_always_reads_comma_space(self, client, dataset):
        # the shipped line is "<trigger>, <caption>" no matter how the source
        # txt was punctuated: half-width comma, full-width comma, no space
        for written in ("miku,sunset\n", "miku，sunset\n", "miku;  sunset\n"):
            (dataset / "0001.txt").write_text(written)
            r = client.get("/api/datasets/demo/export", params={"trigger": "miku"})
            assert r.status_code == 200
            with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                assert z.read("0001.txt").decode() == "miku, sunset\n"
        # no description to follow: the bare trigger, not a dangling "miku, "
        (dataset / "0001.txt").write_text("\n")
        r = client.get("/api/datasets/demo/export", params={"trigger": "miku"})
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            assert z.read("0001.txt").decode() == "miku\n"
        # a trigger typed with its own comma must not become "miku,, sunset"
        (dataset / "0001.txt").write_text("miku, sunset\n")
        r = client.get("/api/datasets/demo/export", params={"trigger": "miku,"})
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            assert z.read("0000.txt").decode() == \
                "miku, 1girl, hatsune miku, A teal haired girl.\n"
            assert z.read("0001.txt").decode() == "miku, sunset\n"

    def test_export_trigger_does_not_invent_a_missing_txt(self, client, dataset):
        (dataset / "0001.txt").unlink()
        r = client.get("/api/datasets/demo/export", params={"trigger": "remiku"})
        assert r.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            # no caption → no trigger-only file, the pair set stays as it is
            assert z.namelist() == ["0000.jpg", "0000.txt", "0001.png"]
            assert z.read("0000.txt").decode().startswith("remiku, ")


class TestMisc:
    def test_version_endpoint(self, client):
        from ldp import __version__
        r = client.get("/api/version")
        assert r.status_code == 200
        assert r.json()["version"] == __version__

    def test_frontend_build_is_served_at_root(self, client):
        from pathlib import Path
        dist = Path(server_mod.ROOT, "frontend", "dist", "index.html")
        assert dist.is_file(), "run npm --prefix frontend run build before pytest"
        page = client.get("/")
        assert page.status_code == 200
        assert '<div id="root"></div>' in page.text
        assert "Latent Forge" in page.text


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


class TestImport:
    """POST /api/datasets/import: a kohya pair folder becomes a dataset."""

    def test_import_builds_a_dataset_that_shows_up_in_the_gallery(self, client, tmp_path):
        src = write_pairs(tmp_path / "anime2real_v2_start")
        r = client.post("/api/datasets/import", json={"source_dir": str(src)})
        assert r.status_code == 200
        body = r.json()
        assert body["name"] == "anime2real_v2_start"
        assert body["imported"] == 2 and body["captioned"] == 2
        assert body["near_duplicates"] == [] and body["skipped"] == {}

        card = client.get("/api/datasets").json()[0]
        assert card["name"] == "anime2real_v2_start"
        assert card["images"] == 2 and card["built"] is True and card["has_raw"] is True
        pair = server_mod.DATA_DIR / "dataset" / "anime2real_v2_start" / "0000.txt"
        assert pair.read_text().strip() == "caption 1"

    def test_import_can_rename_and_set_a_trigger(self, client, tmp_path):
        src = write_pairs(tmp_path / "start", count=1)
        r = client.post("/api/datasets/import", json={
            "source_dir": str(src), "name": "a2r_v2", "trigger": "a2r_v2"})
        assert r.status_code == 200 and r.json()["name"] == "a2r_v2"
        assert (server_mod.DATA_DIR / "dataset" / "a2r_v2" / "0000.txt") \
            .read_text().strip() == "a2r_v2, caption 1"

    def test_import_can_seed_a_series_that_reads_back(self, client, tmp_path):
        src = write_pairs(tmp_path / "start", count=1)
        r = client.post("/api/datasets/import", json={
            "source_dir": str(src), "name": "series_import", "series": " Anime ",
        })
        assert r.status_code == 200, r.text
        assert r.json()["series"] == "Anime"
        assert client.get("/api/datasets").json()[0]["series"] == "Anime"
        assert client.get("/api/datasets/series_import").json()["series"] == "Anime"

    def test_missing_folder_is_reported(self, client, tmp_path):
        r = client.post("/api/datasets/import",
                        json={"source_dir": str(tmp_path / "nope")})
        assert r.status_code == 400 and "没有目录" in r.json()["error"]

    def test_existing_name_is_refused(self, client, tmp_path):
        src = write_pairs(tmp_path / "demo", count=1)
        assert client.post("/api/datasets/import",
                           json={"source_dir": str(src)}).status_code == 200
        r = client.post("/api/datasets/import", json={"source_dir": str(src)})
        assert r.status_code == 409 and "已存在" in r.json()["error"]

    def test_bad_name_is_rejected(self, client, tmp_path):
        src = write_pairs(tmp_path / "demo", count=1)
        r = client.post("/api/datasets/import",
                        json={"source_dir": str(src), "name": "../evil"})
        assert r.status_code == 400


class TestRawCrop:
    """Raw-stage crop endpoints: the #/crop workbench without a review job."""

    def imported(self, client, tmp_path, name="anime2real_v2_start"):
        src = write_pairs(tmp_path / name)
        assert client.post("/api/datasets/import", json={
            "source_dir": str(src), "name": name}).status_code == 200
        return name

    def test_raw_listing_feeds_the_workbench(self, client, tmp_path):
        name = self.imported(client, tmp_path)
        r = client.get(f"/api/raw/{name}")
        assert r.status_code == 200
        body = r.json()
        assert [i["file"] for i in body["items"]] == ["01.jpg", "02.jpg"]
        assert body["items"][0]["url"].endswith(f"/data/raw/{name}/01.jpg")
        assert body["items"][0]["cropped"] is False
        assert body["items"][0]["width"] == 800

    def test_raw_crop_and_rebuild_ships_the_new_pixels(self, client, tmp_path):
        name = self.imported(client, tmp_path)
        raw = server_mod.DATA_DIR / "raw" / name
        dataset = server_mod.DATA_DIR / "dataset" / name

        r = client.post(f"/api/raw/{name}/01.jpg/crop",
                        json={"x": 0, "y": 0, "w": 1, "h": 0.5})
        assert r.status_code == 200
        assert r.json()["size"] == [800, 500]
        assert Image.open(raw / "01.jpg").size == (800, 500)
        assert Image.open(raw / "_original" / "01.jpg").size == (800, 1000)
        assert client.get(f"/api/raw/{name}").json()["items"][0]["cropped"] is True

        # the assembled copy keeps the old pixels until 重建 says otherwise
        assert Image.open(dataset / "0000.jpg").size == (800, 1000)
        assert client.post(f"/api/datasets/{name}/rebuild", json={}).status_code == 200
        assert Image.open(dataset / "0000.jpg").size == (800, 500)

    def test_raw_crop_can_be_restored(self, client, tmp_path):
        name = self.imported(client, tmp_path)
        raw = server_mod.DATA_DIR / "raw" / name
        client.post(f"/api/raw/{name}/01.jpg/crop",
                    json={"x": 0, "y": 0, "w": 0.5, "h": 1})
        r = client.delete(f"/api/raw/{name}/01.jpg/crop")
        assert r.status_code == 200 and r.json()["restored"] is True
        assert Image.open(raw / "01.jpg").size == (800, 1000)

    def test_unknown_dataset_or_file_404(self, client, tmp_path):
        assert client.get("/api/raw/nope").status_code == 404
        name = self.imported(client, tmp_path)
        assert client.get("/api/raw/nope").status_code == 404
        assert client.post(f"/api/raw/{name}/nope.jpg/crop",
                           json={"x": 0, "y": 0, "w": 1, "h": 1}).status_code == 404

    def test_import_pasted_images_into_raw(self, client, tmp_path):
        name = self.imported(client, tmp_path)
        raw = server_mod.DATA_DIR / "raw" / name
        first = make_png((620, 620))
        second = make_png((660, 640))
        r = client.post(
            f"/api/raw/{name}/import",
            data={"origin": "paste"},
            files=[
                ("files", ("shot.png", first, "image/png")),
                ("files", ("shot.png", second, "image/png")),
            ],
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["imported"] == 2
        assert body["files"] == ["shot.png", "shot_1.png"]
        assert (raw / "shot.png").is_file()
        assert (raw / "shot_1.png").is_file()
        rows = [json.loads(line) for line in (raw / "meta.jsonl").read_text().splitlines()]
        assert rows[-1]["origin"] == "paste/shot_1.png"

        duplicate = client.post(
            f"/api/raw/{name}/import",
            data={"origin": "drop"},
            files=[("files", ("again.png", first, "image/png"))],
        )
        assert duplicate.status_code == 200
        assert duplicate.json()["imported"] == 0
        assert duplicate.json()["skipped"]["md5 duplicate"] == 1

    def test_raw_import_needs_images_and_an_existing_collection(self, client, tmp_path):
        assert client.post(
            "/api/raw/nope/import",
            files=[("files", ("shot.png", make_png(), "image/png"))],
        ).status_code == 404
        name = self.imported(client, tmp_path)
        r = client.post(
            f"/api/raw/{name}/import",
            files=[("files", ("notes.txt", b"not an image", "text/plain"))],
        )
        assert r.status_code == 400
        assert "图片" in r.json()["error"]


class TestDatasetBatchActions:
    def imported(self, client, tmp_path, name, count=2):
        src = write_pairs(tmp_path / f"{name}_src", count=count)
        r = client.post("/api/datasets/import", json={
            "source_dir": str(src), "name": name, "trigger": "miku",
        })
        assert r.status_code == 200, r.text
        return name

    def test_merge_creates_a_new_dataset_and_keeps_sources(self, client, tmp_path):
        first = self.imported(client, tmp_path, "first", 2)
        second = self.imported(client, tmp_path, "second", 3)
        r = client.post("/api/datasets/merge", json={
            "names": [first, second], "name": "combined", "trigger": "miku",
        })
        assert r.status_code == 200, r.text
        assert r.json()["images"] == 5
        assert r.json()["captioned"] == 5

        merged = tmp_path / "dataset" / "combined"
        assert [p.name for p in sorted(merged.glob("*.jpg"))] == [
            "0000.jpg", "0001.jpg", "0002.jpg", "0003.jpg", "0004.jpg",
        ]
        assert (merged / "0000.txt").read_text().strip() == "caption 1"
        assert (tmp_path / "dataset" / first / "0000.jpg").is_file()
        assert (tmp_path / "dataset" / second / "0000.jpg").is_file()

    def test_merge_can_remove_the_sources_it_absorbed(self, client, tmp_path):
        first = self.imported(client, tmp_path, "first", 2)
        second = self.imported(client, tmp_path, "second", 3)
        r = client.post("/api/datasets/merge", json={
            "names": [first, second], "name": "combined", "delete_sources": True,
        })
        assert r.status_code == 200, r.text
        assert r.json()["deleted_sources"] == [first, second]
        assert not (tmp_path / "dataset" / first).exists()
        assert not (tmp_path / "raw" / first).exists()
        assert (tmp_path / "dataset" / "combined" / "0004.jpg").is_file()

    def test_merge_never_deletes_the_dataset_it_overwrites(self, client, tmp_path):
        first = self.imported(client, tmp_path, "first", 1)
        second = self.imported(client, tmp_path, "second", 2)
        r = client.post("/api/datasets/merge", json={
            "names": [first, second], "name": first, "overwrite": True,
            "delete_sources": True,
        })
        assert r.status_code == 200, r.text
        assert r.json()["deleted_sources"] == [second]
        assert (tmp_path / "dataset" / first / "0002.jpg").is_file()
        assert (tmp_path / "dataset" / first / "items.json").is_file()

    def test_bulk_delete_reports_each_result_and_can_remove_raw(self, client, tmp_path):
        first = self.imported(client, tmp_path, "first", 1)
        second = self.imported(client, tmp_path, "second", 1)
        r = client.post("/api/datasets/bulk-delete", json={
            "names": [first, second, "missing"], "raw": True,
        })
        assert r.status_code == 200
        assert r.json()["deleted"] == [first, second]
        assert r.json()["failed"][0]["name"] == "missing"
        assert not (tmp_path / "dataset" / first).exists()
        assert not (tmp_path / "raw" / first).exists()

    def test_merge_rejects_unbuilt_and_existing_names(self, client, tmp_path):
        first = self.imported(client, tmp_path, "first", 1)
        second = self.imported(client, tmp_path, "second", 1)
        existing = client.post("/api/datasets/merge", json={
            "names": [first, second], "name": first,
        })
        assert existing.status_code == 409
        (tmp_path / "dataset" / second / "items.json").unlink()
        os.remove(tmp_path / "dataset" / second / "0000.jpg")
        os.remove(tmp_path / "dataset" / second / "0000.txt")
        unbuilt = client.post("/api/datasets/merge", json={
            "names": [first, second], "name": "combined",
        })
        assert unbuilt.status_code == 400

    def test_merge_overwrites_an_existing_dataset_only_when_asked(self, client, tmp_path):
        first = self.imported(client, tmp_path, "first", 2)
        second = self.imported(client, tmp_path, "second", 3)
        third = self.imported(client, tmp_path, "third", 1)
        assert client.post("/api/datasets/merge", json={
            "names": [first, second], "name": "combined",
        }).status_code == 200

        blind = client.post("/api/datasets/merge", json={
            "names": [second, third], "name": "combined",
        })
        assert blind.status_code == 409  # opt-in only

        r = client.post("/api/datasets/merge", json={
            "names": [second, third], "name": "combined", "overwrite": True,
        })
        assert r.status_code == 200, r.text
        assert r.json()["replaced"] is True and r.json()["images"] == 4
        merged = tmp_path / "dataset" / "combined"
        assert [p.name for p in sorted(merged.glob("*.jpg"))] == [
            "0000.jpg", "0001.jpg", "0002.jpg", "0003.jpg",
        ]
        assert not (merged / "0004.jpg").exists()  # the old 5-image merge is gone
        assert (tmp_path / "dataset" / first / "0000.jpg").is_file()

    def test_overwrite_can_target_one_of_the_sources(self, client, tmp_path):
        """“把 B 并进 A” reads A before swapping it, so A itself is a legal target."""
        first = self.imported(client, tmp_path, "first", 2)
        second = self.imported(client, tmp_path, "second", 3)
        r = client.post("/api/datasets/merge", json={
            "names": [first, second], "name": first, "overwrite": True,
        })
        assert r.status_code == 200, r.text
        assert r.json()["replaced"] is True and r.json()["images"] == 5
        merged = tmp_path / "dataset" / first
        assert [p.name for p in sorted(merged.glob("*.jpg"))] == [
            "0000.jpg", "0001.jpg", "0002.jpg", "0003.jpg", "0004.jpg",
        ]
        assert (tmp_path / "dataset" / second / "0000.jpg").is_file()

    def test_overwrite_refuses_an_unbuilt_collection(self, client, tmp_path):
        first = self.imported(client, tmp_path, "first", 1)
        second = self.imported(client, tmp_path, "second", 1)
        raw = tmp_path / "raw" / "rawonly"
        raw.mkdir(parents=True)
        (raw / "a.jpg").write_bytes(b"x")
        r = client.post("/api/datasets/merge", json={
            "names": [first, second], "name": "rawonly", "overwrite": True,
        })
        assert r.status_code == 400 and "未组装" in r.json()["error"]

    def test_merge_keeps_a_common_series_but_does_not_guess_mixed_ones(self, client, tmp_path):
        first = self.imported(client, tmp_path, "first", 1)
        second = self.imported(client, tmp_path, "second", 1)
        third = self.imported(client, tmp_path, "third", 1)
        for name in (first, second):
            assert client.patch(f"/api/datasets/{name}/config",
                                json={"series": "Shared"}).status_code == 200

        same = client.post("/api/datasets/merge", json={
            "names": [first, second], "name": "same_series",
        })
        assert same.status_code == 200, same.text
        assert same.json()["series"] == "Shared"
        assert client.get("/api/datasets/same_series").json()["series"] == "Shared"

        assert client.patch(f"/api/datasets/{third}/config",
                            json={"series": "Other"}).status_code == 200
        mixed = client.post("/api/datasets/merge", json={
            "names": [second, third], "name": "mixed_series",
        })
        assert mixed.status_code == 200, mixed.text
        assert mixed.json()["series"] == ""
        assert client.get("/api/datasets/mixed_series").json()["series"] == ""

    def test_overwrite_keeps_the_target_series_when_sources_disagree(self, client, tmp_path):
        first = self.imported(client, tmp_path, "first", 1)
        second = self.imported(client, tmp_path, "second", 1)
        third = self.imported(client, tmp_path, "third", 1)
        assert client.patch("/api/datasets/first/config",
                            json={"series": "Target Series"}).status_code == 200
        assert client.patch("/api/datasets/second/config",
                            json={"series": "Source Series"}).status_code == 200
        r = client.post("/api/datasets/merge", json={
            "names": [second, third], "name": first, "overwrite": True,
        })
        assert r.status_code == 200, r.text
        assert r.json()["series"] == "Target Series"
        assert client.get(f"/api/datasets/{first}").json()["series"] == "Target Series"


def zip_bytes(entries):
    """An in-memory .zip like the browser uploads (paths inside included)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for path, blob in entries.items():
            z.writestr(path, blob)
    return buf.getvalue()


class TestImportUpload:
    """The browser's way in: folder picker / .zip picker, no server paths."""

    def test_a_picked_folder_uploads_pairs_and_builds(self, client, tmp_path):
        r = client.post("/api/datasets/import/upload", data={"name": "", "trigger": ""},
                        files=[
                            ("files", ("anime2real_v2_start/01.jpg", make_png(),
                                       "image/jpeg")),
                            ("files", ("anime2real_v2_start/01.txt", b"a girl\n",
                                       "text/plain")),
                            ("files", ("anime2real_v2_start/02.jpg", make_png(),
                                       "image/jpeg")),
                        ])
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["name"] == "anime2real_v2_start"
        assert body["imported"] == 2 and body["captioned"] == 1
        ds = server_mod.DATA_DIR / "dataset" / "anime2real_v2_start"
        assert (ds / "0000.txt").read_text().strip() == "a girl"
        rows = [json.loads(line) for line in
                (server_mod.DATA_DIR / "raw" / "anime2real_v2_start" / "meta.jsonl")
                .read_text().splitlines()]
        assert all(row["origin"].startswith("upload:anime2real_v2_start/") for row in rows)

    def test_a_picked_zip_imports_even_with_a_folder_inside(self, client, tmp_path):
        blob = zip_bytes({
            "anime2real_v2_start/01.jpg": make_png(),
            "anime2real_v2_start/01.txt": b"zip caption\n",
            "__MACOSX/._01.jpg": b"junk",
            "anime2real_v2_start/02.jpg": make_png(),
            "anime2real_v2_start/02.txt": b"second\n",
            # zips made on Windows write backslashes; the pair must still land
            "anime2real_v2_start\\03.jpg": make_png(),
            "anime2real_v2_start\\03.txt": b"third\n",
        })
        r = client.post("/api/datasets/import/upload", data={"name": "", "trigger": "a2r"},
                        files=[("files", ("a2r_start.zip", blob, "application/zip"))])
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["name"] == "a2r_start"
        assert body["imported"] == 3 and body["captioned"] == 3
        assert (server_mod.DATA_DIR / "raw" / "a2r_start" / "03.jpg").is_file()
        assert (server_mod.DATA_DIR / "dataset" / "a2r_start" / "0000.txt") \
            .read_text().strip() == "a2r, zip caption"

    def test_an_upload_without_images_is_rejected(self, client):
        r = client.post("/api/datasets/import/upload", data={"name": "nope"},
                        files=[("files", ("readme.txt", b"hello", "text/plain"))])
        assert r.status_code == 400 and "图片" in r.json()["error"]

    def test_a_corrupt_zip_is_rejected(self, client):
        r = client.post("/api/datasets/import/upload", data={"name": "nope"},
                        files=[("files", ("bundle.zip", b"not a zip", "application/zip"))])
        assert r.status_code == 400

    def test_an_upload_refuses_an_existing_name(self, client):
        blob = zip_bytes({"01.jpg": make_png(), "01.txt": b"x"})
        first = client.post("/api/datasets/import/upload", data={"name": "demo"},
                            files=[("files", ("demo.zip", blob, "application/zip"))])
        assert first.status_code == 200
        again = client.post("/api/datasets/import/upload", data={"name": "demo"},
                            files=[("files", ("demo.zip", blob, "application/zip"))])
        assert again.status_code == 409 and "已存在" in again.json()["error"]

    def test_an_upload_can_seed_a_series_that_reads_back(self, client):
        blob = zip_bytes({"01.jpg": make_png(), "01.txt": b"x"})
        r = client.post("/api/datasets/import/upload",
                        data={"name": "upload_series", "series": "Uploaded Series"},
                        files=[("files", ("bundle.zip", blob, "application/zip"))])
        assert r.status_code == 200, r.text
        assert r.json()["series"] == "Uploaded Series"
        cards = client.get("/api/datasets").json()
        assert cards[0]["name"] == "upload_series" and cards[0]["series"] == "Uploaded Series"
        assert client.get("/api/datasets/upload_series").json()["series"] == "Uploaded Series"
