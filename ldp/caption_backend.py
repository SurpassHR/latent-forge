"""Persisted caption backend configuration shared by Studio, MCP and CLI.

The default stays the project's built-in JoyCaption (llama.cpp).  Users can
switch to any OpenAI-compatible vision endpoint without changing the caption
stage itself.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time

from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

from .model_providers import ModelProviderRegistry, WIRE_APIS

from . import backend_instances


CONFIG_FILE = "caption.json"
DEFAULT_PORT = 8765
INSTANCE_PREFIX = "cap"
_REGISTRIES: dict[str, ModelProviderRegistry] = {}
_REGISTRY_LOCK = threading.Lock()

DEFAULT_CONFIG: dict[str, Any] = {
    "backend": "local",
    "local": {
        "models_dir": "",
        "model_file": "",
        "mmproj_file": "",
        "port": DEFAULT_PORT,
        "llama_server": "",
    },
    "openai": {
        "base_url": "",
        "model": "",
        "api_key": "",
        "max_tokens": 512,
        "timeout": 180.0,
        "temperature": 0.6,
        "top_p": 0.9,
    },
}


def _path(data_dir: Path) -> Path:
    return Path(data_dir) / CONFIG_FILE


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _as_int(value: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        number = default if value in (None, "") else int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _as_float(value: Any, default: float, *, minimum: float, maximum: float) -> float:
    try:
        number = default if value in (None, "") else float(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    merged = {key: dict(value) if isinstance(value, dict) else value for key, value in base.items()}
    for key, value in patch.items():
        if key not in merged or value is None:
            continue
        if isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key].update({k: v for k, v in value.items() if v is not None})
        else:
            merged[key] = value
    return merged


def _normalise(raw: dict[str, Any]) -> dict[str, Any]:
    """One caption instance, coerced to the flat shape every reader expects."""
    config = _merge(DEFAULT_CONFIG, raw if isinstance(raw, dict) else {})
    backend = str(config.get("backend") or "local").strip().lower()
    config["backend"] = backend if backend in {"local", "openai"} else "local"

    local = config.get("local") if isinstance(config.get("local"), dict) else {}
    config["local"] = {
        "models_dir": str(local.get("models_dir") or "").strip(),
        "model_file": str(local.get("model_file") or "").strip(),
        "mmproj_file": str(local.get("mmproj_file") or "").strip(),
        "port": _as_int(local.get("port"), DEFAULT_PORT, minimum=1024, maximum=65535),
        "llama_server": str(local.get("llama_server") or "").strip(),
    }

    openai = config.get("openai") if isinstance(config.get("openai"), dict) else {}
    config["openai"] = {
        "base_url": str(openai.get("base_url") or "").strip().rstrip("/"),
        "model": str(openai.get("model") or "").strip(),
        "api_key": str(openai.get("api_key") or ""),
        "provider_id": str(openai.get("provider_id") or "").strip(),
        "max_tokens": _as_int(openai.get("max_tokens"), 512, minimum=16, maximum=8192),
        "timeout": _as_float(openai.get("timeout"), 180.0, minimum=10.0, maximum=1800.0),
        "temperature": _as_float(openai.get("temperature"), 0.6, minimum=0.0, maximum=2.0),
        "top_p": _as_float(openai.get("top_p"), 0.9, minimum=0.0, maximum=1.0),
    }
    return {"backend": config["backend"], "local": config["local"],
            "openai": config["openai"]}


def _document(data_dir: Path) -> dict[str, Any]:
    raw = _read_json(_path(data_dir))
    legacy = raw if not isinstance(raw.get("instances"), list) else None
    return backend_instances.document(raw, prefix=INSTANCE_PREFIX,
                                      coerce=_normalise, legacy=legacy)


def _write_document(data_dir: Path, document: dict[str, Any]) -> None:
    path = _path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"active_id": document["active_id"], "instances": document["instances"]}
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def load_config(data_dir: Path) -> dict[str, Any]:
    """The active instance, in the flat shape Studio, MCP and the CLI read."""
    return backend_instances.active(_document(data_dir))


def save_config(data_dir: Path, patch: dict[str, Any]) -> dict[str, Any]:
    document = _document(data_dir)
    config = backend_instances.active(document)
    if "backend" in patch and patch["backend"] is not None:
        backend = str(patch["backend"]).strip().lower()
        if backend not in {"local", "openai"}:
            raise ValueError("backend 只能是 local 或 openai")
        config["backend"] = backend

    local_patch = patch.get("local") if isinstance(patch.get("local"), dict) else {}
    for key in ("models_dir", "model_file", "mmproj_file", "llama_server"):
        if key in local_patch and local_patch[key] is not None:
            config["local"][key] = str(local_patch[key]).strip()
    if local_patch.get("port") is not None:
        config["local"]["port"] = _as_int(
            local_patch["port"], config["local"]["port"], minimum=1024, maximum=65535)

    openai_patch = patch.get("openai") if isinstance(patch.get("openai"), dict) else {}
    for key in ("base_url", "model"):
        if key in openai_patch and openai_patch[key] is not None:
            config["openai"][key] = str(openai_patch[key]).strip()
    config["openai"]["base_url"] = config["openai"]["base_url"].rstrip("/")
    # API key is write-only: omitted means keep, explicit empty string clears.
    if "api_key" in openai_patch and openai_patch["api_key"] is not None:
        config["openai"]["api_key"] = str(openai_patch["api_key"])
    if "provider_id" in openai_patch and openai_patch["provider_id"] is not None:
        config["openai"]["provider_id"] = str(openai_patch["provider_id"]).strip()
    if openai_patch.get("max_tokens") is not None:
        config["openai"]["max_tokens"] = _as_int(
            openai_patch["max_tokens"], config["openai"]["max_tokens"],
            minimum=16, maximum=8192)
    if openai_patch.get("timeout") is not None:
        config["openai"]["timeout"] = _as_float(
            openai_patch["timeout"], config["openai"]["timeout"],
            minimum=10.0, maximum=1800.0)
    if openai_patch.get("temperature") is not None:
        config["openai"]["temperature"] = _as_float(
            openai_patch["temperature"], config["openai"]["temperature"],
            minimum=0.0, maximum=2.0)
    if openai_patch.get("top_p") is not None:
        config["openai"]["top_p"] = _as_float(
            openai_patch["top_p"], config["openai"]["top_p"],
            minimum=0.0, maximum=1.0)

    config["updated"] = time.time()
    _write_document(data_dir, document)
    return config


def _is_blank(instance: dict[str, Any]) -> bool:
    return not (instance["openai"]["base_url"] or instance["openai"]["model"]
                or instance["local"]["models_dir"])


def _fallback_name(values: dict[str, Any]) -> str:
    config = _normalise(values)
    if config["backend"] == "openai":
        return (config["openai"]["base_url"] or config["openai"]["model"]
                or "OpenAI 兼容 LLM")[:80]
    return (config["local"]["models_dir"] or config["local"]["model_file"]
            or "内置 JoyCaption")[:80]




def provider_connection(data_dir: Path, provider_id: str) -> dict[str, Any]:
    """Resolve one auxiliary model-provider entry (endpoint + token), on demand."""
    return _registry(data_dir).provider_connection(provider_id)


def _registry(data_dir: Path) -> ModelProviderRegistry:
    """Keep model discovery caches warm across status / caption calls."""
    key = str(Path(data_dir).expanduser().resolve())
    with _REGISTRY_LOCK:
        registry = _REGISTRIES.get(key)
        if registry is None:
            registry = ModelProviderRegistry(lambda: Path(data_dir))
            _REGISTRIES[key] = registry
        return registry


def _opencode_api_base(base_url: str) -> str:
    """Map the OpenCode gateway root to its OpenAI-compatible base URL."""
    parsed = urlparse(str(base_url or "").rstrip("/"))
    if "opencode.ai" not in parsed.netloc.lower():
        return str(base_url or "").rstrip("/")
    path = parsed.path.rstrip("/")
    if path.endswith("/openai/v1"):
        return urlunparse(parsed._replace(path=path))
    if path.endswith("/v1"):
        path = path[:-3]
    return urlunparse(parsed._replace(path=path.rstrip("/") + "/openai/v1"))


def _request_headers(base_url: str, provider_id: str, model_id: str) -> dict[str, str]:
    """OpenCode Go requires a stable routing session for inference calls."""
    parsed = urlparse(str(base_url or ""))
    if "opencode.ai" not in parsed.netloc.lower():
        return {}
    digest = hashlib.sha256(
        f"{provider_id}\0{model_id}".encode()).hexdigest()[:24]
    return {"x-opencode-session": f"ses_{digest}"}


def resolve_openai(data_dir: Path, config: dict[str, Any]) -> dict[str, Any]:
    """The OpenAI-compatible endpoint a caption call should use.

    A caption instance can borrow an auxiliary model provider instead of
    storing its own base URL and key: ``openai.provider_id`` wins over the
    manually typed fields, and the provider's token never lands in caption.json.
    """
    openai = dict(config.get("openai") or {})
    provider_id = str(openai.get("provider_id") or "").strip()
    if not provider_id:
        return openai
    model_id = str(openai.get("model") or "").strip()
    try:
        registry = _registry(data_dir)
        connection = registry.provider_connection(provider_id)
    except Exception:  # noqa: BLE001 - unknown provider falls back to manual fields
        return openai
    model_info = None
    vision_models: list[str] = []
    try:
        listing = registry.list_models(provider_id)
        models = listing.get("models") or []
        model_info = next((item for item in models if item.get("id") == model_id), None)
        vision_models = [
            str(item["id"]) for item in models
            if item.get("supports_images") is True
        ][:8]
    except Exception:  # noqa: BLE001 - model metadata is optional
        pass

    provider_base = str(connection.get("base_url") or
                        openai.get("base_url") or "").rstrip("/")
    provider_wire = str(connection.get("wire_api") or "chat-completions")
    recommended = str((model_info or {}).get("recommended_api") or "")
    wire_api = recommended if recommended in WIRE_APIS else provider_wire
    if wire_api not in WIRE_APIS:
        wire_api = "chat-completions"
    endpoints = (model_info or {}).get("api_endpoints") or {}
    base_url = str(endpoints.get(wire_api) or "").rstrip("/")
    if not base_url:
        base_url = _opencode_api_base(provider_base)
    efforts = (model_info or {}).get("reasoning_efforts") or []
    reasoning_effort = ""
    if (model_info or {}).get("supports_reasoning"):
        reasoning_effort = "low" if "low" in efforts else (efforts[0] if efforts else "low")
    return {
        **openai,
        "base_url": base_url,
        "api_key": str(connection.get("token") or ""),
        "wire_api": wire_api,
        "request_headers": _request_headers(base_url, provider_id, model_id),
        "supports_images": (model_info or {}).get("supports_images"),
        "vision_models": vision_models,
        "reasoning_effort": reasoning_effort,
    }


def public_config(config: dict[str, Any]) -> dict[str, Any]:
    """A browser-safe view: never include the API key itself."""
    return {
        "backend": config["backend"],
        "local": {key: value for key, value in config["local"].items()},
        "openai": {
            key: value for key, value in config["openai"].items()
            if key not in {"api_key", "request_headers", "vision_models", "model_info"}
        } | {"has_api_key": bool(config["openai"].get("api_key"))},
    }


def public_instance(instance: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": instance["id"],
        "name": instance["name"],
        **public_config(instance),
        "created": instance["created"],
        "updated": instance["updated"],
    }


def public_instances(data_dir: Path) -> dict[str, Any]:
    document = _document(data_dir)
    return {
        "active_id": document["active_id"],
        "instances": [public_instance(item) for item in document["instances"]],
    }


def create_instance(data_dir: Path, values: dict[str, Any] | None = None,
                    *, name: str = "") -> dict[str, Any]:
    document = _document(data_dir)
    values = values or {}
    incoming = _normalise(values)
    if len(document["instances"]) == 1 and _is_blank(document["instances"][0]) \
            and not _is_blank(incoming):
        # A fresh install starts with one empty instance; configure it in place.
        backend_instances.update(
            document, document["active_id"], coerce=_normalise,
            patch={**values, "name": name or _fallback_name(values)})
    else:
        backend_instances.create(document, prefix=INSTANCE_PREFIX,
                                 coerce=_normalise, values=values,
                                 name=name or _fallback_name(values))
    _write_document(data_dir, document)
    return public_instances(data_dir)


def update_instance(data_dir: Path, instance_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    document = _document(data_dir)
    backend_instances.update(document, instance_id, coerce=_normalise, patch=patch)
    _write_document(data_dir, document)
    return public_instances(data_dir)


def delete_instance(data_dir: Path, instance_id: str) -> dict[str, Any]:
    document = _document(data_dir)
    backend_instances.delete(document, instance_id)
    _write_document(data_dir, document)
    return public_instances(data_dir)


def select_instance(data_dir: Path, instance_id: str) -> dict[str, Any]:
    document = _document(data_dir)
    backend_instances.select(document, instance_id)
    _write_document(data_dir, document)
    return public_instances(data_dir)


def default_local_url(port: int = DEFAULT_PORT) -> str:
    return f"http://127.0.0.1:{int(port)}/v1"


def load_instance(data_dir: Path, instance_id: str) -> dict[str, Any]:
    """One instance's config, for a probe that must not switch the active one."""
    return backend_instances.require(_document(data_dir), instance_id)

