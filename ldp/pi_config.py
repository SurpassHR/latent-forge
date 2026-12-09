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
import threading

from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


_PROVIDER_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_AUTH_METHODS = {"api_key", "oauth"}
_COPIED_CONFIG = ("models.json", "models-store.json")
_CUSTOM_PROVIDERS_FILE = "custom-providers.json"
_KEYLESS_API_KEY = "no-key"
_MODEL_DISCOVERY_TIMEOUT = 3.0
_LOCK = threading.RLock()


def global_agent_dir() -> Path:
    explicit = str(os.environ.get("PI_CODING_AGENT_DIR") or "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    return (Path.home() / ".pi" / "agent").resolve()


def runtime_dir(data_dir: Path) -> Path:
    return Path(data_dir).resolve() / "agent" / "runtime"


def auth_path(data_dir: Path) -> Path:
    return runtime_dir(data_dir) / "auth.json"


def models_path(data_dir: Path) -> Path:
    return runtime_dir(data_dir) / "models.json"


def custom_providers_path(data_dir: Path) -> Path:
    return runtime_dir(data_dir) / _CUSTOM_PROVIDERS_FILE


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
    models = _read_json(models_path(data_dir), {})
    providers = set()
    if isinstance(store, dict):
        providers.update(str(key) for key in store if str(key).strip())
    if isinstance(models, dict) and isinstance(models.get("providers"), dict):
        providers.update(str(key) for key in models["providers"] if str(key).strip())
    providers.update(_custom_providers(data_dir))
    return sorted(providers)


def _model_provider_map(data_dir: Path) -> dict:
    models = _read_json(models_path(data_dir), {})
    if not isinstance(models, dict):
        return {}
    providers = models.get("providers")
    return providers if isinstance(providers, dict) else {}


def _custom_providers(data_dir: Path) -> dict:
    data = _read_json(custom_providers_path(data_dir), {})
    if not isinstance(data, dict):
        return {}
    providers = data.get("providers")
    if not isinstance(providers, dict):
        return {}
    return {
        str(key): value for key, value in providers.items()
        if str(key).strip() and isinstance(value, dict)
    }


def _write_custom_providers(data_dir: Path, providers: dict) -> None:
    _write_secure(custom_providers_path(data_dir), {
        "schema": 1,
        "providers": providers,
    })


def custom_warnings(data_dir: Path) -> list[str]:
    warnings: list[str] = []
    for row in _custom_providers(data_dir).values():
        values = row.get("warnings")
        if not isinstance(values, list):
            continue
        for value in values:
            text = str(value or "").strip()
            if text and text not in warnings:
                warnings.append(text)
    return warnings


def public_config(data_dir: Path, *, warnings: list[str] | None = None) -> dict:
    directory = ensure_runtime_config(data_dir)
    settings = _read_json(directory / "settings.json", {})
    credentials = _auth(data_dir)
    model_providers = _model_provider_map(data_dir)
    custom = _custom_providers(data_dir)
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
        custom_row = custom.get(provider_id) if isinstance(custom.get(provider_id), dict) else {}
        model_row = model_providers.get(provider_id)
        model_row = model_row if isinstance(model_row, dict) else {}
        base_url = str(custom_row.get("base_url") or model_row.get("baseUrl") or "")
        keyless = bool(custom_row.get("keyless"))
        providers.append({
            "provider_id": provider_id,
            "auth_type": row["type"] if row else "",
            "configured": bool(row and row["configured"])
            or bool(keyless and provider_id in model_providers),
            "custom": bool(custom_row),
            "base_url": base_url,
            "keyless": keyless,
        })
    all_warnings: list[str] = []
    for value in [*(warnings or []), *custom_warnings(data_dir)]:
        text = str(value or "").strip()
        if text and text not in all_warnings:
            all_warnings.append(text)
    return {
        "ok": True,
        "agent_dir": str(directory),
        "auth_path": str(auth_path(data_dir)),
        "global_config_used": False,
        "default_provider": str(settings.get("defaultProvider") or ""),
        "default_model": str(settings.get("defaultModel") or ""),
        "providers": providers,
        "warnings": all_warnings,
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


def _validate_base_url(base_url: str) -> str:
    value = str(base_url or "").strip()
    if not value:
        raise ValueError("Base URL 不能为空")
    if len(value) > 400:
        raise ValueError("Base URL 过长")
    if any(char.isspace() for char in value):
        raise ValueError("Base URL 不合法")
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Base URL 必须是合法的 http:// 或 https:// 地址") from exc
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc or not hostname:
        raise ValueError("Base URL 必须是合法的 http:// 或 https:// 地址")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Base URL 不能包含用户名或密码")
    if parsed.query or parsed.fragment:
        raise ValueError("Base URL 不能包含查询参数或片段")
    return value.rstrip("/")


def _positive_int(value) -> int:
    if isinstance(value, bool):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def _model_entries(payload) -> list[dict]:
    rows = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ValueError("模型列表格式无效")
    models = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        model_id = str(row.get("id") or row.get("slug") or "").strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        entry = {"id": model_id}
        name = str(row.get("name") or row.get("display_name") or "").strip()
        if name and name != model_id:
            entry["name"] = name[:200]
        context_window = _positive_int(
            row.get("context_window") or row.get("context_length")
            or row.get("max_context_length")
        )
        if context_window:
            entry["contextWindow"] = context_window
        max_tokens = _positive_int(
            row.get("max_tokens") or row.get("max_completion_tokens")
        )
        if max_tokens:
            entry["maxTokens"] = max_tokens
        if isinstance(row.get("reasoning"), bool):
            entry["reasoning"] = row["reasoning"]
        models.append(entry)
    return models


def _fetch_models(base_url: str, api_key: str = "",
                  timeout: float = _MODEL_DISCOVERY_TIMEOUT) -> list[dict]:
    """Read an OpenAI-compatible ``/models`` list without logging credentials."""
    base = str(base_url or "").rstrip("/")
    candidates = [base + "/models"]
    if not base.endswith("/v1"):
        candidates.insert(0, base + "/v1/models")
    headers = {"Accept": "application/json", "User-Agent": "latent-forge-studio"}
    token = str(api_key or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    errors: list[str] = []
    for url in candidates:
        try:
            request = Request(url, headers=headers, method="GET")
            with urlopen(request, timeout=timeout) as response:
                body = response.read(4_000_000)
        except HTTPError as exc:
            if exc.code in {401, 403}:
                raise ValueError(f"模型发现鉴权失败（HTTP {exc.code}）") from exc
            errors.append(f"{url}: HTTP {exc.code}")
            continue
        except (URLError, OSError, TimeoutError) as exc:
            reason = getattr(exc, "reason", exc)
            errors.append(f"{url}: {reason}")
            continue
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeError, ValueError):
            errors.append(f"{url}: 返回不是 JSON")
            continue
        try:
            models = _model_entries(payload)
        except ValueError as exc:
            errors.append(f"{url}: {exc}")
            continue
        if models:
            return models
        errors.append(f"{url}: 没有返回可用模型")
    raise ValueError("无法发现模型：" + "; ".join(errors[:2]))


def discover_models(base_url: str, api_key: str = "", *,
                    timeout: float = _MODEL_DISCOVERY_TIMEOUT) -> list[dict]:
    base = _validate_base_url(base_url)
    return _fetch_models(base, api_key, timeout=timeout)


def _set_custom_keyless(data_dir: Path, provider_id: str, keyless: bool) -> None:
    custom = _custom_providers(data_dir)
    row = custom.get(provider_id)
    if not isinstance(row, dict):
        return
    custom[provider_id] = {**row, "keyless": bool(keyless)}
    _write_custom_providers(data_dir, custom)

    providers = _model_provider_map(data_dir)
    entry = providers.get(provider_id)
    if not isinstance(entry, dict):
        return
    entry = dict(entry)
    if keyless:
        entry["apiKey"] = _KEYLESS_API_KEY
    else:
        entry.pop("apiKey", None)
    providers[provider_id] = entry
    models = _read_json(models_path(data_dir), {})
    models = models if isinstance(models, dict) else {}
    models["providers"] = providers
    _write_secure(models_path(data_dir), models)


def save_custom_provider(data_dir: Path, provider_id: str, base_url: str,
                         api_key: str = "", *,
                         fetch_models: Callable[[str, str], list[dict]] | None = None) -> dict:
    provider = _validate_provider(provider_id)
    base = _validate_base_url(base_url)
    key = str(api_key or "").strip()
    if len(key) > 4096:
        raise ValueError("API Key 过长")
    warnings: list[str] = []
    with _LOCK:
        ensure_runtime_config(data_dir)
        providers = _model_provider_map(data_dir)
        custom = _custom_providers(data_dir)
        existing_custom = provider in custom
        if not existing_custom and (
                provider in providers or provider in _model_providers(data_dir)
                or provider in _auth(data_dir)):
            raise ValueError("Provider id 已被现有配置占用；请使用新的 provider_id")

        existing_entry = providers.get(provider)
        existing_entry = existing_entry if isinstance(existing_entry, dict) else {}
        existing_models = existing_entry.get("models")
        existing_models = existing_models if isinstance(existing_models, list) else []

        credentials = _auth(data_dir)
        credential = credentials.get(provider)
        credential = credential if isinstance(credential, dict) else None
        has_existing_key = bool(
            credential
            and credential.get("type") == "api_key"
            and str(credential.get("key") or "").strip()
        )
        existing_key = str(credential.get("key") or "").strip() if has_existing_key else ""

        reader = fetch_models or _fetch_models
        try:
            discovered = _model_entries(reader(base, key or existing_key))
        except Exception as exc:  # noqa: BLE001 - surfaced as a readable warning
            discovered = []
            warnings.append(f"模型发现失败：{exc}")
        if discovered:
            model_entries = discovered
        else:
            model_entries = existing_models
            if existing_models:
                warnings.append("已保留上一次发现的模型列表")
            else:
                warnings.append("Pi 模型目录暂时没有该 Provider 的模型")

        if key:
            credentials[provider] = {"type": "api_key", "key": key}
            _write_secure(auth_path(data_dir), credentials)
            keyless = False
        else:
            keyless = not has_existing_key and not (credential and credential.get("type") == "oauth")

        entry = dict(existing_entry)
        entry["name"] = str(entry.get("name") or provider)
        entry["baseUrl"] = base
        entry["api"] = "openai-completions"
        entry["models"] = model_entries
        if keyless:
            entry["apiKey"] = _KEYLESS_API_KEY
        else:
            entry.pop("apiKey", None)
        providers[provider] = entry
        models = _read_json(models_path(data_dir), {})
        models = models if isinstance(models, dict) else {}
        models["providers"] = providers
        _write_secure(models_path(data_dir), models)

        custom[provider] = {
            "base_url": base,
            "keyless": keyless,
            "warnings": list(warnings),
        }
        _write_custom_providers(data_dir, custom)

    result = public_config(data_dir, warnings=warnings)
    result["custom_provider"] = {
        "provider_id": provider,
        "base_url": base,
        "keyless": keyless,
        "models": [str(item.get("id") or "") for item in model_entries if item.get("id")],
    }
    return result


def save_api_key(data_dir: Path, provider_id: str, api_key: str) -> dict:
    provider = _validate_provider(provider_id)
    key = str(api_key or "").strip()
    if not key:
        raise ValueError("API Key 不能为空")
    if len(key) > 4096:
        raise ValueError("API Key 过长")
    with _LOCK:
        ensure_runtime_config(data_dir)
        path = auth_path(data_dir)
        credentials = _auth(data_dir)
        credentials[provider] = {"type": "api_key", "key": key}
        _write_secure(path, credentials)
        _set_custom_keyless(data_dir, provider, False)
        return public_config(data_dir)


def import_global_credential(data_dir: Path, provider_id: str,
                             method: str = "") -> dict:
    provider = _validate_provider(provider_id)
    wanted = str(method or "").strip().lower()
    if wanted and wanted not in _AUTH_METHODS:
        raise ValueError("认证方式只能是 api_key 或 oauth")
    with _LOCK:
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
        _set_custom_keyless(data_dir, provider, False)
        return public_config(data_dir)


def clear_credential(data_dir: Path, provider_id: str) -> dict:
    provider = _validate_provider(provider_id)
    with _LOCK:
        ensure_runtime_config(data_dir)
        path = auth_path(data_dir)
        credentials = _auth(data_dir)
        credentials.pop(provider, None)
        _write_secure(path, credentials)
        if provider in _custom_providers(data_dir):
            _set_custom_keyless(data_dir, provider, True)
        return public_config(data_dir)
