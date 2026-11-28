"""Saved ComfyUI connections: CRUD without exposing proxy tokens."""

import json

import pytest
from fastapi.testclient import TestClient

import server as server_mod


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def test_saved_comfyui_endpoint_crud_and_active_selection(client):
    first = client.post("/api/comfyui/endpoints", json={
        "name": "Local T4", "url": "http://127.0.0.1:8188/", "proxy_token": "secret-a",
    })
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["url"] == "http://127.0.0.1:8188"
    assert body["has_proxy_token"] is True
    assert len(body["endpoints"]) == 1
    endpoint = body["endpoints"][0]
    assert endpoint["name"] == "Local T4" and endpoint["has_proxy_token"] is True
    assert "secret-a" not in first.text

    # Saving the same URL again updates the entry instead of duplicating it.
    duplicate = client.post("/api/comfyui/endpoints", json={
        "name": "Modal SeedVR2", "url": "http://127.0.0.1:8188",
    })
    assert duplicate.status_code == 200
    assert len(duplicate.json()["endpoints"]) == 1
    assert duplicate.json()["endpoints"][0]["name"] == "Modal SeedVR2"
    assert duplicate.json()["endpoints"][0]["has_proxy_token"] is True

    second = client.post("/api/comfyui/endpoints", json={
        "name": "Remote", "url": "https://comfy.example.run", "proxy_token": "secret-b",
    })
    assert second.status_code == 200
    assert len(second.json()["endpoints"]) == 2
    assert second.json()["url"] == "https://comfy.example.run"

    selected = client.post(f"/api/comfyui/endpoints/{endpoint['id']}/select", json={})
    assert selected.status_code == 200
    assert selected.json()["url"] == "http://127.0.0.1:8188"
    assert selected.json()["has_proxy_token"] is True

    updated = client.patch(f"/api/comfyui/endpoints/{endpoint['id']}", json={
        "name": "Edited", "url": "http://127.0.0.1:8190", "proxy_token": "secret-c",
    })
    assert updated.status_code == 200, updated.text
    edited = next(item for item in updated.json()["endpoints"] if item["id"] == endpoint["id"])
    assert edited["name"] == "Edited" and edited["url"] == "http://127.0.0.1:8190"
    # The edited endpoint was active, so the active URL follows it.
    assert updated.json()["url"] == "http://127.0.0.1:8190"
    assert "secret-c" not in updated.text

    removed = client.delete(f"/api/comfyui/endpoints/{endpoint['id']}")
    assert removed.status_code == 200
    assert [item["name"] for item in removed.json()["endpoints"]] == ["Remote"]
    assert removed.json()["url"] == "http://127.0.0.1:8190"


def test_existing_single_comfyui_config_becomes_an_endpoint(client, tmp_path):
    (tmp_path / "comfyui.json").write_text(json.dumps({
        "url": "https://old.example.run/", "proxy_token": "old-secret",
        "workflow": "/tmp/flow.json", "max_short_edge": 1536,
    }))
    config = client.get("/api/comfyui").json()
    assert config["url"] == "https://old.example.run"
    assert config["max_short_edge"] == 1536
    assert len(config["endpoints"]) == 1
    assert config["endpoints"][0]["id"] == "ep_current"
    assert config["endpoints"][0]["has_proxy_token"] is True
    assert "old-secret" not in json.dumps(config)

    selected = client.post("/api/comfyui/endpoints/ep_current/select", json={})
    assert selected.status_code == 200
    saved = json.loads((tmp_path / "comfyui.json").read_text())
    assert saved["endpoints"][0]["id"] == "ep_current"


def test_saved_endpoint_errors_are_explicit(client):
    assert client.post("/api/comfyui/endpoints", json={"url": "  "}).status_code == 400
    assert client.patch("/api/comfyui/endpoints/nope", json={"name": "x"}).status_code == 404
    assert client.delete("/api/comfyui/endpoints/nope").status_code == 404
    assert client.post("/api/comfyui/endpoints/nope/select", json={}).status_code == 404
