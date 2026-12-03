from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.caption_backend import load_config, public_config, save_config
from ldp.model_providers import ModelProviderRegistry
from ldp.caption_service import CaptionService, service_up


def test_defaults_are_local_joycaption(tmp_path):
    config = load_config(tmp_path)
    assert config["backend"] == "local"
    assert config["local"]["port"] == 8765
    assert config["openai"]["api_key"] == ""


def test_save_masks_the_api_key_in_public_config(tmp_path):
    save_config(tmp_path, {
        "backend": "openai",
        "openai": {"base_url": "https://api.example/v1", "model": "vision-1", "api_key": "sk-secret"},
    })
    config = load_config(tmp_path)
    assert config["openai"]["api_key"] == "sk-secret"
    public = public_config(config)
    assert "api_key" not in public["openai"]
    assert public["openai"]["has_api_key"] is True
    assert (tmp_path / "caption.json").stat().st_mode & 0o777 == 0o600


def test_blank_api_key_keeps_existing_and_explicit_empty_clears(tmp_path):
    save_config(tmp_path, {"openai": {"api_key": "sk-one"}})
    save_config(tmp_path, {"openai": {"model": "next"}})
    assert load_config(tmp_path)["openai"]["api_key"] == "sk-one"
    save_config(tmp_path, {"openai": {"api_key": ""}})
    assert load_config(tmp_path)["openai"]["api_key"] == ""


def test_service_uses_configured_local_port(tmp_path):
    save_config(tmp_path, {"local": {"port": 18765}})
    service = CaptionService(config_loader=lambda: load_config(tmp_path))
    assert service.port == 18765
    assert service.default_url == "http://127.0.0.1:18765/v1"


def test_openai_backend_requires_a_base_url(tmp_path):
    save_config(tmp_path, {"backend": "openai"})
    service = CaptionService(config_loader=lambda: load_config(tmp_path))
    with pytest.raises(Exception) as exc:
        service.ensure_target()
    assert "Base URL" in str(exc.value)


def test_service_up_sends_bearer_token(monkeypatch):
    seen = {}

    class Response:
        status_code = 200
        def json(self):
            return {"data": [{"id": "vision-1"}]}

    def fake_get(url, timeout=None, headers=None):
        seen["url"] = url
        seen["headers"] = headers
        return Response()

    monkeypatch.setattr("ldp.caption_service.requests.get", fake_get)
    ok, model = service_up("https://api.example/v1", api_key="sk-secret")
    assert ok and model == "vision-1"
    assert seen["headers"] == {"Authorization": "Bearer sk-secret"}


def test_service_up_explains_a_missing_url():
    ok, detail = service_up("")
    assert ok is False
    assert "Base URL" in detail


def test_service_up_explains_a_url_without_a_scheme():
    ok, detail = service_up("llm.example/v1")
    assert ok is False
    assert "http://" in detail and "https://" in detail
    assert "/models" not in detail


def test_models_dir_override_wins(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    service = CaptionService(models_dir_path=models)
    assert service.models_dir == models


def test_caption_api_round_trip(monkeypatch, tmp_path):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    client = TestClient(server_mod.app)
    state = client.get("/api/caption")
    assert state.status_code == 200
    assert state.json()["backend"] == "local"
    saved = client.put("/api/caption", json={
        "backend": "openai",
        "openai": {"base_url": "https://api.example/v1", "model": "vision-1", "api_key": "sk-secret"},
    })
    assert saved.status_code == 200
    body = saved.json()
    assert body["backend"] == "openai"
    assert body["openai"]["has_api_key"] is True
    assert "api_key" not in body["openai"]


def test_caption_models_discovers_from_a_base_url(monkeypatch, tmp_path):
    seen = {}

    def fetch_models(provider):
        seen.update(provider)
        return [{"id": "vision-1", "name": "Vision One"}, {"id": "vision-2"}]

    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(server_mod, "model_provider_registry",
                        ModelProviderRegistry(lambda: tmp_path, fetch_models=fetch_models))
    client = TestClient(server_mod.app)
    response = client.post("/api/caption/models", json={
        "base_url": "https://api.example/v1", "api_key": "sk-secret",
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "ok"
    assert body["source"] == "manual"
    assert [model["id"] for model in body["models"]] == ["vision-1", "vision-2"]
    assert seen["base_url"] == "https://api.example/v1"
    assert seen["token"] == "sk-secret"
    assert "sk-secret" not in response.text


def test_fizgig_process_api_round_trip(monkeypatch, tmp_path):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    client = TestClient(server_mod.app)
    assert client.get("/api/fizgig/process").status_code == 200
    saved = client.put("/api/fizgig/process", json={
        "host": "myhost",
        "start_command": "bash start.sh",
        "stop_command": "pkill -f fizgig",
    })
    assert saved.status_code == 200
    body = saved.json()
    assert body["host"] == "myhost"
    assert body["start_command"] == "bash start.sh"

