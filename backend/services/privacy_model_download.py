"""Managed model download, install and lifecycle for privacy detection.

Extracted from ``privacy_models.py`` without behavior changes.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

from ..config import privacy_models_dir
from .privacy_common import (
    BBOX_MODEL_SPECS,
    MAX_MODEL_DOWNLOAD_BYTES,
    MODEL_DOWNLOAD_CHUNK_SIZE,
    MODEL_DOWNLOAD_MAX_SECONDS,
    MODEL_DOWNLOAD_TIMEOUT,
    MODEL_KINDS,
    PrivacyDetectionCanceled,
    PrivacyModelExistsError,
    PrivacyModelInUseError,
    PrivacyModelNotFoundError,
    PrivacyModelUnavailableError,
    PrivacyModelValidationError,
    PrivacyModelVerificationError,
    _iso_from_mtime,
    _iso_now,
    _redact_url,
    _safe_exception_text,
)
from .privacy_model_paths import (
    _bbox_model_path,
    _bbox_model_url,
    _normalize_model_name,
    _resolve_model_path,
    _safe_relative_model_path,
    _validate_model_id,
    _validate_model_url,
    verify_bbox_model,
)
from .privacy_model_registry import (
    _REGISTRY_LOCK,
    _builtin_model_id,
    _builtin_spec_for_entry,
    _effective_entries_unlocked,
    _load_registry_unlocked,
    _model_public_payload,
    _record_builtin_download,
    _save_registry_unlocked,
    _stored_entry_from_effective,
    _verify_model_entry,
)


_DOWNLOAD_LOCKS_LOCK = threading.Lock()
_DOWNLOAD_LOCKS: dict[str, threading.Lock] = {}

# Patchable seam for tests (no network in tests).
_http_get = requests.get


def _download_lock_for(path: Path) -> threading.Lock:
    key = str(path)
    with _DOWNLOAD_LOCKS_LOCK:
        lock = _DOWNLOAD_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _DOWNLOAD_LOCKS[key] = lock
        return lock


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
    from . import privacy_jobs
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
                job_id = privacy_jobs._active_job_for_model_unlocked(existing)
                if job_id:
                    raise PrivacyModelInUseError(
                        f"模型 {model_id} 正被活跃检测任务 {job_id} 使用，无法替换"
                    )
            elif target.exists() and not replace:
                raise PrivacyModelExistsError(
                    f"目标模型文件已存在：{relative}；如需替换请显式传入 replace=true"
                )
            elif target.exists() and replace:
                job_id = privacy_jobs._active_job_for_path_unlocked(target, model_id=model_id)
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
                job_id = privacy_jobs._active_job_for_path_unlocked(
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
    from . import privacy_jobs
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
        job_id = privacy_jobs._active_job_for_model_unlocked(entry)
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
    from . import privacy_jobs
    mid = _validate_model_id(model_id)
    entries, _registry = _effective_entries_unlocked()
    entry = next((item for item in entries if item.get("id") == mid), None)
    if entry is None:
        raise PrivacyModelNotFoundError(f"模型不存在：{mid}")
    job_id = privacy_jobs._active_job_for_model_unlocked(entry)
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
