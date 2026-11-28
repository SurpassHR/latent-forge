"""Geometry stage: make review-approved media bucket-friendly without cropping content.

What it does — all of it optional, none of it upscales, none of it touches a
video (video posts become frames before they ever reach the dataset):

* trim a uniform (white / black / transparent) border,
* cap the long edge at the preset's ``max_bucket_reso`` so a 4K source does not
  force a huge training-time downscale,
* composite transparency onto white so training sees plain RGB.

Derivatives land in ``<raw>/_norm/<same file name>`` and every decision is
recorded in ``<raw>/normalize.json``, so the stage is idempotent, resumable and
auditable; :func:`variant_for` is what ``build`` uses to pick the best available
version of a file (``_hr`` > ``_norm`` > source).
"""

from __future__ import annotations

import json

from pathlib import Path

from PIL import Image, ImageChops

from . import presets as preset_mod

#: derivative directories, in preference order for the build stage
VARIANT_DIRS = {"hr": "_hr", "norm": "_norm"}
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def variant_dir(raw_dir: Path, tag: str) -> Path:
    return raw_dir / VARIANT_DIRS[tag]


def variant_for(raw_dir: Path, name: str) -> tuple[Path, str]:
    """Best available version of ``name``: upscaled > normalized > source."""
    for tag in ("hr", "norm"):
        candidate = variant_dir(raw_dir, tag) / name
        if candidate.is_file():
            return candidate, tag
    return raw_dir / name, "src"


def _trim_box(img: Image.Image, tolerance: int = 12, max_trim_ratio: float = 0.5):
    """Bounding box of the non-background area, or None when there is no border.

    The four corners must agree on a background colour (otherwise the "border"
    is content), and the trimmed area is capped: a trim that would eat more
    than ``max_trim_ratio`` of the image is treated as a mistake, not a border.
    Callers pass a much higher ratio for transparent margins, which are always
    safe to remove.
    """
    rgb = img.convert("RGB")
    w, h = rgb.size
    if w < 8 or h < 8:
        return None
    corners = [rgb.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    base = corners[0]
    if any(max(abs(a - b) for a, b in zip(c, base)) > tolerance for c in corners[1:]):
        return None
    background = Image.new("RGB", rgb.size, base)
    mask = ImageChops.difference(rgb, background).convert("L").point(
        lambda v: 255 if v > tolerance else 0)
    box = mask.getbbox()
    if not box:
        return None  # a flat colour block: nothing meaningful to keep
    if box == (0, 0, w, h):
        return None
    keep = (box[2] - box[0]) * (box[3] - box[1])
    if (w * h - keep) > max_trim_ratio * w * h:
        return None
    margin = max(1, int(0.01 * min(w, h)))
    return (max(0, box[0] - margin), max(0, box[1] - margin),
            min(w, box[2] + margin), min(h, box[3] + margin))


def _flatten(img: Image.Image) -> tuple[Image.Image, bool]:
    """Composite transparency onto white; returns (image, changed)."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        if rgba.getchannel("A").getextrema()[0] < 255:
            canvas = Image.new("RGB", rgba.size, (255, 255, 255))
            canvas.paste(rgba, mask=rgba.getchannel("A"))
            return canvas, True
        return rgba.convert("RGB"), False
    if img.mode not in ("RGB", "L"):
        return img.convert("RGB"), True
    return img, False


def normalize_one(raw_dir: Path, name: str, preset: preset_mod.BasePreset,
                  *, trim: bool = True, cap_long_edge: bool = True,
                  flatten_alpha: bool = True, overwrite: bool = False) -> dict:
    """Normalize a single file; returns the journal entry for it."""
    src = raw_dir / name
    dst = variant_dir(raw_dir, "norm") / name
    entry: dict = {"file": name, "variant": "src", "actions": [], "cached": False}
    if dst.is_file() and not overwrite:
        try:
            with Image.open(dst) as im:
                entry.update({"variant": "norm", "cached": True,
                              "size": [im.width, im.height]})
        except Exception:
            entry.update({"variant": "norm", "cached": True})
        return entry

    with Image.open(src) as im:
        im.load()
        img = im.copy()
        src_size = [im.width, im.height]
        fmt = (im.format or "JPEG").upper()
    try:
        img, flattened = _flatten(img) if flatten_alpha else (img, False)
        if flattened:
            entry["actions"].append("flatten-alpha")
        if trim:
            box = _trim_box(img, max_trim_ratio=0.9 if flattened else 0.5)
            if box:
                img = img.crop(box)
                entry["actions"].append("trim-border")
        cap = preset_mod.long_edge_cap(preset)
        if cap_long_edge and max(img.size) > cap:
            ratio = cap / max(img.size)
            new_size = (max(1, round(img.width * ratio)), max(1, round(img.height * ratio)))
            img = img.resize(new_size, Image.LANCZOS)
            entry["actions"].append(f"cap-long-edge:{cap}")
        entry["src_size"] = src_size
        entry["size"] = [img.width, img.height]
        if not entry["actions"]:
            entry["variant"] = "src"
            return entry
        dst.parent.mkdir(parents=True, exist_ok=True)
        save_kwargs = {}
        if fmt in ("JPEG", "JPG"):
            fmt, save_kwargs = "JPEG", {"quality": 95, "subsampling": 0}
        elif fmt == "WEBP":
            save_kwargs = {"quality": 95}
        img.save(dst, format=fmt, **save_kwargs)
        # a fresh geometry pass makes any existing upscale stale: it was
        # derived from the older pixels and build prefers _hr over _norm, so
        # keeping it would ship content the geometry pass just changed
        stale_hr = variant_dir(raw_dir, "hr") / name
        if stale_hr.is_file():
            stale_hr.unlink()
            entry["dropped_hr"] = True
        stale_src = raw_dir / "_hr_src" / name
        if stale_src.is_file():
            stale_src.unlink()
            entry["dropped_hr_src"] = True
        entry["variant"] = "norm"
        return entry
    except Exception as exc:  # noqa: BLE001 - one bad file must not stop the stage
        entry["error"] = f"{type(exc).__name__}: {exc}"
        return entry


def normalize_dir(raw_dir: Path, preset: preset_mod.BasePreset, *,
                  files: list[str] | None = None, trim: bool = True,
                  cap_long_edge: bool = True, flatten_alpha: bool = True,
                  overwrite: bool = False, progress=None) -> dict:
    """Normalize every (or the listed) image in ``raw_dir``.

    Writes ``<raw>/normalize.json`` and returns the summary. Idempotent: an
    existing derivative is reused unless ``overwrite`` is set.
    """
    journal_path = raw_dir / "normalize.json"
    journal: dict = {}
    if journal_path.exists():
        try:
            journal = json.loads(journal_path.read_text())
        except ValueError:
            journal = {}
    entries: dict[str, dict] = dict(journal.get("files") or {})

    wanted = None if files is None else set(files)
    targets = sorted(
        p.name for p in raw_dir.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES
        and (wanted is None or p.name in wanted)
    )
    summary = {"preset": preset.id, "preset_label": preset.label, "files": entries}
    counts = {"normalized": 0, "unchanged": 0, "cached": 0, "failed": 0}
    for idx, name in enumerate(targets, 1):
        entry = normalize_one(raw_dir, name, preset, trim=trim,
                              cap_long_edge=cap_long_edge,
                              flatten_alpha=flatten_alpha, overwrite=overwrite)
        entries[name] = entry
        if entry.get("error"):
            counts["failed"] += 1
        elif entry.get("cached"):
            counts["cached"] += 1
        elif entry.get("variant") == "norm":
            counts["normalized"] += 1
        else:
            counts["unchanged"] += 1
        if progress:
            progress({"type": "normalize_image", "done": idx, "total": len(targets),
                      "file": name, "actions": entry.get("actions", [])})
    summary.update(counts)
    summary["total"] = len(targets)
    journal_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    if progress:
        progress({"type": "normalize_done", "total": len(targets), **counts})
    return summary


def variant_counts(raw_dir: Path) -> dict:
    """How many images of each variant exist right now (for dataset_info)."""
    out = {"src": 0, "norm": 0, "hr": 0}
    for p in raw_dir.iterdir():
        if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES:
            out[variant_for(raw_dir, p.name)[1]] += 1
    return out
