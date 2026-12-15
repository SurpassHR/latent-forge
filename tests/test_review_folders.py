"""Virtual review folders are metadata-only and never become disk directories."""

from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import zipfile

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from tests.test_filters import make_png


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def make_raw(tmp_path: Path, name: str = "demo", files=("a.jpg", "b.jpg")) -> Path:
    raw = tmp_path / "raw" / name
    raw.mkdir(parents=True)
    rows = []
    for index, file in enumerate(files):
        (raw / file).write_bytes(make_png(color=(20 + index, 40, 60)))
        rows.append({"file": file, "source": "fixture", "tags": []})
    (raw / "meta.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return raw


def make_dataset(tmp_path: Path, name: str = "demo") -> Path:
    ds = tmp_path / "dataset" / name
    ds.mkdir(parents=True)
    (ds / "0000.jpg").write_bytes(make_png(color=(10, 20, 30)))
    (ds / "0000.txt").write_text("miku, portrait\n")
    (ds / "0001.png").write_bytes(make_png(color=(90, 90, 90)))
    (ds / "0001.txt").write_text("miku, sunset\n")
    (ds / "dataset_info.json").write_text(json.dumps({
        "images": 2, "trigger": "miku", "captioned": 2,
        "cfg": {"name": name, "trigger": "miku"},
    }), encoding="utf-8")
    (ds / "items.json").write_text(json.dumps([
        {"file": "0000.jpg", "src": "a.jpg", "tags": [],
         "caption": "portrait", "captioned": True},
        {"file": "0001.png", "src": "b.png", "tags": [],
         "caption": "sunset", "captioned": True},
    ]), encoding="utf-8")
    return ds


def folders(client: TestClient, name: str = "demo") -> dict:
    response = client.get(f"/api/review/{name}/folders")
    assert response.status_code == 200, response.text
    return response.json()


def create_folder(client: TestClient, name: str, folder_name: str) -> dict:
    response = client.post(f"/api/review/{name}/folders", json={"name": folder_name})
    assert response.status_code == 200, response.text
    return response.json()


def test_folder_crud_move_filter_state_and_metadata_round_trip(client, tmp_path):
    raw = make_raw(tmp_path)

    initial = folders(client)
    assert initial["folders"] == []
    assert initial["assignments"] == {}
    assert initial["unfiled_id"] == "unfiled"

    created = create_folder(client, "demo", "角色 近景")
    folder = created["folders"][0]
    assert folder["name"] == "角色 近景"
    assert folder["id"].startswith("vf_")
    # Chinese names stay in JSON metadata; they never become directory names.
    assert not (tmp_path / "review" / "demo" / "角色 近景").exists()

    moved = client.post("/api/review/demo/folders/move", json={
        "folder_id": folder["id"], "files": ["a.jpg", "b.jpg"],
    })
    assert moved.status_code == 200, moved.text
    assert moved.json()["assignments"] == {
        "a.jpg": folder["id"], "b.jpg": folder["id"],
    }

    renamed = client.patch(f"/api/review/demo/folders/{folder['id']}", json={"name": "人物"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["folders"][0]["name"] == "人物"

    fresh = TestClient(server_mod.app).get("/api/review/demo/folders").json()
    assert fresh["folders"][0]["name"] == "人物"
    assert fresh["assignments"] == moved.json()["assignments"]

    unfiled = client.post("/api/review/demo/folders/move", json={
        "folder_id": "unfiled", "files": ["a.jpg"],
    })
    assert unfiled.status_code == 200, unfiled.text
    assert unfiled.json()["assignments"] == {"b.jpg": folder["id"]}

    metadata = tmp_path / "review" / "demo" / "folders.json"
    payload = json.loads(metadata.read_text())
    assert payload["schema"] == 1 and payload["dataset"] == "demo"
    assert payload["folders"][0]["name"] == "人物"
    assert not list(metadata.parent.glob("*.part"))
    assert (raw / "a.jpg").is_file() and (raw / "b.jpg").is_file()

    deleted = client.delete(f"/api/review/demo/folders/{folder['id']}")
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["folders"] == []
    assert deleted.json()["assignments"] == {}
    # Deletion ungroups; it must never remove media.
    assert (raw / "a.jpg").is_file() and (raw / "b.jpg").is_file()


def test_missing_and_corrupt_metadata_degrade_to_unfiled_without_blocking(client, tmp_path):
    raw = make_raw(tmp_path)
    review_dir = tmp_path / "review" / "demo"
    review_dir.mkdir(parents=True)
    (review_dir / "folders.json").write_text("{broken", encoding="utf-8")

    response = client.get("/api/review/demo/folders")
    assert response.status_code == 200
    assert response.json()["folders"] == []
    assert response.json()["assignments"] == {}
    assert response.json()["degraded"] is True

    # The damaged file is retained for diagnosis, but review actions still work.
    created = create_folder(client, "demo", "Recovered")
    assert created["degraded"] is False
    assert created["folders"][0]["name"] == "Recovered"
    assert any(path.name != "folders.json" for path in review_dir.iterdir())
    assert (raw / "a.jpg").is_file()


def test_dangling_assignments_are_pruned_on_read(client, tmp_path):
    raw = make_raw(tmp_path)
    folder = create_folder(client, "demo", "Keep")["folders"][0]
    assert client.post("/api/review/demo/folders/move", json={
        "folder_id": folder["id"], "files": ["a.jpg", "b.jpg"],
    }).status_code == 200

    (raw / "b.jpg").unlink()
    state = folders(client)
    assert state["assignments"] == {"a.jpg": folder["id"]}
    payload = json.loads((tmp_path / "review" / "demo" / "folders.json").read_text())
    assert payload["assignments"] == {"a.jpg": folder["id"]}


def test_duplicate_and_delete_sync_dataset_folder_references(client, tmp_path):
    ds = make_dataset(tmp_path)
    folder = create_folder(client, "demo", "Portrait")["folders"][0]
    assert client.post("/api/review/demo/folders/move", json={
        "folder_id": folder["id"], "files": ["0000.jpg"],
    }).status_code == 200

    duplicated = client.post("/api/datasets/demo/items/0000.jpg/duplicate")
    assert duplicated.status_code == 200, duplicated.text
    new_file = duplicated.json()["item"]["file"]
    state = folders(client)
    assert state["assignments"]["0000.jpg"] == folder["id"]
    assert state["assignments"][new_file] == folder["id"]
    assert (ds / new_file).is_file()

    assert client.delete("/api/datasets/demo/items/0000.jpg").status_code == 200
    state = folders(client)
    assert "0000.jpg" not in state["assignments"]
    assert state["assignments"][new_file] == folder["id"]


def test_duplicate_review_item_carries_its_virtual_folder(client, tmp_path):
    make_raw(tmp_path)
    job = server_mod.Job(
        "tq_folders_duplicate",
        server_mod.JobConfig(
            name="demo",
            sources=[{"name": "danbooru", "tags": "fixture"}],
            limit=2,
        ),
    )
    job.status = "review"
    job.review_files = ["a.jpg", "b.jpg"]
    server_mod.manager.jobs[job.id] = job
    folder = create_folder(client, "demo", "Review Copy")["folders"][0]
    assert client.post("/api/review/demo/folders/move", json={
        "folder_id": folder["id"], "files": ["a.jpg"],
    }).status_code == 200

    duplicated = client.post(f"/api/jobs/{job.id}/review/a.jpg/duplicate")

    assert duplicated.status_code == 200, duplicated.text
    new_file = duplicated.json()["item"]["file"]
    state = folders(client)
    assert state["assignments"] == {
        "a.jpg": folder["id"], new_file: folder["id"],
    }


def test_dataset_rename_moves_virtual_folder_metadata_without_real_dirs(client, tmp_path):
    make_raw(tmp_path)
    folder = create_folder(client, "demo", "人物")["folders"][0]
    assert client.post("/api/review/demo/folders/move", json={
        "folder_id": folder["id"], "files": ["a.jpg"],
    }).status_code == 200

    renamed = client.patch("/api/datasets/demo/config", json={"name": "renamed"})
    assert renamed.status_code == 200, renamed.text
    assert client.get("/api/review/demo/folders").status_code == 404
    state = folders(client, "renamed")
    assert state["dataset"] == "renamed"
    assert state["folders"][0]["name"] == "人物"
    assert state["assignments"] == {"a.jpg": folder["id"]}
    assert not (tmp_path / "review" / "renamed" / "人物").exists()


def test_deleting_the_last_dataset_and_raw_record_drops_review_grouping(client, tmp_path):
    make_raw(tmp_path)
    create_folder(client, "demo", "Temporary")
    assert (tmp_path / "review" / "demo" / "folders.json").is_file()

    response = client.delete("/api/raw/demo")

    assert response.status_code == 200, response.text
    assert not (tmp_path / "review" / "demo" / "folders.json").exists()
    assert client.get("/api/review/demo/folders").status_code == 404


def test_concurrent_folder_creates_do_not_lose_updates(client, tmp_path):
    make_raw(tmp_path)

    def create(index: int):
        return TestClient(server_mod.app).post(
            "/api/review/demo/folders", json={"name": f"folder-{index:02d}"})

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(create, range(16)))
    assert all(response.status_code == 200 for response in responses), \
        [response.text for response in responses if response.status_code != 200]

    state = folders(client)
    assert len(state["folders"]) == 16
    assert len({folder["id"] for folder in state["folders"]}) == 16
    assert not list((tmp_path / "review" / "demo").glob("*.part"))


def test_concurrent_moves_keep_every_assignment(client, tmp_path):
    files = [f"image-{index:02d}.jpg" for index in range(16)]
    make_raw(tmp_path, files=files)
    folder_ids = [create_folder(client, "demo", f"batch-{index}")["folders"][-1]["id"]
                  for index in range(4)]

    def move(index: int):
        return TestClient(server_mod.app).post("/api/review/demo/folders/move", json={
            "files": [files[index]],
            "folder_id": folder_ids[index % len(folder_ids)],
        })

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(move, range(len(files))))
    assert all(response.status_code == 200 for response in responses)

    state = folders(client)
    assert set(state["assignments"]) == set(files)
    assert state["assignments"][files[0]] == folder_ids[0]
    assert state["assignments"][files[-1]] == folder_ids[3]


def test_dataset_export_remains_flat_and_omits_folder_metadata(client, tmp_path):
    make_dataset(tmp_path)
    folder = create_folder(client, "demo", "Nested Looking")["folders"][0]
    assert client.post("/api/review/demo/folders/move", json={
        "folder_id": folder["id"], "files": ["0000.jpg", "0001.png"],
    }).status_code == 200

    response = client.get("/api/datasets/demo/export")
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
    assert sorted(names) == ["0000.jpg", "0000.txt", "0001.png", "0001.txt"]
    assert all("/" not in name and "\\" not in name for name in names)
    assert not any("folders.json" in name for name in names)
    # The virtual folder never became a directory on disk.
    assert not (tmp_path / "review" / "demo" / "Nested Looking").exists()


def test_folder_api_rejects_paths_and_unknown_items(client, tmp_path):
    make_raw(tmp_path)
    folder = create_folder(client, "demo", "Valid")["folders"][0]

    assert client.get("/api/review/..%2Fetc/folders").status_code in (404, 422)
    assert client.post("/api/review/demo/folders/move", json={
        "folder_id": folder["id"], "files": ["../escape.jpg"],
    }).status_code == 404
    assert client.post("/api/review/demo/folders/move", json={
        "folder_id": "vf_missing", "files": ["a.jpg"],
    }).status_code == 404


def test_failed_dataset_duplicate_does_not_copy_folder_membership(
        client, tmp_path, monkeypatch):
    ds = make_dataset(tmp_path)
    make_raw(tmp_path)
    folder = create_folder(client, "demo", "Portrait")["folders"][0]
    assert client.post("/api/review/demo/folders/move", json={
        "folder_id": folder["id"], "files": ["0000.jpg"],
    }).status_code == 200
    before_state = folders(client)
    before_items = (ds / "items.json").read_bytes()
    before_info = (ds / "dataset_info.json").read_bytes()
    real_replace = server_mod.os.replace
    failed = False

    def fail_dataset_info(src, dst):
        nonlocal failed
        if Path(dst) == ds / "dataset_info.json" and not failed:
            failed = True
            raise OSError("injected dataset manifest failure")
        return real_replace(src, dst)

    monkeypatch.setattr(server_mod.os, "replace", fail_dataset_info)
    response = client.post("/api/datasets/demo/items/0000.jpg/duplicate")

    assert response.status_code == 400, response.text
    assert (ds / "items.json").read_bytes() == before_items
    assert (ds / "dataset_info.json").read_bytes() == before_info
    assert not (ds / "0002.jpg").exists()
    assert not (ds / "0002.txt").exists()
    assert folders(client) == before_state
    assert not list(ds.rglob("*.part"))
    assert not list((tmp_path / "review" / "demo").rglob("*.part"))


def test_concurrent_dataset_duplicates_all_carry_folder_membership(client, tmp_path):
    ds = make_dataset(tmp_path)
    folder = create_folder(client, "demo", "Portrait")["folders"][0]
    assert client.post("/api/review/demo/folders/move", json={
        "folder_id": folder["id"], "files": ["0000.jpg"],
    }).status_code == 200

    def duplicate(_index):
        return TestClient(server_mod.app).post(
            "/api/datasets/demo/items/0000.jpg/duplicate")

    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(duplicate, range(6)))
    assert all(response.status_code == 200 for response in responses), \
        [response.text for response in responses if response.status_code != 200]

    new_files = sorted(response.json()["item"]["file"] for response in responses)
    assert len(new_files) == len(set(new_files)) == 6
    assert all((ds / name).is_file() for name in new_files)
    state = folders(client)
    assert state["assignments"]["0000.jpg"] == folder["id"]
    assert all(state["assignments"].get(name) == folder["id"] for name in new_files)
    assert not list(ds.rglob("*.part"))
    assert not list((tmp_path / "review" / "demo").rglob("*.part"))

