"""User-defined prompt templates with generation model and example image.

Like training templates, prompt templates are machine-level presets shared by
every workspace and stored in a single JSON file at the data root. Example
images live beside the store under ``prompt_template_assets/`` and are served
through the prompt-template router.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from ldp.media import ImageValidationError, probe_image

from ..config import get_data_dir

_LOCK = threading.RLock()
SCHEMA = 1
MAX_TEMPLATES = 200
MAX_IMAGE_BYTES = 20 * 1024 * 1024
_IMAGE_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _store_path() -> Path:
    return get_data_dir() / "prompt_templates.json"


def _images_dir() -> Path:
    return get_data_dir() / "prompt_template_assets"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _default_store() -> dict[str, Any]:
    return {"schema": SCHEMA, "updatedAt": 0, "templates": []}


def _clean_text(value: Any, limit: int, default: str = "") -> str:
    text = str(value if value is not None else "").strip()
    if not text:
        return default
    return text[:limit]


def _clean_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _clean_name(value: Any) -> str:
    name = _clean_text(value, 80)
    if not name:
        raise ValueError("模板名称不能为空")
    return name


def _clean_prompt(value: Any) -> str:
    prompt = _clean_text(value, 8000)
    if not prompt:
        raise ValueError("提示词内容不能为空")
    return prompt


def _clean_image_file(value: Any) -> str:
    name = str(value or "").strip()
    if not name or not _IMAGE_FILE_RE.match(name):
        return ""
    return name


def _clean_template(
    raw: dict[str, Any], *, template_id: str, preserve_times: bool = False
) -> dict[str, Any]:
    now = _now_ms()
    created = _clean_int(raw.get("createdAt") or now, default=now, minimum=0, maximum=10**16)
    updated = _clean_int(raw.get("updatedAt") or now, default=now, minimum=0, maximum=10**16)
    if not preserve_times:
        created = now
        updated = now
    return {
        "id": template_id,
        "name": _clean_name(raw.get("name")),
        "description": _clean_text(raw.get("description"), 300),
        "prompt": _clean_prompt(raw.get("prompt")),
        "model": _clean_text(raw.get("model"), 120),
        "exampleImageFile": _clean_image_file(raw.get("exampleImageFile")),
        "createdAt": created,
        "updatedAt": updated,
    }


def _public_template(item: dict[str, Any]) -> dict[str, Any]:
    template_id = str(item.get("id") or "")
    image_file = str(item.get("exampleImageFile") or "")
    has_image = bool(image_file) and (_images_dir() / image_file).is_file()
    updated = int(item.get("updatedAt") or 0)
    return {
        "id": template_id,
        "name": item.get("name") or "",
        "description": item.get("description") or "",
        "prompt": item.get("prompt") or "",
        "model": item.get("model") or "",
        "hasExampleImage": has_image,
        "exampleImageUrl": (
            f"/api/prompt-templates/{template_id}/image?v={updated}" if has_image else ""
        ),
        "createdAt": int(item.get("createdAt") or 0),
        "updatedAt": updated,
    }


def _read_unlocked() -> dict[str, Any]:
    path = _store_path()
    if not path.is_file():
        return _default_store()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _default_store()
    if not isinstance(data, dict):
        return _default_store()
    templates = data.get("templates")
    if not isinstance(templates, list):
        templates = []
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in templates:
        if not isinstance(item, dict):
            continue
        tid = str(item.get("id") or "").strip()
        if not tid or tid in seen:
            continue
        seen.add(tid)
        try:
            cleaned.append(_clean_template(item, template_id=tid, preserve_times=True))
        except ValueError:
            continue
    return {
        "schema": SCHEMA,
        "updatedAt": int(data.get("updatedAt") or 0),
        "templates": cleaned,
    }


def _write_unlocked(store: dict[str, Any]) -> None:
    path = _store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    store["schema"] = SCHEMA
    store["updatedAt"] = _now_ms()
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.part")
    data = json.dumps(store, ensure_ascii=False, indent=2)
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


def _write_image_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.part")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _remove_image_file(filename: str) -> None:
    if not filename or not _IMAGE_FILE_RE.match(filename):
        return
    path = _images_dir() / filename
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def list_templates() -> list[dict[str, Any]]:
    with _LOCK:
        store = _read_unlocked()
        templates = list(store.get("templates") or [])
        templates.sort(key=lambda item: int(item.get("updatedAt") or 0), reverse=True)
        return [_public_template(item) for item in templates]


def get_template(template_id: str) -> dict[str, Any]:
    tid = str(template_id or "").strip()
    with _LOCK:
        for item in _read_unlocked().get("templates") or []:
            if item.get("id") == tid:
                return _public_template(item)
    raise KeyError(f"Prompt template not found: {tid}")


def create_template(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("模板数据格式无效")
    with _LOCK:
        store = _read_unlocked()
        templates: list[dict[str, Any]] = store.get("templates") or []
        if len(templates) >= MAX_TEMPLATES:
            raise ValueError(f"提示词模板最多保存 {MAX_TEMPLATES} 个，请先删除不再使用的模板")
        template_id = f"pt_{uuid.uuid4().hex[:10]}"
        while any(item.get("id") == template_id for item in templates):
            template_id = f"pt_{uuid.uuid4().hex[:10]}"
        template = _clean_template(dict(payload), template_id=template_id)
        templates.append(template)
        store["templates"] = templates
        _write_unlocked(store)
        return _public_template(template)


def update_template(template_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    tid = str(template_id or "").strip()
    if not isinstance(patch, dict):
        raise ValueError("模板数据格式无效")
    with _LOCK:
        store = _read_unlocked()
        templates: list[dict[str, Any]] = store.get("templates") or []
        for index, existing in enumerate(templates):
            if existing.get("id") != tid:
                continue
            merged = {**existing, **patch}
            merged["id"] = tid
            merged["createdAt"] = existing.get("createdAt")
            updated = _clean_template(merged, template_id=tid, preserve_times=True)
            updated["updatedAt"] = _now_ms()
            templates[index] = updated
            store["templates"] = templates
            _write_unlocked(store)
            return _public_template(updated)
    raise KeyError(f"Prompt template not found: {tid}")


def delete_template(template_id: str) -> str:
    tid = str(template_id or "").strip()
    with _LOCK:
        store = _read_unlocked()
        templates: list[dict[str, Any]] = store.get("templates") or []
        target = next((item for item in templates if item.get("id") == tid), None)
        remaining = [item for item in templates if item.get("id") != tid]
        if len(remaining) == len(templates):
            raise KeyError(f"Prompt template not found: {tid}")
        if target:
            _remove_image_file(str(target.get("exampleImageFile") or ""))
        store["templates"] = remaining
        _write_unlocked(store)
        return tid


def save_example_image(
    template_id: str, data: bytes, filename: str = "example.png"
) -> dict[str, Any]:
    if not data:
        raise ValueError("示例图不能为空")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("示例图不能超过 20MB")
    try:
        info = probe_image(data, name=filename or "example.png", require_extension=False)
    except ImageValidationError as exc:
        raise ValueError(f"示例图必须是有效的 JPG/PNG/WebP 图片：{exc}") from exc
    ext = info.canonical_extension
    tid = str(template_id or "").strip()
    with _LOCK:
        store = _read_unlocked()
        templates: list[dict[str, Any]] = store.get("templates") or []
        for index, existing in enumerate(templates):
            if existing.get("id") != tid:
                continue
            images_dir = _images_dir()
            new_file = f"{tid}{ext}"
            _write_image_bytes(images_dir / new_file, data)
            old_file = str(existing.get("exampleImageFile") or "")
            if old_file and old_file != new_file:
                _remove_image_file(old_file)
            existing["exampleImageFile"] = new_file
            existing["updatedAt"] = _now_ms()
            templates[index] = existing
            store["templates"] = templates
            _write_unlocked(store)
            return _public_template(existing)
    raise KeyError(f"Prompt template not found: {tid}")


def delete_example_image(template_id: str) -> dict[str, Any]:
    tid = str(template_id or "").strip()
    with _LOCK:
        store = _read_unlocked()
        templates: list[dict[str, Any]] = store.get("templates") or []
        for index, existing in enumerate(templates):
            if existing.get("id") != tid:
                continue
            _remove_image_file(str(existing.get("exampleImageFile") or ""))
            existing["exampleImageFile"] = ""
            existing["updatedAt"] = _now_ms()
            templates[index] = existing
            store["templates"] = templates
            _write_unlocked(store)
            return _public_template(existing)
    raise KeyError(f"Prompt template not found: {tid}")


def resolve_example_image(template_id: str) -> Path:
    tid = str(template_id or "").strip()
    with _LOCK:
        for item in _read_unlocked().get("templates") or []:
            if item.get("id") != tid:
                continue
            filename = str(item.get("exampleImageFile") or "")
            if not filename or not _IMAGE_FILE_RE.match(filename):
                raise FileNotFoundError("Prompt template has no example image")
            path = _images_dir() / filename
            if not path.is_file():
                raise FileNotFoundError("Prompt template example image is missing")
            return path
    raise KeyError(f"Prompt template not found: {tid}")
