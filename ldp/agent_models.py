"""Studio-scoped Codex provider and model registry.

Codex remains the agent runtime, but Studio chooses the provider/model for
each exec/resume invocation.  Imported Codex providers are read-only; custom
Studio providers live in a local 0600 JSON file.  Secrets are never returned by
the public API or placed on the Codex command line.
"""

from __future__ import annotations

import hashlib
import copy
import json
import os
import re
import time
import tomllib
import uuid

from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import requests


SETTINGS_FILE = "agent_settings.json"
PROVIDERS_FILE = "codex_providers.json"
CACHE_TTL = 60.0
DEFAULT_TIMEOUT = 8.0
PROVIDER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
MODEL_ID_RE = re.compile(r"^[^\s\"'<>]{1,240}$")


class AgentModelError(RuntimeError):
    """A provider/model operation that can be shown to the user."""


class ModelUnavailableError(AgentModelError):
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
        raise AgentModelError("Provider ID 只能包含字母、数字、点、下划线和短横线")
    return text


def _clean_model(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise AgentModelError("模型 ID 不能为空")
    if not MODEL_ID_RE.fullmatch(text):
        raise AgentModelError("模型 ID 含有非法字符")
    return text


def _toml_string(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


class CodexModelRegistry:
    def __init__(
        self,
        data_dir: Callable[[], Path],
        *,
        codex_home: Path | str | None = None,
        fetch_models: Callable[[dict], list[dict]] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self._data_dir = data_dir
        self._codex_home = Path(codex_home).expanduser() if codex_home else None
        self._fetch_models = fetch_models or self._http_models
        self._clock = clock
        self._cache: dict[str, dict] = {}
        self._catalog_cache: tuple[str, dict[str, dict]] | None = None
        self._raw_catalog_cache: tuple[str, Path, dict] | None = None

    # -- file helpers ----------------------------------------------------
    def home(self) -> Path:
        if self._codex_home is not None:
            return self._codex_home
        raw = os.environ.get("CODEX_HOME", "").strip()
        return Path(raw).expanduser() if raw else Path.home() / ".codex"

    def _settings_path(self) -> Path:
        return Path(self._data_dir()) / SETTINGS_FILE

    def _providers_path(self) -> Path:
        return Path(self._data_dir()) / PROVIDERS_FILE

    def _global_config(self) -> dict:
        try:
            data = tomllib.loads((self.home() / "config.toml").read_text())
        except (OSError, ValueError):
            data = {}
        return data if isinstance(data, dict) else {}

    def _catalog(self) -> dict[str, dict]:
        path = self._catalog_source_path()
        try:
            stamp = f"{path}:{path.stat().st_mtime_ns}"
        except OSError:
            stamp = str(path)
        if self._catalog_cache and self._catalog_cache[0] == stamp:
            return self._catalog_cache[1]
        data = _read_json(path, {})
        rows = data.get("models") if isinstance(data, dict) else None
        catalog: dict[str, dict] = {}
        for item in rows or []:
            if not isinstance(item, dict):
                continue
            slug = str(item.get("slug") or item.get("id") or "").strip()
            if not slug:
                continue
            levels = [str(level.get("effort") or "")
                      for level in (item.get("supported_reasoning_levels") or [])
                      if isinstance(level, dict) and level.get("effort")]
            catalog[slug] = {
                "display_name": str(item.get("display_name") or slug),
                "description": str(item.get("description") or ""),
                "context_window": item.get("context_window") or item.get("max_context_window"),
                "default_reasoning_level": item.get("default_reasoning_level"),
                "reasoning_levels": levels,
            }
        # Codex sends the provider model id (for example
        # ``deepseek-v4.1-flash``) while the catalog often keys the same model
        # by ``provider/deepseek-v4.1-flash``.  Expose the short alias to the
        # Studio model picker as well.
        for slug, meta in list(catalog.items()):
            alias = slug.rsplit("/", 1)[-1]
            if alias and alias != slug and alias not in catalog:
                catalog[alias] = {**meta, "catalog_slug": slug}
        self._catalog_cache = (stamp, catalog)
        return catalog

    def _catalog_source_path(self) -> Path:
        config = self._global_config()
        raw_path = str(config.get("model_catalog_json") or "").strip()
        path = Path(raw_path).expanduser() if raw_path else self.home() / "models.json"
        if not path.is_absolute():
            path = self.home() / path
        return path

    def _raw_catalog(self) -> tuple[Path, dict]:
        path = self._catalog_source_path()
        try:
            stamp = f"{path}:{path.stat().st_mtime_ns}"
        except OSError:
            stamp = str(path)
        if self._raw_catalog_cache and self._raw_catalog_cache[0] == stamp:
            return self._raw_catalog_cache[1], self._raw_catalog_cache[2]
        data = _read_json(path, {})
        if not isinstance(data, dict):
            data = {}
        self._raw_catalog_cache = (stamp, path, data)
        return path, data

    def _catalog_source_entry(self, model_id: str,
                              provider_id: str = "") -> dict | None:
        _, data = self._raw_catalog()
        rows = data.get("models")
        if not isinstance(rows, list):
            return None
        provider: dict | None = None
        if provider_id:
            try:
                provider = self._provider(provider_id)
            except AgentModelError:
                provider = None
        provider_name = str((provider or {}).get("name") or "").lower()
        provider_host = urlparse(str((provider or {}).get("base_url") or "")).netloc.lower()
        best: tuple[int, dict] | None = None
        for item in rows:
            if not isinstance(item, dict):
                continue
            slug = str(item.get("slug") or item.get("id") or "").strip()
            if not slug:
                continue
            provenance = item.get("opencodex_capability_provenance")
            provenance = provenance if isinstance(provenance, dict) else {}
            score = 0
            if slug == model_id:
                score = 100
            elif slug.endswith("/" + model_id):
                score = 40
            if str(provenance.get("model_id") or "") == model_id:
                score += 20
            haystack = " ".join([
                slug, str(item.get("description") or ""),
                str(provenance.get("provider") or ""),
            ]).lower()
            if provider_name and provider_name in haystack:
                score += 5
            if provider_host:
                parts = [part for part in provider_host.split(".") if part]
                if any(part in haystack for part in parts):
                    score += 2
            if score and (best is None or score > best[0]):
                best = (score, item)
        return best[1] if best else None

    def model_catalog_path(self, selection: dict) -> Path | None:
        """Return a catalog that knows the selected provider's model id.

        Codex resolves metadata by exact slug.  Third-party providers expose
        short ids such as ``deepseek-v4.1-flash`` while the shared catalog may
        only contain ``opencode-go/deepseek-v4.1-flash``.  We write a local
        alias catalog and pass it via ``-c model_catalog_json=...`` so Codex
        gets the real context window and capabilities instead of fallback
        metadata.
        """
        provider_id = _clean_id(selection.get("provider_id") or "")
        model_id = _clean_model(selection.get("model_id") or "")
        _, data = self._raw_catalog()
        rows = data.get("models")
        if not isinstance(rows, list) or not rows:
            return None
        if any(isinstance(item, dict)
               and str(item.get("slug") or item.get("id") or "") == model_id
               for item in rows):
            return None
        source = self._catalog_source_entry(model_id, provider_id)
        if not source:
            return None
        alias = copy.deepcopy(source)
        alias["slug"] = model_id
        alias["auto_review_model_override"] = None
        models = [item for item in rows
                  if not (isinstance(item, dict)
                          and str(item.get("slug") or item.get("id") or "") == model_id)]
        models.append(alias)
        document = {**data, "models": models}
        text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
        out = Path(self._data_dir()) / "agent" / "model_catalog.json"
        try:
            if out.read_text() == text:
                return out
        except OSError:
            pass
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
        return out

    def _custom_document(self) -> dict:
        data = _read_json(self._providers_path(), {})
        if not isinstance(data, dict) or not isinstance(data.get("providers"), list):
            return {"providers": []}
        return data

    def _settings(self) -> dict:
        data = _read_json(self._settings_path(), {})
        return data if isinstance(data, dict) else {}

    # -- provider views --------------------------------------------------
    def provider_public_list(self) -> list[dict]:
        config = self._global_config()
        current = str(config.get("model_provider") or "")
        providers: list[dict] = []
        for provider_id, raw in sorted((config.get("model_providers") or {}).items()):
            if not isinstance(raw, dict):
                continue
            token = str(raw.get("experimental_bearer_token") or "").strip()
            env_key = str(raw.get("env_key") or "").strip()
            providers.append({
                "id": provider_id,
                "name": str(raw.get("name") or provider_id),
                "base_url": str(raw.get("base_url") or ""),
                "wire_api": str(raw.get("wire_api") or "responses"),
                "compatible": str(raw.get("wire_api") or "responses") == "responses",
                "source": "codex",
                "editable": False,
                "has_token": bool(token or (env_key and os.environ.get(env_key))),
                "auth_kind": "config" if token else ("env" if env_key else "none"),
                "manual_models": [],
                "allow_unverified": False,
                "is_codex_default": provider_id == current,
            })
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
                "wire_api": str(raw.get("wire_api") or "responses"),
                "compatible": True,
                "source": "studio",
                "editable": True,
                "has_token": bool(str(raw.get("api_key") or "").strip()),
                "auth_kind": "studio",
                "manual_models": list(raw.get("manual_models") or []),
                "allow_unverified": bool(raw.get("allow_unverified")),
                "is_codex_default": False,
            })
        if current and all(provider["id"] != current for provider in providers):
            providers.insert(0, {
                "id": current,
                "name": current,
                "base_url": "",
                "wire_api": "responses",
                "compatible": True,
                "source": "codex",
                "editable": False,
                "has_token": True,
                "auth_kind": "config",
                "manual_models": [],
                "allow_unverified": False,
                "is_codex_default": True,
            })
        return providers

    def _provider(self, provider_id: str) -> dict:
        provider_id = _clean_id(provider_id)
        config = self._global_config()
        raw = (config.get("model_providers") or {}).get(provider_id)
        if isinstance(raw, dict):
            token = str(raw.get("experimental_bearer_token") or "").strip()
            env_key = str(raw.get("env_key") or "").strip()
            if not token and env_key:
                token = str(os.environ.get(env_key) or "").strip()
            return {
                "id": provider_id,
                "name": str(raw.get("name") or provider_id),
                "base_url": str(raw.get("base_url") or "").rstrip("/"),
                "wire_api": str(raw.get("wire_api") or "responses"),
                "source": "codex",
                "token": token,
                "manual_models": [],
                "allow_unverified": False,
            }
        if provider_id == str(config.get("model_provider") or ""):
            # Codex built-in providers (for example `openai`) do not need a
            # custom model_providers table.  Keep them selectable; model
            # discovery is simply unknown until a custom provider is used.
            return {
                "id": provider_id,
                "name": provider_id,
                "base_url": "",
                "wire_api": "responses",
                "source": "codex",
                "token": "",
                "manual_models": [],
                "allow_unverified": False,
            }
        for item in self._custom_document()["providers"]:
            if isinstance(item, dict) and str(item.get("id") or "") == provider_id:
                return {
                    **item,
                    "base_url": str(item.get("base_url") or "").rstrip("/"),
                    "wire_api": "responses",
                    "source": "studio",
                    "token": str(item.get("api_key") or "").strip(),
                    "manual_models": [str(m) for m in (item.get("manual_models") or [])],
                    "allow_unverified": bool(item.get("allow_unverified")),
                }
        raise AgentModelError(f"未知 Provider：{provider_id}")

    def provider_connection(self, provider_id: str) -> dict:
        """Resolved provider endpoint/credential for server-side model calls.

        The token is intentionally never part of a public payload; callers
        must keep it in the server process.
        """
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
            raise AgentModelError("Provider 没有 Base URL")
        candidates = [base + "/models"]
        if not base.endswith("/v1"):
            candidates = [base + "/v1/models", base + "/models"]
        errors = []
        for url in candidates:
            try:
                response = requests.get(url, headers=self._auth_header(provider.get("token") or ""),
                                        timeout=DEFAULT_TIMEOUT)
            except requests.RequestException as exc:
                errors.append(f"{url}: {exc}")
                continue
            if response.status_code in {401, 403}:
                raise AgentModelError(f"Provider 鉴权失败（HTTP {response.status_code}）")
            if response.status_code == 404:
                errors.append(f"{url}: HTTP 404")
                continue
            if response.status_code >= 400:
                errors.append(f"{url}: HTTP {response.status_code}")
                continue
            try:
                payload = response.json()
            except ValueError as exc:
                errors.append(f"{url}: 返回不是 JSON")
                continue
            rows = payload.get("data") if isinstance(payload, dict) else payload
            if not isinstance(rows, list):
                errors.append(f"{url}: 模型列表格式无效")
                continue
            return [row for row in rows if isinstance(row, dict)]
        raise AgentModelError("无法读取模型列表：" + "; ".join(errors[:2]))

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
        catalog = self._catalog()
        models: list[dict] = []
        seen: set[str] = set()
        for row in rows:
            model_id = str(row.get("id") or row.get("slug") or "").strip()
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            meta = catalog.get(model_id, {})
            models.append({
                "id": model_id,
                "display_name": str(row.get("display_name") or meta.get("display_name") or model_id),
                "provider_id": provider_id,
                "source": "discovered",
                "available": True,
                "verification": "valid",
                "owned_by": str(row.get("owned_by") or ""),
                "description": str(meta.get("description") or row.get("description") or ""),
                "context_window": meta.get("context_window"),
                "default_reasoning_level": meta.get("default_reasoning_level"),
                "reasoning_levels": meta.get("reasoning_levels") or [],
            })
        for model_id in provider.get("manual_models") or []:
            model_id = str(model_id)
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            meta = catalog.get(model_id, {})
            models.append({
                "id": model_id,
                "display_name": str(meta.get("display_name") or model_id),
                "provider_id": provider_id,
                "source": "manual",
                "available": bool(provider.get("allow_unverified")),
                "verification": "unverified",
                "owned_by": "manual",
                "description": "手工添加，未通过 Provider 模型发现验证",
                "context_window": meta.get("context_window"),
                "default_reasoning_level": meta.get("default_reasoning_level"),
                "reasoning_levels": meta.get("reasoning_levels") or [],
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

    def _validate_listing(self, provider_id: str, model_id: str, listing: dict) -> dict:
        model_id = _clean_model(model_id)
        provider = self._provider(provider_id)
        if str(provider.get("wire_api") or "responses") != "responses":
            return {
                "status": "invalid",
                "detail": "Codex 当前只支持 wire_api=responses 的 Provider",
                "checked_at": self._clock(), "suggestions": [],
            }
        models = listing.get("models") or []
        match = next((model for model in models if model.get("id") == model_id), None)
        status = listing.get("status")
        if match and match.get("verification") == "unverified" and not provider.get("allow_unverified"):
            return {
                "status": "invalid", "detail": "该模型是手工添加且未验证；启用“允许未验证模型”后才能使用",
                "checked_at": self._clock(), "suggestions": [m["id"] for m in models if m.get("available")][:8],
            }
        if match:
            return {"status": "valid", "detail": "模型在 Provider 的可用列表中",
                    "checked_at": self._clock(), "suggestions": []}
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

    def require_available(self, provider_id: str, model_id: str, *, refresh: bool = False) -> dict:
        validation = self.validate(provider_id, model_id, refresh=refresh)
        if validation.get("status") == "invalid":
            raise ModelUnavailableError(
                validation.get("detail") or "当前模型不可用",
                provider_id=provider_id, model_id=model_id,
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
        config = self._global_config()
        return {
            "provider_id": str(config.get("model_provider") or ""),
            "model_id": str(config.get("model") or ""),
        }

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
        name = str(body.get("name") if body.get("name") is not None else existing.get("name") or "").strip()
        if not name:
            raise AgentModelError("Provider 名称不能为空")
        base_url = str(body.get("base_url") if body.get("base_url") is not None
                       else existing.get("base_url") or "").strip().rstrip("/")
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise AgentModelError("Base URL 必须是 http:// 或 https:// 地址")
        manual = body.get("manual_models")
        if manual is None:
            manual = existing.get("manual_models") or []
        manual_models = []
        for item in manual if isinstance(manual, list) else []:
            try:
                manual_models.append(_clean_model(item))
            except AgentModelError:
                continue
        api_key = body.get("api_key")
        if api_key is None:
            api_key = existing.get("api_key") or ""
        return {
            "name": name,
            "base_url": base_url,
            "wire_api": "responses",
            "api_key": str(api_key).strip(),
            "manual_models": list(dict.fromkeys(manual_models)),
            "allow_unverified": bool(body.get("allow_unverified", existing.get("allow_unverified", False))),
        }

    def create_provider(self, body: dict) -> dict:
        provider = self._provider_body(body)
        provider["id"] = f"studio_{uuid.uuid4().hex[:10]}"
        doc = self._custom_document()
        doc["providers"].append(provider)
        _write_private_json(self._providers_path(), doc)
        return next(item for item in self.provider_public_list() if item["id"] == provider["id"])

    def update_provider(self, provider_id: str, body: dict) -> dict:
        provider_id = _clean_id(provider_id)
        doc = self._custom_document()
        index = next((i for i, item in enumerate(doc["providers"])
                      if isinstance(item, dict) and item.get("id") == provider_id), None)
        if index is None:
            raise AgentModelError("Codex 导入的 Provider 不能在 Studio 中编辑")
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
            raise AgentModelError("Codex 导入的 Provider 不能在 Studio 中删除")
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
            except AgentModelError as exc:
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
            "codex_home": str(self.home()),
        }

    def session_selection(self, session: dict) -> dict:
        raw = session.get("model_selection") if isinstance(session, dict) else None
        if isinstance(raw, dict) and raw.get("provider_id") and raw.get("model_id"):
            return {"provider_id": str(raw["provider_id"]), "model_id": str(raw["model_id"])}
        return self.default_selection()

    def set_session_selection(self, session: dict, provider_id: str, model_id: str) -> dict:
        provider_id = _clean_id(provider_id)
        model_id = _clean_model(model_id)
        self.require_available(provider_id, model_id)
        selection = {"provider_id": provider_id, "model_id": model_id}
        session["model_selection"] = selection
        return selection

    # -- Codex launch ----------------------------------------------------
    def launch_config(self, selection: dict) -> dict:
        provider_id = _clean_id(selection.get("provider_id") or "")
        model_id = _clean_model(selection.get("model_id") or "")
        provider = self._provider(provider_id)
        args = [
            f"model={_toml_string(model_id)}",
            f"model_provider={_toml_string(provider_id)}",
        ]
        env: dict[str, str] = {}
        if provider["source"] == "studio":
            env_key = "LDS_CODEX_PROVIDER_" + re.sub(r"[^A-Za-z0-9]", "_", provider_id).upper()
            args.extend([
                f"model_providers.{provider_id}.name={_toml_string(provider['name'])}",
                f"model_providers.{provider_id}.base_url={_toml_string(provider['base_url'])}",
                f"model_providers.{provider_id}.wire_api=\"responses\"",
            ])
            if provider.get("token"):
                args.append(f"model_providers.{provider_id}.env_key={_toml_string(env_key)}")
                env[env_key] = str(provider["token"])
        return {"args": args, "env": env, "provider_id": provider_id, "model_id": model_id}

    def failure_payload(self, text: str, selection: dict | None = None) -> dict | None:
        if "403" not in text and "no usable" not in text.lower():
            return None
        match = re.search(r'lists the model\s+["\']([^"\']+)', text, re.I)
        model_id = match.group(1) if match else ""
        selection = selection or self.default_selection()
        provider_id = selection.get("provider_id") or ""
        suggestions: list[str] = []
        cached = self._cache.get(provider_id)
        if cached:
            suggestions = [item["id"] for item in cached["payload"].get("models", [])
                           if item.get("available")][:8]
        return {
            "code": "model_unavailable",
            "error": "当前模型未被 Provider 的账户或模型列表接受，请切换模型后重试",
            "provider_id": provider_id,
            "model_id": model_id or selection.get("model_id") or "",
            "suggestions": suggestions,
            "settings_route": "#/settings",
        }
