"""Studio-owned Pi Agent runtime configuration.

The sidecar no longer reads ``~/.pi/agent`` directly.  Its credentials, model
configuration and default settings live under ``data/agent/runtime`` so that
changing them in Studio cannot alter the user's global Pi installation.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile

from pathlib import Path


_PROVIDER_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_AUTH_METHODS = {"api_key", "oauth"}
_COPIED_CONFIG = ("models.json", "models-store.json")


def global_agent_dir() -> Path:
    explicit = str(os.environ.get("PI_CODING_AGENT_DIR") or "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    return (Path.home() / ".pi" / "agent").resolve()


def runtime_dir(data_dir: Path) -> Path:
    return Path(data_dir).resolve() / "agent" / "runtime"


def auth_path(data_dir: Path) -> Path:
    return runtime_dir(data_dir) / "auth.json"


def _read_json(path: Path, default):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return default
    return value if isinstance(value, type(default)) else default


def _copy_private(source: Path, target: Path) -> None:
    """Copy one config file without ever publishing a world-readable secret."""
    if not source.is_file() or target.exists():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f".{target.name}.{os.getpid()}.part")
    try:
        shutil.copyfile(source, part)
        os.chmod(part, 0o600)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)


def _write_secure(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    handle = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent,
        prefix=f".{path.name}.", suffix=".part", delete=False,
    )
    part = Path(handle.name)
    try:
        with handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(part, 0o600)
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def ensure_runtime_config(data_dir: Path, *, global_dir: Path | None = None) -> Path:
    """Create Studio's private Pi config, seeding non-secret catalogs once."""
    directory = runtime_dir(data_dir)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    source = Path(global_dir).expanduser().resolve() if global_dir else global_agent_dir()
    for name in _COPIED_CONFIG:
        _copy_private(source / name, directory / name)
    settings = directory / "settings.json"
    if not settings.exists():
        _write_secure(settings, {})
    else:
        try:
            os.chmod(settings, 0o600)
        except OSError:
            pass
    auth = directory / "auth.json"
    if not auth.exists():
        _write_secure(auth, {})
    else:
        try:
            os.chmod(auth, 0o600)
        except OSError:
            pass
    return directory


def _auth(data_dir: Path) -> dict:
    path = auth_path(data_dir)
    data = _read_json(path, {})
    return data if isinstance(data, dict) else {}


def _model_providers(data_dir: Path) -> list[str]:
    store = _read_json(runtime_dir(data_dir) / "models-store.json", {})
    models = _read_json(runtime_dir(data_dir) / "models.json", {})
    providers = set()
    if isinstance(store, dict):
        providers.update(str(key) for key in store if str(key).strip())
    if isinstance(models, dict) and isinstance(models.get("providers"), dict):
        providers.update(str(key) for key in models["providers"] if str(key).strip())
    return sorted(providers)


def public_config(data_dir: Path) -> dict:
    directory = ensure_runtime_config(data_dir)
    settings = _read_json(directory / "settings.json", {})
    credentials = _auth(data_dir)
    auth_rows = []
    for provider_id, credential in sorted(credentials.items()):
        if not isinstance(credential, dict):
            continue
        kind = str(credential.get("type") or "").strip()
        auth_rows.append({
            "provider_id": str(provider_id),
            "type": kind,
            "configured": bool(kind in _AUTH_METHODS),
        })
    provider_ids = sorted(set(_model_providers(data_dir))
                          | {row["provider_id"] for row in auth_rows})
    providers = []
    for provider_id in provider_ids:
        row = next((item for item in auth_rows if item["provider_id"] == provider_id), None)
        providers.append({
            "provider_id": provider_id,
            "auth_type": row["type"] if row else "",
            "configured": bool(row and row["configured"]),
        })
    return {
        "ok": True,
        "agent_dir": str(directory),
        "auth_path": str(auth_path(data_dir)),
        "global_config_used": False,
        "default_provider": str(settings.get("defaultProvider") or ""),
        "default_model": str(settings.get("defaultModel") or ""),
        "providers": providers,
        "methods": [
            {"id": "api_key", "label": "API Key"},
            {"id": "oauth", "label": "OAuth / 从全局 Pi 导入"},
        ],
    }


def _validate_provider(provider_id: str) -> str:
    value = str(provider_id or "").strip()
    if not _PROVIDER_RE.fullmatch(value):
        raise ValueError("Provider id 不合法")
    return value


def save_api_key(data_dir: Path, provider_id: str, api_key: str) -> dict:
    provider = _validate_provider(provider_id)
    key = str(api_key or "").strip()
    if not key:
        raise ValueError("API Key 不能为空")
    if len(key) > 4096:
        raise ValueError("API Key 过长")
    ensure_runtime_config(data_dir)
    path = auth_path(data_dir)
    credentials = _auth(data_dir)
    credentials[provider] = {"type": "api_key", "key": key}
    _write_secure(path, credentials)
    return public_config(data_dir)


def import_global_credential(data_dir: Path, provider_id: str,
                             method: str = "") -> dict:
    provider = _validate_provider(provider_id)
    wanted = str(method or "").strip().lower()
    if wanted and wanted not in _AUTH_METHODS:
        raise ValueError("认证方式只能是 api_key 或 oauth")
    ensure_runtime_config(data_dir)
    source = _read_json(global_agent_dir() / "auth.json", {})
    credential = source.get(provider)
    if not isinstance(credential, dict):
        raise ValueError(f"全局 Pi 没有 {provider} 的凭据")
    kind = str(credential.get("type") or "").strip()
    if kind not in _AUTH_METHODS:
        raise ValueError(f"全局 Pi 的 {provider} 凭据类型不支持")
    if wanted and wanted != kind:
        raise ValueError(f"全局 Pi 的 {provider} 凭据是 {kind}，不是 {wanted}")
    path = auth_path(data_dir)
    credentials = _auth(data_dir)
    credentials[provider] = credential
    _write_secure(path, credentials)
    return public_config(data_dir)


def clear_credential(data_dir: Path, provider_id: str) -> dict:
    provider = _validate_provider(provider_id)
    ensure_runtime_config(data_dir)
    path = auth_path(data_dir)
    credentials = _auth(data_dir)
    credentials.pop(provider, None)
    _write_secure(path, credentials)
    return public_config(data_dir)
