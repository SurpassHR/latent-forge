"""Privacy-region detection service with seg-first inference and bbox fallback.

Model weights live in a local cache (``models/privacy_detection`` by default, or
``LATENT_FORGE_PRIVACY_MODEL_DIR``), never in ``data/`` archives or git. The two
bbox fallback weights are pinned to a Hugging Face commit and verified by size
and SHA-256 before an atomic rename into the cache.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Iterable
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit
import uuid

import numpy as np
from PIL import Image, UnidentifiedImageError
import requests

from ..config import (
    privacy_auto_download,
    privacy_device,
    privacy_jobs_dir,
    privacy_models_dir,
)
from ..db import get_conn, serialize_collection, touch_collections_updated_at
from ..events import event_bus
from ..schemas import AnnotationDatasetCreateIn, AnnotationGeometryIn, DetectionAnnotationIn
from . import annotation_service


BBOX_REPO_ID = "ashllay/YOLO_Models"
BBOX_REVISION = "e07b01219ff1807e1885015f439d788b038f49bd"
DEFAULT_CONFIDENCE = 0.25
JOB_SCHEMA = 1
ACTIVE_STATUSES = {"queued", "running", "canceling"}
REGISTRY_SCHEMA = 1
MODEL_KINDS = ("seg", "bbox")
MODEL_DOWNLOAD_CHUNK_SIZE = 1024 * 1024
MAX_MODEL_DOWNLOAD_BYTES = 4 * 1024 * 1024 * 1024
MODEL_DOWNLOAD_MAX_SECONDS = 1800.0
MODEL_DOWNLOAD_TIMEOUT = (10.0, 60.0)
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SENSITIVE_QUERY_KEYS = {
    "access_token",
    "api_key",
    "apikey",
    "auth",
    "credential",
    "key",
    "password",
    "secret",
    "sig",
    "signature",
    "token",
    "x-amz-credential",
    "x-amz-security-token",
    "x-amz-signature",
}

# Pinned fallback weights. Sizes and SHA-256 values come from the Hugging Face
# LFS metadata at BBOX_REVISION; downloads use /resolve/<commit>/... and are
# verified before os.replace().
BBOX_MODEL_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "vagina",
        "label": "vagina",
        "repo_id": BBOX_REPO_ID,
        "revision": BBOX_REVISION,
        "repo_path": "bbox/vagina-v2.6.pt",
        "filename": "vagina-v2.6.pt",
        "sha256": "a86b183e49cc9b1facc18d43cea6d44cf9c0cff0b83e9a6f80e593b454e940e3",
        "size": 22491694,
    },
    {
        "name": "penis",
        "label": "penis",
        "repo_id": BBOX_REPO_ID,
        "revision": BBOX_REVISION,
        "repo_path": "bbox/penis.pt",
        "filename": "penis.pt",
        "sha256": "70298e4304075fdca36cdb8860540f62694a000019da64ef31e6f78983d175b9",
        "size": 6252014,
    },
)


class PrivacyDetectionError(RuntimeError):
    """Base error for privacy detection."""


class PrivacyModelUnavailableError(PrivacyDetectionError):
    """A model file or inference dependency is missing, invalid, or unreadable."""


class PrivacyModelValidationError(PrivacyDetectionError):
    """Invalid model name, URL, kind, id, or path."""


class PrivacyModelVerificationError(PrivacyModelUnavailableError):
    """A downloaded or cached model failed size/SHA-256 verification."""


class PrivacyModelExistsError(PrivacyDetectionError):
    """A model with the same id or file already exists."""


class PrivacyModelInUseError(PrivacyDetectionError):
    """An active detection job is currently using the model."""


class PrivacyModelNotFoundError(PrivacyDetectionError):
    """The requested managed model does not exist."""


class UnsupportedPrivacyModelError(PrivacyDetectionError):
    """The configured segmentation weight does not support instance segmentation."""


class PrivacyDetectionCanceled(PrivacyDetectionError):
    """Cooperative cancellation was requested."""


class PrivacyDetectionNameConflict(PrivacyDetectionError):
    """The requested annotation dataset name already exists."""


@dataclass
class RawDetection:
    label: str
    confidence: float
    bbox: tuple[float, float, float, float]
    mask: list[tuple[float, float]] | None = None


@dataclass
class LoadedModel:
    kind: str
    path: Path
    version: str
    device: str
    label: str = ""
    raw: Any = None
    names: dict[int, str] = field(default_factory=dict)


_JOB_LOCK = threading.RLock()
_JOBS: dict[str, dict[str, Any]] = {}
_CANCEL_EVENTS: dict[str, threading.Event] = {}
_JOB_THREADS: dict[str, threading.Thread] = {}

_DOWNLOAD_LOCKS_LOCK = threading.Lock()
_DOWNLOAD_LOCKS: dict[str, threading.Lock] = {}
_REGISTRY_LOCK = threading.RLock()
_HASH_CACHE_LOCK = threading.Lock()
_HASH_CACHE: dict[tuple[str, int, int], str] = {}

# Patchable seam for tests (no network in tests).
_http_get = requests.get


def _now_ms() -> int:
    return int(time.time() * 1000)


def _dependency_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def sha256_file(path: Path) -> str:
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = None
    if key is not None:
        with _HASH_CACHE_LOCK:
            cached = _HASH_CACHE.get(key)
        if cached is not None:
            return cached
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    value = digest.hexdigest()
    if key is not None:
        with _HASH_CACHE_LOCK:
            if len(_HASH_CACHE) > 256:
                _HASH_CACHE.clear()
            _HASH_CACHE[key] = value
    return value


def _bbox_model_path(spec: dict[str, Any]) -> Path:
    return privacy_models_dir() / "bbox" / str(spec["filename"])


def _bbox_model_url(spec: dict[str, Any]) -> str:
    return (
        f"https://huggingface.co/{spec['repo_id']}/resolve/"
        f"{spec['revision']}/{spec['repo_path']}"
    )


def verify_bbox_model(spec: dict[str, Any], path: Path | None = None) -> tuple[bool, str]:
    target = path or _bbox_model_path(spec)
    if not target.is_file():
        return False, "模型文件不存在"
    try:
        actual_size = target.stat().st_size
    except OSError as exc:
        return False, f"无法读取模型文件：{exc}"
    expected_size = spec.get("size")
    if expected_size and actual_size != int(expected_size):
        return False, f"大小不匹配（期望 {expected_size}，实际 {actual_size}）"
    expected_sha = str(spec.get("sha256") or "")
    if expected_sha:
        try:
            actual_sha = sha256_file(target)
        except OSError as exc:
            return False, f"无法校验模型文件：{exc}"
        if actual_sha != expected_sha:
            return False, "SHA-256 校验失败"
    return True, ""


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _iso_from_mtime(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(
            path.stat().st_mtime, tz=timezone.utc
        ).isoformat(timespec="seconds")
    except OSError:
        return None


def _redact_url(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return "<invalid-url>"
    if not parts.scheme and not parts.netloc:
        return raw
    netloc = parts.netloc.rsplit("@", 1)[-1]
    if "@" in parts.netloc:
        netloc = f"***@{netloc}"
    query_pairs: list[tuple[str, str]] = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lowered = key.lower()
        sensitive = lowered in SENSITIVE_QUERY_KEYS or any(
            marker in lowered
            for marker in (
                "token",
                "secret",
                "password",
                "signature",
                "credential",
                "api_key",
                "apikey",
            )
        )
        query_pairs.append((key, "***" if sensitive else value))
    query = urlencode(query_pairs)
    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))


def _safe_exception_text(
    exc: Exception, url: str = "", redacted_url: str | None = None
) -> str:
    text = str(exc)
    display = redacted_url if redacted_url is not None else _redact_url(url)
    if url and display and url != display:
        text = text.replace(url, display)
    text = re.sub(r"(?i)(https?://)([^/@\s]+)@", r"\1***@", text)
    text = re.sub(
        r"(?i)([?&](?:token|access_token|api_key|apikey|key|auth|signature|sig|password|secret)=)[^&\s]+",
        r"\1***",
        text,
    )
    return text[:500]


def _validate_model_url(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        raise PrivacyModelValidationError("模型下载 URL 不能为空")
    if len(raw) > 4096:
        raise PrivacyModelValidationError("模型下载 URL 过长")
    if any(ord(ch) < 32 or ch.isspace() for ch in raw) or "\\" in raw:
        raise PrivacyModelValidationError("模型下载 URL 包含非法空白或控制字符")
    try:
        parts = urlsplit(raw)
    except ValueError as exc:
        raise PrivacyModelValidationError("模型下载 URL 无效") from exc
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise PrivacyModelValidationError("模型下载只支持 http/https 链接")
    if not parts.hostname:
        raise PrivacyModelValidationError("模型下载 URL 缺少主机名")
    raw_path = parts.path or ""
    decoded_variants = [raw_path]
    current = raw_path
    for _ in range(3):
        decoded = unquote(current)
        if decoded == current:
            break
        decoded_variants.append(decoded)
        current = decoded
    for candidate_path in decoded_variants:
        if "\\" in candidate_path or "\x00" in candidate_path:
            raise PrivacyModelValidationError("模型下载 URL 路径非法")
        segments = [segment for segment in candidate_path.split("/") if segment]
        if any(segment == ".." or segment.startswith("..") for segment in segments):
            raise PrivacyModelValidationError("模型下载 URL 不能包含路径穿越")
    return raw


def _normalize_model_name(name: str) -> tuple[str, str]:
    raw = str(name or "").strip()
    if not raw:
        raise PrivacyModelValidationError("模型名称不能为空")
    if len(raw) > 128:
        raise PrivacyModelValidationError("模型名称过长")
    if (
        "/" in raw
        or "\\" in raw
        or ".." in raw
        or "\x00" in raw
        or any(ord(ch) < 32 for ch in raw)
    ):
        raise PrivacyModelValidationError("模型名称包含非法字符或路径穿越")
    stem = raw[:-3] if raw.lower().endswith(".pt") else raw
    if not stem or not MODEL_NAME_RE.fullmatch(stem):
        raise PrivacyModelValidationError(
            "模型名称只允许 ASCII 字母、数字、点、下划线和连字符，且以字母或数字开头"
        )
    slug = stem.lower()
    if ".." in slug or slug in {".", ".."}:
        raise PrivacyModelValidationError("模型名称包含路径穿越")
    return raw, slug


def _validate_model_id(model_id: str) -> str:
    raw = str(model_id or "").strip()
    if (
        not raw
        or ".." in raw
        or "/" in raw
        or "\\" in raw
        or "\x00" in raw
        or not MODEL_ID_RE.fullmatch(raw)
    ):
        raise PrivacyModelValidationError("模型 id 非法")
    return raw


def _models_root() -> Path:
    return privacy_models_dir().resolve()


def _registry_path() -> Path:
    return privacy_models_dir() / "models.json"


def _safe_relative_model_path(kind: str, filename: str) -> str:
    if kind not in MODEL_KINDS:
        raise PrivacyModelValidationError("模型类型必须是 seg 或 bbox")
    name = str(filename or "")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", name):
        raise PrivacyModelValidationError("模型文件名非法")
    return f"{kind}/{name}"


def _resolve_model_path(entry: dict[str, Any]) -> Path:
    root = _models_root()
    kind = str(entry.get("kind") or "")
    filename = str(entry.get("filename") or "")
    if kind not in MODEL_KINDS:
        raise PrivacyModelValidationError("模型类型非法")
    relative = str(
        entry.get("relativePath") or _safe_relative_model_path(kind, filename)
    )
    rel_path = Path(relative)
    if (
        rel_path.is_absolute()
        or "\\" in relative
        or "\x00" in relative
        or any(part in {"", ".."} for part in rel_path.parts)
        or rel_path.parts != (kind, filename)
    ):
        raise PrivacyModelValidationError("模型路径非法")
    candidate = root / rel_path
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise PrivacyModelValidationError("模型路径无法解析") from exc
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise PrivacyModelValidationError("模型路径超出模型目录") from exc
    if resolved == root:
        raise PrivacyModelValidationError("模型路径非法")
    return candidate


def _default_registry() -> dict[str, Any]:
    return {
        "schema": REGISTRY_SCHEMA,
        "updatedAt": None,
        "models": [],
        "deletedIds": [],
    }


def _load_registry_unlocked() -> dict[str, Any]:
    path = _registry_path()
    if not path.is_file():
        return _default_registry()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _default_registry()
    if not isinstance(data, dict):
        return _default_registry()
    models = data.get("models")
    cleaned: list[dict[str, Any]] = []
    if isinstance(models, list):
        for item in models:
            if (
                isinstance(item, dict)
                and item.get("id")
                and item.get("kind") in MODEL_KINDS
                and item.get("filename")
            ):
                cleaned.append(dict(item))
    deleted = data.get("deletedIds")
    deleted_ids = (
        [str(item) for item in deleted if item] if isinstance(deleted, list) else []
    )
    return {
        "schema": REGISTRY_SCHEMA,
        "updatedAt": data.get("updatedAt"),
        "models": cleaned,
        "deletedIds": deleted_ids[-200:],
    }


def _save_registry_unlocked(registry: dict[str, Any]) -> None:
    registry["schema"] = REGISTRY_SCHEMA
    registry["updatedAt"] = _iso_now()
    registry["models"] = list(registry.get("models") or [])
    registry["deletedIds"] = list(registry.get("deletedIds") or [])[-200:]
    try:
        _atomic_write_json(_registry_path(), registry)
    except OSError as exc:
        raise PrivacyModelUnavailableError(f"模型注册表写入失败：{exc}") from exc


def _ensure_registry_initialized() -> None:
    with _REGISTRY_LOCK:
        if _registry_path().exists():
            return
        registry = _default_registry()
        entries: list[dict[str, Any]] = []
        for spec in BBOX_MODEL_SPECS:
            entry = _builtin_entry(spec)
            ok, _reason = verify_bbox_model(spec)
            entry["verified"] = ok
            if ok:
                entry["downloadedAt"] = (
                    _iso_from_mtime(_bbox_model_path(spec)) or _iso_now()
                )
            entries.append(entry)
        registry["models"] = entries
        _save_registry_unlocked(registry)


def _builtin_model_id(spec: dict[str, Any]) -> str:
    name = str(spec.get("name") or "").strip().lower()
    slug = re.sub(r"[^a-z0-9._-]+", "-", name).strip("-") or "model"
    return f"bbox_{slug}"


def _builtin_entry(spec: dict[str, Any]) -> dict[str, Any]:
    filename = str(spec["filename"])
    return {
        "id": _builtin_model_id(spec),
        "name": str(spec.get("name") or Path(filename).stem),
        "label": str(spec.get("label") or spec.get("name") or filename),
        "kind": "bbox",
        "filename": filename,
        "relativePath": f"bbox/{filename}",
        "sourceUrl": _bbox_model_url(spec),
        "sha256": str(spec.get("sha256") or "").lower(),
        "size": int(spec["size"]) if spec.get("size") else None,
        "downloadedAt": None,
        "verified": False,
        "active": False,
        "builtin": True,
        "registered": True,
        "repoId": str(spec.get("repo_id") or ""),
        "revision": str(spec.get("revision") or ""),
        "repoPath": str(spec.get("repo_path") or ""),
    }


def _builtin_spec_for_entry(entry: dict[str, Any]) -> dict[str, Any] | None:
    for spec in BBOX_MODEL_SPECS:
        if _builtin_model_id(spec) == entry.get("id"):
            return spec
    for spec in BBOX_MODEL_SPECS:
        if str(spec.get("filename") or "") == str(entry.get("filename") or ""):
            return spec
    return None


def _effective_entries_unlocked(
    registry: dict[str, Any] | None = None,
    *,
    include_discovered: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    reg = registry if registry is not None else _load_registry_unlocked()
    persisted = {
        str(item["id"]): dict(item) for item in reg.get("models") or []
    }
    entries: list[dict[str, Any]] = []
    for spec in BBOX_MODEL_SPECS:
        entry = _builtin_entry(spec)
        saved = persisted.pop(entry["id"], None)
        if saved:
            entry["active"] = bool(saved.get("active"))
            for key in ("downloadedAt", "createdAt", "updatedAt"):
                if saved.get(key):
                    entry[key] = saved[key]
        entries.append(entry)
    for entry in persisted.values():
        entry["kind"] = str(entry.get("kind") or "")
        entry["filename"] = str(entry.get("filename") or "")
        entry["relativePath"] = str(
            entry.get("relativePath")
            or f"{entry['kind']}/{entry['filename']}"
        )
        entry.setdefault("name", entry["id"])
        entry.setdefault("label", entry.get("name") or entry["id"])
        entry.setdefault("sourceUrl", "")
        entry.setdefault("sha256", "")
        entry.setdefault("size", None)
        entry.setdefault("downloadedAt", None)
        entry.setdefault("verified", False)
        entry.setdefault("active", False)
        entry.setdefault("builtin", False)
        entry.setdefault("registered", True)
        entries.append(entry)
    if include_discovered:
        known_paths: set[str] = set()
        for entry in entries:
            try:
                known_paths.add(str(_resolve_model_path(entry)))
            except PrivacyModelValidationError:
                continue
        existing_ids = {str(entry.get("id")) for entry in entries}
        root = _models_root()
        for kind in MODEL_KINDS:
            directory = root / kind
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.pt")):
                if not path.is_file() or path.name.startswith("."):
                    continue
                try:
                    resolved = path.resolve(strict=False)
                    resolved.relative_to(root)
                except (OSError, ValueError):
                    continue
                if str(path) in known_paths or str(resolved) in known_paths:
                    continue
                known_paths.add(str(path))
                stem = path.stem
                slug = (
                    re.sub(r"[^a-z0-9._-]+", "-", stem.lower()).strip("-")
                    or "model"
                )
                model_id = f"{kind}_{slug}"
                suffix = 2
                while model_id in existing_ids:
                    model_id = f"{kind}_{slug}-{suffix}"
                    suffix += 1
                existing_ids.add(model_id)
                entries.append(
                    {
                        "id": model_id,
                        "name": stem,
                        "label": stem,
                        "kind": kind,
                        "filename": path.name,
                        "relativePath": f"{kind}/{path.name}",
                        "sourceUrl": "",
                        "sha256": "",
                        "size": None,
                        "downloadedAt": _iso_from_mtime(path),
                        "verified": False,
                        "active": False,
                        "builtin": False,
                        "registered": False,
                    }
                )
    return entries, reg


def _verify_model_entry(
    entry: dict[str, Any],
) -> tuple[bool, str, int | None, str | None, Path | None]:
    try:
        path = _resolve_model_path(entry)
    except PrivacyModelValidationError as exc:
        return False, str(exc), None, None, None
    if not path.is_file():
        return False, "模型文件不存在", None, None, path
    try:
        actual_size = path.stat().st_size
    except OSError as exc:
        return False, f"无法读取模型文件：{exc}", None, None, path
    if actual_size <= 0:
        return False, "模型文件为空", actual_size, None, path
    expected_size = entry.get("size")
    if expected_size is not None:
        try:
            expected_int = int(expected_size)
        except (TypeError, ValueError):
            expected_int = None
        if expected_int is not None and actual_size != expected_int:
            return (
                False,
                f"大小不匹配（期望 {expected_int}，实际 {actual_size}）",
                actual_size,
                None,
                path,
            )
    expected_sha = str(entry.get("sha256") or "").strip().lower()
    try:
        actual_sha = sha256_file(path)
    except OSError as exc:
        return False, f"无法校验模型文件：{exc}", actual_size, None, path
    if expected_sha and actual_sha != expected_sha:
        return False, "SHA-256 校验失败", actual_size, actual_sha, path
    return True, "", actual_size, actual_sha, path


def _active_bbox_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        entry
        for entry in entries
        if entry.get("kind") == "bbox" and entry.get("active")
    ]


def _effective_bbox_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    active = _active_bbox_entries(entries)
    if active:
        return active
    return [
        entry
        for entry in entries
        if entry.get("kind") == "bbox" and entry.get("builtin")
    ]


def _active_seg_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        entry
        for entry in entries
        if entry.get("kind") == "seg" and entry.get("active")
    ]


def _model_version(
    entry: dict[str, Any], verified: bool, actual_sha: str | None
) -> str | None:
    if not verified:
        return None
    sha = str(entry.get("sha256") or actual_sha or "")
    if entry.get("kind") == "bbox" and entry.get("builtin"):
        repo_id = str(entry.get("repoId") or "")
        revision = str(entry.get("revision") or "")
        repo_path = str(entry.get("repoPath") or "")
        if repo_id and revision and repo_path:
            return f"{repo_id}@{revision}#{repo_path}"
    return f"local:{entry.get('filename') or ''}@{sha[:12]}"


def _model_public_payload(entry: dict[str, Any]) -> dict[str, Any]:
    ok, reason, actual_size, actual_sha, path = _verify_model_entry(entry)
    exists = bool(path is not None and path.is_file())
    expected_size = entry.get("size")
    try:
        size_value = int(expected_size) if expected_size is not None else actual_size
    except (TypeError, ValueError):
        size_value = actual_size
    sha = str(entry.get("sha256") or "").lower() or (actual_sha or "")
    source_url = str(entry.get("sourceUrl") or "")
    return {
        "id": str(entry.get("id") or ""),
        "name": str(entry.get("name") or entry.get("id") or ""),
        "label": str(
            entry.get("label") or entry.get("name") or entry.get("id") or ""
        ),
        "kind": str(entry.get("kind") or ""),
        "filename": str(entry.get("filename") or ""),
        "relativePath": str(
            entry.get("relativePath")
            or f"{entry.get('kind')}/{entry.get('filename')}"
        ),
        "path": str(path) if path is not None else None,
        "sourceUrl": _redact_url(source_url) if source_url else "",
        "sha256": sha,
        "actualSha256": actual_sha or "",
        "size": size_value,
        "actualSize": actual_size,
        "downloadedAt": entry.get("downloadedAt")
        or (_iso_from_mtime(path) if exists and path is not None else None),
        "verified": ok,
        "available": ok,
        "exists": exists,
        "active": bool(entry.get("active")),
        "builtin": bool(entry.get("builtin")),
        "registered": bool(entry.get("builtin") or entry.get("registered", True)),
        "error": "" if ok else reason,
        "version": _model_version(entry, ok, actual_sha),
    }


def _stored_entry_from_effective(
    entry: dict[str, Any],
    *,
    actual_size: int | None = None,
    actual_sha: str | None = None,
    registered: bool = True,
) -> dict[str, Any]:
    stored: dict[str, Any] = {
        "id": str(entry["id"]),
        "name": str(entry.get("name") or entry["id"]),
        "label": str(entry.get("label") or entry.get("name") or entry["id"]),
        "kind": str(entry["kind"]),
        "filename": str(entry.get("filename") or ""),
        "relativePath": str(
            entry.get("relativePath")
            or f"{entry['kind']}/{entry.get('filename')}"
        ),
        "sourceUrl": str(entry.get("sourceUrl") or ""),
        "sha256": str(entry.get("sha256") or actual_sha or "").lower(),
        "size": entry.get("size")
        if entry.get("size") is not None
        else actual_size,
        "downloadedAt": entry.get("downloadedAt"),
        "verified": bool(entry.get("verified")),
        "active": bool(entry.get("active")),
        "builtin": bool(entry.get("builtin")),
        "registered": bool(registered),
        "createdAt": entry.get("createdAt"),
        "updatedAt": entry.get("updatedAt"),
    }
    for key in ("repoId", "revision", "repoPath"):
        if entry.get(key):
            stored[key] = entry[key]
    return stored


def _record_builtin_download(spec: dict[str, Any]) -> None:
    entry = _builtin_entry(spec)
    now = _iso_now()
    with _REGISTRY_LOCK:
        registry = _load_registry_unlocked()
        existing = next(
            (
                item
                for item in registry.get("models") or []
                if item.get("id") == entry["id"]
            ),
            None,
        )
        if existing:
            entry["active"] = bool(existing.get("active"))
            entry["createdAt"] = existing.get("createdAt") or now
            entry["downloadedAt"] = existing.get("downloadedAt") or now
        else:
            entry["createdAt"] = now
            entry["downloadedAt"] = now
        entry["verified"] = True
        entry["registered"] = True
        entry["updatedAt"] = now
        registry["models"] = [
            item
            for item in registry.get("models") or []
            if item.get("id") != entry["id"]
        ]
        registry["models"].append(entry)
        registry["deletedIds"] = [
            item
            for item in registry.get("deletedIds") or []
            if item != entry["id"]
        ]
        _save_registry_unlocked(registry)


def _active_job_for_path_unlocked(
    path: Path, *, model_id: str = "", active_flag: bool = False
) -> str | None:
    try:
        target = str(path.resolve(strict=False))
    except OSError:
        target = str(path)
    with _JOB_LOCK:
        for job_id, job in _JOBS.items():
            if job.get("status") not in ACTIVE_STATUSES:
                continue
            model = job.get("model") or {}
            candidates: list[dict[str, Any]] = []
            seg = model.get("seg")
            if isinstance(seg, dict):
                candidates.append(seg)
            for item in model.get("bbox") or []:
                if isinstance(item, dict):
                    candidates.append(item)
            if model_id:
                for candidate in candidates:
                    if candidate.get("id") == model_id:
                        return str(job_id)
            for candidate in candidates:
                candidate_path = candidate.get("path")
                if not candidate_path:
                    continue
                try:
                    resolved = str(Path(str(candidate_path)).resolve(strict=False))
                except OSError:
                    resolved = str(candidate_path)
                if resolved == target:
                    return str(job_id)
            if active_flag and not candidates:
                return str(job_id)
    return None


def _active_job_for_model_unlocked(entry: dict[str, Any]) -> str | None:
    try:
        path = _resolve_model_path(entry)
    except PrivacyModelValidationError:
        path = _models_root() / str(entry.get("relativePath") or "")
    return _active_job_for_path_unlocked(
        path,
        model_id=str(entry.get("id") or ""),
        active_flag=bool(entry.get("active")),
    )


def _download_lock_for(path: Path) -> threading.Lock:
    key = str(path)
    with _DOWNLOAD_LOCKS_LOCK:
        lock = _DOWNLOAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _DOWNLOAD_LOCKS[key] = lock
        return lock


def _missing_models_message(missing: list[str]) -> str:
    detail = "；".join(missing) if missing else "未找到可用的分割或 bbox 模型"
    return (
        f"隐私检测模型缺失或校验失败：{detail}。"
        f"请调用 POST /api/privacy-detection/models/download 下载固定版本 "
        f"（{BBOX_REPO_ID}@{BBOX_REVISION}），或通过模型管理接口下载/激活模型；"
        f"也可手动将权重放入 {privacy_models_dir() / 'bbox'} 或 "
        f"{privacy_models_dir() / 'seg'}；也可用 LATENT_FORGE_PRIVACY_SEG_MODEL "
        f"指向本地实例分割权重。"
    )


def _stream_download(
    url: str,
    part_path: Path,
    *,
    expected_size: int | None,
    expected_sha256: str | None,
    cancel_event: threading.Event | None,
    timeout: tuple[float, float] = MODEL_DOWNLOAD_TIMEOUT,
    max_bytes: int | None = MAX_MODEL_DOWNLOAD_BYTES,
    max_seconds: float | None = MODEL_DOWNLOAD_MAX_SECONDS,
    redacted_url: str | None = None,
) -> tuple[int, str]:
    display_url = redacted_url if redacted_url is not None else _redact_url(url)
    hasher = hashlib.sha256()
    total = 0
    started = time.monotonic()
    response = None
    try:
        response = _http_get(
            url,
            stream=True,
            timeout=timeout,
            allow_redirects=True,
        )
        status = int(getattr(response, "status_code", 200))
        if status != 200:
            raise PrivacyModelUnavailableError(
                f"下载失败：HTTP {status}（{display_url}）"
            )
        final_url = getattr(response, "url", None)
        if final_url:
            try:
                final_scheme = urlsplit(str(final_url)).scheme.lower()
            except ValueError:
                final_scheme = ""
            if final_scheme and final_scheme not in {"http", "https"}:
                raise PrivacyModelUnavailableError(
                    f"下载重定向到不支持的协议（{final_scheme}）"
                )
        if (
            max_seconds is not None
            and time.monotonic() - started > max_seconds
        ):
            raise PrivacyModelUnavailableError("模型下载超时")
        headers = getattr(response, "headers", None) or {}
        content_length = headers.get("Content-Length") or headers.get("content-length")
        if content_length is not None and max_bytes is not None:
            try:
                declared = int(content_length)
            except (TypeError, ValueError):
                declared = None
            if declared is not None and declared > max_bytes:
                raise PrivacyModelVerificationError(
                    f"下载文件过大（{declared} > {max_bytes} 字节）"
                )
        with open(part_path, "wb") as handle:
            for chunk in response.iter_content(
                chunk_size=MODEL_DOWNLOAD_CHUNK_SIZE
            ):
                if cancel_event is not None and cancel_event.is_set():
                    raise PrivacyDetectionCanceled("模型下载已取消")
                if (
                    max_seconds is not None
                    and time.monotonic() - started > max_seconds
                ):
                    raise PrivacyModelUnavailableError("模型下载超时")
                if not chunk:
                    continue
                total += len(chunk)
                if max_bytes is not None and total > max_bytes:
                    raise PrivacyModelVerificationError(
                        f"下载文件超过大小限制（{max_bytes} 字节）"
                    )
                handle.write(chunk)
                hasher.update(chunk)
            handle.flush()
            os.fsync(handle.fileno())
        if total == 0:
            raise PrivacyModelVerificationError("下载文件为空")
        if (
            max_seconds is not None
            and time.monotonic() - started > max_seconds
        ):
            raise PrivacyModelUnavailableError("模型下载超时")
        if expected_size is not None and total != expected_size:
            raise PrivacyModelVerificationError(
                f"下载文件大小不匹配（期望 {expected_size}，实际 {total}）"
            )
        digest = hasher.hexdigest()
        if expected_sha256 and digest != expected_sha256:
            raise PrivacyModelVerificationError(
                f"下载文件 SHA-256 校验失败（期望 {expected_sha256[:12]}…，实际 {digest[:12]}…）"
            )
        return total, digest
    except PrivacyDetectionCanceled:
        raise
    except PrivacyModelUnavailableError:
        raise
    except requests.RequestException as exc:
        detail = _safe_exception_text(exc, url, display_url)
        raise PrivacyModelUnavailableError(
            f"模型下载失败（网络错误）：{detail}"
        ) from exc
    except OSError as exc:
        raise PrivacyModelUnavailableError(f"模型写入失败：{exc}") from exc
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass


def download_bbox_model(
    spec: dict[str, Any],
    *,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Download and verify one pinned bbox model atomically; idempotent."""
    target = _bbox_model_path(spec)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _download_lock_for(target):
        ok, _reason = verify_bbox_model(spec, target)
        if ok:
            _record_builtin_download(spec)
            return target
        part = target.with_name(
            f".{target.name}.{os.getpid()}.{threading.get_ident()}.part"
        )
        try:
            url = _bbox_model_url(spec)
            _stream_download(
                url,
                part,
                expected_size=int(spec["size"]) if spec.get("size") else None,
                expected_sha256=str(spec.get("sha256") or "") or None,
                cancel_event=cancel_event,
                redacted_url=_redact_url(url),
            )
            os.replace(part, target)
            try:
                os.chmod(target, 0o600)
            except OSError:
                pass
            _record_builtin_download(spec)
        finally:
            if part.exists():
                try:
                    part.unlink()
                except OSError:
                    pass
    return target


def download_bbox_models() -> dict[str, Any]:
    """Ensure both pinned bbox fallback weights exist and verify them."""
    models: list[dict[str, Any]] = []
    errors: list[str] = []
    for spec in BBOX_MODEL_SPECS:
        target = _bbox_model_path(spec)
        was_valid, _reason = verify_bbox_model(spec, target)
        try:
            if not was_valid:
                target = download_bbox_model(spec)
            else:
                _record_builtin_download(spec)
        except PrivacyModelUnavailableError as exc:
            errors.append(f"{spec['filename']}：{exc}")
            continue
        models.append(
            {
                "id": _builtin_model_id(spec),
                "name": spec["name"],
                "label": spec.get("label") or spec["name"],
                "path": str(target),
                "repoId": spec["repo_id"],
                "revision": spec["revision"],
                "repoPath": spec["repo_path"],
                "sha256": spec["sha256"],
                "size": spec["size"],
                "downloaded": not was_valid,
                "verified": True,
            }
        )
    if errors:
        raise PrivacyModelUnavailableError("bbox 模型下载失败：" + "；".join(errors))
    return {
        "ok": True,
        "models": models,
        "cacheDir": str(privacy_models_dir()),
    }


def download_model_from_url(
    *,
    name: str,
    url: str,
    kind: str,
    sha256: str | None = None,
    replace: bool = False,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Download a model from http/https into the managed cache atomically."""
    kind_norm = str(kind or "").strip().lower()
    if kind_norm not in MODEL_KINDS:
        raise PrivacyModelValidationError("模型类型必须是 seg 或 bbox")
    raw_name, slug = _normalize_model_name(name)
    validated_url = _validate_model_url(url)
    expected_sha: str | None = None
    if sha256 is not None and str(sha256).strip():
        candidate = str(sha256).strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", candidate):
            raise PrivacyModelValidationError("sha256 必须是 64 位十六进制字符串")
        expected_sha = candidate
    model_id = f"{kind_norm}_{slug}"
    builtin_spec = (
        _builtin_spec_for_entry({"id": model_id})
        if kind_norm == "bbox"
        else None
    )
    is_builtin_url = bool(
        builtin_spec is not None
        and validated_url == _bbox_model_url(builtin_spec)
    )
    if is_builtin_url:
        spec_sha = str(builtin_spec.get("sha256") or "").lower()
        if expected_sha and spec_sha and expected_sha != spec_sha:
            raise PrivacyModelValidationError(
                "内置模型的 sha256 与固定版本不一致"
            )
        if not expected_sha and spec_sha:
            expected_sha = spec_sha
        filename = str(builtin_spec["filename"])
        expected_size = (
            int(builtin_spec["size"]) if builtin_spec.get("size") else None
        )
    else:
        filename = f"{slug}.pt"
        expected_size = None
    relative = _safe_relative_model_path(kind_norm, filename)
    target = _resolve_model_path(
        {"kind": kind_norm, "filename": filename, "relativePath": relative}
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    display_url = _redact_url(validated_url)

    with _download_lock_for(target):
        existing: dict[str, Any] | None = None
        with _REGISTRY_LOCK:
            entries, registry = _effective_entries_unlocked()
            existing = next(
                (entry for entry in entries if entry.get("id") == model_id),
                None,
            )
            path_owner = next(
                (
                    entry
                    for entry in entries
                    if entry.get("id") != model_id
                    and str(entry.get("relativePath") or "")
                    == relative
                ),
                None,
            )
            if path_owner is not None:
                raise PrivacyModelExistsError(
                    f"目标模型文件 {relative} 已由模型 {path_owner.get('id')} 管理"
                )
            if existing is not None:
                same_source = (
                    str(existing.get("sourceUrl") or "") == validated_url
                )
                existing_ok, _reason, _size, existing_sha, _path = (
                    _verify_model_entry(existing)
                )
                if existing.get("builtin") and replace:
                    if existing_ok or not same_source:
                        raise PrivacyModelExistsError(
                            "内置模型不能通过 replace 覆盖；请先删除后使用固定 URL 重新下载"
                        )
                if not replace:
                    existing_digest = str(
                        existing.get("sha256") or existing_sha or ""
                    ).lower()
                    expected_matches = (
                        expected_sha is None
                        or existing_digest == expected_sha
                    )
                    if existing_ok and same_source and expected_matches:
                        public = _model_public_payload(existing)
                        return {
                            "ok": True,
                            "downloaded": False,
                            "model": public,
                            "models": [public],
                            "cacheDir": str(privacy_models_dir()),
                        }
                    if target.exists() or not same_source:
                        raise PrivacyModelExistsError(
                            f"模型 {model_id} 已存在；如需替换请显式传入 replace=true"
                        )
                job_id = _active_job_for_model_unlocked(existing)
                if job_id:
                    raise PrivacyModelInUseError(
                        f"模型 {model_id} 正被活跃检测任务 {job_id} 使用，无法替换"
                    )
            elif target.exists() and not replace:
                raise PrivacyModelExistsError(
                    f"目标模型文件已存在：{relative}；如需替换请显式传入 replace=true"
                )
            elif target.exists() and replace:
                job_id = _active_job_for_path_unlocked(target, model_id=model_id)
                if job_id:
                    raise PrivacyModelInUseError(
                        f"模型 {model_id} 正被活跃检测任务 {job_id} 使用，无法替换"
                    )

        part = target.with_name(
            f".{target.name}.{os.getpid()}.{threading.get_ident()}.part"
        )
        try:
            actual_size, actual_sha = _stream_download(
                validated_url,
                part,
                expected_size=expected_size,
                expected_sha256=expected_sha,
                cancel_event=cancel_event,
                timeout=MODEL_DOWNLOAD_TIMEOUT,
                max_bytes=MAX_MODEL_DOWNLOAD_BYTES,
                max_seconds=MODEL_DOWNLOAD_MAX_SECONDS,
                redacted_url=display_url,
            )
            with _REGISTRY_LOCK:
                registry = _load_registry_unlocked()
                current_entry = next(
                    (
                        item
                        for item in registry.get("models") or []
                        if item.get("id") == model_id
                    ),
                    None,
                )
                if current_entry is not None and not replace:
                    raise PrivacyModelExistsError(
                        f"模型 {model_id} 已存在；如需替换请显式传入 replace=true"
                    )
                job_id = _active_job_for_path_unlocked(
                    target, model_id=model_id
                )
                if job_id:
                    raise PrivacyModelInUseError(
                        f"模型 {model_id} 正被活跃检测任务 {job_id} 使用，无法替换"
                    )
                if target.exists() and not replace:
                    raise PrivacyModelExistsError(
                        f"目标模型文件已存在：{relative}；如需替换请显式传入 replace=true"
                    )
                os.replace(part, target)
                try:
                    os.chmod(target, 0o600)
                except OSError:
                    pass
                now = _iso_now()
                active_value = bool(
                    current_entry.get("active")
                    if current_entry is not None
                    else (existing.get("active") if existing else False)
                )
                created_at = (
                    (current_entry.get("createdAt") if current_entry else None)
                    or (existing.get("createdAt") if existing else None)
                    or now
                )
                entry = {
                    "id": model_id,
                    "name": raw_name,
                    "label": raw_name,
                    "kind": kind_norm,
                    "filename": filename,
                    "relativePath": relative,
                    "sourceUrl": validated_url,
                    "sha256": expected_sha or actual_sha,
                    "size": actual_size,
                    "downloadedAt": now,
                    "verified": True,
                    "active": active_value,
                    "builtin": is_builtin_url,
                    "registered": True,
                    "createdAt": created_at,
                    "updatedAt": now,
                }
                if is_builtin_url and builtin_spec is not None:
                    entry["repoId"] = str(builtin_spec.get("repo_id") or "")
                    entry["revision"] = str(builtin_spec.get("revision") or "")
                    entry["repoPath"] = str(builtin_spec.get("repo_path") or "")
                registry["models"] = [
                    item
                    for item in registry.get("models") or []
                    if item.get("id") != model_id
                ]
                registry["models"].append(entry)
                registry["deletedIds"] = [
                    item
                    for item in registry.get("deletedIds") or []
                    if item != model_id
                ]
                _save_registry_unlocked(registry)
        finally:
            if part.exists():
                try:
                    part.unlink()
                except OSError:
                    pass

    public = _model_public_payload(entry)
    return {
        "ok": True,
        "downloaded": True,
        "model": public,
        "models": [public],
        "cacheDir": str(privacy_models_dir()),
    }


def set_model_active(model_id: str, *, active: bool) -> dict[str, Any]:
    """Activate or deactivate a managed model (single active seg, multi bbox)."""
    mid = _validate_model_id(model_id)
    with _REGISTRY_LOCK:
        entries, registry = _effective_entries_unlocked()
        entry = next((item for item in entries if item.get("id") == mid), None)
        if entry is None:
            raise PrivacyModelNotFoundError(f"模型不存在：{mid}")
        ok, reason, actual_size, actual_sha, path = _verify_model_entry(entry)
        if active and not ok:
            raise PrivacyModelUnavailableError(
                f"模型 {mid} 不可用，无法激活：{reason}"
            )
        stored = _stored_entry_from_effective(
            entry,
            actual_size=actual_size,
            actual_sha=actual_sha,
            registered=True,
        )
        now = _iso_now()
        stored["active"] = bool(active)
        stored["verified"] = ok
        stored["createdAt"] = stored.get("createdAt") or now
        stored["updatedAt"] = now
        if not stored.get("downloadedAt"):
            stored["downloadedAt"] = entry.get("downloadedAt") or (
                _iso_from_mtime(path) if path is not None else None
            )
        models = [
            item
            for item in registry.get("models") or []
            if item.get("id") != mid
        ]
        if entry.get("kind") == "seg" and active:
            for other in models:
                if other.get("kind") == "seg":
                    other["active"] = False
        models.append(stored)
        registry["models"] = models
        registry["deletedIds"] = [
            item
            for item in registry.get("deletedIds") or []
            if item != mid
        ]
        _save_registry_unlocked(registry)
    return {
        "ok": True,
        "active": bool(active),
        "model": _model_public_payload(stored),
        "cacheDir": str(privacy_models_dir()),
    }


def delete_model(model_id: str) -> dict[str, Any]:
    """Delete a managed model file and registry entry; refuse active jobs."""
    mid = _validate_model_id(model_id)
    with _REGISTRY_LOCK:
        entries, registry = _effective_entries_unlocked()
        entry = next((item for item in entries if item.get("id") == mid), None)
        if entry is None:
            if mid in {str(item) for item in registry.get("deletedIds") or []}:
                return {
                    "ok": True,
                    "deleted": False,
                    "id": mid,
                    "message": "模型已删除",
                }
            raise PrivacyModelNotFoundError(f"模型不存在：{mid}")
        job_id = _active_job_for_model_unlocked(entry)
        if job_id:
            raise PrivacyModelInUseError(
                f"模型 {mid} 正被活跃检测任务 {job_id} 使用，无法删除；"
                "请先取消或等待任务完成"
            )
        try:
            target = _resolve_model_path(entry)
        except PrivacyModelValidationError as exc:
            raise PrivacyModelValidationError(
                f"拒绝删除模型目录外的文件：{exc}"
            ) from exc
        deleted_file = False
        if target.is_symlink() or target.is_file():
            try:
                target.unlink()
                deleted_file = True
            except OSError as exc:
                raise PrivacyModelUnavailableError(
                    f"删除模型文件失败：{exc}"
                ) from exc
        elif target.exists():
            raise PrivacyModelValidationError("模型路径不是普通文件，拒绝删除")
        before = len(registry.get("models") or [])
        registry["models"] = [
            item
            for item in registry.get("models") or []
            if item.get("id") != mid
        ]
        removed_entry = len(registry["models"]) != before
        deleted_ids = [
            str(item) for item in registry.get("deletedIds") or [] if item
        ]
        if mid not in deleted_ids:
            deleted_ids.append(mid)
        registry["deletedIds"] = deleted_ids[-200:]
        _save_registry_unlocked(registry)
        return {
            "ok": True,
            "deleted": deleted_file or removed_entry,
            "id": mid,
            "file": str(target),
            "kind": entry.get("kind"),
            "name": entry.get("name"),
            "cacheDir": str(privacy_models_dir()),
        }


def redownload_model(model_id: str) -> dict[str, Any]:
    """Re-download a missing or corrupt managed model from its source URL."""
    mid = _validate_model_id(model_id)
    entries, _registry = _effective_entries_unlocked()
    entry = next((item for item in entries if item.get("id") == mid), None)
    if entry is None:
        raise PrivacyModelNotFoundError(f"模型不存在：{mid}")
    job_id = _active_job_for_model_unlocked(entry)
    if job_id:
        raise PrivacyModelInUseError(
            f"模型 {mid} 正被活跃检测任务 {job_id} 使用，无法重新下载；"
            "请先取消或等待任务完成"
        )
    ok, _reason, _size, _sha, _path = _verify_model_entry(entry)
    if ok:
        public = _model_public_payload(entry)
        return {
            "ok": True,
            "downloaded": False,
            "model": public,
            "models": [public],
            "cacheDir": str(privacy_models_dir()),
        }
    if entry.get("builtin"):
        spec = _builtin_spec_for_entry(entry)
        if spec is None:
            raise PrivacyModelUnavailableError("内置模型配置缺失")
        download_bbox_model(spec)
        refreshed_entries, _ = _effective_entries_unlocked()
        refreshed = next(
            (item for item in refreshed_entries if item.get("id") == mid),
            entry,
        )
        public = _model_public_payload(refreshed)
        return {
            "ok": True,
            "downloaded": True,
            "model": public,
            "models": [public],
            "cacheDir": str(privacy_models_dir()),
        }
    source_url = str(entry.get("sourceUrl") or "").strip()
    if not source_url:
        raise PrivacyModelValidationError(
            "该模型没有可重新下载的来源 URL；请通过 URL 重新下载"
        )
    return download_model_from_url(
        name=str(entry.get("name") or mid),
        url=source_url,
        kind=str(entry["kind"]),
        sha256=str(entry.get("sha256") or "") or None,
        replace=True,
    )


def resolve_seg_model_path() -> tuple[Path | None, str]:
    """Return (path, source). Active managed seg wins; then env; then cache."""
    entries, _registry = _effective_entries_unlocked(include_discovered=False)
    for entry in _active_seg_entries(entries):
        ok, _reason, _size, _sha, path = _verify_model_entry(entry)
        if ok and path is not None:
            return path, "registry"
    env_path = os.environ.get("LATENT_FORGE_PRIVACY_SEG_MODEL", "").strip()
    if env_path:
        path = Path(env_path).expanduser().resolve()
        return path, "env" if path.is_file() else "env-missing"
    seg_dir = privacy_models_dir() / "seg"
    for filename in ("privacy-seg.pt", "seg.pt"):
        candidate = seg_dir / filename
        if candidate.is_file():
            return candidate, "cache"
    if seg_dir.is_dir():
        candidates = sorted(seg_dir.glob("*.pt"))
        if candidates:
            return candidates[0], "cache"
    return None, "none"


def _preflight_models() -> None:
    entries, _registry = _effective_entries_unlocked(include_discovered=False)
    seg_path, _source = resolve_seg_model_path()
    if seg_path is not None and seg_path.is_file():
        return
    missing: list[str] = []
    custom_missing = False
    for entry in _effective_bbox_entries(entries):
        ok, reason, _size, _sha, path = _verify_model_entry(entry)
        if not ok:
            if not entry.get("builtin"):
                custom_missing = True
            cache_path = path or (
                _models_root()
                / str(entry.get("relativePath") or entry.get("filename") or "")
            )
            missing.append(
                f"{entry.get('filename')}（{reason}；缓存路径 {cache_path}）"
            )
    if not missing:
        return
    if custom_missing or not privacy_auto_download():
        raise PrivacyModelUnavailableError(_missing_models_message(missing))
    if privacy_auto_download():
        # The worker downloads pinned weights off the request thread.
        return


def _plan_bbox_entry(
    entry: dict[str, Any], path: Path, actual_sha: str | None
) -> dict[str, Any]:
    version = _model_version(entry, True, actual_sha)
    return {
        "id": str(entry.get("id") or ""),
        "name": str(entry.get("name") or entry.get("id") or "bbox"),
        "label": str(
            entry.get("label") or entry.get("name") or entry.get("id") or ""
        ),
        "path": str(path),
        "version": version or "",
        "revision": str(entry.get("revision") or ""),
        "builtin": bool(entry.get("builtin")),
        "sourceUrl": _redact_url(str(entry.get("sourceUrl") or ""))
        if entry.get("sourceUrl")
        else "",
    }


def resolve_model_plan(
    *,
    download: bool = False,
    cancel_event: threading.Event | None = None,
    progress: Any = None,
) -> dict[str, Any]:
    """Resolve seg preference and bbox fallback weights without loading them."""
    entries, _registry = _effective_entries_unlocked()
    warnings: list[str] = []
    for entry in _active_seg_entries(entries):
        ok, reason, _size, _sha, _path = _verify_model_entry(entry)
        if not ok:
            warnings.append(
                f"激活的分割模型 {entry.get('name') or entry.get('id')} 不可用：{reason}"
            )
    seg_path, seg_source = resolve_seg_model_path()
    seg_available = bool(seg_path is not None and seg_path.is_file())
    seg_info: dict[str, Any] | None = None
    if seg_path is not None:
        seg_entry: dict[str, Any] | None = None
        seg_resolved = seg_path.resolve(strict=False)
        for entry in entries:
            if entry.get("kind") != "seg":
                continue
            try:
                if (
                    _resolve_model_path(entry).resolve(strict=False)
                    == seg_resolved
                ):
                    seg_entry = entry
                    break
            except PrivacyModelValidationError:
                continue
        seg_info = {
            "id": str(seg_entry.get("id")) if seg_entry else None,
            "name": str(
                seg_entry.get("name") if seg_entry else seg_path.name
            ),
            "label": str(seg_entry.get("label") or "") if seg_entry else "",
            "path": str(seg_path),
            "source": seg_source,
            "available": seg_available,
            "builtin": bool(seg_entry.get("builtin")) if seg_entry else False,
            "version": f"local:{seg_path.name}@{sha256_file(seg_path)[:12]}"
            if seg_available
            else None,
        }

    bbox_specs = _effective_bbox_entries(entries)
    bbox_entries: list[dict[str, Any]] = []
    missing: list[tuple[dict[str, Any], Path, str]] = []
    for entry in bbox_specs:
        ok, reason, _size, actual_sha, path = _verify_model_entry(entry)
        target_path = path or (
            _models_root()
            / str(entry.get("relativePath") or entry.get("filename") or "")
        )
        if ok:
            bbox_entries.append(
                _plan_bbox_entry(entry, target_path, actual_sha)
            )
        else:
            missing.append((entry, target_path, reason))

    if download and missing:
        remaining_missing: list[tuple[dict[str, Any], Path, str]] = []
        for entry, path, reason in missing:
            spec = (
                _builtin_spec_for_entry(entry)
                if entry.get("builtin")
                else None
            )
            if spec is None:
                remaining_missing.append((entry, path, reason))
                continue
            if cancel_event is not None and cancel_event.is_set():
                raise PrivacyDetectionCanceled("任务已取消")
            if progress:
                progress(
                    {
                        "stage": f"下载模型 {entry.get('filename')}",
                        "percent": 0,
                    }
                )
            try:
                final_path = download_bbox_model(spec, cancel_event=cancel_event)
            except PrivacyDetectionCanceled:
                raise
            except PrivacyModelUnavailableError as exc:
                warnings.append(
                    f"{entry.get('filename')} 下载失败：{exc}"
                )
                remaining_missing.append((entry, path, reason))
                continue
            bbox_entries.append(
                _plan_bbox_entry(
                    entry,
                    final_path,
                    sha256_file(final_path) if final_path.is_file() else None,
                )
            )
        missing = remaining_missing

    expected_count = len(bbox_specs)
    if not seg_available and len(bbox_entries) < expected_count:
        missing_desc = [
            f"{entry.get('filename')}（{reason}）"
            for entry, _path, reason in missing
        ]
        missing_desc.extend(warnings)
        raise PrivacyModelUnavailableError(_missing_models_message(missing_desc))

    fallback_available = len(bbox_entries) >= expected_count
    if seg_available and not fallback_available:
        warnings.append("bbox 回退模型不完整；分割模型无结果时可能无法回退到 bbox")

    return {
        "seg": seg_info,
        "bbox": bbox_entries,
        "bboxExpectedCount": expected_count,
        "fallbackAvailable": fallback_available,
        "warnings": warnings,
    }


def model_status() -> dict[str, Any]:
    _ensure_registry_initialized()
    entries, _registry = _effective_entries_unlocked()
    seg_path, seg_source = resolve_seg_model_path()
    seg_available = bool(seg_path is not None and seg_path.is_file())
    active_seg = _active_seg_entries(entries)
    effective_bbox = _effective_bbox_entries(entries)
    effective_bbox_ids = {str(entry.get("id")) for entry in effective_bbox}
    effective_seg_id: str | None = None
    if seg_path is not None:
        seg_resolved = seg_path.resolve(strict=False)
        for entry in entries:
            if entry.get("kind") != "seg":
                continue
            try:
                if (
                    _resolve_model_path(entry).resolve(strict=False)
                    == seg_resolved
                ):
                    effective_seg_id = str(entry.get("id"))
                    break
            except PrivacyModelValidationError:
                continue
    models_public: list[dict[str, Any]] = []
    for entry in entries:
        payload = _model_public_payload(entry)
        payload["effective"] = bool(
            (
                entry.get("kind") == "seg"
                and effective_seg_id is not None
                and entry.get("id") == effective_seg_id
            )
            or (
                entry.get("kind") == "bbox"
                and str(entry.get("id")) in effective_bbox_ids
            )
        )
        models_public.append(payload)
    seg_entry = next(
        (entry for entry in entries if entry.get("id") == effective_seg_id),
        None,
    )
    seg = {
        "configured": seg_path is not None,
        "source": seg_source,
        "path": str(seg_path) if seg_path is not None else None,
        "available": seg_available,
        "version": f"local:{seg_path.name}@{sha256_file(seg_path)[:12]}"
        if seg_available
        else None,
        "id": effective_seg_id,
        "name": str(
            seg_entry.get("name")
            if seg_entry is not None
            else (seg_path.name if seg_path is not None else "")
        )
        or None,
        "activeModelId": str(active_seg[0].get("id")) if active_seg else None,
        "effectiveModelId": effective_seg_id,
    }
    bbox: list[dict[str, Any]] = []
    for entry in effective_bbox:
        payload = _model_public_payload(entry)
        bbox.append(
            {
                "id": payload["id"],
                "name": payload["name"],
                "label": payload["label"],
                "kind": "bbox",
                "path": payload["path"]
                or str(
                    _models_root()
                    / str(
                        entry.get("relativePath")
                        or entry.get("filename")
                        or ""
                    )
                ),
                "url": _redact_url(str(entry.get("sourceUrl") or ""))
                if entry.get("sourceUrl")
                else "",
                "repoId": str(entry.get("repoId") or ""),
                "revision": str(entry.get("revision") or ""),
                "repoPath": str(entry.get("repoPath") or ""),
                "sha256": payload["sha256"],
                "size": payload["size"],
                "available": payload["available"],
                "error": payload["error"],
                "version": payload["version"],
                "active": payload["active"],
                "builtin": payload["builtin"],
            }
        )
    return {
        "models": models_public,
        "seg": seg,
        "bbox": bbox,
        "active": {
            "seg": str(active_seg[0].get("id")) if active_seg else None,
            "bbox": [
                str(entry.get("id"))
                for entry in entries
                if entry.get("kind") == "bbox" and entry.get("active")
            ],
        },
        "cacheDir": str(privacy_models_dir()),
        "segDir": str(privacy_models_dir() / "seg"),
        "bboxDir": str(privacy_models_dir() / "bbox"),
        "registryPath": str(_registry_path()),
        "device": privacy_device(),
        "autoDownload": privacy_auto_download(),
        "dependencies": {
            "ultralytics": _dependency_available("ultralytics"),
            "torch": _dependency_available("torch"),
        },
    }


# ---------------------------------------------------------------------------
# Mask -> polygon conversion and Ultralytics backend
# ---------------------------------------------------------------------------


def _shoelace(points: list[tuple[int, int]] | list[tuple[float, float]]) -> float:
    area = 0.0
    count = len(points)
    for index in range(count):
        x1, y1 = points[index]
        x2, y2 = points[(index + 1) % count]
        area += x1 * y2 - x2 * y1
    return area / 2.0


def _polygon_area(points: list[list[float]]) -> float:
    if len(points) < 3:
        return 0.0
    area = 0.0
    for index, (x1, y1) in enumerate(points):
        x2, y2 = points[(index + 1) % len(points)]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def _remove_collinear(
    points: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    if len(points) <= 3:
        return list(points)
    out: list[tuple[float, float]] = []
    count = len(points)
    for index in range(count):
        ax, ay = points[index - 1]
        bx, by = points[index]
        cx, cy = points[(index + 1) % count]
        cross = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
        if abs(cross) > 1e-9:
            out.append((bx, by))
    return out


def _rdp(
    points: list[tuple[float, float]], epsilon: float
) -> list[tuple[float, float]]:
    if len(points) <= 2:
        return list(points)
    stack = [(0, len(points) - 1)]
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    while stack:
        start, end = stack.pop()
        if end <= start + 1:
            continue
        ax, ay = points[start]
        bx, by = points[end]
        dx, dy = bx - ax, by - ay
        length = (dx * dx + dy * dy) ** 0.5
        best_index = -1
        best_distance = -1.0
        for index in range(start + 1, end):
            px, py = points[index]
            if length <= 1e-9:
                distance = ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
            else:
                distance = abs(dy * px - dx * py + bx * ay - by * ax) / length
            if distance > best_distance:
                best_distance = distance
                best_index = index
        if best_distance > epsilon and best_index >= 0:
            keep[best_index] = True
            stack.append((start, best_index))
            stack.append((best_index, end))
    return [point for point, kept in zip(points, keep) if kept]


def _rdp_closed(
    points: list[tuple[float, float]], epsilon: float
) -> list[tuple[float, float]]:
    if len(points) <= 3:
        return list(points)
    x0, y0 = points[0]
    farthest = max(
        range(1, len(points)),
        key=lambda index: (points[index][0] - x0) ** 2 + (points[index][1] - y0) ** 2,
    )
    first = _rdp(points[: farthest + 1], epsilon)
    second = _rdp(points[farthest:] + [points[0]], epsilon)
    merged = first[:-1] + second[:-1]
    return merged if len(merged) >= 3 else list(points)


def mask_to_polygon(mask: Any) -> list[list[float]]:
    """Trace the largest outer contour of a boolean mask into pixel coordinates."""
    array = np.asarray(mask, dtype=bool)
    if array.ndim != 2 or not array.any():
        return []
    padded = np.pad(array, 1, mode="constant", constant_values=False)
    edges: dict[tuple[int, int], list[tuple[int, int]]] = {}

    def add_edge(src: tuple[int, int], dst: tuple[int, int]) -> None:
        edges.setdefault(src, []).append(dst)

    ys, xs = np.nonzero(padded)
    for y, x in zip(ys.tolist(), xs.tolist()):
        if not padded[y - 1, x]:
            add_edge((x, y), (x + 1, y))
        if not padded[y, x + 1]:
            add_edge((x + 1, y), (x + 1, y + 1))
        if not padded[y + 1, x]:
            add_edge((x + 1, y + 1), (x, y + 1))
        if not padded[y, x - 1]:
            add_edge((x, y + 1), (x, y))
    if not edges:
        return []

    def edge_rank(
        previous: tuple[int, int], candidate: tuple[int, int]
    ) -> int:
        right = (-previous[1], previous[0])
        if candidate == right:
            return 0
        if candidate == previous:
            return 1
        if candidate == (-right[0], -right[1]):
            return 2
        return 3

    best: list[tuple[int, int]] = []
    best_area = 0.0
    while edges:
        start = min(edges.keys())
        contour = [start]
        current = start
        previous_dir: tuple[int, int] | None = None
        while True:
            candidates = edges.get(current)
            if not candidates:
                break
            if previous_dir is not None and len(candidates) > 1:
                candidates.sort(
                    key=lambda nxt: edge_rank(
                        previous_dir, (nxt[0] - current[0], nxt[1] - current[1])
                    )
                )
            nxt = candidates.pop(0)
            if not candidates:
                del edges[current]
            contour.append(nxt)
            previous_dir = (nxt[0] - current[0], nxt[1] - current[1])
            current = nxt
            if current == start:
                break
        if len(contour) >= 4:
            area = abs(_shoelace(contour))
            if area > best_area:
                best_area = area
                best = contour
    if len(best) < 4:
        return []
    points = best[:-1] if best[0] == best[-1] else best
    points = [(float(x - 1), float(y - 1)) for x, y in points]
    points = _remove_collinear(points)
    points = _rdp_closed(points, 0.75)
    if len(points) < 3:
        return []
    return [[x, y] for x, y in points]


def _to_numpy(value: Any) -> np.ndarray | None:
    if value is None:
        return None
    if hasattr(value, "detach"):
        value = value.detach()
    if hasattr(value, "cpu"):
        value = value.cpu()
    if hasattr(value, "numpy"):
        value = value.numpy()
    return np.asarray(value)


def _extract_mask_polygons(
    masks: Any, image_size: tuple[int, int]
) -> list[list[tuple[float, float]] | None] | None:
    if masks is None:
        return None
    xy = getattr(masks, "xy", None)
    if xy is not None:
        try:
            entries = list(xy)
        except TypeError:
            entries = []
        if entries:
            polygons: list[list[tuple[float, float]] | None] = []
            for item in entries:
                array = _to_numpy(item)
                if array is None or array.ndim != 2 or array.shape[0] < 3:
                    polygons.append(None)
                else:
                    polygons.append(
                        [(float(point[0]), float(point[1])) for point in array[:, :2]]
                    )
            return polygons
    data = getattr(masks, "data", None)
    if data is None:
        return None
    array = _to_numpy(data)
    if array is None or array.ndim != 3:
        return None
    _count, mask_height, mask_width = array.shape
    scale_x = image_size[0] / max(1, mask_width)
    scale_y = image_size[1] / max(1, mask_height)
    polygons = []
    for mask in array:
        polygon = mask_to_polygon(mask > 0.5)
        if not polygon:
            polygons.append(None)
        else:
            polygons.append([(x * scale_x, y * scale_y) for x, y in polygon])
    return polygons


class UltralyticsBackend:
    """Lazy Ultralytics YOLO loader/inferencer (optional dependency)."""

    def __init__(self) -> None:
        self._yolo_cls: Any = None

    def _yolo(self) -> Any:
        if self._yolo_cls is None:
            try:
                from ultralytics import YOLO
            except ImportError as exc:
                raise PrivacyModelUnavailableError(
                    '隐私检测推理依赖未安装：请执行 `pip install "ultralytics>=8.3"`'
                    "（会自动安装 torch）。"
                ) from exc
            self._yolo_cls = YOLO
        return self._yolo_cls

    def resolve_device(self, requested: str | None) -> str:
        wanted = (requested or privacy_device() or "auto").strip().lower()
        if not wanted:
            wanted = "auto"
        if wanted != "auto":
            if not re.fullmatch(r"(cpu|mps|cuda(:\d+)?)", wanted):
                raise ValueError(
                    f"不支持的设备：{requested}（可选 auto / cpu / mps / cuda:0）"
                )
            return wanted
        try:
            import torch
        except ImportError:
            return "cpu"
        if torch.cuda.is_available():
            return "cuda:0"
        mps = getattr(torch.backends, "mps", None)
        if mps is not None and mps.is_available():
            return "mps"
        return "cpu"

    def load(
        self,
        path: Path,
        *,
        kind: str,
        device: str,
        label: str = "",
    ) -> LoadedModel:
        yolo_cls = self._yolo()
        try:
            model = yolo_cls(str(path))
        except Exception as exc:
            raise PrivacyModelUnavailableError(
                f"模型加载失败（{path.name}）：{exc}"
            ) from exc
        task = str(getattr(model, "task", "") or "").lower()
        if kind == "seg" and task != "segment":
            raise UnsupportedPrivacyModelError(
                f"模型 {path.name} 不支持实例分割（task={task or 'unknown'}）"
            )
        raw_names = getattr(model, "names", None)
        names: dict[int, str] = {}
        if isinstance(raw_names, dict):
            names = {int(key): str(value) for key, value in raw_names.items()}
        elif isinstance(raw_names, (list, tuple)):
            names = {index: str(value) for index, value in enumerate(raw_names)}
        digest = sha256_file(path)[:12]
        if kind == "seg":
            version = f"local:{path.name}@{digest}"
        else:
            version = f"{BBOX_REPO_ID}@{BBOX_REVISION}#{path.name}@{digest}"
        return LoadedModel(
            kind=kind,
            path=path,
            version=version,
            device=device,
            label=label,
            raw=model,
            names=names,
        )

    def predict(
        self,
        loaded: LoadedModel,
        image: Image.Image,
        *,
        confidence: float,
    ) -> list[RawDetection]:
        model = loaded.raw
        try:
            results = model.predict(
                source=image,
                conf=float(confidence),
                device=loaded.device,
                verbose=False,
            )
        except Exception as exc:
            raise PrivacyDetectionError(
                f"推理失败（{loaded.path.name}）：{exc}"
            ) from exc
        detections: list[RawDetection] = []
        for result in results or []:
            boxes = getattr(result, "boxes", None)
            if boxes is None or len(boxes) == 0:
                continue
            xyxy = _to_numpy(getattr(boxes, "xyxy", None))
            confs = _to_numpy(getattr(boxes, "conf", None))
            clss = _to_numpy(getattr(boxes, "cls", None))
            if xyxy is None or confs is None:
                continue
            polygons = _extract_mask_polygons(
                getattr(result, "masks", None), image.size
            )
            result_names = getattr(result, "names", None) or loaded.names
            for index in range(len(xyxy)):
                cls_index = (
                    int(clss[index])
                    if clss is not None and index < len(clss)
                    else 0
                )
                if isinstance(result_names, dict):
                    label_value = result_names.get(
                        cls_index, result_names.get(str(cls_index))
                    )
                    label = str(
                        label_value
                        if label_value is not None
                        else (loaded.label or cls_index)
                    )
                elif isinstance(result_names, (list, tuple)) and cls_index < len(
                    result_names
                ):
                    label = str(result_names[cls_index])
                else:
                    label = str(loaded.label or cls_index)
                box = xyxy[index]
                polygon = (
                    polygons[index]
                    if polygons is not None and index < len(polygons)
                    else None
                )
                detections.append(
                    RawDetection(
                        label=label,
                        confidence=float(confs[index]),
                        bbox=(
                            float(box[0]),
                            float(box[1]),
                            float(box[2]),
                            float(box[3]),
                        ),
                        mask=polygon,
                    )
                )
        return detections


def create_backend() -> UltralyticsBackend:
    """Patchable factory for the inference backend."""
    return UltralyticsBackend()


def _clamp01(value: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number != number:
        return 0.0
    return max(0.0, min(1.0, number))


def _round6(value: float) -> float:
    return round(_clamp01(value), 6)


def _normalize_raw_detection(
    raw: RawDetection,
    width: int,
    height: int,
    *,
    model_version: str,
    allow_mask: bool = True,
) -> dict[str, Any] | None:
    if width <= 0 or height <= 0:
        return None
    mask = raw.mask if allow_mask else None
    if mask and len(mask) >= 3:
        points = [
            [_round6(x / width), _round6(y / height)] for x, y in mask
        ]
        if len(points) >= 3:
            xs = [point[0] for point in points]
            ys = [point[1] for point in points]
            bbox = {
                "x": round(min(xs), 6),
                "y": round(min(ys), 6),
                "width": round(max(0.0, max(xs) - min(xs)), 6),
                "height": round(max(0.0, max(ys) - min(ys)), 6),
            }
            return {
                "label": str(raw.label),
                "confidence": round(_clamp01(raw.confidence), 4),
                "kind": "seg",
                "geometry": {"kind": "seg", "points": points},
                "bbox": bbox,
                "model": model_version,
            }
    x1, y1, x2, y2 = raw.bbox
    x1n, x2n = sorted((_round6(x1 / width), _round6(x2 / width)))
    y1n, y2n = sorted((_round6(y1 / height), _round6(y2 / height)))
    bbox = {
        "x": x1n,
        "y": y1n,
        "width": round(max(0.0, x2n - x1n), 6),
        "height": round(max(0.0, y2n - y1n), 6),
    }
    return {
        "label": str(raw.label),
        "confidence": round(_clamp01(raw.confidence), 4),
        "kind": "bbox",
        "geometry": {"kind": "bbox", **bbox},
        "bbox": bbox,
        "model": model_version,
    }


def _detect_image(
    backend: Any,
    *,
    seg_model: LoadedModel | None,
    bbox_models: list[tuple[dict[str, Any], LoadedModel]],
    image_path: Path,
    confidence: float,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    result: dict[str, Any] = {
        "status": "error",
        "detections": [],
        "error": None,
        "width": None,
        "height": None,
        "durationMs": 0,
        "engine": None,
        "fallbackReason": "",
    }
    if cancel_event is not None and cancel_event.is_set():
        raise PrivacyDetectionCanceled("任务已取消")
    try:
        with Image.open(image_path) as image:
            image.load()
            width, height = image.size
            rgb = image.convert("RGB")
    except FileNotFoundError:
        result["error"] = f"图片不存在：{image_path}"
        result["durationMs"] = int((time.monotonic() - started) * 1000)
        return result
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        result["error"] = f"图片无法解码：{exc}"
        result["durationMs"] = int((time.monotonic() - started) * 1000)
        return result
    result["width"] = width
    result["height"] = height

    detections: list[dict[str, Any]] = []
    engine_used: str | None = None
    fallback_reason = ""
    any_model_ok = False
    model_errors: list[str] = []

    seg_box_candidates: list[dict[str, Any]] = []
    if seg_model is not None:
        try:
            raws = backend.predict(seg_model, rgb, confidence=confidence)
            any_model_ok = True
        except PrivacyDetectionCanceled:
            raise
        except Exception as exc:
            fallback_reason = f"分割模型推理失败：{exc}"
            model_errors.append(f"分割模型：{exc}")
            raws = []
        for raw in raws:
            if raw.mask and len(raw.mask) >= 3:
                detection = _normalize_raw_detection(
                    raw,
                    width,
                    height,
                    model_version=seg_model.version,
                    allow_mask=True,
                )
                if detection and detection["kind"] == "seg":
                    detections.append(detection)
            else:
                detection = _normalize_raw_detection(
                    raw,
                    width,
                    height,
                    model_version=seg_model.version,
                    allow_mask=False,
                )
                if detection:
                    seg_box_candidates.append(detection)
        if detections:
            engine_used = "seg"
        elif not fallback_reason:
            fallback_reason = "分割模型未返回 polygon"

    if not detections:
        bbox_detections: list[dict[str, Any]] = []
        for entry, model in bbox_models:
            if cancel_event is not None and cancel_event.is_set():
                raise PrivacyDetectionCanceled("任务已取消")
            try:
                raws = backend.predict(model, rgb, confidence=confidence)
                any_model_ok = True
            except PrivacyDetectionCanceled:
                raise
            except Exception as exc:
                model_errors.append(f"{entry.get('name', 'bbox')}：{exc}")
                continue
            for raw in raws:
                detection = _normalize_raw_detection(
                    raw,
                    width,
                    height,
                    model_version=model.version,
                    allow_mask=False,
                )
                if detection:
                    bbox_detections.append(detection)
        if bbox_detections:
            detections.extend(bbox_detections)
            engine_used = "bbox"
        elif seg_box_candidates:
            detections.extend(seg_box_candidates)
            engine_used = "seg"
        elif model_errors and not any_model_ok:
            result["error"] = "；".join(model_errors)

    result["detections"] = detections
    result["engine"] = engine_used
    result["fallbackReason"] = fallback_reason if engine_used == "bbox" else ""
    if result["error"] is None:
        result["status"] = "ok" if detections else "empty"
    result["durationMs"] = int((time.monotonic() - started) * 1000)
    return result


# ---------------------------------------------------------------------------
# Job persistence and lifecycle
# ---------------------------------------------------------------------------


def _jobs_dir() -> Path:
    directory = privacy_jobs_dir()
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    return directory


def _job_path(job_id: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_.-]", "_", str(job_id))
    return _jobs_dir() / f"{safe}.json"


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.part")
    data = json.dumps(payload, ensure_ascii=False, indent=2)
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _persist_job_unlocked(job: dict[str, Any]) -> None:
    _atomic_write_json(_job_path(str(job["id"])), job)


def _load_job_file(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("id"):
        return None
    return data


def sync_jobs_on_startup() -> None:
    """Load persisted jobs; mark jobs that were active at shutdown as interrupted."""
    directory = _jobs_dir()
    now = _now_ms()
    loaded: dict[str, dict[str, Any]] = {}
    for path in sorted(directory.glob("*.json")):
        job = _load_job_file(path)
        if job is None:
            continue
        if job.get("status") in ACTIVE_STATUSES:
            job["status"] = "interrupted"
            job["stage"] = "interrupted"
            job["error"] = "服务重启，检测任务已中断；请重新创建任务"
            job["current"] = None
            job["updatedAt"] = now
            job["finishedAt"] = now
            _persist_job_unlocked(job)
        loaded[str(job["id"])] = job
    with _JOB_LOCK:
        _JOBS.clear()
        _JOBS.update(loaded)
        _CANCEL_EVENTS.clear()
        _JOB_THREADS.clear()


def _load_job_from_disk(job_id: str) -> dict[str, Any] | None:
    path = _job_path(job_id)
    if not path.is_file():
        return None
    return _load_job_file(path)


def _job_summary(job: dict[str, Any]) -> dict[str, Any]:
    summary = copy.deepcopy(
        {key: value for key, value in job.items() if key not in ("results", "items")}
    )
    results = job.get("results") or []
    summary["resultCount"] = len(results)
    summary["lastResult"] = copy.deepcopy(results[-1]) if results else None
    return summary


def _publish_job(job: dict[str, Any], *, result: dict[str, Any] | None = None) -> None:
    event_bus.publish("privacy_detection.progress", {"job": _job_summary(job)})
    if result is not None:
        event_bus.publish(
            "privacy_detection.result",
            {"jobId": job["id"], "result": copy.deepcopy(result)},
        )


def get_job(job_id: str) -> dict[str, Any] | None:
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            job = _load_job_from_disk(job_id)
            if job is not None:
                _JOBS[job_id] = job
        return copy.deepcopy(job) if job is not None else None


def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    capped = max(1, min(200, int(limit)))
    with _JOB_LOCK:
        try:
            directory = privacy_jobs_dir()
            if directory.is_dir():
                for path in directory.glob("*.json"):
                    if path.stem in _JOBS:
                        continue
                    job = _load_job_file(path)
                    if job is not None:
                        _JOBS[str(job["id"])] = job
        except OSError:
            pass
        jobs = sorted(
            _JOBS.values(),
            key=lambda item: int(item.get("createdAt") or 0),
            reverse=True,
        )[:capped]
        return [_job_summary(job) for job in jobs]


def _dedupe_strings(values: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _collection_tree_ids(conn: Any, root_id: str) -> list[str]:
    ids = [root_id]
    seen = {root_id}
    frontier = [root_id]
    while frontier:
        placeholders = ",".join("?" for _ in frontier)
        rows = conn.execute(
            f"SELECT id FROM collections WHERE parent_id IN ({placeholders}) AND trashed = 0",
            frontier,
        ).fetchall()
        next_frontier: list[str] = []
        for row in rows:
            collection_id = str(row["id"])
            if collection_id not in seen:
                seen.add(collection_id)
                ids.append(collection_id)
                next_frontier.append(collection_id)
        frontier = next_frontier
    return ids


def _resolve_sources(
    asset_ids: Iterable[str],
    collection_ids: Iterable[str],
    files: Iterable[str],
    include_subcollections: bool,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen_asset_ids: set[str] = set()
    seen_paths: set[str] = set()

    def add_asset_item(
        item: dict[str, Any],
        *,
        asset_id: str | None = None,
        path: str | None = None,
    ) -> None:
        if asset_id and asset_id in seen_asset_ids:
            return
        if path and path in seen_paths:
            return
        if asset_id:
            seen_asset_ids.add(asset_id)
        if path:
            seen_paths.add(path)
        items.append(item)

    with get_conn() as conn:
        for asset_id in _dedupe_strings(asset_ids):
            row = conn.execute(
                "SELECT id, title, current_path, kind, trashed FROM assets WHERE id = ?",
                (asset_id,),
            ).fetchone()
            if not row or row["trashed"] or row["kind"] != "image":
                add_asset_item(
                    {
                        "source": {"kind": "asset", "id": asset_id, "title": ""},
                        "path": None,
                        "preflightError": "素材不存在、已回收或不是图片",
                    },
                    asset_id=asset_id,
                )
                continue
            path = str(row["current_path"] or "")
            add_asset_item(
                {
                    "source": {
                        "kind": "asset",
                        "id": asset_id,
                        "title": row["title"],
                        "path": path,
                    },
                    "path": path,
                },
                asset_id=asset_id,
                path=path or None,
            )

        for collection_id in _dedupe_strings(collection_ids):
            collection = conn.execute(
                "SELECT id, name, trashed FROM collections WHERE id = ?",
                (collection_id,),
            ).fetchone()
            if not collection or collection["trashed"]:
                raise ValueError(f"集合不存在或已回收：{collection_id}")
            tree_ids = (
                _collection_tree_ids(conn, collection_id)
                if include_subcollections
                else [collection_id]
            )
            placeholders = ",".join("?" for _ in tree_ids)
            rows = conn.execute(
                f"""
                SELECT id, title, current_path, collection_id
                FROM assets
                WHERE collection_id IN ({placeholders})
                  AND trashed = 0 AND kind = 'image'
                ORDER BY created_at ASC
                """,
                tree_ids,
            ).fetchall()
            for row in rows:
                asset_id = str(row["id"])
                path = str(row["current_path"] or "")
                add_asset_item(
                    {
                        "source": {
                            "kind": "collection",
                            "id": collection_id,
                            "collectionId": row["collection_id"],
                            "assetId": asset_id,
                            "title": row["title"],
                            "path": path,
                        },
                        "path": path,
                    },
                    asset_id=asset_id,
                    path=path or None,
                )

    for raw_path in files or []:
        text = str(raw_path or "").strip()
        if not text:
            continue
        candidate = Path(text).expanduser()
        try:
            resolved = str(candidate.resolve())
        except OSError:
            resolved = str(candidate.absolute())
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        if not candidate.exists():
            items.append(
                {
                    "source": {"kind": "file", "path": resolved},
                    "path": None,
                    "preflightError": f"文件不存在：{resolved}",
                }
            )
        elif not candidate.is_file():
            items.append(
                {
                    "source": {"kind": "file", "path": resolved},
                    "path": None,
                    "preflightError": f"不是文件：{resolved}",
                }
            )
        else:
            items.append(
                {
                    "source": {"kind": "file", "path": resolved},
                    "path": resolved,
                }
            )
    return items


def _resolve_confidence(value: float | None) -> float:
    if value is None:
        env = os.environ.get("LATENT_FORGE_PRIVACY_CONFIDENCE", "").strip()
        try:
            value = float(env) if env else DEFAULT_CONFIDENCE
        except ValueError:
            value = DEFAULT_CONFIDENCE
    try:
        confidence = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("confidence 必须是 0 到 1 之间的数字") from exc
    if not (0.0 <= confidence <= 1.0):
        raise ValueError("confidence 必须在 0 到 1 之间")
    return confidence


def _validate_device_request(value: str | None) -> str:
    requested = (value if value is not None else privacy_device()).strip().lower()
    if not requested:
        requested = "auto"
    if not re.fullmatch(r"(auto|cpu|mps|cuda(:\d+)?)", requested):
        raise ValueError(f"不支持的设备：{value}（可选 auto / cpu / mps / cuda:0）")
    return requested


def _update_prepare_stage(job_id: str, info: dict[str, Any]) -> None:
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return
        job["stage"] = str(info.get("stage") or "preparing")
        job["updatedAt"] = _now_ms()
        _persist_job_unlocked(job)
        snapshot = copy.deepcopy(job)
    _publish_job(snapshot)


def _finish_job(
    job_id: str,
    *,
    status: str | None = None,
    error: str | None = None,
) -> dict[str, Any] | None:
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return None
        if status is None:
            if int(job.get("completed") or 0) == 0 and int(job.get("failed") or 0) > 0:
                status = "failed"
            elif int(job.get("failed") or 0) > 0:
                status = "partial"
            else:
                status = "completed"
        now = _now_ms()
        job["status"] = status
        job["stage"] = {
            "completed": "completed",
            "partial": "completed",
            "failed": "failed",
            "canceled": "canceled",
            "interrupted": "interrupted",
        }.get(status, status)
        job["current"] = None
        if status in ("completed", "partial"):
            job["progress"] = 1.0
            job["percent"] = 100
        if error is not None:
            job["error"] = str(error)
        job["updatedAt"] = now
        job["finishedAt"] = now
        _persist_job_unlocked(job)
        snapshot = copy.deepcopy(job)
    _publish_job(snapshot)
    try:
        if status == "completed":
            event_bus.publish(
                "toast",
                {
                    "message": f"隐私检测完成：{snapshot['completed']}/{snapshot['total']} 张"
                },
            )
        elif status == "partial":
            event_bus.publish(
                "toast",
                {
                    "message": (
                        f"隐私检测完成：成功 {snapshot['completed']} 张，"
                        f"失败 {snapshot['failed']} 张"
                    )
                },
            )
        elif status == "failed":
            event_bus.publish(
                "toast",
                {"message": f"隐私检测失败：{snapshot.get('error') or '未知错误'}"},
            )
        elif status == "canceled":
            event_bus.publish(
                "toast",
                {
                    "message": (
                        f"已取消隐私检测（已处理 {snapshot.get('processed', 0)}/"
                        f"{snapshot.get('total', 0)} 张）"
                    )
                },
            )
    except Exception:
        pass
    return snapshot


def _run_job(job_id: str) -> None:
    try:
        with _JOB_LOCK:
            cancel_event = _CANCEL_EVENTS.get(job_id) or threading.Event()
            job = _JOBS.get(job_id)
            if job is None:
                return
            if cancel_event.is_set():
                pass
            else:
                now = _now_ms()
                job["status"] = "running"
                job["stage"] = "preparing"
                job["startedAt"] = now
                job["updatedAt"] = now
                _persist_job_unlocked(job)
                snapshot = copy.deepcopy(job)
        if cancel_event.is_set():
            _finish_job(job_id, status="canceled", error="任务已取消")
            return
        _publish_job(snapshot)

        backend = create_backend()
        with _JOB_LOCK:
            job = _JOBS.get(job_id)
            if job is None:
                return
            requested_device = str(job.get("device") or "auto")
        device = backend.resolve_device(requested_device)

        plan = resolve_model_plan(
            download=privacy_auto_download(),
            cancel_event=cancel_event,
            progress=lambda info: _update_prepare_stage(job_id, info),
        )
        if cancel_event.is_set():
            _finish_job(job_id, status="canceled", error="任务已取消")
            return

        warnings = list(plan.get("warnings") or [])
        with _JOB_LOCK:
            job = _JOBS.get(job_id)
            if job is not None:
                job["model"] = {
                    "seg": plan.get("seg")
                    if plan.get("seg") and plan["seg"].get("available")
                    else None,
                    "bbox": copy.deepcopy(plan.get("bbox") or []),
                    "device": device,
                    "fallbackAvailable": bool(plan.get("fallbackAvailable")),
                    "warnings": list(warnings),
                }
                job["updatedAt"] = _now_ms()
                _persist_job_unlocked(job)
        seg_model: LoadedModel | None = None
        seg_info = plan.get("seg")
        if seg_info and seg_info.get("available"):
            _update_prepare_stage(job_id, {"stage": "加载分割模型", "percent": 0})
            try:
                seg_model = backend.load(
                    Path(str(seg_info["path"])),
                    kind="seg",
                    device=device,
                    label=str(seg_info.get("label") or ""),
                )
                seg_info = {
                    **seg_info,
                    "supported": True,
                    "version": seg_model.version,
                    "reason": "",
                }
            except UnsupportedPrivacyModelError as exc:
                warnings.append(str(exc))
                seg_info = {**seg_info, "supported": False, "reason": str(exc)}
            except PrivacyModelUnavailableError as exc:
                warnings.append(str(exc))
                seg_info = {**seg_info, "supported": False, "reason": str(exc)}
        elif seg_info is not None:
            seg_info = {
                **seg_info,
                "supported": False,
                "reason": "分割权重不存在",
            }

        bbox_models: list[tuple[dict[str, Any], LoadedModel]] = []
        bbox_public: list[dict[str, Any]] = []
        for entry in plan.get("bbox") or []:
            _update_prepare_stage(
                job_id,
                {"stage": f"加载模型 {entry.get('name', 'bbox')}", "percent": 0},
            )
            try:
                loaded = backend.load(
                    Path(str(entry["path"])),
                    kind="bbox",
                    device=device,
                    label=str(entry.get("label") or entry.get("name") or ""),
                )
            except PrivacyModelUnavailableError as exc:
                warnings.append(str(exc))
                continue
            if not entry.get("builtin"):
                try:
                    digest = sha256_file(Path(str(entry["path"])))[:12]
                    loaded.version = (
                        f"local:{Path(str(entry['path'])).name}@{digest}"
                    )
                except OSError:
                    pass
            bbox_models.append((entry, loaded))
            bbox_public.append(
                {
                    **entry,
                    "version": loaded.version,
                    "loaded": True,
                }
            )
        if seg_model is None and not bbox_models:
            raise PrivacyModelUnavailableError(
                "没有可用的隐私检测模型："
                + ("；".join(warnings) if warnings else "未找到分割或 bbox 权重")
            )

        model_public = {
            "seg": seg_info if seg_info and seg_info.get("available") else None,
            "bbox": bbox_public,
            "device": device,
            "fallbackAvailable": len(bbox_models)
            >= int(plan.get("bboxExpectedCount") or len(BBOX_MODEL_SPECS)),
            "warnings": warnings,
        }
        seg_fallback_hint = ""
        if seg_model is None and seg_info is not None:
            seg_fallback_hint = str(seg_info.get("reason") or "分割模型不可用")
        with _JOB_LOCK:
            job = _JOBS.get(job_id)
            if job is None:
                return
            job["model"] = model_public
            job["stage"] = "detecting"
            job["updatedAt"] = _now_ms()
            _persist_job_unlocked(job)
            snapshot = copy.deepcopy(job)
        _publish_job(snapshot)

        with _JOB_LOCK:
            job = _JOBS.get(job_id)
            if job is None:
                return
            items = list(job.get("items") or [])
            confidence = float(job.get("confidence") or DEFAULT_CONFIDENCE)
        total = len(items)

        for index, item in enumerate(items):
            if cancel_event.is_set():
                break
            with _JOB_LOCK:
                job = _JOBS.get(job_id)
                if job is None:
                    return
                job["current"] = {
                    "index": index,
                    "total": total,
                    "source": copy.deepcopy(item.get("source") or {}),
                }
                job["stage"] = "detecting"
                job["updatedAt"] = _now_ms()
                _persist_job_unlocked(job)
                snapshot = copy.deepcopy(job)
            _publish_job(snapshot)

            if item.get("preflightError") or not item.get("path"):
                item_result: dict[str, Any] = {
                    "index": index,
                    "source": copy.deepcopy(item.get("source") or {}),
                    "status": "error",
                    "detections": [],
                    "error": str(item.get("preflightError") or "缺少图片路径"),
                    "width": None,
                    "height": None,
                    "durationMs": 0,
                    "engine": None,
                    "fallbackReason": "",
                }
            else:
                try:
                    item_result = _detect_image(
                        backend,
                        seg_model=seg_model,
                        bbox_models=bbox_models,
                        image_path=Path(str(item["path"])),
                        confidence=confidence,
                        cancel_event=cancel_event,
                    )
                except PrivacyDetectionCanceled:
                    break
                except Exception as exc:
                    item_result = {
                        "index": index,
                        "source": copy.deepcopy(item.get("source") or {}),
                        "status": "error",
                        "detections": [],
                        "error": str(exc),
                        "width": None,
                        "height": None,
                        "durationMs": 0,
                        "engine": None,
                        "fallbackReason": "",
                    }
                if (
                    seg_fallback_hint
                    and item_result.get("engine") == "bbox"
                    and not item_result.get("fallbackReason")
                ):
                    item_result["fallbackReason"] = (
                        f"分割模型不可用：{seg_fallback_hint}"
                    )
                item_result["index"] = index
                item_result["source"] = copy.deepcopy(item.get("source") or {})
            if cancel_event.is_set():
                break

            with _JOB_LOCK:
                job = _JOBS.get(job_id)
                if job is None:
                    return
                job["results"].append(item_result)
                job["processed"] = int(job.get("processed") or 0) + 1
                if item_result["status"] == "error":
                    job["failed"] = int(job.get("failed") or 0) + 1
                else:
                    job["completed"] = int(job.get("completed") or 0) + 1
                job["progress"] = round(
                    job["processed"] / max(1, int(job.get("total") or total)), 4
                )
                job["percent"] = int(round(job["progress"] * 100))
                job["updatedAt"] = _now_ms()
                _persist_job_unlocked(job)
                snapshot = copy.deepcopy(job)
            _publish_job(snapshot, result=item_result)

        if cancel_event.is_set():
            _finish_job(job_id, status="canceled", error="任务已取消")
        else:
            _finish_job(job_id)
    except PrivacyDetectionCanceled:
        _finish_job(job_id, status="canceled", error="任务已取消")
    except PrivacyModelUnavailableError as exc:
        _finish_job(job_id, status="failed", error=str(exc))
    except Exception as exc:
        _finish_job(job_id, status="failed", error=f"隐私检测任务失败：{exc}")
    finally:
        with _JOB_LOCK:
            _CANCEL_EVENTS.pop(job_id, None)
            _JOB_THREADS.pop(job_id, None)


def create_job(
    *,
    asset_ids: Iterable[str] = (),
    collection_ids: Iterable[str] = (),
    files: Iterable[str] = (),
    confidence: float | None = None,
    device: str | None = None,
    include_subcollections: bool = True,
) -> dict[str, Any]:
    """Create and start a background privacy-detection batch job."""
    items = _resolve_sources(
        asset_ids, collection_ids, files, include_subcollections
    )
    if not items:
        raise ValueError(
            "请至少提供一张图片：assetIds / collectionIds / files 不能为空"
        )
    resolved_confidence = _resolve_confidence(confidence)
    requested_device = _validate_device_request(device)
    _preflight_models()

    job_id = f"pd_{uuid.uuid4().hex[:10]}"
    now = _now_ms()
    job: dict[str, Any] = {
        "schema": JOB_SCHEMA,
        "id": job_id,
        "status": "queued",
        "stage": "queued",
        "total": len(items),
        "processed": 0,
        "completed": 0,
        "failed": 0,
        "progress": 0.0,
        "percent": 0,
        "confidence": resolved_confidence,
        "device": requested_device,
        "current": None,
        "items": items,
        "results": [],
        "model": {
            "seg": None,
            "bbox": [],
            "device": None,
            "fallbackAvailable": False,
            "warnings": [],
        },
        "error": "",
        "createdAt": now,
        "startedAt": None,
        "updatedAt": now,
        "finishedAt": None,
    }
    cancel_event = threading.Event()
    with _JOB_LOCK:
        _JOBS[job_id] = job
        _CANCEL_EVENTS[job_id] = cancel_event
        _persist_job_unlocked(job)
        snapshot = copy.deepcopy(job)
    _publish_job(snapshot)

    thread = threading.Thread(
        target=_run_job,
        args=(job_id,),
        name=f"privacy-detection-{job_id}",
        daemon=True,
    )
    with _JOB_LOCK:
        _JOB_THREADS[job_id] = thread
    thread.start()
    return snapshot


def cancel_job(job_id: str) -> dict[str, Any] | None:
    """Request cooperative cancellation; idempotent for finished jobs."""
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            job = _load_job_from_disk(job_id)
            if job is not None:
                _JOBS[job_id] = job
        if job is None:
            return None
        if job.get("status") in ("queued", "running"):
            event = _CANCEL_EVENTS.get(job_id)
            if event is not None:
                event.set()
            job["status"] = "canceling"
            job["stage"] = "canceling"
            job["updatedAt"] = _now_ms()
            _persist_job_unlocked(job)
        snapshot = copy.deepcopy(job)
    _publish_job(snapshot)
    return snapshot


# ---------------------------------------------------------------------------
# Save reviewed detections into annotation datasets
# ---------------------------------------------------------------------------


def _normalize_save_geometry(raw: Any) -> dict[str, Any]:
    if isinstance(raw, AnnotationGeometryIn):
        return raw.normalized()
    if not isinstance(raw, dict):
        raise ValueError("标注 geometry 无效：需要归一化 bbox 或 seg")
    payload = dict(raw)
    kind = str(payload.get("kind") or "").strip().lower()
    if kind == "bbox":
        if "w" not in payload and "width" in payload:
            payload["w"] = payload.get("width")
        if "h" not in payload and "height" in payload:
            payload["h"] = payload.get("height")
        payload.pop("width", None)
        payload.pop("height", None)
    try:
        model = AnnotationGeometryIn.model_validate(payload)
    except Exception as exc:
        raise ValueError("标注 geometry 无效：需要归一化 bbox(x,y,w,h) 或 seg(points)") from exc
    return model.normalized()


def _normalize_save_detections(detections: Iterable[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for raw in detections or []:
        if hasattr(raw, "model_dump"):
            item = raw.model_dump()
        elif isinstance(raw, dict):
            item = dict(raw)
        else:
            raise ValueError("标注条目格式无效")
        asset_id = str(item.get("assetId") or item.get("asset_id") or "").strip()
        if not asset_id:
            raise ValueError("标注缺少源图 assetId")
        label = str(item.get("label") or "").strip()
        if not label:
            raise ValueError("标注 label 不能为空")
        geometry = _normalize_save_geometry(item.get("geometry"))
        confidence_raw = item.get("confidence")
        confidence: float | None = None
        if confidence_raw is not None:
            try:
                confidence = float(confidence_raw)
            except (TypeError, ValueError) as exc:
                raise ValueError("confidence 必须在 0..1 之间") from exc
            if not 0.0 <= confidence <= 1.0:
                raise ValueError("confidence 必须在 0..1 之间")
        normalized.append(
            {
                "assetId": asset_id,
                "label": label,
                "geometry": geometry,
                "confidence": confidence,
                "model": str(item.get("model") or "").strip(),
                "sourceRun": str(
                    item.get("sourceRun") or item.get("source_run") or ""
                ).strip(),
                "reviewed": bool(item.get("reviewed")),
            }
        )
    return normalized


def _normalize_save_asset_ids(asset_ids: Iterable[Any]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in asset_ids or []:
        asset_id = str(raw or "").strip()
        if not asset_id or asset_id in seen:
            continue
        seen.add(asset_id)
        normalized.append(asset_id)
    return normalized


def _annotation_name_exists(conn: Any, name: str) -> bool:
    row = conn.execute(
        """
        SELECT id FROM collections
        WHERE trashed = 0 AND lower(trim(name)) = lower(trim(?))
        LIMIT 1
        """,
        (name,),
    ).fetchone()
    return row is not None


def _append_to_annotation_dataset(
    *,
    dataset_id: str,
    detections: list[dict[str, Any]],
    asset_ids: list[str],
    model: str,
    source_run: str,
) -> dict[str, Any]:
    now_ms = _now_ms()
    with get_conn() as conn:
        col_row = annotation_service._get_annotation_collection(conn, dataset_id)
        annotation_service._sync_dataset_from_files(conn, dataset_id)
        annotation_service._ensure_writable_dataset(conn, dataset_id)

        source_ids: list[str] = []
        seen_sources: set[str] = set()
        for item in detections:
            source_id = str(item["assetId"])
            if source_id not in seen_sources:
                seen_sources.add(source_id)
                source_ids.append(source_id)
        for asset_id in asset_ids:
            source_id = str(asset_id)
            if source_id not in seen_sources:
                seen_sources.add(source_id)
                source_ids.append(source_id)
        if not source_ids:
            raise ValueError("没有可保存的标注或源图")

        placeholders = ",".join("?" for _ in source_ids)
        rows = conn.execute(
            f"SELECT * FROM assets WHERE id IN ({placeholders})", source_ids
        ).fetchall()
        by_id = {str(row["id"]): row for row in rows}
        if any(source_id not in by_id for source_id in source_ids):
            raise ValueError("部分源图不存在，无法保存到标注数据集")
        for source_id in source_ids:
            source_row = by_id[source_id]
            if source_row["trashed"] or source_row["kind"] != "image":
                raise ValueError("目标标注数据集只支持未回收的图片源素材")
            raw_path = str(
                source_row["current_path"] or source_row["orig_path"] or ""
            )
            if not raw_path or not Path(raw_path).exists():
                raise ValueError("源图文件不可用，无法保存到标注数据集")

        existing_links = {
            str(link["source_asset_id"]): link
            for link in annotation_service._fetch_link_rows(conn, dataset_id)
        }
        added_assets = 0
        link_by_source: dict[str, dict[str, Any]] = {}
        for index, source_id in enumerate(source_ids):
            existing = existing_links.get(source_id)
            if existing:
                link_by_source[source_id] = existing
                continue
            source_row = by_id[source_id]
            image_path = Path(
                str(source_row["current_path"] or source_row["orig_path"])
            )
            image_sha = annotation_service._sha256_file(image_path)
            width, height = annotation_service._parse_dimensions(
                source_row["dimensions"]
            )
            source_collection_id = str(source_row["collection_id"] or "")
            created_at = now_ms + index
            conn.execute(
                """
                INSERT OR IGNORE INTO annotation_assets (
                    collection_id, source_asset_id, source_collection_id,
                    source_sha256, width, height, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dataset_id,
                    source_id,
                    source_collection_id,
                    image_sha,
                    width,
                    height,
                    created_at,
                ),
            )
            link_by_source[source_id] = {
                "source_asset_id": source_id,
                "source_collection_id": source_collection_id,
                "source_sha256": image_sha,
                "width": width,
                "height": height,
                "created_at": created_at,
            }
            added_assets += 1

        added_annotations = 0
        for index, item in enumerate(detections):
            source_id = str(item["assetId"])
            link = link_by_source.get(source_id)
            if not link:
                raise ValueError("源图未能加入目标标注数据集")
            ann_id = f"ann_{uuid.uuid4().hex[:12]}"
            timestamp = now_ms + added_assets + index
            geometry = item["geometry"]
            doc = annotation_service._annotation_doc(
                annotation_id=ann_id,
                collection_id=dataset_id,
                revision=1,
                deleted=False,
                asset_id=source_id,
                source_asset_id=source_id,
                source_collection_id=str(link.get("source_collection_id") or ""),
                image_sha256=str(link.get("source_sha256") or ""),
                label=item["label"],
                geometry=geometry,
                confidence=item["confidence"],
                model=item["model"] or model,
                source_run=item["sourceRun"] or source_run,
                reviewed=bool(item["reviewed"]),
                created_at=timestamp,
                updated_at=timestamp,
            )
            annotation_service._write_annotation_revision(dataset_id, doc)
            conn.execute(
                """
                INSERT INTO annotations (
                    id, collection_id, asset_id, source_asset_id, label,
                    geometry_kind, geometry_json, confidence, model, source_run,
                    reviewed, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ann_id,
                    dataset_id,
                    source_id,
                    source_id,
                    item["label"],
                    geometry["kind"],
                    json.dumps(geometry, ensure_ascii=False),
                    item["confidence"],
                    item["model"] or model,
                    item["sourceRun"] or source_run,
                    int(bool(item["reviewed"])),
                    timestamp,
                    timestamp,
                ),
            )
            added_annotations += 1

        if model or source_run:
            conn.execute(
                """
                UPDATE annotation_datasets
                SET model = CASE WHEN model = '' THEN ? ELSE model END,
                    source_run = CASE WHEN source_run = '' THEN ? ELSE source_run END
                WHERE collection_id = ?
                """,
                (model, source_run, dataset_id),
            )
        conn.execute(
            "UPDATE annotation_datasets SET updated_at = ? WHERE collection_id = ?",
            (now_ms, dataset_id),
        )
        touch_collections_updated_at(conn, [dataset_id], ts_ms=now_ms)
        updated_col = conn.execute(
            "SELECT * FROM collections WHERE id = ?", (dataset_id,)
        ).fetchone()
        dataset = annotation_service._serialize_dataset(
            conn, updated_col, include_details=True
        )
        collection_payload = serialize_collection(updated_col)

    event_bus.publish("collection.updated", {"collection": collection_payload})
    return {
        "dataset": dataset,
        "target": {
            "collectionId": dataset_id,
            "name": str(updated_col["name"]),
        },
        "addedAssets": added_assets,
        "addedAnnotations": added_annotations,
        "totalAssets": int(dataset.get("assetCount") or 0),
        "totalAnnotations": int(dataset.get("annotationCount") or 0),
    }


def save_detections(
    *,
    detections: Iterable[Any],
    asset_ids: Iterable[Any] = (),
    name: str = "",
    dataset_id: str | None = None,
    parent_id: str | None = None,
    source_collection_id: str | None = None,
    model: str = "",
    source_run: str = "",
    job_id: str = "",
) -> dict[str, Any]:
    """Save reviewed detections into a new or existing annotation dataset."""
    normalized = _normalize_save_detections(detections)
    normalized_asset_ids = _normalize_save_asset_ids(asset_ids)
    if not normalized and not normalized_asset_ids:
        raise ValueError("没有可保存的标注或源图")
    effective_run = (source_run or job_id or "").strip()
    effective_model = (model or "").strip()
    target_dataset_id = (dataset_id or "").strip()

    if target_dataset_id:
        return _append_to_annotation_dataset(
            dataset_id=target_dataset_id,
            detections=normalized,
            asset_ids=normalized_asset_ids,
            model=effective_model,
            source_run=effective_run,
        )

    dataset_name = (name or "").strip()
    if not dataset_name:
        raise ValueError("请输入新标注数据集名称")
    with get_conn() as conn:
        if _annotation_name_exists(conn, dataset_name):
            raise PrivacyDetectionNameConflict(
                f"已存在同名集合或数据集“{dataset_name}”，请换一个名称（不会覆盖现有内容）"
            )

    payload = AnnotationDatasetCreateIn(
        name=dataset_name,
        parentId=parent_id,
        sourceCollectionId=source_collection_id or None,
        model=effective_model,
        sourceRun=effective_run,
        detections=[
            DetectionAnnotationIn(
                assetId=item["assetId"],
                label=item["label"],
                geometry=AnnotationGeometryIn.model_validate(item["geometry"]),
                confidence=item["confidence"],
                model=item["model"] or effective_model,
                sourceRun=item["sourceRun"] or effective_run,
                reviewed=item["reviewed"],
            )
            for item in normalized
        ],
        assetIds=normalized_asset_ids,
    )
    dataset = annotation_service.create_annotation_dataset(payload)
    total_assets = int(dataset.get("assetCount") or 0)
    return {
        "dataset": dataset,
        "target": {
            "collectionId": dataset["collectionId"],
            "name": dataset["name"],
        },
        "addedAssets": total_assets,
        "addedAnnotations": len(normalized),
        "totalAssets": total_assets,
        "totalAnnotations": int(dataset.get("annotationCount") or len(normalized)),
    }
