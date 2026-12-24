"""User-defined training configuration templates.

Templates are machine-level presets shared by every workspace (like the server
registry), so they live in one JSON file at the data root rather than in a
per-workspace database. Writes are atomic and serialized by a process lock.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from ..config import get_data_dir

_LOCK = threading.RLock()
SCHEMA = 1
MAX_TEMPLATES = 200
_OVERRIDE_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


def _store_path() -> Path:
    return get_data_dir() / "training_templates.json"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _default_store() -> dict[str, Any]:
    return {"schema": SCHEMA, "updatedAt": 0, "templates": []}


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
        name = str(item.get("name") or "").strip()
        if not tid or not name or tid in seen:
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


def _clean_text(value: Any, limit: int, default: str = "") -> str:
    text = str(value if value is not None else "").strip()
    if not text:
        return default
    return text[:limit]


def _clean_name(value: Any) -> str:
    name = _clean_text(value, 80)
    if not name:
        raise ValueError("模板名称不能为空")
    return name


def _clean_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _clean_overrides(raw: Any) -> dict[str, str | int | float | bool]:
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, str | int | float | bool] = {}
    for key, value in raw.items():
        k = str(key or "").strip()
        if not _OVERRIDE_KEY_RE.match(k):
            continue
        if isinstance(value, bool):
            cleaned[k] = value
        elif isinstance(value, (int, float)):
            if isinstance(value, float) and not math.isfinite(value):
                continue
            cleaned[k] = value
        elif isinstance(value, str):
            text = value.strip()
            if text:
                cleaned[k] = text[:300]
        if len(cleaned) >= 64:
            break
    return cleaned


def _clean_train_mode(value: Any) -> str:
    mode = str(value or "auto").strip().lower()
    return mode if mode in {"auto", "t2i", "i2i"} else "auto"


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
        "family": _clean_text(raw.get("family"), 64, "krea2"),
        "trainMode": _clean_train_mode(raw.get("trainMode")),
        "rank": _clean_int(raw.get("rank"), default=16, minimum=1, maximum=128),
        "epochs": _clean_int(raw.get("epochs"), default=20, minimum=1, maximum=200),
        "megapixels": _clean_text(raw.get("megapixels"), 16, "1.0"),
        "serverId": _clean_text(raw.get("serverId"), 128),
        "loraBase": _clean_text(raw.get("loraBase"), 80),
        "loraVersion": _clean_text(raw.get("loraVersion"), 32, "v1"),
        "preset": _clean_text(raw.get("preset"), 64),
        "overrides": _clean_overrides(raw.get("overrides")),
        "sampleAtFirst": bool(raw.get("sampleAtFirst", False)),
        "shutdownAfterTrain": bool(raw.get("shutdownAfterTrain", False)),
        "sampleMaxOutputs": _clean_int(
            raw.get("sampleMaxOutputs"), default=6, minimum=1, maximum=24
        ),
        "sampleEveryNEpochs": _clean_int(
            raw.get("sampleEveryNEpochs"), default=0, minimum=0, maximum=50
        ),
        "createdAt": created,
        "updatedAt": updated,
    }


def save_template_from_job(
    job: dict[str, Any], *, name: str = "", description: str = ""
) -> dict[str, Any]:
    """Create a reusable training template from a serialized queue job."""
    if not isinstance(job, dict) or not str(job.get("id") or "").strip():
        raise ValueError("训练任务数据无效")
    cfg = job.get("sampleConfig")
    if not isinstance(cfg, dict):
        cfg = {}
    raw_overrides = cfg.get("overrides")
    overrides = raw_overrides if isinstance(raw_overrides, dict) else {}

    lora_name = str(job.get("loraName") or "").strip()
    target_lora = str(job.get("targetLora") or "").strip()
    lora_base = target_lora
    lora_version = "v1"
    match = re.match(r"^(.*?)[_-](v\d+)$", lora_name, re.IGNORECASE)
    if match and match.group(1):
        if not lora_base:
            lora_base = match.group(1)
        lora_version = match.group(2).lower()
    elif lora_name and not lora_base:
        lora_base = lora_name

    family = str(job.get("family") or "krea2").strip() or "krea2"
    train_mode = str(job.get("trainMode") or "auto").strip().lower()
    megapixels = str(job.get("megapixels") or cfg.get("megapixels") or "1.0").strip() or "1.0"
    preset = str(cfg.get("preset") or job.get("preset") or "").strip()
    sample_at_first = job.get("sampleAtFirst")
    if sample_at_first is None:
        sample_at_first = cfg.get("sampleAtFirst", False)
    max_outputs = cfg.get("maxOutputs")
    if max_outputs is None:
        max_outputs = cfg.get("sampleMaxOutputs", 6)
    every_n = cfg.get("everyNEpochs")
    if every_n is None:
        every_n = cfg.get("sampleEveryNEpochs", 0)

    job_id = str(job.get("id") or "").strip()
    dataset_name = str(job.get("datasetName") or "").strip()
    default_name = f"{lora_name or dataset_name or job_id} · {family} · r{job.get('rank', 16)} · {job.get('epochs', 20)}e"
    default_desc = f"由训练任务 {job_id}"
    if dataset_name:
        default_desc += f"（{dataset_name}）"
    default_desc += " 保存"

    return create_template(
        {
            "name": str(name or "").strip() or default_name,
            "description": str(description or "").strip() or default_desc,
            "family": family,
            "trainMode": train_mode,
            "rank": job.get("rank"),
            "epochs": job.get("epochs"),
            "megapixels": megapixels,
            "serverId": str(job.get("serverId") or "").strip(),
            "loraBase": lora_base,
            "loraVersion": lora_version,
            "preset": preset,
            "overrides": overrides,
            "sampleAtFirst": bool(sample_at_first),
            "shutdownAfterTrain": bool(cfg.get("shutdownAfterTrain", False)),
            "sampleMaxOutputs": max_outputs,
            "sampleEveryNEpochs": every_n,
        }
    )


def list_templates() -> list[dict[str, Any]]:
    with _LOCK:
        store = _read_unlocked()
        templates = list(store.get("templates") or [])
        templates.sort(key=lambda item: int(item.get("updatedAt") or 0), reverse=True)
        return templates


def get_template(template_id: str) -> dict[str, Any]:
    tid = str(template_id or "").strip()
    with _LOCK:
        for item in _read_unlocked().get("templates") or []:
            if item.get("id") == tid:
                return dict(item)
    raise KeyError(f"Training template not found: {tid}")


def create_template(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("模板数据格式无效")
    with _LOCK:
        store = _read_unlocked()
        templates: list[dict[str, Any]] = store.get("templates") or []
        if len(templates) >= MAX_TEMPLATES:
            raise ValueError(f"训练模板最多保存 {MAX_TEMPLATES} 个，请先删除不再使用的模板")
        template_id = f"tt_{uuid.uuid4().hex[:10]}"
        while any(item.get("id") == template_id for item in templates):
            template_id = f"tt_{uuid.uuid4().hex[:10]}"
        template = _clean_template(dict(payload), template_id=template_id)
        templates.append(template)
        store["templates"] = templates
        _write_unlocked(store)
        return dict(template)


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
            return dict(updated)
    raise KeyError(f"Training template not found: {tid}")


def delete_template(template_id: str) -> str:
    tid = str(template_id or "").strip()
    with _LOCK:
        store = _read_unlocked()
        templates: list[dict[str, Any]] = store.get("templates") or []
        remaining = [item for item in templates if item.get("id") != tid]
        if len(remaining) == len(templates):
            raise KeyError(f"Training template not found: {tid}")
        store["templates"] = remaining
        _write_unlocked(store)
        return tid
