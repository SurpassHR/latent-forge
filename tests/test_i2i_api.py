"""i2i API: create, import both sides, pair, finalize, build and list."""

from __future__ import annotations

import io
import json
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import server as server_mod


def blob(width=800, height=1000, color=(120, 80, 160)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def gif_blob(width=800, height=1000) -> bytes:
    buf = io.BytesIO()
    Image.effect_noise((width, height), 64).convert("RGB").save(buf, format="GIF")
    return buf.getvalue()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def create_dataset(client, name="pairs"):
    r = client.post("/api/datasets", json={"name": name, "type": "i2i",
                                            "trigger": "pair"})
    assert r.status_code == 200, r.text
    return r.json()


def import_side(client, name, side, files):
    return client.post(
        f"/api/datasets/{name}/i2i/import",
        params={"side": side},
        files=[("files", (filename, data, "image/png")) for filename, data in files],
    )


def test_create_import_pair_finalize_build(client):
    created = create_dataset(client)
    assert created["type"] == "i2i"
    assert created["i2i"]["pairs"] == []

    r = import_side(client, "pairs", "start", [("a.png", blob())])
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == ["a.png"]
    r = import_side(client, "pairs", "end", [("b.png", blob(color=(10, 220, 30)))])
    assert r.status_code == 200, r.text

    listing = client.get("/api/datasets").json()
    card = next(item for item in listing if item["name"] == "pairs")
    assert card["type"] == "i2i"
    assert card["i2i"]["sides"]["start"]["total"] == 1
    assert card["cover"].endswith("/_i2i/inbox/end/b.png")

    r = client.post("/api/datasets/pairs/i2i/pairs", json={"start": "a.png", "end": "b.png"})
    assert r.status_code == 200, r.text
    pair = r.json()["pair"]
    assert pair["id"] == "0001"

    r = client.post("/api/datasets/pairs/i2i/finalize")
    assert r.status_code == 200, r.text
    assert r.json()["pairs"] == 1
    card = next(item for item in client.get("/api/datasets").json()
                if item["name"] == "pairs")
    assert card["cover"].endswith("/raw/pairs/end/b.png")

    # build needs the end caption; write it the way the caption stage does
    end_caps = server_mod.DATA_DIR / "raw" / "pairs" / "end" / "captions.json"
    end_caps.write_text(json.dumps({"b.png": {"caption": "a girl, portrait"}}))
    start_caps = server_mod.DATA_DIR / "raw" / "pairs" / "start" / "captions.json"
    start_caps.write_text(json.dumps({"a.png": {"caption": "anime girl"}}))
    r = client.post("/api/datasets/pairs/i2i/build")
    assert r.status_code == 200, r.text
    assert (server_mod.DATA_DIR / "dataset" / "pairs" / "0000.png").is_file()
    assert (server_mod.DATA_DIR / "dataset" / "pairs" / "0000.txt").read_text().strip() == (
        "pair, a girl, portrait")
    assert (server_mod.DATA_DIR / "dataset" / "pairs" / "_control" / "0000.png").is_file()

    detail = client.get("/api/datasets/pairs").json()
    assert detail["type"] == "i2i"
    assert detail["built"] is True
    assert detail["i2i"]["pairs"][0]["id"] == "0001"
    assert detail["i2i"]["pairs"][0]["start_caption"] == "anime girl"
    assert detail["i2i"]["pairs"][0]["end_caption"] == "a girl, portrait"

    built = server_mod.DATA_DIR / "dataset" / "pairs"
    info = json.loads((built / "dataset_info.json").read_text())
    assert info["control_dir"] == "_control"
    assert server_mod.train_mode_mod.resolve(built, "pairs") == (
        "i2i", "pairs_start")
    server_mod._record_control_dataset(built, "pairs_remote_start")
    recorded = json.loads((built / "dataset_info.json").read_text())
    assert recorded["control_dataset"] == "pairs_remote_start"
    assert server_mod.train_mode_mod.resolve(built, "pairs") == (
        "i2i", "pairs_remote_start")


def test_manual_pair_caption_api_updates_captions_and_instruction(client):
    create_dataset(client)
    import_side(client, "pairs", "start", [("a.png", blob())])
    import_side(client, "pairs", "end", [("b.png", blob(color=(10, 220, 30)))])
    client.post("/api/datasets/pairs/i2i/pairs", json={"start": "a.png", "end": "b.png"})
    client.post("/api/datasets/pairs/i2i/finalize")

    r = client.patch("/api/datasets/pairs/i2i/pairs/0001", json={
        "start_caption": "anime girl, portrait",
        "end_caption": "photo-real girl, portrait",
        "instruction": "Remove the mosaic and restore the hidden detail.",
    })
    assert r.status_code == 200, r.text
    pair = r.json()["i2i"]["pairs"][0]
    assert pair["start_caption"] == "anime girl, portrait"
    assert pair["end_caption"] == "photo-real girl, portrait"
    assert pair["instruction"] == (
        "Remove the mosaic and restore the hidden detail.")
    assert pair["start_captioned"] is True
    assert pair["end_captioned"] is True

    built = client.post("/api/datasets/pairs/i2i/build")
    assert built.status_code == 200, built.text
    assert (server_mod.DATA_DIR / "dataset" / "pairs" / "0000.txt").read_text().strip() == (
        "Remove the mosaic and restore the hidden detail.")

    r = client.patch("/api/datasets/pairs/i2i/pairs/9999", json={"end_caption": "x"})
    assert r.status_code == 404


def test_pair_rejects_aspect_mismatch_and_unpair_returns(client):
    create_dataset(client)
    import_side(client, "pairs", "start", [("a.png", blob())])
    import_side(client, "pairs", "end", [("wide.png", blob(1600, 900))])
    r = client.post("/api/datasets/pairs/i2i/pairs",
                    json={"start": "a.png", "end": "wide.png"})
    assert r.status_code == 400
    assert "长宽比" in r.json()["error"]
    assert client.get("/api/datasets/pairs/i2i").json()["i2i"]["pairs"] == []


def test_unpaired_image_can_be_removed(client):
    create_dataset(client)
    import_side(client, "pairs", "end", [("wide.png", blob(1600, 900))])
    r = client.delete("/api/datasets/pairs/i2i/inbox/end/wide.png")
    assert r.status_code == 200
    state = client.get("/api/datasets/pairs/i2i").json()["i2i"]
    assert state["sides"]["end"]["available"] == []


def test_manual_pair_can_use_a_renamed_cropped_start(client):
    create_dataset(client)
    # The old start is the wrong aspect ratio; the cropped replacement gets
    # the _1 suffix because the inbox already contains 0018.png.
    import_side(client, "pairs", "start", [
        ("0018.png", blob(800, 1000)),
        ("0018.png", blob(1000, 1200, color=(10, 20, 30))),
    ])
    import_side(client, "pairs", "end", [
        ("0018.png", blob(1000, 1200, color=(30, 20, 10))),
    ])
    state = client.get("/api/datasets/pairs/i2i").json()["i2i"]
    starts = {row["file"]: row for row in state["sides"]["start"]["available"]}
    assert "0018.png" in starts and "0018_1.png" in starts

    r = client.post("/api/datasets/pairs/i2i/pairs", json={
        "start": "0018_1.png", "end": "0018.png",
    })
    assert r.status_code == 200, r.text
    assert r.json()["pair"]["start"] == "0018_1.png"
    finalized = client.post("/api/datasets/pairs/i2i/finalize")
    assert finalized.status_code == 200, finalized.text
    assert finalized.json()["pairs"] == 1


def test_create_is_immutable_and_duplicate_is_rejected(client):
    create_dataset(client)
    r = client.post("/api/datasets", json={"name": "pairs", "type": "i2i"})
    assert r.status_code == 409
    r = client.patch("/api/datasets/pairs/config",
                     json={"name": "pairs", "trigger": "new"})
    assert r.status_code == 200
    detail = client.get("/api/datasets/pairs").json()
    assert detail["type"] == "i2i"
    assert detail["trigger"] == "new"


def test_i2i_caption_job_runs_both_sides(client, monkeypatch):
    create_dataset(client)
    import_side(client, "pairs", "start", [("a.png", blob())])
    import_side(client, "pairs", "end", [("b.png", blob(color=(10, 220, 30)))])
    client.post("/api/datasets/pairs/i2i/pairs", json={"start": "a.png", "end": "b.png"})
    client.post("/api/datasets/pairs/i2i/finalize")

    calls = []

    def fake_caption(folder, url, **kwargs):
        calls.append(folder.name)
        (folder / "captions.json").write_text(json.dumps({
            next(p.name for p in folder.iterdir() if p.suffix == ".png"):
                {"caption": folder.name + " content"},
        }))
        kwargs["progress"]({"type": "caption_done", "ok": 1, "failed": 0})

    monkeypatch.setattr(server_mod, "caption_dir", fake_caption)
    monkeypatch.setattr(server_mod.manager, "ensure_server", lambda emit=None: "http://stub/v1")
    monkeypatch.setattr(server_mod.manager, "release_server", lambda: None)
    r = client.post("/api/datasets/pairs/i2i/caption", json={"side": "both"})
    assert r.status_code == 200, r.text
    job = server_mod.manager.jobs[r.json()["job_id"]]
    for _ in range(100):
        if job.status in {"done", "error"}:
            break
        time.sleep(0.02)
    assert job.status == "done", job.error
    assert calls == ["start", "end"]
    state = client.get("/api/datasets/pairs/i2i").json()["i2i"]
    assert state["sides"]["start"]["captioned"] == 1
    assert state["sides"]["end"]["captioned"] == 1


def test_fizgig_upload_uploads_end_and_control(client, monkeypatch):
    create_dataset(client)
    import_side(client, "pairs", "start", [("a.png", blob())])
    import_side(client, "pairs", "end", [("b.png", blob(color=(10, 220, 30)))])
    client.post("/api/datasets/pairs/i2i/pairs", json={"start": "a.png", "end": "b.png"})
    client.post("/api/datasets/pairs/i2i/finalize")
    (server_mod.DATA_DIR / "raw" / "pairs" / "end" / "captions.json").write_text(
        json.dumps({"b.png": {"caption": "a girl"}}))
    assert client.post("/api/datasets/pairs/i2i/build").status_code == 200

    class Uploads:
        def __init__(self):
            self.folders = []

        def upload_dataset(self, zip_path, folder):
            self.folders.append(folder)
            return {"folder": f"/uploads/{folder}", "saved": []}

        def datasets(self):
            return {"datasets": [
                {"name": "pairs", "path": "/uploads/pairs"},
                {"name": "pairs_start", "path": "/uploads/pairs_start"},
            ]}

    fake = Uploads()
    monkeypatch.setattr(server_mod, "_fizgig_client", lambda: fake)
    result = server_mod._fizgig_upload("pairs")
    assert fake.folders == ["pairs", "pairs_start"]
    assert result["control_dataset"]["path"] == "/uploads/pairs_start"


def test_create_i2i_from_two_existing_collections(client):
    raw = server_mod.DATA_DIR / "raw"
    for side in ("demo_start", "demo_end"):
        (raw / side).mkdir(parents=True)
        captions = {}
        for index in range(2):
            name = f"{index:04d}.png"
            (raw / side / name).write_bytes(
                blob(color=(index * 20, 40 if side == "demo_start" else 200, 60)))
            captions[name] = {"caption": f"{side} caption {index}"}
        (raw / side / "captions.json").write_text(json.dumps(captions))
    r = client.post("/api/datasets/i2i/from-collections", json={
        "name": "paired", "start": "demo_start", "end": "demo_end",
        "trigger": "demo",
    })
    assert r.status_code == 200, r.text
    assert len(r.json()["pairs"]) == 2
    assert r.json()["captions_reused"] == 4
    detail = client.get("/api/datasets/paired").json()
    assert detail["type"] == "i2i"
    assert len(detail["i2i"]["pairs"]) == 2
    assert client.post("/api/datasets/paired/i2i/finalize").status_code == 200
    built = client.post("/api/datasets/paired/i2i/build")
    assert built.status_code == 200, built.text
    assert built.json()["info"]["pairs"] == 2


def test_from_collections_can_use_hr_source(client):
    raw = server_mod.DATA_DIR / "raw"
    for side in ("hr_start", "hr_end"):
        (raw / side / "_hr").mkdir(parents=True)
        captions = {}
        for index in range(2):
            name = f"{index:04d}.png"
            (raw / side / "_hr" / name).write_bytes(
                blob(color=(20 + index * 20, 40 if side == "hr_start" else 200, 60)))
            captions[name] = {"caption": f"{side} {index}"}
        (raw / side / "captions.json").write_text(json.dumps(captions))
    r = client.post("/api/datasets/i2i/from-collections", json={
        "name": "hr_pairs", "start": "hr_start", "end": "hr_end",
        "source": "hr",
    })
    assert r.status_code == 200, r.text
    assert len(r.json()["pairs"]) == 2
    assert r.json()["captions_reused"] == 4


def test_add_existing_collections_into_empty_i2i(client):
    create_dataset(client)
    raw = server_mod.DATA_DIR / "raw"
    for side in ("src_start", "src_end"):
        (raw / side).mkdir(parents=True)
        for index in range(2):
            (raw / side / f"{index:04d}.png").write_bytes(
                blob(color=(index * 10, 30 if side == "src_start" else 180, 70)))
    r = client.post("/api/datasets/pairs/i2i/from-collections",
                    json={"start": "src_start", "end": "src_end"})
    assert r.status_code == 200, r.text
    assert len(r.json()["pairs"]) == 2
    assert len(client.get("/api/datasets/pairs/i2i").json()["i2i"]["pairs"]) == 2


def test_i2i_import_rejects_unknown_extension_and_real_gif(client):
    create_dataset(client)
    r = import_side(client, "pairs", "start", [
        ("clip.gif", blob()),
        ("animated.jpg", gif_blob()),
    ])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["imported"] == []
    assert body["skipped"] == {}
    assert len(body["errors"]) == 2
    assert ".gif" in body["errors"][0]["error"]
    assert "不支持" in body["errors"][0]["error"]
    assert "GIF" in body["errors"][1]["error"]
    assert "不支持" in body["errors"][1]["error"]
    inbox = server_mod.DATA_DIR / "raw" / "pairs" / "_i2i" / "inbox" / "start"
    assert not any(path.is_file() for path in inbox.iterdir())
    assert not (inbox / "clip.jpg").exists()
    assert client.get("/api/datasets/pairs/i2i").json()["i2i"]["sides"]["start"]["total"] == 0


def test_dataset_item_upload_uses_shared_image_validation(client):
    ds = server_mod.DATA_DIR / "dataset" / "demo"
    ds.mkdir(parents=True)
    small = io.BytesIO()
    Image.new("RGB", (100, 100), (10, 20, 30)).save(small, format="PNG")

    r = client.post("/api/datasets/demo/items", files=[
        ("files", ("ok.png", blob(), "image/png")),
        ("files", ("clip.gif", blob(), "image/gif")),
        ("files", ("animated.jpg", gif_blob(), "image/jpeg")),
        ("files", ("broken.png", b"<html>nope</html>" * 100, "image/png")),
        ("files", ("tiny.png", small.getvalue(), "image/png")),
    ])

    assert r.status_code == 200, r.text
    body = r.json()
    assert [item["file"] for item in body["created"]] == ["0000.png"]
    reasons = {item["file"]: item["reason"] for item in body["failed"]}
    assert ".gif" in reasons["clip.gif"] and "不支持" in reasons["clip.gif"]
    assert "GIF" in reasons["animated.jpg"] and "不支持" in reasons["animated.jpg"]
    assert reasons["broken.png"] == "不是有效图片"
    assert reasons["tiny.png"] == "分辨率低于 256px"
    assert not (ds / "clip.jpg").exists()
    assert not (ds / "animated.jpg").exists()
