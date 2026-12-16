"""Small, reversible moves between a raw collection and its side folders."""

from __future__ import annotations

from pathlib import Path

from . import labels as labels_mod
from .media import IMAGE_EXTS

SOURCE_DIRS = {"rejected": "_rejected", "reserve": "_reserve"}
DERIVATIVE_DIRS = ("_norm", "_hr", "_hr_src")


def discard_derivatives(raw_dir: Path, names: list[str]) -> list[str]:
    """Drop pixel derivatives for images whose active source just changed.

    The pristine ``_original/`` crop backup is deliberately kept: a rejected
    or restored file may still need its pre-crop pixels later. Only rebuilt
    outputs (``_norm`` / ``_hr`` / ``_hr_src``) are invalidated.
    """
    dropped: list[str] = []
    for raw_name in dict.fromkeys(names):
        if not isinstance(raw_name, str) or not raw_name or Path(raw_name).name != raw_name:
            continue
        for folder in DERIVATIVE_DIRS:
            candidate = raw_dir / folder / raw_name
            if candidate.is_file():
                try:
                    candidate.unlink()
                    dropped.append(f"{folder}/{raw_name}")
                except OSError:
                    pass
    return dropped


def _valid_name(name: str) -> str:
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise ValueError(f"非法文件名：{name!r}")
    if Path(name).suffix.lower() not in IMAGE_EXTS:
        raise ValueError(f"不是图片文件：{name!r}")
    return name


def _images(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        path for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_EXTS
    )


def _update_existing_labels(raw_dir: Path, names: list[str], verdict: str) -> None:
    store = labels_mod.load(raw_dir)
    updates = {name: {"verdict": verdict} for name in names if name in store}
    if updates:
        labels_mod.merge(raw_dir, updates)


def reject_files(raw_dir: Path, files: list[str], *, dry_run: bool = False) -> dict:
    """Move explicit raw images to ``_rejected/``, one step and reversible."""
    if not raw_dir.is_dir():
        raise ValueError(f"没有采集目录 {raw_dir}")
    names = list(dict.fromkeys(_valid_name(name) for name in files))
    if not names:
        raise ValueError("files 不能为空")
    rejected_dir = raw_dir / "_rejected"
    moved: list[str] = []
    skipped: list[dict] = []
    for name in names:
        source = raw_dir / name
        target = rejected_dir / name
        if target.exists():
            skipped.append({"file": name, "reason": "already_rejected"})
        elif not source.is_file():
            skipped.append({"file": name, "reason": "missing"})
        else:
            moved.append(name)
    if not dry_run and moved:
        rejected_dir.mkdir(exist_ok=True)
        for name in moved:
            (raw_dir / name).replace(rejected_dir / name)
        _update_existing_labels(raw_dir, moved, "reject")
    return {
        "ok": True,
        "name": raw_dir.name,
        "moved": moved,
        "skipped": skipped,
        "dry_run": dry_run,
        "images": len(_images(raw_dir)),
        "rejected": len(_images(rejected_dir)),
    }


def restore_files(raw_dir: Path, files: list[str] | None = None, *,
                  source: str = "rejected", dry_run: bool = False) -> dict:
    """Move a whole side folder (or selected images) back into the raw set.

    No active file is ever overwritten. An absent source file that already
    exists in raw is reported as ``already_restored`` so the operation is safe
    to repeat. Existing review labels for rejected images are changed back to
    ``keep``; other metadata, captions and pixels are untouched.
    """
    if not raw_dir.is_dir():
        raise ValueError(f"没有采集目录 {raw_dir}")
    if source not in SOURCE_DIRS:
        raise ValueError(f"source 必须是 {', '.join(SOURCE_DIRS)}")
    side_dir = raw_dir / SOURCE_DIRS[source]
    requested = None if files is None or len(files) == 0 else list(dict.fromkeys(_valid_name(name) for name in files))
    if requested is None:
        requested = [path.name for path in _images(side_dir)]
    restored: list[str] = []
    skipped: list[dict] = []
    for name in requested:
        source_path = side_dir / name
        target = raw_dir / name
        if not source_path.is_file():
            if target.is_file():
                skipped.append({"file": name, "reason": "already_restored"})
            else:
                skipped.append({"file": name, "reason": "missing"})
        elif target.exists():
            skipped.append({"file": name, "reason": "conflict"})
        else:
            restored.append(name)
    if not dry_run and restored:
        for name in restored:
            (side_dir / name).replace(raw_dir / name)
        if source == "rejected":
            _update_existing_labels(raw_dir, restored, "keep")
    return {
        "ok": True,
        "name": raw_dir.name,
        "source": source,
        "restored": restored,
        "skipped": skipped,
        "dry_run": dry_run,
        "images": len(_images(raw_dir)),
        "remaining": len(_images(side_dir)),
    }
