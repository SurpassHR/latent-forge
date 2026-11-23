"""Studio-scoped Codex Provider/Model registry."""

from __future__ import annotations

import json
import os
import tomllib

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.agent import AgentManager
from ldp.agent_models import CodexModelRegistry, ModelUnavailableError


def _home(tmp_path: Path) -> Path:
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "config.toml").write_text("""
model = "provider/model-a"
model_provider = "provider"
model_catalog_json = "{catalog}"

[model_providers.provider]
name = "Main Provider"
base_url = "https://provider.example/v1"
wire_api = "responses"
experimental_bearer_token = "sk-secret-value"
""".format(catalog=home / "models.json"))
    (home / "models.json").write_text(json.dumps({"models": [
        {"slug": "provider/model-a", "display_name": "Model A", "context_window": 128000,
         "supported_reasoning_levels": [{"effort": "medium"}]},
        {"slug": "provider/model-b", "display_name": "Model B"},
    ]}))
    return home


def _fetch(provider):
    assert provider["token"] in {"sk-secret-value", "sk-custom"}
    return [
        {"id": "provider/model-a", "display_name": "Model A"},
        {"id": "provider/model-b", "display_name": "Model B"},
        {"id": "provider/model-c", "display_name": "Model C"},
    ]


def test_reads_codex_providers_without_exposing_secrets(tmp_path):
    home = _home(tmp_path)
    registry = CodexModelRegistry(lambda: tmp_path / "data", codex_home=home, fetch_models=_fetch)
    providers = registry.provider_public_list()
    assert providers[0]["id"] == "provider"
    assert providers[0]["source"] == "codex"
    assert providers[0]["has_token"] is True
    assert "sk-secret-value" not in json.dumps(providers)
    selection = registry.default_selection()
    assert selection == {"provider_id": "provider", "model_id": "provider/model-a"}


def test_custom_provider_crud_and_local_secret_file(tmp_path):
    home = _home(tmp_path)
    registry = CodexModelRegistry(lambda: tmp_path / "data", codex_home=home, fetch_models=_fetch)
    created = registry.create_provider({
        "name": "Local API", "base_url": "http://127.0.0.1:9000/v1",
        "api_key": "sk-custom", "manual_models": ["manual/model"],
        "allow_unverified": True,
    })
    assert created["source"] == "studio"
    assert created["has_token"] is True
    assert "sk-custom" not in json.dumps(created)
    secret_file = tmp_path / "data" / "codex_providers.json"
    assert secret_file.exists()
    assert (secret_file.stat().st_mode & 0o777) == 0o600
    assert json.loads(secret_file.read_text())["providers"][0]["api_key"] == "sk-custom"

    updated = registry.update_provider(created["id"], {
        "name": "Local API 2", "api_key": None,
    })
    assert updated["name"] == "Local API 2"
    assert updated["has_token"] is True
    registry.delete_provider(created["id"])
    assert all(p["id"] != created["id"] for p in registry.provider_public_list())


def test_models_merge_catalog_and_validate_unavailable_model(tmp_path):
    home = _home(tmp_path)
    registry = CodexModelRegistry(lambda: tmp_path / "data", codex_home=home, fetch_models=_fetch)
    listing = registry.list_models("provider")
    assert [m["id"] for m in listing["models"]] == [
        "provider/model-a", "provider/model-b", "provider/model-c",
    ]
    assert listing["models"][0]["display_name"] == "Model A"
    assert listing["models"][0]["context_window"] == 128000
    assert listing["models"][0]["available"] is True

    valid = registry.validate("provider", "provider/model-c")
    assert valid["status"] == "valid"
    with pytest.raises(ModelUnavailableError) as exc:
        registry.require_available("provider", "google-antigravity/gemini-4-argon")
    assert "provider/model-a" in exc.value.suggestions


def test_launch_config_injects_custom_provider_via_env_not_argv(tmp_path):
    home = _home(tmp_path)
    registry = CodexModelRegistry(lambda: tmp_path / "data", codex_home=home, fetch_models=_fetch)
    provider = registry.create_provider({
        "name": "Studio API", "base_url": "http://127.0.0.1:9000/v1",
        "api_key": "sk-custom", "allow_unverified": False,
    })
    launch = registry.launch_config({
        "provider_id": provider["id"], "model_id": "provider/model-a",
    })
    joined = " ".join(launch["args"])
    assert "sk-custom" not in joined
    assert any(arg.startswith(f"model_providers.{provider['id']}.env_key=") for arg in launch["args"])
    assert any("sk-custom" in value for value in launch["env"].values())
    assert 'model="provider/model-a"' in launch["args"]


def test_model_catalog_alias_reuses_provider_metadata(tmp_path):
    home = _home(tmp_path)
    catalog = json.loads((home / "models.json").read_text())
    catalog["models"].append({
        "slug": "opencode-go/deepseek-v4.1-flash",
        "display_name": "DeepSeek V4.1 Flash",
        "context_window": 1048576,
        "supported_reasoning_levels": [{"effort": "high"}],
        "auto_review_model_override": "commandcode/minimax-minimax-m3.1-flash",
        "opencodex_capability_provenance": {
            "provider": "opencode-go", "model_id": "deepseek-v4.1-flash",
        },
    })
    (home / "models.json").write_text(json.dumps(catalog))
    registry = CodexModelRegistry(lambda: tmp_path / "data", codex_home=home, fetch_models=_fetch)
    provider = registry.create_provider({
        "name": "opencode",
        "base_url": "https://opencode.ai/inference/go/v1",
        "api_key": "sk-custom",
        "manual_models": ["deepseek-v4.1-flash"],
        "allow_unverified": True,
    })
    path = registry.model_catalog_path({
        "provider_id": provider["id"], "model_id": "deepseek-v4.1-flash",
    })
    assert path is not None and path.exists()
    document = json.loads(path.read_text())
    alias = next(item for item in document["models"]
                 if item["slug"] == "deepseek-v4.1-flash")
    assert alias["context_window"] == 1048576
    assert alias["auto_review_model_override"] is None
    listing = registry.list_models(provider["id"])
    model = next(item for item in listing["models"] if item["id"] == "deepseek-v4.1-flash")
    assert model["context_window"] == 1048576
    assert model["reasoning_levels"] == ["high"]


def test_selection_persists_and_failure_is_normalized(tmp_path):
    home = _home(tmp_path)
    registry = CodexModelRegistry(lambda: tmp_path / "data", codex_home=home, fetch_models=_fetch)
    saved = registry.save_default("provider", "provider/model-b")
    assert saved["provider_id"] == "provider"
    reloaded = CodexModelRegistry(lambda: tmp_path / "data", codex_home=home, fetch_models=_fetch)
    assert reloaded.default_selection()["model_id"] == "provider/model-b"

    failure = registry.failure_payload(
        'unexpected status 403 Forbidden: No usable Google account lists the model '
        '"google-antigravity/gemini-4-argon" in its model discovery.'
    )
    assert failure["code"] == "model_unavailable"
    assert failure["model_id"] == "google-antigravity/gemini-4-argon"
    assert failure["settings_route"] == "#/settings"


def test_catalog_path_can_be_relative_to_codex_home(tmp_path):
    home = _home(tmp_path)
    config = tomllib.loads((home / "config.toml").read_text())
    assert config["model_catalog_json"].endswith("models.json")
    data = json.loads(Path(config["model_catalog_json"]).read_text())
    assert data["models"][0]["slug"] == "provider/model-a"


@pytest.fixture()
def model_api(tmp_path, monkeypatch):
    home = _home(tmp_path)
    registry = CodexModelRegistry(
        lambda: tmp_path / "data", codex_home=home, fetch_models=_fetch,
    )
    manager = AgentManager(tmp_path, lambda: tmp_path / "data", model_registry=registry)
    monkeypatch.setattr(server_mod, "agent_model_registry", registry)
    monkeypatch.setattr(server_mod, "agent_manager", manager)
    try:
        yield TestClient(server_mod.app), registry
    finally:
        manager.close_all()


def test_agent_settings_api_and_session_override(model_api, tmp_path):
    client, registry = model_api
    settings = client.get("/api/agent/settings").json()
    assert settings["providers"][0]["id"] == "provider"
    assert settings["selection"]["model_id"] == "provider/model-a"
    assert "sk-secret-value" not in json.dumps(settings)

    created = client.post("/api/agent/providers", json={
        "name": "Local", "base_url": "http://127.0.0.1:9000/v1",
        "api_key": "sk-custom",
    }).json()
    assert created["has_token"] is True
    assert "sk-custom" not in json.dumps(created)
    provider_id = created["id"]
    models = client.get(f"/api/agent/providers/{provider_id}/models").json()
    assert models["status"] == "ok"

    session = client.post("/api/agent/sessions", json={"context": {}}).json()
    overridden = client.put(f"/api/agent/sessions/{session['id']}/model", json={
        "provider_id": "provider", "model_id": "provider/model-b",
    })
    assert overridden.status_code == 200
    assert overridden.json()["model_selection"]["model_id"] == "provider/model-b"

    refused = client.put(f"/api/agent/sessions/{session['id']}/model", json={
        "provider_id": "provider", "model_id": "missing/model",
    })
    assert refused.status_code == 409
    assert refused.json()["code"] == "model_unavailable"
    assert client.delete(f"/api/agent/providers/{provider_id}").status_code == 200


def test_agent_settings_rejects_custom_provider_without_name(model_api):
    client, _ = model_api
    response = client.post("/api/agent/providers", json={
        "name": "", "base_url": "http://127.0.0.1:9000/v1", "api_key": "x",
    })
    assert response.status_code == 400
