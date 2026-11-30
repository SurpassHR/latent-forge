"""Named backend instances, in the shape the Provider & Models panel uses.

Every backend keeps one file holding the instances the user can switch between::

    {"active_id": "fz_1a2b3c4d", "instances": [{"id": …, "name": …, …}]}

Files written before this existed hold a single flat configuration.  The flat
values are wrapped into a ``默认`` instance, so an existing install keeps working
without a migration step and the surrounding code keeps reading one active
configuration.
"""

from __future__ import annotations

import time
import uuid

from typing import Any, Callable

Coerce = Callable[[dict[str, Any]], dict[str, Any]]

NAME_LIMIT = 80


class InstanceError(ValueError):
    """An instance operation the UI should reject with this message."""


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def clean_name(value: object) -> str:
    return " ".join(str(value or "").split())[:NAME_LIMIT]


def fallback_name(values: dict[str, Any]) -> str:
    """A readable name when the user did not type one."""
    for key in ("url", "base_url", "host"):
        text = str(values.get(key) or "").strip()
        if text:
            return text[:NAME_LIMIT]
    return "未命名"


def unique_name(document: dict[str, Any], base: str) -> str:
    taken = {str(item.get("name") or "") for item in document["instances"]}
    if base not in taken:
        return base
    index = 2
    while f"{base} {index}" in taken:
        index += 1
    return f"{base} {index}"


def document(
    raw: dict[str, Any],
    *,
    prefix: str,
    coerce: Coerce,
    legacy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Normalise a stored file into ``{"active_id", "instances"}``.

    ``legacy`` seeds the first instance with the flat configuration the file
    used to hold; it is only used when the file has no ``instances`` list yet.
    """
    raw = raw if isinstance(raw, dict) else {}
    instances: list[dict[str, Any]] = []
    stored = raw.get("instances")
    if isinstance(stored, list):
        for index, item in enumerate(stored):
            if not isinstance(item, dict):
                continue
            values = coerce(item)
            values["id"] = str(item.get("id") or "").strip() or f"{prefix}_stored_{index + 1}"
            values["name"] = clean_name(item.get("name")) or fallback_name(values)
            created = float(item.get("created") or 0) or time.time()
            values["created"] = created
            values["updated"] = float(item.get("updated") or 0) or created
            instances.append(values)
    if not instances:
        seed = dict(legacy or {})
        values = coerce(seed)
        now = time.time()
        instances.append({
            **values,
            "id": f"{prefix}_default",
            "name": clean_name(seed.get("name")) or "默认",
            "created": now,
            "updated": now,
        })
    active_id = str(raw.get("active_id") or "").strip()
    if active_id not in {item["id"] for item in instances}:
        active_id = instances[0]["id"]
    return {"active_id": active_id, "instances": instances}


def find(document: dict[str, Any], instance_id: str) -> dict[str, Any] | None:
    for item in document["instances"]:
        if item["id"] == instance_id:
            return item
    return None


def require(document: dict[str, Any], instance_id: str) -> dict[str, Any]:
    instance = find(document, instance_id)
    if instance is None:
        raise InstanceError("实例不存在")
    return instance


def active(document: dict[str, Any]) -> dict[str, Any]:
    """The instance every other reader treats as *the* configuration."""
    return find(document, document["active_id"]) or document["instances"][0]


def create(
    document_: dict[str, Any],
    *,
    prefix: str,
    coerce: Coerce,
    values: dict[str, Any] | None = None,
    name: str = "",
) -> dict[str, Any]:
    values = coerce(values or {})
    now = time.time()
    instance = {
        **values,
        "id": new_id(prefix),
        "name": clean_name(name) or unique_name(document_, fallback_name(values)),
        "created": now,
        "updated": now,
    }
    document_["instances"].append(instance)
    return instance


def update(
    document_: dict[str, Any],
    instance_id: str,
    *,
    coerce: Coerce,
    patch: dict[str, Any] | None = None,
) -> dict[str, Any]:
    instance = require(document_, instance_id)
    merged = dict(instance)
    for key, value in (patch or {}).items():
        if value is None:
            continue
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            # Nested blocks (launcher, local, openai) merge field by field, so a
            # patch that only names one of them cannot wipe the rest.
            merged[key] = {**current, **value}
        else:
            merged[key] = value
    values = coerce(merged)
    created = float(instance.get("created") or 0) or time.time()
    name = clean_name(merged.get("name")) or instance["name"] or fallback_name(values)
    instance.clear()
    instance.update({**values, "id": instance_id, "name": name,
                     "created": created, "updated": time.time()})
    return instance


def delete(document_: dict[str, Any], instance_id: str) -> dict[str, Any]:
    instance = require(document_, instance_id)
    if len(document_["instances"]) <= 1:
        raise InstanceError("至少保留一个实例")
    document_["instances"] = [item for item in document_["instances"] if item is not instance]
    if document_["active_id"] == instance_id:
        document_["active_id"] = document_["instances"][0]["id"]
    return document_


def is_placeholder(document_: dict[str, Any]) -> bool:
    """The single instance an empty file starts with: no URL, never configured."""
    if len(document_["instances"]) != 1:
        return False
    return not str(document_["instances"][0].get("url") or "").strip()

def select(document_: dict[str, Any], instance_id: str) -> dict[str, Any]:
    require(document_, instance_id)
    document_["active_id"] = instance_id
    return document_
