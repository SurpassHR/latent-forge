"""Build stage: assemble a kohya sd-scripts style dataset (image + same-name .txt)."""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from PIL import Image

from .normalize import variant_counts, variant_for
from . import schemes as scheme_mod


def _sync_stamp() -> str:
    """Local ISO-8601 timestamp for the dataset manifest."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _pixel_size(path: Path) -> tuple[int, int]:
    """Actual pixel size of the file that ends up in the dataset.

    The manifest must describe the *shipped* pixels: normalize/upscale change
    them, and meta.jsonl still holds the original fetch sizes.
    """
    try:
        with Image.open(path) as im:
            return im.width, im.height
    except Exception:  # noqa: BLE001 - a broken file is reported by preflight
        return 0, 0

# booru metadata tags that carry no visual meaning and hurt training
DEFAULT_TAG_BLACKLIST = {
    "highres", "absurdres", "commentary request", "commentary",
    "bad id", "bad twitter id", "md5 mismatch", "verified link", "non-web source",
}


def _clean_tags(tags: list[str], keep_underscores: bool) -> list[str]:
    out = []
    for tag in tags:
        t = tag.replace("_", " ") if not keep_underscores else tag
        t = t.strip()
        if not t or t.lower() in DEFAULT_TAG_BLACKLIST:
            continue
        out.append(t)
    # preserve order, drop repeats
    return list(dict.fromkeys(out))


def compose_txt(trigger: str, caption: str) -> str:
    """The .txt caption line: the trigger first, then the model's description.

    Search tags/keywords are deliberately absent: they are the query used to
    *find* images, not a description of them, and training on them teaches the
    trigger as noise (tag-shaped datasets come from the booru caption mode).
    They stay recorded in items.json as provenance chips.
    """
    parts = []
    if trigger.strip():
        parts.append(trigger.strip())
    if caption.strip():
        parts.append(caption.strip())
    return ", ".join(parts)


def build_dataset(
    raw_dir: Path,
    out_dir: Path,
    trigger: str = "",
    keep_underscores: bool = False,
    captions_file: str = "captions.json",
    scheme: str = "",
    progress=None,
) -> Path:
    """Copy images into out_dir with paired .txt caption files. Returns out_dir."""
    if progress:
        progress({"type": "build_start", "out": str(out_dir)})
    meta = {}
    meta_path = raw_dir / "meta.jsonl"
    if meta_path.exists():
        for line in meta_path.read_text().splitlines():
            try:
                row = json.loads(line)
                meta[row["file"]] = row
            except ValueError:
                continue

    caps_path = raw_dir / captions_file
    captions = json.loads(caps_path.read_text()) if caps_path.exists() else {}
    scheme_id = scheme_mod.normalize(scheme)
    trigger = (trigger or "").strip()
    caption_trigger = scheme_mod.effective_trigger(scheme_id, trigger)

    out_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    used_caption = 0
    items: list[dict] = []
    for image in sorted(raw_dir.iterdir()):
        if image.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"} or not image.is_file():
            continue
        row = meta.get(image.name, {})
        # the fetched tags stay in items.json as provenance chips; the caption
        # itself is trigger + description only (see compose_txt)
        tags = _clean_tags(row.get("tags", []), keep_underscores)
        cap = captions.get(image.name, {}).get("caption", "")
        if cap:
            used_caption += 1
        # every reviewed-in image enters the dataset, captioned or not — the
        # gallery flags uncaptioned ones so they can be re-captioned later.
        # The best available derivative wins: upscaled (_hr) > normalized
        # (_norm) > the reviewed source file.
        source, variant = variant_for(raw_dir, image.name)
        dest = out_dir / f"{n:04d}{source.suffix.lower()}"
        shutil.copy2(source, dest)
        dest.with_suffix(".txt").write_text(compose_txt(caption_trigger, cap) + "\n")
        width, height = _pixel_size(dest)
        items.append({
            "file": dest.name,
            "src": image.name,
            "variant": variant,
            "width": width,
            "height": height,
            "tags": tags,
            "caption": cap.strip(),
            "captioned": bool(cap),
        })
        n += 1

    info = {
        "images": n,
        "trigger": trigger,
        "captioned": used_caption,
        "uncaptioned": n - used_caption,
        "from": str(raw_dir),
        "variants": variant_counts(raw_dir),
        "last_sync": _sync_stamp(),
    }
    if scheme_id:
        info["scheme"] = scheme_id
    (out_dir / "dataset_info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2))
    (out_dir / "items.json").write_text(json.dumps(items, ensure_ascii=False, indent=1))
    print(
        f"[build] {n} image/txt pairs -> {out_dir} "
        f"(captions on {used_caption}, uncaptioned {n - used_caption})"
    )
    if progress:
        progress({"type": "build_done", "images": n, "out": str(out_dir)})
    return out_dir


_IDX_RE = re.compile(r"^(\d{4})\.")


def _next_index(out_dir: Path) -> int:
    return max((int(m.group(1)) for p in out_dir.iterdir()
                if (m := _IDX_RE.match(p.name))), default=-1) + 1


def append_to_dataset(
    raw_dir: Path,
    out_dir: Path,
    files: list[str],
    trigger: str = "",
    keep_underscores: bool = False,
    captions_file: str = "captions.json",
    scheme: str = "",
) -> list[dict]:
    """Append specific raw images to an existing dataset as new numbered items.

    Used when the fetch stage is re-run to top a dataset up: items.json keeps
    all manual edits untouched and only the new files are added, numbered
    after the current max index. Files already present (by src name) are
    skipped. Returns the appended items.
    """
    items_path = out_dir / "items.json"
    if items_path.exists():
        items = json.loads(items_path.read_text())
    else:  # legacy dataset without a manifest: reconstruct from disk
        items = []
        for img in sorted(out_dir.iterdir()):
            if img.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} and img.is_file():
                txt = img.with_suffix(".txt")
                caption = txt.read_text().strip() if txt.exists() else ""
                items.append({"file": img.name, "src": None, "tags": [],
                              "caption": caption, "captioned": bool(caption)})

    info_path = out_dir / "dataset_info.json"
    existing_info = {}
    if info_path.exists():
        try:
            existing_info = json.loads(info_path.read_text())
        except (OSError, ValueError):
            existing_info = {}
    recorded = existing_info if isinstance(existing_info, dict) else {}
    scheme_id = scheme_mod.normalize(
        scheme or str(recorded.get("scheme") or ""))
    trigger = (trigger or "").strip()
    caption_trigger = scheme_mod.effective_trigger(scheme_id, trigger)

    meta: dict[str, dict] = {}
    meta_path = raw_dir / "meta.jsonl"
    if meta_path.exists():
        for line in meta_path.read_text().splitlines():
            try:
                row = json.loads(line)
                meta[row["file"]] = row
            except (ValueError, KeyError):
                continue
    caps_path = raw_dir / captions_file
    captions = json.loads(caps_path.read_text()) if caps_path.exists() else {}

    known_src = {i["src"] for i in items if i.get("src")}
    out_dir.mkdir(parents=True, exist_ok=True)
    n = _next_index(out_dir)
    appended: list[dict] = []
    for fname in sorted(files):
        if fname in known_src:
            continue
        image = raw_dir / fname
        if not image.is_file() or image.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            continue
        row = meta.get(fname, {})
        # provenance chips only: the caption is trigger + description (compose_txt)
        tags = _clean_tags(row.get("tags", []), keep_underscores)
        cap = captions.get(fname, {}).get("caption", "")
        source, variant = variant_for(raw_dir, fname)
        dest = out_dir / f"{n:04d}{source.suffix.lower()}"
        shutil.copy2(source, dest)
        dest.with_suffix(".txt").write_text(compose_txt(caption_trigger, cap) + "\n")
        width, height = _pixel_size(dest)
        item = {"file": dest.name, "src": fname, "variant": variant,
                "width": width, "height": height, "tags": tags,
                "caption": cap.strip(), "captioned": bool(cap)}
        items.append(item)
        appended.append(item)
        n += 1

    if not appended:
        return []
    items_path.write_text(json.dumps(items, ensure_ascii=False, indent=1))
    if info_path.exists():
        info = json.loads(info_path.read_text())
        used = sum(1 for i in items if i.get("captioned"))
        info.update({"images": len(items), "captioned": used,
                     "uncaptioned": len(items) - used,
                     "last_sync": _sync_stamp()})
        if scheme_id:
            info["scheme"] = scheme_id
            info["trigger"] = trigger
        info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2))
    return appended
