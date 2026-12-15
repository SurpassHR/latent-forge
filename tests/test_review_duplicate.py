"""Duplicate an image from the human review gallery."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.build import append_to_dataset
from tests.test_filters import make_png
from tests.test_stages import stub_caption, stub_fetch, stub_llama, wait_status  # noqa: F401


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def test_duplicate_dataset_item_allocates_next_number_and_copies_caption(
        client, dataset):
    before = (dataset / "0000.jpg").read_bytes()

    r = client.post("/api/datasets/demo/items/0000.jpg/duplicate")

    assert r.status_code == 200, r.text
    created = r.json()["item"]
    assert created["file"] == "0002.jpg"
    assert (dataset / "0002.jpg").read_bytes() == before
    assert (dataset / "0002.txt").read_text() == (dataset / "0000.txt").read_text()
    items = json.loads((dataset / "items.json").read_text())
    assert [item["file"] for item in items] == ["0000.jpg", "0001.png", "0002.jpg"]
    assert items[-1]["caption"] == items[0]["caption"]
    assert items[-1]["src"] == items[0]["src"]
    info = json.loads((dataset / "dataset_info.json").read_text())
    assert (info["images"], info["captioned"], info["uncaptioned"]) == (3, 2, 1)
    assert not list(dataset.glob("*.part"))


def test_duplicate_dataset_item_skips_occupied_numbers_without_overwriting(
        client, dataset):
    occupied = dataset / "0002.jpg"
    occupied.write_bytes(make_png(color=(255, 0, 0)))
    original = occupied.read_bytes()

    r = client.post("/api/datasets/demo/items/0000.jpg/duplicate")

    assert r.status_code == 200, r.text
    assert r.json()["item"]["file"] == "0003.jpg"
    assert occupied.read_bytes() == original


def test_duplicate_dataset_item_allocates_unique_names_concurrently(client, dataset):
    def duplicate():
        return client.post("/api/datasets/demo/items/0000.jpg/duplicate")

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(lambda _: duplicate(), range(8)))

    assert all(response.status_code == 200 for response in responses)
    names = sorted(response.json()["item"]["file"] for response in responses)
    assert names == [f"{index:04d}.jpg" for index in range(2, 10)]
    assert all((dataset / name).is_file() for name in names)
    items = json.loads((dataset / "items.json").read_text())
    info = json.loads((dataset / "dataset_info.json").read_text())
    assert len(items) == 10 == info["images"]
    assert not list(dataset.glob("*.part"))


@pytest.mark.parametrize("file", ["missing.jpg", "../secret.jpg", "..%2Fsecret.jpg"])
def test_duplicate_dataset_item_validates_the_source_path(client, dataset, file):
    r = client.post(f"/api/datasets/demo/items/{file}/duplicate")
    assert r.status_code in (404, 405), r.text
    assert not (dataset.parent.parent / "secret.jpg").exists()
    if file != "missing.jpg":
        # The router refuses encoded slashes, so also exercise the handler's
        # own bare-name check directly.
        direct = server_mod.duplicate_dataset_item("demo", file)
        assert direct.status_code == 404


def test_duplicate_dataset_item_refuses_a_symlink_escape(client, dataset, tmp_path):
    outside = tmp_path / "outside.png"
    outside.write_bytes(make_png(color=(1, 2, 3)))
    link = dataset / "0002.png"
    link.symlink_to(outside)

    r = client.post("/api/datasets/demo/items/0002.png/duplicate")

    assert r.status_code == 404, r.text
    assert not (dataset / "0003.png").exists()
    assert not list(dataset.glob("*.part"))


def test_duplicate_dataset_item_refuses_an_i2i_dataset(client, dataset, tmp_path):
    raw = tmp_path / "raw" / "demo"
    raw.mkdir(parents=True)
    (raw / "i2i.json").write_text(json.dumps({"type": "i2i"}))
    items_before = (dataset / "items.json").read_text()

    r = client.post("/api/datasets/demo/items/0000.jpg/duplicate")

    assert r.status_code == 409, r.text
    assert "i2i" in r.json()["error"]
    assert (dataset / "items.json").read_text() == items_before
    assert not (dataset / "0002.jpg").exists()


def test_duplicate_dataset_item_does_not_follow_a_caption_symlink(client, dataset, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("SECRET FROM OUTSIDE\n")
    (dataset / "0000.txt").unlink()
    (dataset / "0000.txt").symlink_to(outside)

    r = client.post("/api/datasets/demo/items/0000.jpg/duplicate")

    assert r.status_code == 200, r.text
    assert "SECRET" not in (dataset / "0002.txt").read_text()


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
    return job, raw, names


def snapshot_files(root: Path) -> dict[Path, bytes]:
    return {path.relative_to(root): path.read_bytes()
            for path in root.rglob("*") if path.is_file()}


def test_duplicate_review_item_appears_in_the_current_round(
        client, stub_fetch, stub_caption, stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "duplicate_review")
    captions = raw / "captions.json"
    captions.write_text(json.dumps({
        names[0]: {"caption": "the same caption", "source": "fixture"},
    }))

    r = client.post(f"/api/jobs/{job.id}/review/{names[0]}/duplicate")

    assert r.status_code == 200, r.text
    created = r.json()["item"]
    assert created["file"] != names[0]
    assert (raw / created["file"]).read_bytes() == (raw / names[0]).read_bytes()
    saved_captions = json.loads(captions.read_text())
    assert saved_captions[created["file"]]["caption"] == "the same caption"
    listing = client.get(f"/api/jobs/{job.id}/review").json()
    assert created["file"] in {item["file"] for item in listing["items"]}
    assert not list(raw.glob("*.part"))

def test_duplicate_review_image_keeps_crop_state_and_original(
        client, stub_fetch, stub_caption, stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "duplicate_cropped")
    source = raw / names[0]
    original = source.read_bytes()
    r = client.post(f"/api/jobs/{job.id}/review/{names[0]}/crop",
                    json={"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5})
    assert r.status_code == 200, r.text
    cropped = source.read_bytes()
    assert cropped != original

    r = client.post(f"/api/jobs/{job.id}/review/{names[0]}/duplicate")

    assert r.status_code == 200, r.text
    created = r.json()["item"]
    assert created["cropped"] is True
    assert created["width"] and created["height"]
    assert (raw / created["file"]).read_bytes() == cropped
    journal = json.loads((raw / "crops.json").read_text())
    assert journal[created["file"]]["size"] == [created["width"], created["height"]]
    assert (raw / "_original" / created["file"]).read_bytes() == original
    restored = client.delete(f"/api/jobs/{job.id}/review/{created['file']}/crop")
    assert restored.status_code == 200, restored.text
    assert (raw / created["file"]).read_bytes() == original


def test_duplicate_review_image_updates_an_assembled_dataset_manifest(
        client, stub_fetch, stub_caption, stub_llama, tmp_path):  # noqa: F811
    job, raw, names = start_review_job(client, "duplicate_review_dataset")
    dataset_dir = tmp_path / "dataset" / "duplicate_review_dataset"
    dataset_dir.mkdir(parents=True)
    (dataset_dir / "0000.jpg").write_bytes(make_png(color=(8, 8, 8)))
    (dataset_dir / "0000.txt").write_text("miku, existing\n")
    (dataset_dir / "items.json").write_text(json.dumps([
        {"file": "0000.jpg", "src": "old.png", "tags": [],
         "caption": "existing", "captioned": True},
    ]))
    (dataset_dir / "dataset_info.json").write_text(json.dumps(
        {"images": 1, "captioned": 1, "uncaptioned": 0, "trigger": "miku"}))
    (raw / "captions.json").write_text(json.dumps({
        names[0]: {"caption": "copied description"},
    }))

    r = client.post(f"/api/jobs/{job.id}/review/{names[0]}/duplicate")

    assert r.status_code == 200, r.text
    raw_item = r.json()["item"]
    dataset_item = r.json()["dataset_item"]
    assert dataset_item["file"] == "0001.png"
    assert dataset_item["src"] == raw_item["file"]
    assert dataset_item["caption"] == "copied description"
    assert (dataset_dir / "0001.png").read_bytes() == (raw / raw_item["file"]).read_bytes()
    assert (dataset_dir / "0001.txt").read_text() == "miku, copied description\n"
    items = json.loads((dataset_dir / "items.json").read_text())
    info = json.loads((dataset_dir / "dataset_info.json").read_text())
    assert [item["file"] for item in items] == ["0000.jpg", "0001.png"]
    assert (info["images"], info["captioned"], info["uncaptioned"]) == (2, 2, 0)
    assert append_to_dataset(raw, dataset_dir, [raw_item["file"]], trigger="miku") == []
    assert not list(dataset_dir.glob("*.part"))


def test_duplicate_review_image_leaves_nothing_when_metadata_read_fails(
        client, stub_fetch, stub_caption, stub_llama, monkeypatch):  # noqa: F811
    job, raw, names = start_review_job(client, "duplicate_meta_failure")
    before = {path.name for path in raw.iterdir() if path.is_file()}

    def broken(_raw_dir):
        raise OSError("metadata unavailable")

    monkeypatch.setattr(server_mod, "_meta_rows", broken)
    r = client.post(f"/api/jobs/{job.id}/review/{names[0]}/duplicate")

    assert r.status_code == 400, r.text
    after = {path.name for path in raw.iterdir() if path.is_file()}
    assert after == before
    assert not list(raw.glob("*.part"))


def test_rejected_review_item_cannot_be_duplicated(
        client, stub_fetch, stub_caption, stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "duplicate_rejected")
    assert client.post(f"/api/jobs/{job.id}/review/reject",
                       json={"files": [names[0]]}).status_code == 200

    r = client.post(f"/api/jobs/{job.id}/review/{names[0]}/duplicate")

    assert r.status_code == 409, r.text
    assert "已排除" in r.json()["error"]
    assert not (raw / names[0]).exists()


def test_duplicate_review_item_rejects_path_traversal(
        client, stub_fetch, stub_caption, stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "duplicate_review_path")
    for bad in ("../job.json", "..%2Fjob.json"):
        r = client.post(f"/api/jobs/{job.id}/review/{bad}/duplicate")
        assert r.status_code in (404, 405), r.text
        direct = server_mod.duplicate_review_item(job.id, bad)
        assert direct.status_code in (400, 404)
    assert not list(raw.glob("*.part"))


def test_duplicate_review_image_rolls_back_raw_metadata_on_publish_failure(
        client, stub_fetch, stub_caption, stub_llama, monkeypatch):  # noqa: F811
    job, raw, names = start_review_job(client, "duplicate_raw_rollback")
    source = raw / names[0]
    cropped = client.post(f"/api/jobs/{job.id}/review/{names[0]}/crop",
                          json={"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5})
    assert cropped.status_code == 200, cropped.text
    (raw / "captions.json").write_text(json.dumps({
        names[0]: {"caption": "shared caption", "mode": "long"},
        "untouched.png": {"caption": "stay"},
    }, ensure_ascii=False, indent=1))
    before_raw = snapshot_files(raw)
    before_review = list(job.review_files or [])
    before_deleted = list(job.deleted)
    real_replace = server_mod.os.replace
    failed = False

    def fail_on_crops(src, dst):
        nonlocal failed
        if Path(dst).name == "crops.json" and not failed:
            failed = True
            raise OSError("injected crops publish failure")
        return real_replace(src, dst)

    monkeypatch.setattr(server_mod.os, "replace", fail_on_crops)
    response = client.post(f"/api/jobs/{job.id}/review/{names[0]}/duplicate")

    assert response.status_code == 400, response.text
    assert "复制失败" in response.json()["error"]
    assert snapshot_files(raw) == before_raw
    assert list(job.review_files or []) == before_review
    assert list(job.deleted) == before_deleted
    assert not list(raw.rglob("*.part"))


def test_duplicate_review_image_rolls_back_raw_and_dataset_on_clone_failure(
        client, stub_fetch, stub_caption, stub_llama, tmp_path, monkeypatch):  # noqa: F811
    job, raw, names = start_review_job(client, "duplicate_clone_rollback")
    source = raw / names[0]
    cropped = client.post(f"/api/jobs/{job.id}/review/{names[0]}/crop",
                          json={"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5})
    assert cropped.status_code == 200, cropped.text
    (raw / "captions.json").write_text(json.dumps({
        names[0]: {"caption": "copied description"},
    }, ensure_ascii=False))

    dataset_dir = tmp_path / "dataset" / "duplicate_clone_rollback"
    dataset_dir.mkdir(parents=True)
    (dataset_dir / "0000.jpg").write_bytes(make_png(color=(8, 8, 8)))
    (dataset_dir / "0000.txt").write_text("miku, existing\n")
    (dataset_dir / "items.json").write_text(json.dumps([
        {"file": "0000.jpg", "src": "old.png", "tags": [],
         "caption": "existing", "captioned": True},
    ]))
    (dataset_dir / "dataset_info.json").write_text(json.dumps(
        {"images": 1, "captioned": 1, "uncaptioned": 0, "trigger": "miku"},
        ensure_ascii=False, indent=2) + "\n")

    before_raw = snapshot_files(raw)
    before_dataset = snapshot_files(dataset_dir)
    before_review = list(job.review_files or [])
    real_replace = server_mod.os.replace
    failed = False

    def fail_dataset_info(src, dst):
        nonlocal failed
        if Path(dst) == dataset_dir / "dataset_info.json" and not failed:
            failed = True
            raise OSError("injected dataset manifest failure")
        return real_replace(src, dst)

    monkeypatch.setattr(server_mod.os, "replace", fail_dataset_info)
    response = client.post(f"/api/jobs/{job.id}/review/{names[0]}/duplicate")

    assert response.status_code == 400, response.text
    assert snapshot_files(raw) == before_raw
    assert snapshot_files(dataset_dir) == before_dataset
    assert list(job.review_files or []) == before_review
    assert not list(raw.rglob("*.part"))
    assert not list(dataset_dir.rglob("*.part"))


def test_duplicate_review_image_copies_metadata_caption_and_crop_concurrently(
        client, stub_fetch, stub_caption, stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "duplicate_review_concurrent")
    source = raw / names[0]
    original_bytes = source.read_bytes()
    cropped = client.post(f"/api/jobs/{job.id}/review/{names[0]}/crop",
                          json={"x": 0.1, "y": 0.1, "w": 0.5, "h": 0.5})
    assert cropped.status_code == 200, cropped.text
    (raw / "captions.json").write_text(json.dumps({
        names[0]: {"caption": "shared caption", "mode": "long"},
    }, ensure_ascii=False))
    source_row = next(row for row in server_mod._meta_rows(raw)
                      if row.get("file") == names[0])

    def duplicate(_index):
        return TestClient(server_mod.app).post(
            f"/api/jobs/{job.id}/review/{names[0]}/duplicate")

    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(duplicate, range(6)))
    assert all(response.status_code == 200 for response in responses), \
        [response.text for response in responses if response.status_code != 200]

    created = sorted(response.json()["item"]["file"] for response in responses)
    assert len(created) == len(set(created)) == 6
    assert all(len(Path(name).stem) == 4 for name in created)
    rows = {row.get("file"): row for row in server_mod._meta_rows(raw)}
    captions = json.loads((raw / "captions.json").read_text())
    crops = server_mod.read_crops(raw)
    for name in created:
        assert (raw / name).read_bytes() == source.read_bytes()
        assert (raw / "_original" / name).read_bytes() == original_bytes
        assert rows[name]["post_id"] == f"{source_row['post_id']}:duplicate"
        assert captions[name]["caption"] == "shared caption"
        assert crops[name]["dropped_variants"] == []
    listing = client.get(f"/api/jobs/{job.id}/review").json()
    assert set(created).issubset({item["file"] for item in listing["items"]})
    if job.review_files is not None:
        assert set(created).issubset(set(job.review_files))
    assert not list(raw.rglob("*.part"))
