"""Shared constants, errors, dataclasses and helpers for privacy detection.

Extracted from ``privacy_detection_service.py`` without behavior changes.
Symbols keep their original names; ``privacy_detection_service`` re-exports
them so existing call sites and tests keep working.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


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

_HASH_CACHE_LOCK = threading.Lock()
_HASH_CACHE: dict[tuple[str, int, int], str] = {}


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
