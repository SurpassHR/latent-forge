"""Resolve a training mode and its Fizgig control folder.

The queue stores the resolved values so a later tick never has to guess the
mode from a dataset name, an uploaded folder or a ``_start`` suffix.  This is
the single server-side implementation used by every enqueue path.
"""

from __future__ import annotations

import json

from pathlib import Path


MODES = {"auto", "t2i", "i2i"}


def _read_info(dataset_dir: Path | None) -> dict:
    if dataset_dir is None:
        return {}
    try:
        info = json.loads((Path(dataset_dir) / "dataset_info.json").read_text())
    except (OSError, ValueError):
        return {}
    return info if isinstance(info, dict) else {}


def resolve(dataset_dir: Path | None, name: str, *,
            train_mode: str = "auto",
            control_dataset: str = "") -> tuple[str, str]:
    """Return ``(resolved_mode, control_dataset)`` for a training job.

    Explicit values win.  ``auto`` reads ``dataset_info.json``: a recorded
    ``type: i2i`` or a non-empty ``control_dir`` means i2i.  An i2i job without
    an explicit control name reuses ``control_dataset`` from the metadata, or
    the documented ``<name>_start`` convention when a control folder exists.
    """
    requested = (train_mode or "auto").strip().lower()
    if requested not in MODES:
        raise ValueError("train_mode 只能是 auto、t2i 或 i2i")
    info = _read_info(dataset_dir)
    control_dir = str(info.get("control_dir") or "").strip()
    recorded_type = str(info.get("type") or "").strip().lower()
    inferred = recorded_type == "i2i" or bool(control_dir)
    mode = (requested if requested in {"t2i", "i2i"}
            else ("i2i" if inferred else "t2i"))
    if mode == "t2i":
        return "t2i", ""
    control = (control_dataset or "").strip()
    if not control:
        control = str(info.get("control_dataset") or "").strip()
    if not control and (control_dir or (
            dataset_dir is not None and (Path(dataset_dir) / "_control").is_dir())):
        control = f"{name}_start"
    if not control:
        raise ValueError(
            "i2i 训练缺少控制集：请传 control_dataset，或在 dataset_info.json "
            "记录 control_dataset / control_dir"
        )
    return "i2i", control
