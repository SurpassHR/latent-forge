"""Auxiliary Studio model-provider registry and migration tests."""

import json
import os
import stat

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp import atomicio
from ldp.model_providers import (ModelProviderRegistry, ModelUnavailableError,
                                 migrate_legacy_config)


def fetch_models(_provider):
    return [
        {
            "id": "model-b", "name": "Model B",
            "modalities": {"input": ["text"]},
            "recommended_api": "chat-completions",
            "api": {"chat-completions": {"base_url": "http://example.test/v1"}},
        },
        {
            "id": "model-a", "name": "Model A",
            "modalities": {"input": ["text", "image/png"]},
            "capabilities": {"reasoning": {"supported": True, "effort": ["low", "high"]}},
            "recommended_api": "responses",
            "api": {"responses": {"base_url": "http://example.test/openai/v1"}},
        },
    ]


def write_provider(data_dir, *, provider_id="studio_test", model="model-a"):
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "model_providers.json"
    path.write_text(json.dumps({
        "schema": 1,
        "providers": [{
            "id": provider_id,
            "name": "Stub",
            "base_url": "http://127.0.0.1:12345/v1",
            "wire_api": "responses",
            "api_key": "secret-key",
            "manual_models": [],
            "allow_unverified": False,
        }],
    }))
    os.chmod(path, 0o600)
    (data_dir / "model_provider_settings.json").write_text(json.dumps({
        "provider_id": provider_id,
        "model_id": model,
    }))


def test_custom_provider_crud_and_secret_is_not_public(tmp_path):
    data = tmp_path / "data"
    registry = ModelProviderRegistry(lambda: data, fetch_models=fetch_models)
    created = registry.create_provider({
        "name": "Stub",
        "base_url": "http://127.0.0.1:12345/v1",
        "wire_api": "responses",
        "api_key": "secret-key",
    })
    assert created["has_token"] is True
    assert created["wire_api"] == "responses"
    assert "secret-key" not in json.dumps(registry.provider_public_list())
    listing = registry.list_models(created["id"], refresh=True)
    assert [item["id"] for item in listing["models"]] == ["model-b", "model-a"]
    assert listing["models"][0]["supports_images"] is False
    assert listing["models"][1]["supports_images"] is True
    assert listing["models"][1]["recommended_api"] == "responses"
    assert listing["models"][1]["api_endpoints"]["responses"] == "http://example.test/openai/v1"
    assert listing["models"][1]["supports_reasoning"] is True
    assert listing["models"][1]["reasoning_efforts"] == ["low", "high"]
    selection = registry.save_default(created["id"], "model-a")
    assert selection["model_id"] == "model-a"
    assert registry.default_selection()["provider_id"] == created["id"]
    updated = registry.update_provider(created["id"], {"name": "Stub renamed"})
    assert updated["name"] == "Stub renamed"
    assert updated["wire_api"] == "responses"
    with pytest.raises(ModelUnavailableError):
        registry.require_available(created["id"], "missing-model")
    registry.delete_provider(created["id"])
    assert registry.provider_public_list() == []

def test_legacy_provider_and_settings_are_copied_without_deleting(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "codex_providers.json").write_text(json.dumps({
        "providers": [{
            "id": "studio_old", "name": "Old", "base_url": "http://127.0.0.1:1/v1",
            "wire_api": "responses",
            "api_key": "old-key", "manual_models": [], "allow_unverified": False,
        }],
    }))
    (data / "agent_settings.json").write_text(json.dumps({
        "provider_id": "studio_old", "model_id": "old-model",
    }))
    dry = migrate_legacy_config(data, dry_run=True)
    assert dry["providers"]["written"] is False
    assert not (data / "model_providers.json").exists()
    report = migrate_legacy_config(data)
    assert report["providers"]["written"] is True
    assert (data / "codex_providers.json").exists()
    migrated = json.loads((data / "model_providers.json").read_text())
    assert migrated["providers"][0]["id"] == "studio_old"
    assert migrated["providers"][0]["wire_api"] == "responses"
    assert (data / "model_provider_settings.json").is_file()


def test_provider_json_is_private_before_publish_and_keeps_format(tmp_path, monkeypatch):
    data = tmp_path / "data"
    observed: list[tuple[Path, int]] = []
    real_replace = atomicio.os.replace

    def inspect_replace(source, destination):
        observed.append((Path(destination),
                         stat.S_IMODE(Path(source).stat().st_mode)))
        real_replace(source, destination)

    monkeypatch.setattr(atomicio.os, "replace", inspect_replace)
    registry = ModelProviderRegistry(lambda: data, fetch_models=fetch_models)
    created = registry.create_provider({
        "name": "Stub",
        "base_url": "http://127.0.0.1:12345/v1",
        "wire_api": "responses",
        "api_key": "secret-key",
    })
    registry.save_default(created["id"], "model-a")

    providers_path = data / "model_providers.json"
    settings_path = data / "model_provider_settings.json"
    assert observed
    assert all(mode == 0o600 for _path, mode in observed)
    for path in (providers_path, settings_path):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        raw = path.read_text(encoding="utf-8")
        assert raw.endswith("\n")
        assert raw.startswith("{\n  ")
    assert not list(data.glob(".*.part"))


def test_model_settings_api_shape(tmp_path, monkeypatch):
    write_provider(tmp_path, model="model-a")
    registry = ModelProviderRegistry(lambda: tmp_path, fetch_models=fetch_models)
    monkeypatch.setattr(server_mod, "model_provider_registry", registry)
    client = TestClient(server_mod.app)
    response = client.get("/api/model-settings")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["selection"]["provider_id"] == "studio_test"
    assert body["validation"]["status"] == "valid"
    assert "config_path" in body
    providers = client.get("/api/model-providers").json()
    assert providers[0]["id"] == "studio_test"
    assert providers[0]["wire_api"] == "responses"
    models = client.get("/api/model-providers/studio_test/models?refresh=true").json()
    assert [item["id"] for item in models["models"]] == ["model-b", "model-a"]


def test_old_agent_provider_routes_are_removed(tmp_path, monkeypatch):
    registry = ModelProviderRegistry(lambda: tmp_path, fetch_models=fetch_models)
    monkeypatch.setattr(server_mod, "model_provider_registry", registry)
    client = TestClient(server_mod.app)
    assert client.get("/api/agent/providers").status_code == 404
    assert client.get("/api/agent/settings").status_code == 404

