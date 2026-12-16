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

from dataclasses import dataclass
from fractions import Fraction
import json
import math
import shutil
import time

from pathlib import Path

from PIL import Image

from .media import IMAGE_SUFFIXES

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

ASPECT_TIE_EPSILON = 1e-12


@dataclass(frozen=True)
class CropAspect:
    """One crop ratio in the shared table; width/height are exact integers."""

    id: str
    label: str
    name: str
    width: int
    height: int
    group: str

    @property
    def ratio(self) -> Fraction:
        return Fraction(self.width, self.height)

    @property
    def ratio_float(self) -> float:
        return self.width / self.height


# Keep in sync with frontend/src/lib/crop.ts. Order is table order and also
# supplies the readable list in validation errors.
ASPECT_PRESETS: tuple[CropAspect, ...] = (
    CropAspect("8:1", "8:1 宽横幅", "宽横幅", 8, 1, "横幅"),
    CropAspect("4:1", "4:1 全景", "全景", 4, 1, "横幅"),
    CropAspect("21:9", "21:9 电影宽屏", "电影宽屏", 21, 9, "横幅"),
    CropAspect("2:1", "2:1 宽幅", "宽幅", 2, 1, "横幅"),
    CropAspect("16:9", "16:9 宽屏", "宽屏", 16, 9, "横幅"),
    CropAspect("3:2", "3:2 照片", "照片", 3, 2, "横幅"),
    CropAspect("4:3", "4:3 电视", "电视", 4, 3, "横幅"),
    CropAspect("5:4", "5:4 印刷", "印刷", 5, 4, "横幅"),
    CropAspect("1:1", "1:1 头像", "头像", 1, 1, "横幅"),
    CropAspect("1:8", "1:8 摩天大楼", "摩天大楼", 1, 8, "竖幅"),
    CropAspect("1:4", "1:4 高横幅", "高横幅", 1, 4, "竖幅"),
    CropAspect("1:2", "1:2 竖幅", "竖幅", 1, 2, "竖幅"),
    CropAspect("9:16", "9:16 故事", "故事", 9, 16, "竖幅"),
    CropAspect("2:3", "2:3 海报", "海报", 2, 3, "竖幅"),
    CropAspect("3:4", "3:4 纵向", "纵向", 3, 4, "竖幅"),
    CropAspect("4:5", "4:5 社交", "社交", 4, 5, "竖幅"),
)

ASPECT_BY_ID = {entry.id: entry for entry in ASPECT_PRESETS}


def aspect_preset(value: str) -> CropAspect:
    """Look up one canonical ratio id such as 16:9 or 21:9."""
    key = value.strip() if isinstance(value, str) else ""
    found = ASPECT_BY_ID.get(key)
    if found is not None:
        return found
    valid = "、".join(entry.id for entry in ASPECT_PRESETS)
    raise ValueError(
        f"未知裁剪比例 {value!r}；可用：auto、{valid}"
    )


def nearest_aspect(width: int, height: int) -> CropAspect:
    """Pick the closest table ratio by |ln((width/height) / target_ratio)|.

    Equal log-distance ties prefer the wider ratio, matching the frontend.
    """
    if width <= 0 or height <= 0:
        raise ValueError("图片宽高必须大于 0")
    source_ratio = float(width) / float(height)
    best: CropAspect | None = None
    best_distance = math.inf
    for entry in ASPECT_PRESETS:
        distance = abs(math.log(source_ratio / entry.ratio_float))
        tied = abs(distance - best_distance) <= ASPECT_TIE_EPSILON
        if (best is None or distance < best_distance - ASPECT_TIE_EPSILON
                or (tied and entry.ratio > best.ratio)):
            best = entry
            best_distance = distance
    assert best is not None
    return best


def _resolve_aspect(width: int, height: int, aspect: str | CropAspect) -> CropAspect:
    if isinstance(aspect, CropAspect):
        return aspect
    key = aspect.strip() if isinstance(aspect, str) else ""
    if key == "auto":
        return nearest_aspect(width, height)
    return aspect_preset(key)


def max_centered_aspect_fractions(
    width: int, height: int, aspect: str | CropAspect,
) -> tuple[float, float, float, float]:
    """Largest centered crop for an aspect, as (x, y, w, h) fractions."""
    if width <= 0 or height <= 0:
        raise ValueError("图片宽高必须大于 0")
    preset = _resolve_aspect(width, height, aspect)
    target = preset.ratio
    source = Fraction(width, height)
    if source >= target:
        w = float(target / source)
        h = 1.0
    else:
        w = 1.0
        h = float(source / target)
    x = (1.0 - w) / 2.0
    y = (1.0 - h) / 2.0
    return x, y, w, h


def max_centered_aspect_box(
    width: int, height: int, aspect: str | CropAspect,
) -> tuple[int, int, int, int]:
    """Largest centered crop as pixel (left, top, right, bottom)."""
    preset = _resolve_aspect(width, height, aspect)
    x, y, w, h = max_centered_aspect_fractions(width, height, preset)
    try:
        return fraction_box(width, height, x, y, w, h)
    except ValueError as exc:
        if "太小" in str(exc):
            raise ValueError(
                f"按 {preset.id} 裁剪后尺寸过小（短边至少 {MIN_SIDE} 像素）"
            ) from exc
        raise


def aspect_crop_plan(raw_dir: Path, name: str, aspect: str) -> dict:
    """Calculate (and validate) one aspect crop without touching disk."""
    key = aspect.strip() if isinstance(aspect, str) else ""
    if key != "auto" and key not in ASPECT_BY_ID:
        # Reuse the readable canonical-list error from aspect_preset.
        aspect_preset(key)
    src = Path(raw_dir) / name
    if not src.is_file():
        raise ValueError(f"图片不存在：{name}")
    with Image.open(src) as im:
        width, height = im.size
    preset = nearest_aspect(width, height) if key == "auto" else aspect_preset(key)
    x, y, w, h = max_centered_aspect_fractions(width, height, preset)
    box = max_centered_aspect_box(width, height, preset)
    return {
        "file": name,
        "from_size": [width, height],
        "size": [box[2] - box[0], box[3] - box[1]],
        "box": list(box),
        "fractions": [x, y, w, h],
        "aspect": "auto" if key == "auto" else preset.id,
        "matched_aspect": preset.id,
        "ratio": preset.ratio_float,
    }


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
                   w: float, h: float, *, meta: dict | None = None) -> dict:
    """Crop one file from UI fractions (0..1 of the current image).

    The image is opened once for its size; :func:`fraction_box` validates the
    requested box against it and :func:`crop_image` does the work.
    """
    src = raw_dir / name
    with Image.open(src) as im:
        width, height = im.width, im.height
    box = fraction_box(width, height, x, y, w, h)
    return crop_image(raw_dir, name, box, meta=meta)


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


def crop_image(raw_dir: Path, name: str, box: tuple[int, int, int, int],
               *, meta: dict | None = None) -> dict:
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
        **(meta or {}),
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


def crop_aspect(raw_dir: Path, name: str, aspect: str,
                *, plan: dict | None = None) -> dict:
    """Crop one raw image to a named table ratio (or auto-match it)."""
    raw_dir = Path(raw_dir)
    planned = plan if plan is not None else aspect_crop_plan(raw_dir, name, aspect)
    meta = {
        "aspect": planned["aspect"],
        "matched_aspect": planned["matched_aspect"],
        "ratio": planned["ratio"],
    }
    box = tuple(int(v) for v in planned["box"])
    return crop_image(raw_dir, name, box, meta=meta)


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
