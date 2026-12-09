"""Named ComfyUI instances: CRUD, active selection and the flat-file migration."""

import json

import pytest
from fastapi.testclient import TestClient

import server as server_mod


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def test_comfyui_instance_crud_and_active_selection(client):
    created = client.post("/api/comfyui/instances", json={
        "name": "Local T4", "url": "http://127.0.0.1:8188/", "proxy_token": "secret-a",
        "workflow": "/tmp/flow.json", "max_short_edge": 1024,
    })
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["url"] == "http://127.0.0.1:8188"
    assert body["has_proxy_token"] is True
    assert body["workflow"] == "/tmp/flow.json"
    assert body["max_short_edge"] == 1024
    instance = body["instances"][0]
    assert instance["name"] == "Local T4"
    assert instance["has_proxy_token"] is True
    assert "secret-a" not in created.text

    # Saving a connection means "use it now".
    second = client.post("/api/comfyui/instances", json={
        "name": "Remote", "url": "https://comfy.example.run", "proxy_token": "secret-b",
    })
    assert second.status_code == 200
    assert len(second.json()["instances"]) == 2
    assert second.json()["active_id"] == second.json()["instances"][1]["id"]
    assert second.json()["url"] == "https://comfy.example.run"

    duplicate = client.post("/api/comfyui/instances",
                            json={"url": "https://comfy.example.run"})
    assert duplicate.status_code == 409

    selected = client.post(f"/api/comfyui/instances/{instance['id']}/select", json={})
    assert selected.status_code == 200
    assert selected.json()["active_id"] == instance["id"]
    assert selected.json()["url"] == "http://127.0.0.1:8188"

    updated = client.patch(f"/api/comfyui/instances/{instance['id']}", json={
        "name": "Edited", "url": "http://127.0.0.1:8190", "max_short_edge": 1536,
    })
    assert updated.status_code == 200, updated.text
    edited = next(item for item in updated.json()["instances"] if item["id"] == instance["id"])
    assert edited["name"] == "Edited"
    assert edited["max_short_edge"] == 1536
    assert edited["workflow"] == "/tmp/flow.json"
    assert updated.json()["url"] == "http://127.0.0.1:8190"

    removed = client.delete(f"/api/comfyui/instances/{instance['id']}")
    assert removed.status_code == 200
    assert [item["name"] for item in removed.json()["instances"]] == ["Remote"]
    assert removed.json()["url"] == "https://comfy.example.run"


def test_last_comfyui_instance_cannot_be_deleted(client):
    client.post("/api/comfyui/instances", json={"url": "http://127.0.0.1:8188"})
    active_id = client.get("/api/comfyui").json()["active_id"]
    assert client.delete(f"/api/comfyui/instances/{active_id}").status_code == 400
    assert len(client.get("/api/comfyui").json()["instances"]) == 1


def test_flat_comfyui_file_becomes_one_instance(client, tmp_path):
    (tmp_path / "comfyui.json").write_text(json.dumps({
        "url": "https://old.example.run/", "proxy_token": "old-secret",
        "workflow": "/tmp/flow.json", "max_short_edge": 1536,
    }))
    config = client.get("/api/comfyui").json()
    assert config["url"] == "https://old.example.run"
    assert config["max_short_edge"] == 1536
    assert config["workflow"] == "/tmp/flow.json"
    assert [item["id"] for item in config["instances"]] == ["ep_default"]
    assert config["instances"][0]["has_proxy_token"] is True
    assert "old-secret" not in json.dumps(config)


def test_saved_comfyui_endpoints_become_instances(client, tmp_path):
    (tmp_path / "comfyui.json").write_text(json.dumps({
        "url": "http://127.0.0.1:8188", "workflow": "/tmp/flow.json",
        "endpoints": [
            {"id": "ep_a", "name": "Local", "url": "http://127.0.0.1:8188",
             "proxy_token": "a"},
            {"id": "ep_b", "name": "Remote", "url": "https://remote.run",
             "proxy_token": ""},
        ],
    }))
    config = client.get("/api/comfyui").json()
    assert [item["name"] for item in config["instances"]] == ["Local", "Remote"]
    assert config["active_id"] == "ep_a"
    assert all(item["workflow"] == "/tmp/flow.json" for item in config["instances"])

    selected = client.post("/api/comfyui/instances/ep_b/select", json={})
    assert selected.json()["url"] == "https://remote.run"
    saved = json.loads((tmp_path / "comfyui.json").read_text())
    assert saved["active_id"] == "ep_b"
    assert saved["instances"][0]["workflow"] == "/tmp/flow.json"


def test_comfyui_instance_errors_are_explicit(client):
    assert client.post("/api/comfyui/instances", json={"url": "  "}).status_code == 400
    assert client.patch("/api/comfyui/instances/nope", json={"name": "x"}).status_code == 404
    assert client.delete("/api/comfyui/instances/nope").status_code == 404
    assert client.post("/api/comfyui/instances/nope/select", json={}).status_code == 404
    assert client.post("/api/comfyui/instances/nope/test").status_code == 404


def test_comfyui_instance_probe_accepts_a_short_timeout(client, monkeypatch):
    created = client.post("/api/comfyui/instances", json={
        "name": "Local", "url": "http://127.0.0.1:8188",
    }).json()
    instance = created["instances"][0]
    seen: dict = {}

    class FakeClient:
        def __init__(self, base_url, *, timeout=30.0, proxy_token=""):
            seen.update(base_url=base_url, timeout=timeout, proxy_token=proxy_token)
            self.base_url = base_url

        def reachable(self):
            return True, "NVIDIA T4"

    monkeypatch.setattr(server_mod, "ComfyUIClient", FakeClient)
    response = client.post(f"/api/comfyui/instances/{instance['id']}/test?timeout=5", json={})
    assert response.status_code == 200
    assert response.json()["reachable"] is True
    assert seen["timeout"] == 5.0
    assert seen["base_url"] == "http://127.0.0.1:8188"
