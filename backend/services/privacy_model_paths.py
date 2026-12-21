"""Model cache paths and security validation for privacy detection.

Extracted from ``privacy_models.py`` without behavior changes.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from ..config import privacy_models_dir
from .privacy_common import (
    MODEL_ID_RE,
    MODEL_KINDS,
    MODEL_NAME_RE,
    PrivacyModelValidationError,
    sha256_file,
)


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
