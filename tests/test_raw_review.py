"""Raw-mode image CRUD, reversible staging and stale downstream signals."""

import json

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.build import build_dataset
from tests.test_filters import make_png


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def assembled(tmp_path, name="raw_review"):
    raw = tmp_path / "raw" / name
    raw.mkdir(parents=True)
    for index, color in enumerate(((10, 20, 30), (90, 80, 70), (55, 66, 77))):
        fname = f"img_{index}.jpg"
        (raw / fname).write_bytes(make_png(color=color))
    (raw / "captions.json").write_text(json.dumps({
        "img_0.jpg": {"caption": "first"},
        "img_1.jpg": {"caption": "second"},
        "img_2.jpg": {"caption": "third"},
    }))
    (raw / "meta.jsonl").write_text("\n".join(json.dumps(
        {"file": f"img_{i}.jpg", "tags": ["1girl"], "source": "danbooru"}
    ) for i in range(3)) + "\n")
    out = tmp_path / "dataset" / name
    build_dataset(raw, out, trigger="miku")
    return raw, out


def test_raw_reject_restore_and_listing_are_durable(client, tmp_path):
    raw, _ = assembled(tmp_path)
    (raw / "labels.json").write_text(json.dumps({
        "img_1.jpg": {"verdict": "keep", "note": "keep me"},
    }))

    r = client.post("/api/raw/raw_review/reject", json={"files": ["img_1.jpg"]})
    assert r.status_code == 200, r.text
    assert r.json()["changed"] == ["img_1.jpg"]
    assert r.json()["rejected"] == ["img_1.jpg"]
    assert r.json()["images"] == 2
    assert not (raw / "img_1.jpg").exists()
    assert (raw / "_rejected" / "img_1.jpg").is_file()
    listing = client.get("/api/raw/raw_review").json()
    assert [i["file"] for i in listing["items"]] == ["img_0.jpg", "img_2.jpg"]
    assert listing["rejected"] == ["img_1.jpg"]
    assert listing["rejected_count"] == 1

    restored = client.post("/api/raw/raw_review/restore", json={"files": ["img_1.jpg"]})
    assert restored.status_code == 200, restored.text
    assert restored.json()["restored"] == ["img_1.jpg"]
    assert restored.json()["rejected"] == []
    assert (raw / "img_1.jpg").is_file()
    labels = json.loads((raw / "labels.json").read_text())
    assert labels["img_1.jpg"] == {"verdict": "keep", "note": "keep me"}


def test_raw_reject_is_validated_idempotent_and_never_overwrites(client, tmp_path):
    raw, _ = assembled(tmp_path)
    for bad in ("missing.jpg", "../escape.jpg", "img_0.jpg/../../evil.jpg", "notes.txt"):
        r = client.post("/api/raw/raw_review/reject", json={"files": ["img_0.jpg", bad]})
        assert r.status_code == 404, (bad, r.text)
    assert (raw / "img_0.jpg").is_file()
    assert not (raw / "_rejected").exists()

    assert client.post("/api/raw/raw_review/reject", json={"files": []}).status_code == 400
    first = client.post("/api/raw/raw_review/reject", json={"files": ["img_0.jpg", "img_0.jpg"]})
    assert first.status_code == 200 and first.json()["changed"] == ["img_0.jpg"]
    again = client.post("/api/raw/raw_review/reject", json={"files": ["img_0.jpg"]})
    assert again.status_code == 200 and again.json()["changed"] == []

    active = make_png(color=(250, 1, 1))
    (raw / "img_0.jpg").write_bytes(active)
    conflict = client.post("/api/raw/raw_review/reject", json={"files": ["img_0.jpg"]})
    assert conflict.status_code == 409
    assert (raw / "img_0.jpg").read_bytes() == active
    assert (raw / "_rejected" / "img_0.jpg").is_file()


def test_raw_restore_validates_batch_and_never_overwrites(client, tmp_path):
    raw, _ = assembled(tmp_path)
    client.post("/api/raw/raw_review/reject", json={"files": ["img_0.jpg", "img_1.jpg"]})
    parked = (raw / "_rejected" / "img_0.jpg").read_bytes()
    active = make_png(color=(200, 10, 10))
    (raw / "img_0.jpg").write_bytes(active)
    r = client.post("/api/raw/raw_review/restore",
                    json={"files": ["img_1.jpg", "img_0.jpg"]})
    assert r.status_code == 409
    assert (raw / "_rejected" / "img_1.jpg").is_file()
    assert (raw / "_rejected" / "img_0.jpg").read_bytes() == parked
    assert (raw / "img_0.jpg").read_bytes() == active
    for bad in ("../escape.jpg", "missing.jpg"):
        assert client.post("/api/raw/raw_review/restore",
                           json={"files": [bad]}).status_code == 404


def test_raw_changes_invalidate_derivatives_and_mark_built_dataset_stale(client, tmp_path):
    raw, out = assembled(tmp_path)
    for sub in ("_norm", "_hr", "_hr_src"):
        (raw / sub).mkdir(exist_ok=True)
        (raw / sub / "img_1.jpg").write_bytes(make_png(color=(1, 2, 3)))
    (raw / "_original").mkdir()
    (raw / "_original" / "img_1.jpg").write_bytes(make_png(color=(1, 2, 3)))

    r = client.post("/api/raw/raw_review/reject", json={"files": ["img_1.jpg"]})
    assert r.status_code == 200
    for sub in ("_norm", "_hr", "_hr_src"):
        assert not (raw / sub / "img_1.jpg").exists()
    # The pristine crop backup remains available for restore/crop undo.
    assert (raw / "_original" / "img_1.jpg").is_file()

    detail = client.get("/api/datasets/raw_review").json()
    assert detail["needs_rebuild"] is True and detail["stale"] is True
    assert detail["rejected_raw"] == ["img_1.jpg"]
    assert "已从原图移出" in detail["stale_reason"]
    assert next(i for i in detail["items"] if i["src"] == "img_1.jpg")["stale"] is True
    card = client.get("/api/datasets").json()[0]
    assert card["needs_rebuild"] is True

    # Restoring is allowed too. Pixels are identical again, but discarded
    # derivatives reset crop completion and are regenerated on the next pass.
    assert client.post("/api/raw/raw_review/restore",
                       json={"files": ["img_1.jpg"]}).status_code == 200
    still = client.get("/api/datasets/raw_review").json()
    assert still["rejected_raw"] == []
    assert still["crop_done"] is False
    assert client.post("/api/datasets/raw_review/rebuild", json={}).status_code == 200
    fresh = client.get("/api/datasets/raw_review").json()
    assert fresh["needs_rebuild"] is False and fresh["stale"] is False


def test_raw_additions_still_report_pending_sync_and_stale(client, tmp_path):
    raw, _ = assembled(tmp_path)
    (raw / "new.png").write_bytes(make_png(color=(3, 4, 5)))
    detail = client.get("/api/datasets/raw_review").json()
    assert detail["pending_sync"]["files"] == ["new.png"]
    assert detail["needs_rebuild"] is True
    assert "尚未同步" in detail["stale_reason"]


def test_raw_crop_marks_existing_dataset_item_stale_until_rebuild(client, tmp_path):
    raw, _ = assembled(tmp_path)
    r = client.post("/api/raw/raw_review/img_0.jpg/crop",
                    json={"x": 0, "y": 0, "w": 0.5, "h": 0.5})
    assert r.status_code == 200, r.text
    detail = client.get("/api/datasets/raw_review").json()
    assert detail["needs_rebuild"] is True
    assert next(i for i in detail["items"] if i["src"] == "img_0.jpg")["stale"] is True
    assert "像素已变更" in detail["stale_reason"]
    assert (raw / "_original" / "img_0.jpg").is_file()
    assert client.post("/api/datasets/raw_review/rebuild", json={}).status_code == 200
    assert client.get("/api/datasets/raw_review").json()["needs_rebuild"] is False


def test_dataset_item_delete_rejects_the_raw_source_reversibly(client, tmp_path):
    raw, out = assembled(tmp_path)
    r = client.delete("/api/datasets/raw_review/items/0001.jpg")
    assert r.status_code == 200, r.text
    assert r.json()["raw_rejected"] == "img_1.jpg"
    assert not (out / "0001.jpg").exists()
    assert (raw / "_rejected" / "img_1.jpg").is_file()
    assert not (raw / "img_1.jpg").exists()
    # It no longer appears as pending because the dataset item is gone, and
    # restoring it makes it a recoverable pending addition.
    assert client.post("/api/raw/raw_review/restore",
                       json={"files": ["img_1.jpg"]}).status_code == 200
    detail = client.get("/api/datasets/raw_review").json()
    assert detail["pending_sync"]["files"] == ["img_1.jpg"]


def test_caption_and_crop_actions_warn_instead_of_blocking(client, tmp_path, monkeypatch):
    raw = tmp_path / "raw" / "ungated"
    raw.mkdir(parents=True)
    (raw / "a.jpg").write_bytes(make_png(size=(800, 800), color=(44, 55, 66)))
    (raw / "job.json").write_text(json.dumps({
        "name": "ungated", "status": "done", "stage": "build",
        "params": {"preset": "krea2"},
    }))
    created = []
    monkeypatch.setattr(server_mod.manager, "create", lambda cfg, kind="pipeline", params=None: (
        created.append((kind, params)) or type("J", (), {"id": "tq_fake"})()
    ))
    r = client.post("/api/datasets/ungated/stages/caption",
                    json={"mode": "long"})
    assert r.status_code == 200, r.text
    assert r.json()["warnings"]

    skip = client.post("/api/datasets/ungated/a.jpg/crop-skip")
    assert skip.status_code == 200, skip.text
    assert skip.json()["warnings"]
    done = client.post("/api/datasets/ungated/crop-done")
    assert done.status_code == 200, done.text


def test_job_review_accepts_raw_files_outside_the_topup_snapshot(client, tmp_path):
    raw, _ = assembled(tmp_path)
    job = server_mod.Job("tq_snapshot", None, kind="topup", params={"name": "raw_review"})
    job.status = "review"
    job.review_files = ["img_0.jpg"]
    server_mod.manager.jobs[job.id] = job
    try:
        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert {i["file"] for i in listing["items"]} == {
            "img_0.jpg", "img_1.jpg", "img_2.jpg",
        }
        r = client.post(f"/api/jobs/{job.id}/review/reject",
                        json={"files": ["img_1.jpg"]})
        assert r.status_code == 200, r.text
        assert (raw / "_rejected" / "img_1.jpg").is_file()
        restored = client.post(f"/api/jobs/{job.id}/review/restore",
                               json={"files": ["img_1.jpg"]})
        assert restored.status_code == 200, restored.text
        assert (raw / "img_1.jpg").is_file()
        cropped = client.post(f"/api/jobs/{job.id}/review/img_2.jpg/crop",
                              json={"x": 0, "y": 0, "w": 0.5, "h": 0.5})
        assert cropped.status_code == 200, cropped.text
    finally:
        server_mod.manager.jobs.pop(job.id, None)
