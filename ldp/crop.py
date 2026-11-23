"""Review-stage bucket crop: the user picks what gets cut, training keeps it.

Kohya's aspect-ratio bucketing center-crops whatever does not fit a bucket, so
an ill-placed subject silently loses its top / bottom / side at training time.
This module backs the review page's 「✂ 裁剪」 button: the user drags a crop
rectangle (usually at a bucket aspect ratio), the raw file is cropped **in
place**, and from then on every later stage — captioning first of all, since
captions must describe the final pixels — sees exactly what will be trained on.

Contract:

* the pristine original is kept in ``<raw>/_original/<same file name>`` and
  「恢复原图」 copies it back, so a misclick is always recoverable,
* every crop is journaled in ``<raw>/crops.json`` (box, before/after size), so
  the listing can show which items were trimmed and with what,
* derivatives made from the pre-crop pixels (``_norm/`` and ``_hr/``) are
  dropped so the geometry/upscale stages re-derive from the new pixels.

Cropping never upscales and never changes the file name or format.
"""

from __future__ import annotations

import json
import shutil
import time

from pathlib import Path

from PIL import Image

#: where the pre-crop originals live (never listed as media, like _rejected/)
ORIGINAL_DIR = "_original"

#: derivative variants (tags as in ldp.normalize.VARIANT_DIRS) that were made
#: from the old pixels and must be re-derived after a crop
DERIVATIVE_DIRS = {"norm": "_norm", "hr_src": "_hr_src", "hr": "_hr"}

JOURNAL_NAME = "crops.json"
HR_SRC_DIR = "_hr_src"
HR_DIR = "_hr"
CROP_STATE_NAME = "crop_state.json"

MIN_SIDE = 8  # pixels; anything smaller is a misclick, not a crop
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def journal_path(raw_dir: Path) -> Path:
    return raw_dir / JOURNAL_NAME


def read_journal(raw_dir: Path) -> dict:
    path = journal_path(raw_dir)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def write_journal(raw_dir: Path, journal: dict) -> None:
    journal_path(raw_dir).write_text(json.dumps(journal, ensure_ascii=False, indent=1))


def crop_state(raw_dir: Path, name: str) -> dict | None:
    """Journal entry for one file, or None when it was never cropped here."""
    return read_journal(raw_dir).get(name)


def fraction_box(width: int, height: int, x: float, y: float,
                 w: float, h: float) -> tuple[int, int, int, int]:
    """Turn UI fractions (0..1 of the current image) into a pixel crop box.

    Raises ``ValueError`` with a readable message when the box is degenerate,
    outside the image, or would produce a sliver.
    """
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        raise ValueError("裁剪框起点必须在图片范围内")
    if w <= 0 or h <= 0:
        raise ValueError("裁剪框宽高必须大于 0")
    if x + w > 1.000001 or y + h > 1.000001:
        raise ValueError("裁剪框超出图片范围")
    left = int(round(x * width))
    top = int(round(y * height))
    right = int(round(min(1.0, x + w) * width))
    bottom = int(round(min(1.0, y + h) * height))
    if right - left < MIN_SIDE or bottom - top < MIN_SIDE:
        raise ValueError(f"裁剪框太小（短边至少 {MIN_SIDE} 像素）")
    return left, top, right, bottom


def crop_fractions(raw_dir: Path, name: str, x: float, y: float,
                   w: float, h: float) -> dict:
    """Crop one file from UI fractions (0..1 of the current image).

    The image is opened once for its size; :func:`fraction_box` validates the
    requested box against it and :func:`crop_image` does the work.
    """
    src = raw_dir / name
    with Image.open(src) as im:
        width, height = im.width, im.height
    box = fraction_box(width, height, x, y, w, h)
    return crop_image(raw_dir, name, box)


def _save(img: Image.Image, dst: Path, fmt: str) -> None:
    """Save back in the source format; jpeg/webp get sane quality defaults."""
    save_kwargs: dict = {}
    out_fmt = fmt
    if fmt in ("JPEG", "JPG"):
        out_fmt, save_kwargs = "JPEG", {"quality": 95, "subsampling": 0}
    elif fmt == "WEBP":
        save_kwargs = {"quality": 95}
    img.save(dst, format=out_fmt, **save_kwargs)


def _drop_derivatives(raw_dir: Path, name: str) -> list[str]:
    """Remove _norm/_hr copies derived from the old pixels; returns the tags."""
    dropped = []
    for tag, sub in DERIVATIVE_DIRS.items():
        candidate = raw_dir / sub / name
        if candidate.is_file():
            candidate.unlink()
            dropped.append(tag)
    return dropped


def crop_image(raw_dir: Path, name: str, box: tuple[int, int, int, int]) -> dict:
    """Crop one raw image in place; returns the journal entry for it.

    ``box`` is ``(left, top, right, bottom)`` in pixels of the current file.
    The first crop also stashes the pristine original in ``_original/``.
    """
    src = raw_dir / name
    if not src.is_file():
        raise FileNotFoundError(name)
    journal = read_journal(raw_dir)
    backup = raw_dir / ORIGINAL_DIR / name
    if not backup.is_file():
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(src.read_bytes())
        if not journal.get(name, {}).get("orig_size"):
            with Image.open(backup) as im:
                orig_size = [im.width, im.height]
        else:
            orig_size = journal[name]["orig_size"]
    else:
        orig_size = journal.get(name, {}).get("orig_size")
        if not orig_size:
            with Image.open(backup) as im:
                orig_size = [im.width, im.height]

    with Image.open(src) as im:
        im.load()
        from_size = [im.width, im.height]
        fmt = (im.format or "JPEG").upper()
        img = im.crop(box)

    _save(img, src, fmt)
    dropped = _drop_derivatives(raw_dir, name)
    entry = {
        "file": name,
        "box": list(box),
        "from_size": from_size,
        "size": [img.width, img.height],
        "orig_size": orig_size,
        "dropped_variants": dropped,
        "ts": time.time(),
    }
    journal[name] = entry
    write_journal(raw_dir, journal)
    return entry


def restore_image(raw_dir: Path, name: str) -> dict:
    """Copy the pristine original back over a cropped file.

    Raises ``ValueError`` when the file has no crop record (nothing to undo).
    """
    src = raw_dir / name
    backup = raw_dir / ORIGINAL_DIR / name
    journal = read_journal(raw_dir)
    if not backup.is_file() or name not in journal:
        raise ValueError("该图没有裁剪记录，无需恢复")
    src.write_bytes(backup.read_bytes())
    entry = journal.pop(name)
    write_journal(raw_dir, journal)
    dropped = _drop_derivatives(raw_dir, name)
    with Image.open(src) as im:
        size = [im.width, im.height]
    return {"file": name, "restored": True, "size": size,
            "orig_size": entry.get("orig_size") or size,
            "dropped_variants": dropped}


# ---------------------------------------------------------------- upscale crop

def _crop_state_path(raw_dir: Path) -> Path:
    return raw_dir / CROP_STATE_NAME


def read_crop_state(raw_dir: Path) -> dict:
    try:
        data = json.loads(_crop_state_path(raw_dir).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_crop_state(raw_dir: Path, state: dict) -> None:
    path = _crop_state_path(raw_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1))


def reset_crop_done(raw_dir: Path) -> None:
    state = read_crop_state(raw_dir)
    if not state:
        return
    state["done"] = False
    write_crop_state(raw_dir, state)


def ensure_crop_layout(raw_dir: Path) -> dict:
    """Migrate the old ``_hr`` final variant into the new ``_hr_src`` layout.

    Non-destructive: existing ``_hr`` pixels are copied to ``_hr_src`` so the
    Crop page can re-crop them, while ``_hr`` stays valid as the legacy final
    output.  A dataset that already had ``_hr`` is treated as crop-done until
    the user explicitly recrops it.
    """
    raw_dir = Path(raw_dir)
    hr = raw_dir / HR_DIR
    src = raw_dir / HR_SRC_DIR
    state_path = _crop_state_path(raw_dir)
    existed = state_path.exists()
    state = read_crop_state(raw_dir)
    state.setdefault("files", {})
    fresh_upscale = src.is_dir()
    if hr.is_dir() and not existed and not fresh_upscale:
        src.mkdir(parents=True, exist_ok=True)
        for item in hr.iterdir():
            if not item.is_file() or item.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            target = src / item.name
            if not target.is_file():
                shutil.copy2(item, target)
            if item.name not in state["files"]:
                try:
                    with Image.open(item) as im:
                        size = [im.width, im.height]
                except Exception:  # noqa: BLE001
                    size = [0, 0]
                state["files"][item.name] = {
                    "source_variant": "legacy_hr",
                    "source_size": size,
                    "size": size,
                    "cropped": False,
                    "skipped": False,
                    "migrated": True,
                    "ts": time.time(),
                }
        state["done"] = True
        state["migrated"] = True
        legacy_manifest = hr / "manifest.json"
        migrated: dict = {"migrated": True}
        if legacy_manifest.is_file():
            try:
                migrated = {**json.loads(legacy_manifest.read_text()), "migrated": True}
            except ValueError:
                pass
        (src / "manifest.json").write_text(json.dumps(migrated, ensure_ascii=False, indent=1))
    elif hr.is_dir() and not existed and fresh_upscale:
        # A fresh upscale writes _hr as a convenience copy, but the human crop
        # pass is still pending. Do not mistake it for a legacy final image.
        state["done"] = False
        for item in hr.iterdir():
            if not item.is_file() or item.suffix.lower() not in IMAGE_SUFFIXES:
                continue
            state["files"].setdefault(item.name, {
                "source_variant": "hr_src", "cropped": False,
                "skipped": False, "ts": time.time(),
            })
    state.setdefault("done", False)
    if not existed:
        write_crop_state(raw_dir, state)
    return state


def crop_source(raw_dir: Path, name: str) -> tuple[Path, str]:
    """Pixels the Crop stage edits: upscaled source, then normalized, then raw."""
    for tag, sub in (("hr_src", HR_SRC_DIR), ("norm", "_norm")):
        candidate = raw_dir / sub / name
        if candidate.is_file():
            return candidate, tag
    return raw_dir / name, "src"


def crop_upscaled_fractions(raw_dir: Path, name: str, x: float, y: float,
                            w: float, h: float) -> dict:
    """Crop the upscaled source into the final ``_hr`` variant; raw is untouched."""
    raw_dir = Path(raw_dir)
    source, variant = crop_source(raw_dir, name)
    if not source.is_file():
        raise FileNotFoundError(name)
    with Image.open(source) as im:
        width, height = im.width, im.height
    box = fraction_box(width, height, x, y, w, h)
    with Image.open(source) as im:
        im.load()
        fmt = (im.format or "PNG").upper()
        img = im.crop(box)
    final = raw_dir / HR_DIR / name
    final.parent.mkdir(parents=True, exist_ok=True)
    _save(img, final, fmt)
    state = ensure_crop_layout(raw_dir)
    entry = {
        "source_variant": variant,
        "source_size": [width, height],
        "box": list(box),
        "size": [img.width, img.height],
        "cropped": True,
        "skipped": False,
        "ts": time.time(),
    }
    state.setdefault("files", {})[name] = entry
    state["done"] = False
    write_crop_state(raw_dir, state)
    return {"file": name, **entry}


def skip_upscaled_crop(raw_dir: Path, name: str) -> dict:
    raw_dir = Path(raw_dir)
    source, variant = crop_source(raw_dir, name)
    if not source.is_file():
        raise FileNotFoundError(name)
    final = raw_dir / HR_DIR / name
    final.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, final)
    with Image.open(final) as im:
        size = [im.width, im.height]
    state = ensure_crop_layout(raw_dir)
    state.setdefault("files", {})[name] = {
        "source_variant": variant, "source_size": size, "size": size,
        "cropped": False, "skipped": True, "ts": time.time(),
    }
    state["done"] = False
    write_crop_state(raw_dir, state)
    return {"file": name, "skipped": True, "size": size}


def restore_upscaled_crop(raw_dir: Path, name: str) -> dict:
    raw_dir = Path(raw_dir)
    source, variant = crop_source(raw_dir, name)
    if not source.is_file():
        raise FileNotFoundError(name)
    final = raw_dir / HR_DIR / name
    final.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, final)
    with Image.open(final) as im:
        size = [im.width, im.height]
    state = ensure_crop_layout(raw_dir)
    state.setdefault("files", {})[name] = {
        "source_variant": variant, "source_size": size, "size": size,
        "cropped": False, "skipped": True, "ts": time.time(),
    }
    state["done"] = False
    write_crop_state(raw_dir, state)
    return {"file": name, "restored": True, "size": size}


def mark_upscaled_crop_done(raw_dir: Path) -> dict:
    raw_dir = Path(raw_dir)
    state = ensure_crop_layout(raw_dir)
    for name in sorted(p.name for p in raw_dir.iterdir()
                       if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES):
        if (raw_dir / HR_DIR / name).is_file():
            continue
        skip_upscaled_crop(raw_dir, name)
        state = read_crop_state(raw_dir)
    state["done"] = True
    state["updated"] = time.time()
    write_crop_state(raw_dir, state)
    return state


def crop_status(raw_dir: Path) -> dict:
    raw_dir = Path(raw_dir)
    state = ensure_crop_layout(raw_dir)
    names = sorted(p.name for p in raw_dir.iterdir()
                   if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES)
    files = state.get("files") or {}
    items = []
    for name in names:
        source, variant = crop_source(raw_dir, name)
        with Image.open(source) as im:
            source_size = [im.width, im.height]
        entry = files.get(name) or {}
        final = raw_dir / HR_DIR / name
        items.append({
            "file": name,
            "source_variant": variant,
            "source_size": source_size,
            "width": entry.get("size", source_size)[0] if entry.get("size") else source_size[0],
            "height": entry.get("size", source_size)[1] if entry.get("size") else source_size[1],
            "cropped": bool(entry.get("cropped")),
            "skipped": bool(entry.get("skipped")),
            "has_final": final.is_file(),
            "cropV": int(final.stat().st_mtime) if final.is_file() else 0,
        })
    return {"done": bool(state.get("done")), "total": len(items),
            "cropped": sum(1 for i in items if i["cropped"]),
            "skipped": sum(1 for i in items if i["skipped"]),
            "items": items}
