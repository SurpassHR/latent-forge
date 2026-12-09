"""Studio-owned Pi Agent config, credentials and permissions."""

from __future__ import annotations

import json
import stat

from pathlib import Path

import pytest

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
