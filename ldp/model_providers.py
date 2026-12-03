"""Studio-scoped OpenAI-compatible providers for auxiliary generation tasks.

The Pi Agent runtime inherits models and credentials from the global Pi agent
directory. This registry remains for captioning and training-prompt generation,
which need an explicitly configured OpenAI-compatible endpoint.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import time
import uuid

from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import requests


SETTINGS_FILE = "model_provider_settings.json"
PROVIDERS_FILE = "model_providers.json"
LEGACY_SETTINGS_FILE = "agent_settings.json"
LEGACY_PROVIDERS_FILE = "codex_providers.json"
CACHE_TTL = 60.0
DEFAULT_TIMEOUT = 8.0
PROVIDER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
MODEL_ID_RE = re.compile(r"^[^\s\"'<>]{1,240}$")
WIRE_APIS = {"chat-completions", "responses"}


class ModelProviderError(RuntimeError):
    """A provider/model operation that can be shown to the user."""


class ModelUnavailableError(ModelProviderError):
    def __init__(self, message: str, *, provider_id: str, model_id: str,
                 suggestions: list[str] | None = None):
        super().__init__(message)
        self.provider_id = provider_id
        self.model_id = model_id
        self.suggestions = suggestions or []

    def as_payload(self) -> dict:
        return {
            "error": str(self),
            "code": "model_unavailable",
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "suggestions": self.suggestions,
            "settings_route": "#/settings",
        }


def _now() -> float:
    return round(time.time(), 3)


def _read_json(path: Path, fallback: Any) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return fallback


def _write_private_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _clean_id(value: Any) -> str:
    text = str(value or "").strip()
    if not PROVIDER_ID_RE.fullmatch(text):
        raise ModelProviderError("Provider ID 只能包含字母、数字、点、下划线和短横线")
    return text


def _clean_model(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise ModelProviderError("模型 ID 不能为空")
    if not MODEL_ID_RE.fullmatch(text):
        raise ModelProviderError("模型 ID 含有非法字符")
    return text


def _wire_api(value: Any, default: str = "chat-completions") -> str:
    text = str(value or "").strip().lower().replace("_", "-")
    aliases = {
        "chat": "chat-completions",
        "chatcompletions": "chat-completions",
        "chat-completion": "chat-completions",
        "response": "responses",
    }
    text = aliases.get(text, text)
    return text if text in WIRE_APIS else default


def migrate_legacy_config(data_dir: Path, *, dry_run: bool = False) -> dict:
    """Copy old Studio provider config into the new names without deleting it."""
    data_dir = Path(data_dir)
    providers_path = data_dir / PROVIDERS_FILE
    settings_path = data_dir / SETTINGS_FILE
    legacy_providers = data_dir / LEGACY_PROVIDERS_FILE
    legacy_settings = data_dir / LEGACY_SETTINGS_FILE
    report = {
        "schema": 1,
        "dry_run": bool(dry_run),
        "source": str(data_dir),
        "providers": {"from": str(legacy_providers), "to": str(providers_path),
                      "exists": legacy_providers.is_file(), "written": False},
        "settings": {"from": str(legacy_settings), "to": str(settings_path),
                     "exists": legacy_settings.is_file(), "written": False},
    }
    if providers_path.exists() or not legacy_providers.is_file():
        report["providers"]["exists"] = legacy_providers.is_file()
    else:
        data = _read_json(legacy_providers, {})
        providers = data.get("providers") if isinstance(data, dict) else None
        if isinstance(providers, list):
            report["providers"]["count"] = len(providers)
            report["providers"]["written"] = not dry_run
            if not dry_run:
                _write_private_json(providers_path, {
                    "schema": 1,
                    "migrated_from": LEGACY_PROVIDERS_FILE,
                    "providers": providers,
                })
    if not settings_path.exists() and legacy_settings.is_file():
        data = _read_json(legacy_settings, {})
        if isinstance(data, dict) and data.get("provider_id") and data.get("model_id"):
            report["settings"]["selection"] = {
                "provider_id": str(data["provider_id"]),
                "model_id": str(data["model_id"]),
            }
            report["settings"]["written"] = not dry_run
            if not dry_run:
                _write_private_json(settings_path, report["settings"]["selection"])
    return report


class ModelProviderRegistry:
    def __init__(
        self,
        data_dir: Callable[[], Path],
        *,
        fetch_models: Callable[[dict], list[dict]] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self._data_dir = data_dir
        self._fetch_models = fetch_models or self._http_models
        self._clock = clock
        self._cache: dict[str, dict] = {}
        self._migrated = False

    # -- file helpers ----------------------------------------------------
    def _ensure_migrated(self) -> None:
        if self._migrated:
            return
        self._migrated = True
        try:
            migrate_legacy_config(Path(self._data_dir()))
        except OSError:
            pass

    def _settings_path(self) -> Path:
        return Path(self._data_dir()) / SETTINGS_FILE

    def _providers_path(self) -> Path:
        return Path(self._data_dir()) / PROVIDERS_FILE

    def _custom_document(self) -> dict:
        self._ensure_migrated()
        data = _read_json(self._providers_path(), {})
        if not isinstance(data, dict) or not isinstance(data.get("providers"), list):
            return {"schema": 1, "providers": []}
        return data

    def _settings(self) -> dict:
        self._ensure_migrated()
        data = _read_json(self._settings_path(), {})
        return data if isinstance(data, dict) else {}

    # -- provider views --------------------------------------------------
    def provider_public_list(self) -> list[dict]:
        providers: list[dict] = []
        for raw in self._custom_document()["providers"]:
            if not isinstance(raw, dict):
                continue
            provider_id = str(raw.get("id") or "").strip()
            if not provider_id:
                continue
            providers.append({
                "id": provider_id,
                "name": str(raw.get("name") or provider_id),
                "base_url": str(raw.get("base_url") or ""),
                "source": "studio",
                "editable": True,
                "has_token": bool(str(raw.get("api_key") or "").strip()),
                "auth_kind": "studio",
                "manual_models": [str(item) for item in (raw.get("manual_models") or [])],
                "allow_unverified": bool(raw.get("allow_unverified")),
                "wire_api": _wire_api(raw.get("wire_api")),
                "compatible": True,
            })
        return providers

    def _provider(self, provider_id: str) -> dict:
        provider_id = _clean_id(provider_id)
        for item in self._custom_document()["providers"]:
            if isinstance(item, dict) and str(item.get("id") or "") == provider_id:
                return {
                    "id": provider_id,
                    "name": str(item.get("name") or provider_id),
                    "base_url": str(item.get("base_url") or "").rstrip("/"),
                    "token": str(item.get("api_key") or "").strip(),
                    "manual_models": [str(m) for m in (item.get("manual_models") or [])],
                    "allow_unverified": bool(item.get("allow_unverified")),
                    "wire_api": _wire_api(item.get("wire_api")),
                }
        raise ModelProviderError(f"未知 Provider：{provider_id}")

    def provider_connection(self, provider_id: str) -> dict:
        """Resolved endpoint/credential for server-side model calls."""
        return self._provider(provider_id)

    # -- model discovery -------------------------------------------------
    @staticmethod
    def _auth_header(token: str) -> dict[str, str]:
        token = token.strip()
        if not token:
            return {}
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        return {"Authorization": f"Bearer {token}"}

    def _http_models(self, provider: dict) -> list[dict]:
        base = str(provider.get("base_url") or "").rstrip("/")
        if not base:
            raise ModelProviderError("Provider 没有 Base URL")
        candidates = [base + "/models"]
        if not base.endswith("/v1"):
            candidates = [base + "/v1/models", base + "/models"]
        errors = []
        for url in candidates:
            try:
                response = requests.get(
                    url,
                    headers=self._auth_header(provider.get("token") or ""),
                    timeout=DEFAULT_TIMEOUT,
                )
            except requests.RequestException as exc:
                errors.append(f"{url}: {exc}")
                continue
            if response.status_code in {401, 403}:
                raise ModelProviderError(f"Provider 鉴权失败（HTTP {response.status_code}）")
            if response.status_code == 404:
                errors.append(f"{url}: HTTP 404")
                continue
            if response.status_code >= 400:
                errors.append(f"{url}: HTTP {response.status_code}")
                continue
            try:
                payload = response.json()
            except ValueError:
                errors.append(f"{url}: 返回不是 JSON")
                continue
            rows = payload.get("data") if isinstance(payload, dict) else payload
            if not isinstance(rows, list):
                errors.append(f"{url}: 模型列表格式无效")
                continue
            return [row for row in rows if isinstance(row, dict)]
        raise ModelProviderError("无法读取模型列表：" + "; ".join(errors[:2]))

    @staticmethod
    def _model_rows(provider_id: str, rows: list[dict]) -> tuple[list[dict], set[str]]:
        models: list[dict] = []
        seen: set[str] = set()
        for row in rows:
            model_id = str(row.get("id") or row.get("slug") or "").strip()
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            modalities = row.get("modalities")
            inputs = []
            if isinstance(modalities, dict) and isinstance(modalities.get("input"), list):
                inputs = [str(item) for item in modalities["input"]]
            api = row.get("api") if isinstance(row.get("api"), dict) else {}
            api_endpoints = {}
            for api_name, api_config in api.items():
                if not isinstance(api_config, dict):
                    continue
                base_url = str(api_config.get("base_url") or "").strip().rstrip("/")
                if base_url:
                    api_endpoints[str(api_name)] = base_url
            declared = row.get("supports_images")
            supports_images = None
            if inputs:
                supports_images = any(item.lower().startswith("image/") for item in inputs)
            elif isinstance(declared, bool):
                supports_images = declared
            capabilities = row.get("capabilities") if isinstance(row.get("capabilities"), dict) else {}
            reasoning = capabilities.get("reasoning") \
                if isinstance(capabilities.get("reasoning"), dict) else {}
            reasoning_efforts = [
                str(item) for item in (reasoning.get("effort") or [])
                if str(item).strip()
            ]
            models.append({
                "id": model_id,
                "display_name": str(row.get("display_name") or row.get("name") or model_id),
                "provider_id": provider_id,
                "source": "discovered",
                "available": True,
                "verification": "valid",
                "owned_by": str(row.get("owned_by") or ""),
                "description": str(row.get("description") or ""),
                "input_modalities": inputs,
                "supports_images": supports_images,
                "recommended_api": _wire_api(row.get("recommended_api"), default=""),
                "api_endpoints": api_endpoints,
                "supports_reasoning": bool(reasoning.get("supported")) or bool(reasoning_efforts),
                "reasoning_efforts": reasoning_efforts,
            })
        return models, seen

    def _signature(self, provider: dict) -> str:
        raw = f"{provider.get('base_url')}\0{provider.get('token')}"
        return hashlib.sha256(raw.encode()).hexdigest()

    def list_models(self, provider_id: str, *, refresh: bool = False) -> dict:
        provider = self._provider(provider_id)
        signature = self._signature(provider)
        now = self._clock()
        cached = self._cache.get(provider_id)
        if not refresh and cached and cached.get("signature") == signature \
                and now - float(cached.get("fetched_at") or 0) < CACHE_TTL:
            return {**cached["payload"], "cached": True}
        detail = ""
        status = "ok"
        rows: list[dict] = []
        try:
            rows = self._fetch_models(provider)
        except Exception as exc:  # noqa: BLE001 - returned as provider health
            detail = str(exc)
            status = "error"
            if cached and cached.get("signature") == signature:
                payload = cached["payload"]
                return {**payload, "status": "stale", "detail": detail, "cached": True}
        models, seen = self._model_rows(provider_id, rows)
        for model_id in provider.get("manual_models") or []:
            model_id = str(model_id)
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            models.append({
                "id": model_id,
                "display_name": model_id,
                "provider_id": provider_id,
                "source": "manual",
                "available": bool(provider.get("allow_unverified")),
                "verification": "unverified",
                "owned_by": "manual",
                "description": "手工添加，未通过 Provider 模型发现验证",
                "input_modalities": [],
                "supports_images": None,
                "recommended_api": "",
                "api_endpoints": {},
                "supports_reasoning": False,
                "reasoning_efforts": [],
            })
        payload = {
            "provider_id": provider_id,
            "models": models,
            "status": status,
            "detail": detail,
            "fetched_at": now if status == "ok" else None,
            "cached": False,
        }
        if status == "ok":
            self._cache[provider_id] = {
                "signature": signature, "fetched_at": now, "payload": payload,
            }
        return payload

    def model_info(self, provider_id: str, model_id: str, *,
                   refresh: bool = False) -> dict | None:
        """Metadata for one model, including its native wire API and image support."""
        listing = self.list_models(provider_id, refresh=refresh)
        wanted = str(model_id or "").strip()
        return next((item for item in listing.get("models") or []
                     if item.get("id") == wanted), None)

    def discover_models(self, base_url: str, token: str = "") -> dict:
        """Discover models for a one-off Base URL without saving a provider."""
        base = str(base_url or "").strip().rstrip("/")
        if not base:
            raise ModelProviderError("Base URL 不能为空")
        now = self._clock()
        try:
            rows = self._fetch_models({"base_url": base, "token": str(token or "")})
        except Exception as exc:  # noqa: BLE001 - shown in the caption form
            return {
                "provider_id": "", "models": [], "status": "error",
                "detail": str(exc), "fetched_at": None, "cached": False,
            }
        models, _ = self._model_rows("", rows)
        return {
            "provider_id": "", "models": models, "status": "ok",
            "detail": "", "fetched_at": now, "cached": False,
        }

    def _validate_listing(self, provider_id: str, model_id: str, listing: dict) -> dict:
        model_id = _clean_model(model_id)
        provider = self._provider(provider_id)
        models = listing.get("models") or []
        match = next((model for model in models if model.get("id") == model_id), None)
        status = listing.get("status")
        if match and match.get("verification") == "unverified" and not provider.get("allow_unverified"):
            return {
                "status": "invalid",
                "detail": "该模型是手工添加且未验证；启用“允许未验证模型”后才能使用",
                "checked_at": self._clock(),
                "suggestions": [m["id"] for m in models if m.get("available")][:8],
            }
        if match:
            return {
                "status": "valid",
                "detail": "模型在 Provider 的可用列表中",
                "checked_at": self._clock(),
                "suggestions": [],
            }
        if status in {"ok", "stale"} and models:
            return {
                "status": "invalid",
                "detail": f"Provider 的模型列表中没有 {model_id}",
                "checked_at": self._clock(),
                "suggestions": [m["id"] for m in models if m.get("available")][:8],
            }
        return {
            "status": "unknown",
            "detail": listing.get("detail") or "无法读取模型列表；发送前无法预检",
            "checked_at": self._clock(),
            "suggestions": [],
        }

    def validate(self, provider_id: str, model_id: str, *, refresh: bool = False) -> dict:
        listing = self.list_models(provider_id, refresh=refresh)
        return self._validate_listing(provider_id, model_id, listing)

    def require_available(self, provider_id: str, model_id: str,
                          *, refresh: bool = False) -> dict:
        validation = self.validate(provider_id, model_id, refresh=refresh)
        if validation.get("status") == "invalid":
            raise ModelUnavailableError(
                validation.get("detail") or "当前模型不可用",
                provider_id=provider_id,
                model_id=model_id,
                suggestions=validation.get("suggestions") or [],
            )
        return validation

    # -- selection -------------------------------------------------------
    def default_selection(self) -> dict:
        settings = self._settings()
        provider_id = str(settings.get("provider_id") or "").strip()
        model_id = str(settings.get("model_id") or "").strip()
        providers = {provider["id"] for provider in self.provider_public_list()}
        if provider_id in providers and model_id:
            return {"provider_id": provider_id, "model_id": model_id}
        return {"provider_id": "", "model_id": ""}

    def save_default(self, provider_id: str, model_id: str) -> dict:
        provider_id = _clean_id(provider_id)
        model_id = _clean_model(model_id)
        self._provider(provider_id)
        self.require_available(provider_id, model_id)
        _write_private_json(self._settings_path(), {
            "provider_id": provider_id,
            "model_id": model_id,
            "updated_at": _now(),
        })
        return {"provider_id": provider_id, "model_id": model_id}

    # -- custom provider CRUD -------------------------------------------
    def _provider_body(self, body: dict, existing: dict | None = None) -> dict:
        existing = existing or {}
        name = str(body.get("name") if body.get("name") is not None
                   else existing.get("name") or "").strip()
        if not name:
            raise ModelProviderError("Provider 名称不能为空")
        base_url = str(body.get("base_url") if body.get("base_url") is not None
                       else existing.get("base_url") or "").strip().rstrip("/")
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ModelProviderError("Base URL 必须是 http:// 或 https:// 地址")
        manual = body.get("manual_models")
        if manual is None:
            manual = existing.get("manual_models") or []
        manual_models = []
        for item in manual if isinstance(manual, list) else []:
            try:
                manual_models.append(_clean_model(item))
            except ModelProviderError:
                continue
        api_key = body.get("api_key")
        if api_key is None:
            api_key = existing.get("api_key") or ""
        wire_api = _wire_api(body.get("wire_api", existing.get("wire_api")))
        return {
            "name": name,
            "base_url": base_url,
            "api_key": str(api_key).strip(),
            "manual_models": list(dict.fromkeys(manual_models)),
            "allow_unverified": bool(body.get("allow_unverified", existing.get("allow_unverified", False))),
            "wire_api": wire_api,
        }

    def create_provider(self, body: dict) -> dict:
        provider = self._provider_body(body)
        provider["id"] = f"studio_{uuid.uuid4().hex[:10]}"
        doc = self._custom_document()
        doc.setdefault("schema", 1)
        doc["providers"].append(provider)
        _write_private_json(self._providers_path(), doc)
        return next(item for item in self.provider_public_list() if item["id"] == provider["id"])

    def update_provider(self, provider_id: str, body: dict) -> dict:
        provider_id = _clean_id(provider_id)
        doc = self._custom_document()
        index = next((i for i, item in enumerate(doc["providers"])
                      if isinstance(item, dict) and item.get("id") == provider_id), None)
        if index is None:
            raise ModelProviderError(f"未知 Provider：{provider_id}")
        provider = self._provider_body(body, doc["providers"][index])
        provider["id"] = provider_id
        doc["providers"][index] = provider
        _write_private_json(self._providers_path(), doc)
        self._cache.pop(provider_id, None)
        return next(item for item in self.provider_public_list() if item["id"] == provider_id)

    def delete_provider(self, provider_id: str) -> None:
        provider_id = _clean_id(provider_id)
        doc = self._custom_document()
        kept = [item for item in doc["providers"]
                if not (isinstance(item, dict) and item.get("id") == provider_id)]
        if len(kept) == len(doc["providers"]):
            raise ModelProviderError(f"未知 Provider：{provider_id}")
        doc["providers"] = kept
        _write_private_json(self._providers_path(), doc)
        self._cache.pop(provider_id, None)
        selection = self.default_selection()
        if selection.get("provider_id") == provider_id:
            try:
                self._settings_path().unlink(missing_ok=True)
            except OSError:
                pass

    # -- public settings -------------------------------------------------
    def settings_payload(self, *, provider_id: str | None = None,
                         refresh: bool = False) -> dict:
        providers = self.provider_public_list()
        selection = self.default_selection()
        active_id = provider_id or selection.get("provider_id") or (providers[0]["id"] if providers else "")
        listing = {"provider_id": active_id, "models": [], "status": "error",
                   "detail": "没有可用 Provider", "fetched_at": None, "cached": False}
        validation = {"status": "unknown", "detail": "没有可用 Provider",
                      "checked_at": _now(), "suggestions": []}
        active_provider = next((item for item in providers if item["id"] == active_id), None)
        if active_id:
            try:
                listing = self.list_models(active_id, refresh=refresh)
                if selection.get("provider_id") == active_id and selection.get("model_id"):
                    validation = self._validate_listing(active_id, selection["model_id"], listing)
            except ModelProviderError as exc:
                listing["detail"] = str(exc)
        return {
            "providers": providers,
            "provider": active_provider,
            "models": listing.get("models") or [],
            "models_status": listing.get("status"),
            "models_detail": listing.get("detail") or "",
            "models_cached": bool(listing.get("cached")),
            "selection": selection,
            "validation": validation,
            "config_path": str(self._providers_path()),
        }


def _main() -> int:
    parser = argparse.ArgumentParser(description="Migrate legacy Studio provider config")
    parser.add_argument("data_dir", nargs="?", default="data")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    report = migrate_legacy_config(Path(args.data_dir), dry_run=args.dry_run)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())

