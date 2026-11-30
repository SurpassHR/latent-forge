"""Modal launch instances: CRUD over the API and the flat-file migration."""

import json

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.modal_runtime import load_config


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def test_flat_modal_config_becomes_one_instance(client, tmp_path):
    (tmp_path / "modal.json").write_text(json.dumps({
        "project_dir": "/projects/modal-fizgig", "app_name": "custom-app",
        "gpu": "A10G", "auto_stop": False,
    }))
    payload = client.get("/api/modal/instances").json()
    assert [item["id"] for item in payload["instances"]] == ["md_default"]
    instance = payload["instances"][0]
    assert instance["name"] == "默认"
    assert instance["project_dir"] == "/projects/modal-fizgig"
    assert instance["app_name"] == "custom-app"
    assert instance["gpu"] == "A10G"
    assert instance["auto_stop"] is False
    # Readers still see one flat configuration.
    assert load_config(tmp_path)["app_name"] == "custom-app"


def test_modal_instance_crud(client, tmp_path):
    created = client.post("/api/modal/instances", json={
        "name": "A10G 训练", "project_dir": "/projects/modal-fizgig",
        "gpu": "A10G", "auto_stop": False, "min_containers": 1,
    })
    assert created.status_code == 200, created.text
    instance = next(item for item in created.json()["instances"]
                    if item["name"] == "A10G 训练")
    assert instance["auto_stop"] is False
    assert instance["app_file"] == "app.py"

    selected = client.post(f"/api/modal/instances/{instance['id']}/select", json={})
    assert selected.status_code == 200
    assert selected.json()["active_id"] == instance["id"]
    assert load_config(tmp_path)["gpu"] == "A10G"

    updated = client.patch(f"/api/modal/instances/{instance['id']}",
                           json={"gpu": "L4", "auto_stop": True})
    assert updated.status_code == 200, updated.text
    edited = next(item for item in updated.json()["instances"]
                  if item["id"] == instance["id"])
    assert edited["gpu"] == "L4"
    assert edited["auto_stop"] is True
    assert edited["project_dir"] == "/projects/modal-fizgig"
    assert load_config(tmp_path)["gpu"] == "L4"

    second = client.post("/api/modal/instances", json={"name": "备用", "gpu": "L4"})
    assert [item["name"] for item in second.json()["instances"]].count("备用") == 1

    removed = client.delete(f"/api/modal/instances/{instance['id']}")
    assert removed.status_code == 200
    assert all(item["id"] != instance["id"] for item in removed.json()["instances"])


def test_first_modal_instance_replaces_the_untouched_default(client):
    created = client.post("/api/modal/instances", json={
        "name": "A10G", "gpu": "A10G", "project_dir": "/tmp/does-not-exist",
    })
    assert [item["name"] for item in created.json()["instances"]] == ["A10G"]


def test_last_modal_instance_cannot_be_deleted(client):
    active_id = client.get("/api/modal/instances").json()["active_id"]
    assert client.delete(f"/api/modal/instances/{active_id}").status_code == 400


def test_modal_instance_check_does_not_switch_instances(client):
    created = client.post("/api/modal/instances", json={
        "name": "坏路径", "project_dir": "/tmp/definitely-missing-modal-fizgig",
    })
    instance = next(item for item in created.json()["instances"]
                    if item["name"] == "坏路径")
    active_before = created.json()["active_id"]
    checked = client.post(f"/api/modal/instances/{instance['id']}/check")
    assert checked.status_code == 200
    assert checked.json()["configured"] is False
    assert checked.json()["project_exists"] is False
    assert client.get("/api/modal/instances").json()["active_id"] == active_before


def test_modal_instance_errors_are_explicit(client):
    assert client.patch("/api/modal/instances/nope", json={"gpu": "L4"}).status_code == 404
    assert client.delete("/api/modal/instances/nope").status_code == 404
    assert client.post("/api/modal/instances/nope/select", json={}).status_code == 404
    assert client.post("/api/modal/instances/nope/check").status_code == 404
