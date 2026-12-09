"""Fizgig instances: CRUD over the API, and the launcher travelling with one."""

import json

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.fizgig import load_config, public_config, save_config
from ldp.fizgig_process import load_config as load_launcher
from ldp.fizgig_process import save_config as save_launcher


def active_instance(payload: dict) -> dict:
    return next(item for item in payload["instances"]
                if item["id"] == payload["active_id"])


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    server_mod._reset_fizgig_client()
    return TestClient(server_mod.app)


def test_legacy_flat_config_becomes_one_instance(client, tmp_path):
    (tmp_path / "fizgig.json").write_text(json.dumps({
        "url": "https://old.modal.run/", "proxy_token": "wk-a.ws-b",
        "epochs": 7, "sample_prompts": ["miku, portrait"],
    }))
    (tmp_path / "fizgig_process.json").write_text(json.dumps({
        "host": "myhost", "start_command": "bash start.sh",
    }))
    instances = client.get("/api/fizgig/instances").json()
    assert [item["id"] for item in instances["instances"]] == ["fz_default"]
    instance = instances["instances"][0]
    assert instance["name"] == "默认"
    assert instance["url"] == "https://old.modal.run"
    assert instance["has_proxy_token"] is True
    # The old launcher file moves into the instance.
    assert instance["launcher"]["host"] == "myhost"
    assert instance["launcher"]["start_command"] == "bash start.sh"
    assert "wk-a.ws-b" not in json.dumps(instances)
    # Training defaults stay global, not per instance.
    payload = public_config(load_config(tmp_path))
    assert payload["epochs"] == 7
    assert payload["sample_prompts"] == ["miku, portrait"]


def test_fizgig_instance_crud_and_launcher_patch(client):
    created = client.post("/api/fizgig/instances", json={
        "name": "本机", "url": "http://127.0.0.1:9",
        "launcher": {"start_command": "bash start.sh", "workdir": "/opt/fizgig"},
    })
    assert created.status_code == 200, created.text
    instances = created.json()["instances"]
    # The empty instance a fresh install starts with gets configured in place.
    assert [item["name"] for item in instances] == ["本机"]
    instance = instances[0]
    assert instance["launcher"]["start_command"] == "bash start.sh"

    selected = client.post(f"/api/fizgig/instances/{instance['id']}/select", json={})
    assert selected.status_code == 200
    payload = selected.json()
    assert payload["active_id"] == instance["id"]
    assert active_instance(payload)["url"] == "http://127.0.0.1:9"

    updated = client.patch(f"/api/fizgig/instances/{instance['id']}", json={
        "name": "训练机", "launcher": {"stop_command": "pkill -f fizgig"},
    })
    assert updated.status_code == 200, updated.text
    edited = next(item for item in updated.json()["instances"]
                  if item["id"] == instance["id"])
    assert edited["name"] == "训练机"
    assert edited["launcher"]["stop_command"] == "pkill -f fizgig"
    assert edited["launcher"]["start_command"] == "bash start.sh"
    assert edited["url"] == "http://127.0.0.1:9"

    second = client.post("/api/fizgig/instances",
                         json={"name": "备用", "url": "http://127.0.0.1:8"})
    assert [item["name"] for item in second.json()["instances"]] == ["训练机", "备用"]

    removed = client.delete(f"/api/fizgig/instances/{instance['id']}")
    assert removed.status_code == 200
    assert [item["name"] for item in removed.json()["instances"]] == ["备用"]
    assert removed.json()["active_id"] == removed.json()["instances"][0]["id"]


def test_last_fizgig_instance_cannot_be_deleted(client):
    active_id = client.get("/api/fizgig/instances").json()["active_id"]
    assert client.delete(f"/api/fizgig/instances/{active_id}").status_code == 400


def test_connection_and_launcher_share_the_active_instance(tmp_path):
    save_config(tmp_path, {"url": "http://127.0.0.1:18181", "proxy_token": "wk-x.ws-y"})
    assert load_config(tmp_path)["url"] == "http://127.0.0.1:18181"

    save_launcher(tmp_path, {"start_command": "bash start.sh"})
    assert load_launcher(tmp_path)["start_command"] == "bash start.sh"
    # Writing the launcher must not disturb the connection of the same instance.
    assert load_config(tmp_path)["url"] == "http://127.0.0.1:18181"
    assert load_config(tmp_path)["proxy_token"] == "wk-x.ws-y"

    saved = json.loads((tmp_path / "fizgig.json").read_text())
    assert {"active_id", "instances"} <= set(saved)
    assert saved["instances"][0]["launcher"]["start_command"] == "bash start.sh"
    assert (tmp_path / "fizgig.json").stat().st_mode & 0o777 == 0o600
    # The launcher no longer owns a config file of its own.
    assert not (tmp_path / "fizgig_process.json").exists()


def test_fizgig_instance_errors_are_explicit(client):
    assert client.post("/api/fizgig/instances", json={"url": "not-a-url"}).status_code == 400
    assert client.patch("/api/fizgig/instances/nope", json={"name": "x"}).status_code == 404
    assert client.delete("/api/fizgig/instances/nope").status_code == 404
    assert client.post("/api/fizgig/instances/nope/select", json={}).status_code == 404
    assert client.post("/api/fizgig/instances/nope/test").status_code == 404


def test_fizgig_instance_probe_accepts_a_short_timeout(client, monkeypatch):
    first = client.post("/api/fizgig/instances", json={
        "name": "modal", "url": "https://modal.example",
    }).json()["instances"][0]
    client.post("/api/fizgig/instances", json={
        "name": "myhost", "url": "http://127.0.0.1:18081",
    })
    active_before = client.get("/api/fizgig/instances").json()["active_id"]
    seen: dict = {}

    class FakeClient:
        def __init__(self, url, proxy_token="", *, password="", timeout=30.0):
            seen.update(url=url, proxy_token=proxy_token, password=password,
                        timeout=timeout)

        def probe(self):
            return {"reachable": True, "device": "NVIDIA L4",
                    "detail": "Fizgig 可达 · NVIDIA L4"}

    monkeypatch.setattr(server_mod, "FizgigClient", FakeClient)
    response = client.post(f"/api/fizgig/instances/{first['id']}/test?timeout=5", json={})
    assert response.status_code == 200
    assert response.json()["reachable"] is True
    assert seen == {
        "url": "https://modal.example", "proxy_token": "", "password": "",
        "timeout": 5.0,
    }
    # Probing one instance must not switch the active instance.
    assert client.get("/api/fizgig/instances").json()["active_id"] == active_before


def test_modal_connection_save_does_not_overwrite_the_active_local_instance(client):
    modal = client.post("/api/fizgig/instances", json={
        "name": "modal", "url": "https://old--modal-fizgig.modal.run",
    }).json()["instances"][0]
    local = client.post("/api/fizgig/instances", json={
        "name": "myhost", "url": "http://127.0.0.1:18081",
    }).json()["instances"][1]
    client.post(f"/api/fizgig/instances/{local['id']}/select", json={})

    server_mod._save_fizgig_connection({
        "url": "https://new--modal-fizgig.modal.run",
        "proxy_token": "Bearer wk-new.ws-secret",
    })

    payload = client.get("/api/fizgig/instances").json()
    by_id = {item["id"]: item for item in payload["instances"]}
    assert payload["active_id"] == local["id"]
    assert by_id[local["id"]]["url"] == "http://127.0.0.1:18081"
    assert by_id[modal["id"]]["url"] == "https://new--modal-fizgig.modal.run"
    assert by_id[modal["id"]]["has_proxy_token"] is True
    assert "wk-new.ws-secret" not in json.dumps(payload)


def test_fizgig_instance_rejects_https_loopback(client):
    instance = client.post("/api/fizgig/instances", json={
        "name": "myhost", "url": "http://127.0.0.1:18081",
    }).json()["instances"][0]
    response = client.patch(f"/api/fizgig/instances/{instance['id']}", json={
        "url": "https://127.0.0.1:18081",
    })
    assert response.status_code == 400
    assert "http://" in response.json()["error"]
