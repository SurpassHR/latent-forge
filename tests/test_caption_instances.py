"""Caption backend instances: CRUD over the API, secrets stay write-only."""

import json

import pytest
from fastapi.testclient import TestClient

import server as server_mod
import ldp.caption_backend as caption_backend_mod
from ldp.caption_backend import load_config, resolve_openai, save_config


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def test_flat_caption_config_becomes_one_instance(client, tmp_path):
    (tmp_path / "caption.json").write_text(json.dumps({
        "backend": "openai",
        "openai": {"base_url": "https://llm.example/v1/", "model": "vision-8b",
                   "api_key": "sk-secret"},
    }))
    payload = client.get("/api/caption/instances").json()
    assert [item["id"] for item in payload["instances"]] == ["cap_default"]
    instance = payload["instances"][0]
    assert instance["name"] == "默认"
    assert instance["backend"] == "openai"
    assert instance["openai"]["base_url"] == "https://llm.example/v1"
    assert instance["openai"]["model"] == "vision-8b"
    assert instance["openai"]["has_api_key"] is True
    assert "sk-secret" not in json.dumps(payload)
    # The flat view keeps the key for the client that actually calls the model.
    assert load_config(tmp_path)["openai"]["api_key"] == "sk-secret"


def test_caption_instance_crud(client, tmp_path):
    created = client.post("/api/caption/instances", json={
        "name": "本地 JoyCaption", "backend": "local",
        "local": {"models_dir": "/models/joycaption", "port": 8766},
    })
    assert created.status_code == 200, created.text
    instance = next(item for item in created.json()["instances"]
                    if item["name"] == "本地 JoyCaption")
    assert instance["local"]["models_dir"] == "/models/joycaption"
    assert instance["local"]["port"] == 8766

    selected = client.post(f"/api/caption/instances/{instance['id']}/select", json={})
    assert selected.status_code == 200
    assert selected.json()["active_id"] == instance["id"]
    assert load_config(tmp_path)["local"]["models_dir"] == "/models/joycaption"

    updated = client.patch(f"/api/caption/instances/{instance['id']}", json={
        "backend": "openai",
        "openai": {"base_url": "https://llm.example/v1", "api_key": "sk-new"},
    })
    assert updated.status_code == 200, updated.text
    edited = next(item for item in updated.json()["instances"]
                  if item["id"] == instance["id"])
    assert edited["backend"] == "openai"
    assert edited["openai"]["has_api_key"] is True
    assert edited["local"]["models_dir"] == "/models/joycaption"
    assert "sk-new" not in updated.text
    assert load_config(tmp_path)["openai"]["api_key"] == "sk-new"

    second = client.post("/api/caption/instances", json={"name": "云端 VLM"})
    assert len(second.json()["instances"]) == 2

    removed = client.delete(f"/api/caption/instances/{instance['id']}")
    assert removed.status_code == 200
    assert [item["name"] for item in removed.json()["instances"]] == ["云端 VLM"]


def test_last_caption_instance_cannot_be_deleted(client):
    active_id = client.get("/api/caption/instances").json()["active_id"]
    assert client.delete(f"/api/caption/instances/{active_id}").status_code == 400


def test_caption_instance_errors_are_explicit(client):
    assert client.patch("/api/caption/instances/nope", json={"backend": "local"}).status_code == 404
    assert client.delete("/api/caption/instances/nope").status_code == 404
    assert client.post("/api/caption/instances/nope/select", json={}).status_code == 404
    assert client.post("/api/caption/instances/nope/test").status_code == 404


def test_caption_instance_probe_uses_its_own_local_port(client, monkeypatch):
    created = client.post("/api/caption/instances", json={
        "name": "Second local", "backend": "local",
        "local": {"port": 8766},
    }).json()
    instance = next(item for item in created["instances"]
                    if item["name"] == "Second local")
    seen: dict = {}

    def fake_service_up(url, *, timeout=2.0, api_key=""):
        seen.update(url=url, timeout=timeout, api_key=api_key)
        return True, "joycaption"

    monkeypatch.setattr(server_mod, "caption_service_up", fake_service_up)
    response = client.post(f"/api/caption/instances/{instance['id']}/test", json={})
    assert response.status_code == 200
    assert response.json()["reachable"] is True
    assert seen == {"url": "http://127.0.0.1:8766/v1", "timeout": 2.0, "api_key": ""}


def test_openai_instance_can_borrow_a_studio_provider(tmp_path):
    (tmp_path / "model_providers.json").write_text(json.dumps({"providers": [{
        "id": "vision", "name": "Vision", "base_url": "https://llm.example/v1/",
        "api_key": "sk-provider",
    }]}))
    save_config(tmp_path, {"backend": "openai",
                           "openai": {"provider_id": "vision", "model": "vision-8b"}})
    config = load_config(tmp_path)
    assert config["openai"]["provider_id"] == "vision"
    # Nothing is copied out of the provider into caption.json.
    assert config["openai"]["base_url"] == ""
    assert config["openai"]["api_key"] == ""

    resolved = resolve_openai(tmp_path, config)
    assert resolved["base_url"] == "https://llm.example/v1"
    assert resolved["api_key"] == "sk-provider"
    assert resolved["model"] == "vision-8b"


def test_provider_model_metadata_selects_native_api_and_session(monkeypatch, tmp_path):
    class Registry:
        def provider_connection(self, provider_id):
            assert provider_id == "vision"
            return {
                "id": provider_id,
                "base_url": "https://opencode.ai/inference/go/v1",
                "token": "sk-provider",
                "wire_api": "responses",
            }

        def list_models(self, provider_id):
            assert provider_id == "vision"
            return {"models": [{
                "id": "deepseek-v4.1-flash",
                "supports_images": True,
                "recommended_api": "chat-completions",
                "api_endpoints": {
                    "chat-completions": "https://opencode.ai/inference/go/openai/v1",
                },
                "supports_reasoning": True,
                "reasoning_efforts": ["low", "high", "max"],
            }]}

    monkeypatch.setattr(caption_backend_mod, "_registry", lambda _data_dir: Registry())
    save_config(tmp_path, {
        "backend": "openai",
        "openai": {"provider_id": "vision", "model": "deepseek-v4.1-flash"},
    })

    resolved = resolve_openai(tmp_path, load_config(tmp_path))
    assert resolved["base_url"] == "https://opencode.ai/inference/go/openai/v1"
    assert resolved["wire_api"] == "chat-completions"
    assert resolved["supports_images"] is True
    assert resolved["reasoning_effort"] == "low"
    assert resolved["request_headers"]["x-opencode-session"].startswith("ses_")


def test_provider_metadata_can_select_responses(monkeypatch, tmp_path):
    class Registry:
        def provider_connection(self, provider_id):
            return {
                "id": provider_id,
                "base_url": "https://example.test/v1",
                "token": "sk-provider",
                "wire_api": "chat-completions",
            }

        def list_models(self, provider_id):
            return {"models": [{
                "id": "responses-vision",
                "supports_images": True,
                "recommended_api": "responses",
                "api_endpoints": {"responses": "https://example.test/openai/v1"},
            }]}

    monkeypatch.setattr(caption_backend_mod, "_registry", lambda _data_dir: Registry())
    save_config(tmp_path, {
        "backend": "openai",
        "openai": {"provider_id": "vision", "model": "responses-vision"},
    })

    resolved = resolve_openai(tmp_path, load_config(tmp_path))
    assert resolved["base_url"] == "https://example.test/openai/v1"
    assert resolved["wire_api"] == "responses"


def test_server_caption_service_resolves_provider_before_probing(
        client, tmp_path, caption_stub):
    (tmp_path / "model_providers.json").write_text(json.dumps({"providers": [{
        "id": "vision", "name": "Vision", "base_url": caption_stub.url,
        "api_key": "sk-provider",
    }]}))
    save_config(tmp_path, {"backend": "openai",
                           "openai": {"provider_id": "vision", "model": "vision-8b"}})

    target = server_mod.caption_service.ensure_target()
    assert target == {
        "url": caption_stub.url,
        "model": "vision-8b",
        "api_key": "sk-provider",
        "backend": "openai",
        "wire_api": "chat-completions",
        "request_headers": {},
        "reasoning_effort": "",
    }


def test_manual_openai_fields_stay_in_charge_without_a_provider(tmp_path):
    save_config(tmp_path, {"backend": "openai",
                           "openai": {"base_url": "https://manual/v1",
                                      "api_key": "sk-manual", "model": "m"}})
    resolved = resolve_openai(tmp_path, load_config(tmp_path))
    assert resolved["base_url"] == "https://manual/v1"
    assert resolved["api_key"] == "sk-manual"


def test_unknown_provider_falls_back_to_the_manual_fields(tmp_path):
    save_config(tmp_path, {"backend": "openai",
                           "openai": {"provider_id": "gone",
                                      "base_url": "https://manual/v1", "model": "m"}})
    resolved = resolve_openai(tmp_path, load_config(tmp_path))
    assert resolved["base_url"] == "https://manual/v1"


def test_patching_the_provider_keeps_the_other_openai_fields(client):
    created = client.post("/api/caption/instances", json={
        "name": "云端", "backend": "openai",
        "openai": {"base_url": "https://manual/v1", "model": "vision-8b",
                   "max_tokens": 800},
    })
    instance = next(item for item in created.json()["instances"]
                    if item["name"] == "云端")
    updated = client.patch(f"/api/caption/instances/{instance['id']}",
                           json={"openai": {"provider_id": "vision"}})
    assert updated.status_code == 200, updated.text
    edited = next(item for item in updated.json()["instances"]
                  if item["id"] == instance["id"])
    assert edited["openai"]["provider_id"] == "vision"
    # A one-field patch must not reset the rest of the block.
    assert edited["openai"]["base_url"] == "https://manual/v1"
    assert edited["openai"]["model"] == "vision-8b"
    assert edited["openai"]["max_tokens"] == 800
