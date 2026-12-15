"""Studio-owned Pi Agent config, credentials and permissions."""

from __future__ import annotations

import json
import stat

from pathlib import Path

import pytest

from ldp import atomicio
from ldp import pi_config


def seed_global(tmp_path: Path) -> Path:
    root = tmp_path / "global-pi"
    root.mkdir()
    (root / "settings.json").write_text(json.dumps({
        "defaultProvider": "opencode-go",
        "defaultModel": "deepseek-v4.1-flash",
    }))
    (root / "models.json").write_text(json.dumps({"providers": {}}))
    (root / "models-store.json").write_text(json.dumps({
        "opencode-go": {"models": [{"id": "deepseek-v4.1-flash"}]},
        "deepseek": {"models": [{"id": "deepseek-v4-pro"}]},
    }))
    (root / "auth.json").write_text(json.dumps({
        "opencode-go": {"type": "api_key", "key": "global-secret"},
        "openai-codex": {
            "type": "oauth", "refresh": "refresh-secret",
            "access": "access-secret", "expires": 9999999999,
        },
    }))
    (root / "auth.json").chmod(0o600)
    return root


def test_runtime_config_copies_only_non_secret_settings(tmp_path):
    global_dir = seed_global(tmp_path)
    data = tmp_path / "data"

    directory = pi_config.ensure_runtime_config(data, global_dir=global_dir)

    assert directory == data / "agent" / "runtime"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert (directory / "settings.json").is_file()
    assert json.loads((directory / "settings.json").read_text()) == {}
    assert (directory / "models-store.json").is_file()
    assert (directory / "models-store.json").read_bytes() == (
        global_dir / "models-store.json").read_bytes()
    assert json.loads((directory / "auth.json").read_text()) == {}
    assert stat.S_IMODE((directory / "auth.json").stat().st_mode) == 0o600
    assert "global-secret" not in (directory / "auth.json").read_text()
    # The global source remains untouched.
    assert "global-secret" in (global_dir / "auth.json").read_text()


def test_api_key_is_written_to_the_runtime_and_never_returned(
        tmp_path, monkeypatch):
    global_dir = seed_global(tmp_path)
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    data = tmp_path / "data"

    initial = pi_config.public_config(data)
    providers = {row["provider_id"]: row for row in initial["providers"]}
    assert providers["opencode-go"]["configured"] is False
    assert providers["deepseek"]["configured"] is False
    assert initial["global_config_used"] is False

    updated = pi_config.save_api_key(data, "opencode-go", "studio-secret-key")
    own = data / "agent" / "runtime" / "auth.json"
    saved = json.loads(own.read_text())
    assert saved["opencode-go"]["key"] == "studio-secret-key"
    assert stat.S_IMODE(own.stat().st_mode) == 0o600
    assert "studio-secret-key" not in json.dumps(updated)
    assert "studio-secret-key" not in (global_dir / "auth.json").read_text()
    assert "global-secret" in (global_dir / "auth.json").read_text()

    cleared = pi_config.clear_credential(data, "opencode-go")
    assert "opencode-go" not in json.loads(own.read_text())
    assert all(row["provider_id"] != "opencode-go" or not row["configured"]
               for row in cleared["providers"])


def test_private_runtime_files_are_0600_before_publish(tmp_path, monkeypatch):
    global_dir = seed_global(tmp_path)
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    data = tmp_path / "data"
    published: list[tuple[Path, int]] = []
    real_replace = atomicio.os.replace

    def inspect_replace(source, destination):
        published.append((Path(destination),
                          stat.S_IMODE(Path(source).stat().st_mode)))
        real_replace(source, destination)

    monkeypatch.setattr(atomicio.os, "replace", inspect_replace)
    pi_config.save_api_key(data, "opencode-go", "studio-secret-key")

    auth = data / "agent" / "runtime" / "auth.json"
    models_store = data / "agent" / "runtime" / "models-store.json"
    assert published
    assert all(mode == 0o600 for _path, mode in published)
    assert stat.S_IMODE(auth.stat().st_mode) == 0o600
    assert stat.S_IMODE(models_store.stat().st_mode) == 0o600
    text = auth.read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert '\n  "opencode-go": {' in text
    assert not list((data / "agent" / "runtime").glob(".*.part"))


def test_global_oauth_import_is_opt_in_and_keeps_other_credentials(
        tmp_path, monkeypatch):
    global_dir = seed_global(tmp_path)
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    data = tmp_path / "data"
    pi_config.save_api_key(data, "deepseek", "local-deepseek-key")

    imported = pi_config.import_global_credential(data, "openai-codex", "oauth")

    auth = json.loads((data / "agent" / "runtime" / "auth.json").read_text())
    assert auth["deepseek"]["key"] == "local-deepseek-key"
    assert auth["openai-codex"]["type"] == "oauth"
    assert auth["openai-codex"]["access"] == "access-secret"
    assert "access-secret" not in json.dumps(imported)


def test_import_rejects_a_method_mismatch(tmp_path, monkeypatch):
    global_dir = seed_global(tmp_path)
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    with pytest.raises(ValueError, match="不是 api_key"):
        pi_config.import_global_credential(tmp_path / "data", "openai-codex", "api_key")


def test_invalid_provider_ids_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="Provider id"):
        pi_config.save_api_key(tmp_path / "data", "../escape", "key")


def test_custom_provider_without_key_is_saved_and_visible(tmp_path, monkeypatch):
    global_dir = seed_global(tmp_path)
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    data = tmp_path / "data"
    seen = []

    def fetch(base_url, api_key):
        seen.append((base_url, api_key))
        return [{
            "id": "stub-chat", "name": "Stub Chat",
            "context_window": 8192, "max_tokens": 1024,
        }]

    result = pi_config.save_custom_provider(
        data, "custom-local", "http://127.0.0.1:1234/v1", "",
        fetch_models=fetch,
    )

    assert seen == [("http://127.0.0.1:1234/v1", "")]
    own_models = data / "agent" / "runtime" / "models.json"
    own_auth = data / "agent" / "runtime" / "auth.json"
    saved_models = json.loads(own_models.read_text())
    provider = saved_models["providers"]["custom-local"]
    assert provider["baseUrl"] == "http://127.0.0.1:1234/v1"
    assert provider["api"] == "openai-completions"
    assert provider["apiKey"] == pi_config._KEYLESS_API_KEY
    assert provider["models"][0]["id"] == "stub-chat"
    assert provider["models"][0]["contextWindow"] == 8192
    assert "custom-local" not in json.loads(own_auth.read_text())

    rows = {row["provider_id"]: row for row in result["providers"]}
    assert rows["custom-local"]["custom"] is True
    assert rows["custom-local"]["configured"] is True
    assert rows["custom-local"]["keyless"] is True
    assert rows["custom-local"]["base_url"] == "http://127.0.0.1:1234/v1"
    assert "no-key" not in json.dumps(result)
    assert stat.S_IMODE(own_models.stat().st_mode) == 0o600
    assert stat.S_IMODE(own_auth.stat().st_mode) == 0o600
    assert stat.S_IMODE(pi_config.custom_providers_path(data).stat().st_mode) == 0o600
    assert pi_config._custom_providers(data)["custom-local"]["keyless"] is True


def test_custom_provider_blank_key_keeps_existing_secret(tmp_path, monkeypatch):
    global_dir = seed_global(tmp_path)
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    data = tmp_path / "data"
    secret = "custom-provider-secret"
    seen = []

    def fetch(base_url, api_key):
        seen.append((base_url, api_key))
        return [{"id": "stub-chat"}]

    pi_config.save_custom_provider(
        data, "custom-local", "http://127.0.0.1:1234/v1", secret,
        fetch_models=fetch,
    )
    own_auth = data / "agent" / "runtime" / "auth.json"
    assert json.loads(own_auth.read_text())["custom-local"]["key"] == secret

    updated = pi_config.save_custom_provider(
        data, "custom-local", "http://127.0.0.1:2345/v1", "",
        fetch_models=fetch,
    )

    assert seen[-1] == ("http://127.0.0.1:2345/v1", secret)
    assert json.loads(own_auth.read_text())["custom-local"]["key"] == secret
    assert secret not in json.dumps(updated)
    own_models = json.loads((data / "agent" / "runtime" / "models.json").read_text())
    assert "apiKey" not in own_models["providers"]["custom-local"]
    row = next(item for item in updated["providers"] if item["provider_id"] == "custom-local")
    assert row["keyless"] is False
    assert row["configured"] is True


def test_custom_provider_discovery_failure_keeps_models_and_warns(
        tmp_path, monkeypatch):
    global_dir = seed_global(tmp_path)
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    data = tmp_path / "data"
    pi_config.save_custom_provider(
        data, "custom-local", "http://127.0.0.1:1234/v1", "",
        fetch_models=lambda base, key: [{"id": "stub-chat"}],
    )

    def offline(base_url, api_key):
        raise RuntimeError("stub offline")

    result = pi_config.save_custom_provider(
        data, "custom-local", "http://127.0.0.1:1234/v1", "",
        fetch_models=offline,
    )

    assert any("模型发现失败" in warning and "stub offline" in warning
               for warning in result["warnings"])
    own_models = json.loads((data / "agent" / "runtime" / "models.json").read_text())
    assert own_models["providers"]["custom-local"]["models"][0]["id"] == "stub-chat"


def test_clearing_custom_provider_key_falls_back_to_keyless(tmp_path, monkeypatch):
    global_dir = seed_global(tmp_path)
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    data = tmp_path / "data"
    pi_config.save_custom_provider(
        data, "custom-local", "http://127.0.0.1:1234/v1", "secret-value",
        fetch_models=lambda base, key: [{"id": "stub-chat"}],
    )

    cleared = pi_config.clear_credential(data, "custom-local")

    runtime = data / "agent" / "runtime"
    assert "custom-local" not in json.loads((runtime / "auth.json").read_text())
    models = json.loads((runtime / "models.json").read_text())
    assert models["providers"]["custom-local"]["apiKey"] == pi_config._KEYLESS_API_KEY
    row = next(item for item in cleared["providers"] if item["provider_id"] == "custom-local")
    assert row["keyless"] is True
    assert row["configured"] is True


@pytest.mark.parametrize("base_url", [
    "",
    "ftp://127.0.0.1/v1",
    "127.0.0.1:1234/v1",
    "http://127.0.0.1/v1?token=bad",
    "http://127.0.0.1:bad/v1",
])
def test_custom_provider_rejects_invalid_base_url(tmp_path, base_url):
    with pytest.raises(ValueError, match="Base URL"):
        pi_config.save_custom_provider(
            tmp_path / "data", "custom-local", base_url, "",
            fetch_models=lambda base, key: [{"id": "stub-chat"}],
        )


def test_custom_provider_rejects_an_existing_provider_id(tmp_path, monkeypatch):
    global_dir = seed_global(tmp_path)
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    with pytest.raises(ValueError, match="已被现有配置占用"):
        pi_config.save_custom_provider(
            tmp_path / "data", "opencode-go", "http://127.0.0.1:1234/v1", "",
            fetch_models=lambda base, key: [{"id": "stub-chat"}],
        )
