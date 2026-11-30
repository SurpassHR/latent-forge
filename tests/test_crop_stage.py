"""Upscale-first crop: _hr_src -> _hr, raw stays untouched."""

import json

from PIL import Image

from ldp.crop import (crop_upscaled_fractions, ensure_crop_layout,
                      mark_upscaled_crop_done, read_crop_state,
                      restore_upscaled_crop)


def _img(path, size, color=(20, 30, 40)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)


def test_crop_upscaled_writes_hr_and_keeps_raw(tmp_path):
    raw = tmp_path / "raw"
    _img(raw / "a.png", (400, 300), (200, 20, 20))
    _img(raw / "_hr_src" / "a.png", (800, 600), (20, 200, 20))
    entry = crop_upscaled_fractions(raw, "a.png", 0.25, 0.25, 0.5, 0.5)
    assert entry["cropped"] is True
    with Image.open(raw / "a.png") as im:
        assert im.size == (400, 300)
        assert im.getpixel((0, 0)) == (200, 20, 20)
    with Image.open(raw / "_hr" / "a.png") as im:
        assert im.size == (400, 300)
        assert im.getpixel((0, 0)) == (20, 200, 20)
    state = read_crop_state(raw)
    assert state["files"]["a.png"]["source_variant"] == "hr_src"
    assert state["done"] is False


def test_restore_crop_copies_hr_src_back(tmp_path):
    raw = tmp_path / "raw"
    _img(raw / "a.png", (400, 300))
    _img(raw / "_hr_src" / "a.png", (800, 600))
    crop_upscaled_fractions(raw, "a.png", 0.1, 0.1, 0.5, 0.5)
    restore_upscaled_crop(raw, "a.png")
    with Image.open(raw / "_hr" / "a.png") as im:
        assert im.size == (800, 600)


def test_finish_copies_uncropped_sources_and_marks_done(tmp_path):
    raw = tmp_path / "raw"
    _img(raw / "a.png", (400, 300))
    _img(raw / "b.png", (500, 400))
    _img(raw / "_hr_src" / "a.png", (800, 600))
    state = mark_upscaled_crop_done(raw)
    assert state["done"] is True
    assert (raw / "_hr" / "a.png").is_file()
    assert (raw / "_hr" / "b.png").is_file()
    assert read_crop_state(raw)["done"] is True


def test_legacy_hr_is_migrated_to_hr_src(tmp_path):
    raw = tmp_path / "raw"
    _img(raw / "_hr" / "a.png", (900, 700))
    state = ensure_crop_layout(raw)
    assert (raw / "_hr_src" / "a.png").is_file()
    assert state["done"] is True
    assert state["migrated"] is True


def test_fresh_upscale_does_not_count_as_legacy_crop_done(tmp_path):
    raw = tmp_path / "raw"
    _img(raw / "a.png", (400, 300))
    _img(raw / "_hr_src" / "a.png", (800, 600))
    _img(raw / "_hr" / "a.png", (800, 600))
    state = ensure_crop_layout(raw)
    assert state["done"] is False
    assert state["files"]["a.png"]["source_variant"] == "hr_src"


def test_crop_list_keeps_pending_upscale_items_visible(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import server as server_mod

    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    raw = tmp_path / "raw" / "demo"
    _img(raw / "a.png", (400, 300))
    info = tmp_path / "dataset" / "demo"
    info.mkdir(parents=True)
    (info / "dataset_info.json").write_text('{"preset": "sdxl"}')
    client = TestClient(server_mod.app)
    listing = client.get("/api/datasets/demo/crop").json()
    assert listing["items"][0]["upscale_pending"] is True
    assert listing["items"][0]["cropable"] is False
    _img(raw / "_hr_src" / "a.png", (800, 600))
    listing = client.get("/api/datasets/demo/crop").json()
    assert listing["items"][0]["upscale_pending"] is False
    assert listing["items"][0]["cropable"] is True


def test_skip_crop_keeps_source_and_marks_reviewed(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import server as server_mod

    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    raw = tmp_path / "raw" / "demo"
    _img(raw / "a.png", (400, 300))
    _img(raw / "_hr_src" / "a.png", (800, 600))
    client = TestClient(server_mod.app)
    r = client.post("/api/datasets/demo/a.png/crop-skip")
    assert r.status_code == 200, r.text
    assert (raw / "_hr" / "a.png").is_file()
    state = read_crop_state(raw)
    assert state["files"]["a.png"]["skipped"] is True
    assert state["done"] is False


def test_dataset_detail_exposes_effective_upscaled_size(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import server as server_mod

    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    raw = tmp_path / "raw" / "demo"
    _img(raw / "a.png", (400, 300))
    _img(raw / "_hr" / "a.png", (800, 600))
    dataset = tmp_path / "dataset" / "demo"
    dataset.mkdir(parents=True)
    (dataset / "0000.png").write_bytes((raw / "a.png").read_bytes())
    (dataset / "0000.txt").write_text("demo\n")
    (dataset / "items.json").write_text(json.dumps([{
        "file": "0000.png", "src": "a.png", "variant": "src",
        "width": 400, "height": 300, "caption": "demo", "captioned": True,
    }]))
    body = TestClient(server_mod.app).get("/api/datasets/demo").json()
    item = body["items"][0]
    assert item["effective_width"] == 800
    assert item["effective_height"] == 600
    assert item["effective_variant"] == "hr"
    assert item["stale"] is True


def test_crop_api_exposes_source_and_marks_done(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import server as server_mod

    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    raw = tmp_path / "raw" / "demo"
    _img(raw / "a.png", (400, 300), (200, 20, 20))
    _img(raw / "_hr_src" / "a.png", (800, 600), (20, 200, 20))
    client = TestClient(server_mod.app)
    listing = client.get("/api/datasets/demo/crop")
    assert listing.status_code == 200, listing.text
    item = listing.json()["items"][0]
    assert item["source_variant"] == "hr_src"
    assert item["source_url"].endswith("_hr_src/a.png")
    saved = client.post("/api/datasets/demo/a.png/crop",
                        json={"x": 0.25, "y": 0.25, "w": 0.5, "h": 0.5})
    assert saved.status_code == 200, saved.text
    assert saved.json()["size"] == [400, 300]
    with Image.open(raw / "a.png") as im:
        assert im.size == (400, 300)
    done = client.post("/api/datasets/demo/crop-done")
    assert done.status_code == 200, done.text
    assert done.json()["done"] is True


def test_crop_gate_is_skipped_for_a_job_with_upscale_off(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    import server as server_mod

    class FakeJob:
        cfg = type("Cfg", (), {"upscale": False})()
        stage = "caption"
        status = "running"
        crop_done = False

        def save(self):
            pass

    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    raw = tmp_path / "raw" / "demo"
    _img(raw / "a.png", (400, 300))
    dataset = tmp_path / "dataset" / "demo"
    dataset.mkdir(parents=True)
    (dataset / "dataset_info.json").write_text(
        '{"preset": "moss-image", "cfg": {"upscale": false}}')
    monkeypatch.setattr(
        server_mod, "_active_job_for",
        lambda _name: FakeJob())

    client = TestClient(server_mod.app)
    listing = client.get("/api/datasets/demo/crop").json()
    assert listing["upscale_needed"] == 0
    assert listing["items"][0]["upscale_pending"] is False
    done = client.post("/api/datasets/demo/crop-done")
    assert done.status_code == 200, done.text


def test_crop_gate_still_blocks_when_the_job_enabled_upscale(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient
    import server as server_mod

    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    raw = tmp_path / "raw" / "demo"
    _img(raw / "a.png", (400, 300))
    dataset = tmp_path / "dataset" / "demo"
    dataset.mkdir(parents=True)
    (dataset / "dataset_info.json").write_text('{"preset": "moss-image"}')
    monkeypatch.setattr(
        server_mod, "_active_job_for",
        lambda _name: SimpleNamespace(cfg=SimpleNamespace(upscale=True)))

    client = TestClient(server_mod.app)
    listing = client.get("/api/datasets/demo/crop").json()
    assert listing["upscale_needed"] == 1
    assert listing["items"][0]["upscale_pending"] is True
    blocked = client.post("/api/datasets/demo/crop-done")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "upscale_required"
