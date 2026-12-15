"""Per-image review labels.

Anime frames carry no booru tags, so the reviewer's per-image judgement is the
only source of framing/angle/background for the quota curator. The store is a
plain ``labels.json`` next to the images (same convention as ``captions.json``),
so it survives a re-fetch and can be edited by hand.

Validated on write: a typo in a field name would otherwise silently drop a
label and quietly skew the quota report.
"""

from __future__ import annotations

import json

from pathlib import Path

from .media import IMAGE_EXTS

FRAMINGS = ("full_body", "upper_body", "close_up", "back")
ANGLES = ("front", "three_quarter", "profile", "back")
BACKGROUNDS = ("scene", "sky", "simple")
VERDICTS = ("keep", "reject", "unsure")
ENUMS = {"framing": FRAMINGS, "angle": ANGLES,
         "background": BACKGROUNDS, "verdict": VERDICTS}
TEXT_FIELDS = ("outfit", "expression", "note")
FIELDS = (*ENUMS, *TEXT_FIELDS)


def labels_path(raw_dir: Path) -> Path:
    return raw_dir / "labels.json"


def load(raw_dir: Path) -> dict[str, dict]:
    path = labels_path(raw_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _validate(file: str, entry: dict) -> dict:
    if not isinstance(entry, dict):
        raise ValueError(f"{file}: 每条标注必须是对象，收到 {type(entry).__name__}")
    clean = {}
    for key, value in entry.items():
        if key not in FIELDS:
            raise ValueError(f"{file}: 未知字段 {key!r}；可用：{', '.join(FIELDS)}")
        if key in ENUMS:
            if value not in ENUMS[key]:
                raise ValueError(f"{file}: {key}={value!r} 非法；可用：{', '.join(ENUMS[key])}")
        elif value is not None and not isinstance(value, str):
            raise ValueError(f"{file}: {key} 必须是字符串")
        clean[key] = value
    return clean


def merge(raw_dir: Path, updates: dict[str, dict]) -> dict:
    """Merge per-file labels in; returns the store plus coverage numbers."""
    store = load(raw_dir)
    for file, entry in updates.items():
        if not isinstance(file, str) or not file:
            raise ValueError("labels 的键必须是文件名")
        store.setdefault(file, {}).update(_validate(file, entry))
    labels_path(raw_dir).write_text(
        json.dumps(store, ensure_ascii=False, indent=1, sort_keys=True))
    cov = coverage(raw_dir, store)
    return {"labels": store, "coverage": cov, "images": cov["images"],
            "labeled": cov["labeled"], "unlabeled": cov["unlabeled"]}


def coverage(raw_dir: Path, store: dict | None = None) -> dict:
    """Label counts per bucket, plus which images still need a label."""
    store = load(raw_dir) if store is None else store
    on_disk = sorted(
        p.name for p in raw_dir.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
    counts = {field: {bucket: 0 for bucket in buckets} for field, buckets in ENUMS.items()}
    counts["verdict"].setdefault("uncertain", 0)
    for file, entry in store.items():
        for field, buckets in ENUMS.items():
            value = entry.get(field)
            if value in counts[field]:
                counts[field][value] += 1
    labeled = [f for f in on_disk if store.get(f)]
    return {
        "images": len(on_disk),
        "labeled": len(labeled),
        "unlabeled": [f for f in on_disk if not store.get(f)][:50],
        **counts,
        "fields": list(FIELDS),
    }
