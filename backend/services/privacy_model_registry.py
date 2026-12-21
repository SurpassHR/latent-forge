"""Managed model registry, catalog resolution and status for privacy detection.

Extracted from ``privacy_models.py`` without behavior changes.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from ..config import privacy_auto_download, privacy_device, privacy_models_dir
from .privacy_common import (
    BBOX_MODEL_SPECS,
    BBOX_REPO_ID,
    BBOX_REVISION,
    MODEL_KINDS,
    REGISTRY_SCHEMA,
    PrivacyDetectionCanceled,
    PrivacyModelUnavailableError,
    PrivacyModelValidationError,
    _atomic_write_json,
    _dependency_available,
    _iso_from_mtime,
    _iso_now,
    _redact_url,
    sha256_file,
)
from .privacy_model_paths import (
    _bbox_model_path,
    _bbox_model_url,
    _models_root,
    _registry_path,
    _resolve_model_path,
    verify_bbox_model,
)


_REGISTRY_LOCK = threading.RLock()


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
    from . import privacy_model_download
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
                final_path = privacy_model_download.download_bbox_model(
                    spec, cancel_event=cancel_event
                )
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
