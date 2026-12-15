"""Read-only inventory of the on-disk workspace (raw collections + datasets).

The MCP server uses this to answer "what do I have, and where is each thing in
the pipeline?" without needing the web backend. Nothing here writes, and no
path escapes ``<data>/raw`` / ``<data>/dataset``: names are validated first.
"""

from __future__ import annotations

import json
import re

from pathlib import Path

from . import schemes as scheme_mod
from .media import IMAGE_EXTS

VIDEO_EXTS = {".mp4", ".webm", ".mov", ".mkv"}
NAME_RE = re.compile(r"^[\w\u4e00-\u9fff\-]+$")


def safe_name(name: str) -> str:
    """Validate a dataset/collection name (the only names that reach the disk)."""
    name = (name or "").strip()
    if not NAME_RE.match(name):
        raise ValueError(
            f"非法数据集名 {name!r}：只允许字母、数字、下划线、连字符与中文")
    return name


def raw_dir(data_dir: Path, name: str) -> Path:
    return Path(data_dir) / "raw" / safe_name(name)


def dataset_dir(data_dir: Path, name: str) -> Path:
    return Path(data_dir) / "dataset" / safe_name(name)


def _load_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def image_names(directory: Path) -> list[str]:
    """Image files directly inside `directory` (top level, sorted)."""
    if not directory.is_dir():
        return []
    return sorted(p.name for p in directory.iterdir()
                  if p.is_file() and p.suffix.lower() in IMAGE_EXTS)


def _image_count(directory: Path, skip: set[str] | None = None) -> int:
    if not directory.is_dir():
        return 0
    skip = skip or set()
    return sum(1 for p in directory.iterdir()
               if p.is_file() and p.name not in skip
               and p.suffix.lower() in IMAGE_EXTS)


def caption_map(raw: Path) -> dict[str, str]:
    """Non-empty captions from ``captions.json``, keyed by file name."""
    data = _load_json(raw / "captions.json")
    out: dict[str, str] = {}
    for name, entry in data.items():
        text = (entry or {}).get("caption") if isinstance(entry, dict) else None
        if text and str(text).strip():
            out[name] = str(text).strip()
    return out


def _job_record(raw: Path) -> dict:
    return _load_json(raw / "job.json")


def _marker_scheme(raw: Path) -> str:
    """Scheme stored on a t2i/i2i marker before the dataset is assembled."""
    for name in ("t2i.json", "i2i.json"):
        scheme = str(_load_json(raw / name).get("scheme") or "")
        if scheme:
            return scheme
    return ""


def _marker_series(raw: Path) -> str:
    """Display-only library series stored on a raw t2i/i2i marker."""
    for name in ("t2i.json", "i2i.json"):
        series = str(_load_json(raw / name).get("series") or "").strip()
        if series:
            return series
    return ""


def _recorded(info: dict, job: dict, field: str) -> str:
    """Where the studio records a setting: dataset_info first, then job.json.

    Assembled datasets keep the fetch config in ``cfg``; stages that ran on a
    dataset without one record the field at the top level (v0.3.9).
    """
    cfg = info.get("cfg")
    if isinstance(cfg, dict) and cfg.get(field):
        return str(cfg[field])
    if info.get(field):
        return str(info[field])
    jcfg = job.get("cfg")
    if isinstance(jcfg, dict) and jcfg.get(field):
        return str(jcfg[field])
    return ""


def _paired(dataset: Path) -> int:
    """Assembled image + .txt pairs in a dataset directory."""
    return sum(1 for name in image_names(dataset)
               if (dataset / f"{Path(name).stem}.txt").is_file())


def _stage(*, images: int, captioned: int, built: int, job_status: str) -> str:
    if built:
        return "已组装"
    if job_status == "review":
        return "待审核"
    if images and captioned >= images:
        return "已打标"
    if images:
        return "已采集"
    return "空"


def overview(data_dir: Path, name: str) -> dict:
    """One collection's state across the whole pipeline."""
    data_dir = Path(data_dir)
    raw = raw_dir(data_dir, name)
    dataset = dataset_dir(data_dir, name)
    images = image_names(raw)
    captions = caption_map(raw)
    info = _load_json(dataset / "dataset_info.json")
    job = _job_record(raw)

    captioned = sum(1 for n in images if n in captions)
    ds_images = image_names(dataset)
    built = _paired(dataset)
    cover = (f"raw/{name}/{images[0]}" if images else
             f"dataset/{name}/{ds_images[0]}" if ds_images else None)
    stamps = [p.stat().st_mtime for p in (raw, dataset) if p.is_dir()]

    scheme = _recorded(info, job, "scheme") or _marker_scheme(raw)
    raw_info = _load_json(raw / "dataset_info.json")
    series = (_recorded(info, job, "series")
              or str(raw_info.get("series") or "").strip()
              or _marker_series(raw))
    return {
        "name": name,
        "raw_dir": str(raw) if raw.is_dir() else None,
        "dataset_dir": str(dataset) if dataset.is_dir() else None,
        "images": len(images),
        "captioned": captioned,
        "rejected": sum(1 for p in (raw / "_rejected").glob("*") if p.is_file())
        if (raw / "_rejected").is_dir() else 0,
        "normalized": _image_count(raw / "_norm"),
        "hr_src": _image_count(raw / "_hr_src", skip={"manifest.json"}),
        "upscaled": _image_count(raw / "_hr", skip={"manifest.json"}),
        "built": built,
        "trigger": _recorded(info, job, "trigger"),
        "scheme": scheme_mod.normalize(scheme),
        "series": series,
        "preset": _recorded(info, job, "preset"),
        "job_status": str(job.get("status") or ""),
        "parked": bool(job.get("parked")),
        "crop_done": bool(job.get("crop_done")),
        "stage": _stage(images=len(images), captioned=captioned, built=built,
                        job_status=str(job.get("status") or "")),
        "cover": cover,
        "mtime": max(stamps) if stamps else 0.0,
    }


def dataset_names(data_dir: Path) -> list[str]:
    """Every name that has a raw collection, a dataset directory, or both."""
    data_dir = Path(data_dir)
    names: set[str] = set()
    for sub in ("raw", "dataset"):
        root = data_dir / sub
        if root.is_dir():
            names.update(p.name for p in root.iterdir() if p.is_dir())
    return sorted(names)


def overview_all(data_dir: Path) -> list[dict]:
    """All collections/datasets, most recently touched first."""
    cards = [overview(data_dir, name) for name in dataset_names(data_dir)]
    cards.sort(key=lambda c: (-c["mtime"], c["name"]))
    return cards


def detail(data_dir: Path, name: str) -> dict:
    """`overview` plus the per-file facts an agent needs before acting."""
    card = overview(data_dir, name)
    raw = raw_dir(data_dir, name)
    dataset = dataset_dir(data_dir, name)
    images = image_names(raw)
    captions = caption_map(raw)
    card["files"] = [
        {"file": n, "captioned": n in captions, "caption": captions.get(n, ""),
         "normalized": (raw / "_norm" / n).is_file(),
         "hr_src": (raw / "_hr_src" / n).is_file(),
         "upscaled": (raw / "_hr" / n).is_file()}
        for n in images
    ]
    card["videos"] = sorted(p.name for p in raw.iterdir()
                            if p.is_file() and p.suffix.lower() in VIDEO_EXTS) \
        if raw.is_dir() else []
    card["dataset_items"] = len(_load_json_list(dataset / "items.json"))
    card["dataset_info"] = _load_json(dataset / "dataset_info.json")
    card["job"] = _job_record(raw)
    return card


def _load_json_list(path: Path) -> list:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []
