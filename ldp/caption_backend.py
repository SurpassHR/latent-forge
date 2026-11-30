"""Persisted caption backend configuration shared by Studio, MCP and CLI.

The default stays the project's built-in JoyCaption (llama.cpp).  Users can
switch to any OpenAI-compatible vision endpoint without changing the caption
stage itself.
"""

from __future__ import annotations

import json
import os

from pathlib import Path
from typing import Any


CONFIG_FILE = "caption.json"
DEFAULT_PORT = 8765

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


def load_config(data_dir: Path) -> dict[str, Any]:
    raw = _read_json(_path(data_dir))
    config = _merge(DEFAULT_CONFIG, raw)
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
        "max_tokens": _as_int(openai.get("max_tokens"), 512, minimum=16, maximum=8192),
        "timeout": _as_float(openai.get("timeout"), 180.0, minimum=10.0, maximum=1800.0),
        "temperature": _as_float(openai.get("temperature"), 0.6, minimum=0.0, maximum=2.0),
        "top_p": _as_float(openai.get("top_p"), 0.9, minimum=0.0, maximum=1.0),
    }
    return config


def save_config(data_dir: Path, patch: dict[str, Any]) -> dict[str, Any]:
    config = load_config(data_dir)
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
    if openai_patch.get("max_tokens") is not None:
        config["openai"]["max_tokens"] = _as_int(
            openai_patch["max_tokens"], config["openai"]["max_tokens"], minimum=16, maximum=8192)
    if openai_patch.get("timeout") is not None:
        config["openai"]["timeout"] = _as_float(
            openai_patch["timeout"], config["openai"]["timeout"], minimum=10.0, maximum=1800.0)
    if openai_patch.get("temperature") is not None:
        config["openai"]["temperature"] = _as_float(
            openai_patch["temperature"], config["openai"]["temperature"], minimum=0.0, maximum=2.0)
    if openai_patch.get("top_p") is not None:
        config["openai"]["top_p"] = _as_float(
            openai_patch["top_p"], config["openai"]["top_p"], minimum=0.0, maximum=1.0)

    path = _path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return config


def public_config(config: dict[str, Any]) -> dict[str, Any]:
    """A browser-safe view: never include the API key itself."""
    return {
        "backend": config["backend"],
        "local": {key: value for key, value in config["local"].items()},
        "openai": {
            key: value for key, value in config["openai"].items()
            if key != "api_key"
        } | {"has_api_key": bool(config["openai"].get("api_key"))},
    }


def default_local_url(port: int = DEFAULT_PORT) -> str:
    return f"http://127.0.0.1:{int(port)}/v1"

