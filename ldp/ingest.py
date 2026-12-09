"""Import local folders into a raw collection.

Two entrances:

* :func:`import_dir` — a folder of images (official anime key visuals, frames
  the user cut by hand). Same contract as :mod:`ldp.fetch` — copy into
  ``data/raw/<name>/``, append one ``meta.jsonl`` row per kept file, dedupe by
  md5 and dhash, name collisions resolved — so every later stage is
  source-agnostic.
* :func:`import_dataset` — somebody else's finished kohya pair set
  (``01.jpg`` + ``01.txt``): the captions come in with the images, land in
  ``captions.json``, and the raw collection is assembled right away. The
  result is an ordinary dataset, so crop / upscale / caption / pack all work.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil

from pathlib import Path

from PIL import Image

from .build import build_dataset
from .filters import DHASH_THRESHOLD, Deduper, dhash, hamming

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def _collect(source: Path, recursive: bool) -> list[Path]:
    if source.is_file():
        return [source]
    if not source.is_dir():
        raise ValueError(f"没有目录 {source}")
    walk = source.rglob("*") if recursive else source.iterdir()
    return sorted(p for p in walk
                  if p.is_file() and p.suffix.lower() in IMAGE_EXTS
                  and not p.name.startswith("."))


def _safe_stem(name: str) -> str:
    return re.sub(r"[^\w\-]+", "_", name).strip("_") or "image"


def _copy_caption(caption: Path, destination: Path, skipped: dict) -> int:
    """Copy ``caption`` bytes to ``destination`` unless it already exists."""
    if destination.exists():
        return 0
    try:
        shutil.copyfile(caption, destination)
        return 1
    except OSError:
        skipped["txt_unreadable"] = skipped.get("txt_unreadable", 0) + 1
        return 0


def import_dir(source: Path, raw_dir: Path, *, recursive: bool = True,
               min_short: int = 0, dedupe: int = 4, origin: str = "",
               include_txt: bool = False) -> dict:
    """Copy images in, one meta row each; returns counts and the kept names."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    deduper = Deduper(threshold=dedupe)
    existing_rows = _existing(raw_dir)
    for row in existing_rows:
        deduper.register(row.get("md5", ""), row.get("dhash", ""))
    # Exact re-imports may add a caption that the first import did not ask for.
    # Only trust an existing row when its basename matches the source image.
    existing_by_md5: dict[str, str] = {}
    for row in existing_rows:
        md5, saved = str(row.get("md5") or ""), Path(str(row.get("file") or "")).name
        if md5 and saved:
            existing_by_md5.setdefault(md5, saved)

    kept, skipped = [], {}
    copied_txt = 0
    for path in _collect(Path(source).expanduser(), recursive):
        try:
            blob = path.read_bytes()
        except OSError:
            skipped["unreadable"] = skipped.get("unreadable", 0) + 1
            continue
        if len(blob) < 1024:
            skipped["too_small"] = skipped.get("too_small", 0) + 1
            continue
        digest = hashlib.md5(blob).hexdigest()
        try:
            with Image.open(path) as im:
                width, height = im.size
                hash_hex = dhash(im)
        except Exception:  # noqa: BLE001
            skipped["unreadable"] = skipped.get("unreadable", 0) + 1
            continue
        if min_short and min(width, height) < min_short:
            skipped["too_small"] = skipped.get("too_small", 0) + 1
            continue
        duplicate = deduper.is_duplicate(digest, hash_hex)
        if duplicate:
            skipped[duplicate] = skipped.get(duplicate, 0) + 1
            saved = existing_by_md5.get(digest, "")
            saved_path = raw_dir / saved if saved else None
            caption = path.with_suffix(".txt")
            if (include_txt and duplicate == "md5 duplicate" and saved_path
                    and saved_path.is_file()
                    and Path(saved).stem == _safe_stem(path.stem)
                    and caption.is_file()):
                copied_txt += _copy_caption(
                    caption, saved_path.with_suffix(".txt"), skipped)
            continue

        # A same-stem caption is part of the accepted pair. When it is being
        # imported, pick a free *pair* name: an existing ``a.txt`` must not be
        # overwritten, and the new image must not silently adopt that caption.
        caption = path.with_suffix(".txt") if include_txt else None
        if caption is not None and not caption.is_file():
            caption = None
        stem, suffix = _safe_stem(path.stem), path.suffix.lower()
        target = raw_dir / f"{stem}{suffix}"
        n = 1
        while target.exists() or (caption is not None
                                  and target.with_suffix(".txt").exists()):
            target = raw_dir / f"{stem}_{n}{suffix}"
            n += 1
        shutil.copyfile(path, target)
        if caption is not None:
            copied_txt += _copy_caption(caption, target.with_suffix(".txt"), skipped)
        with (raw_dir / "meta.jsonl").open("a") as meta:
            meta.write(json.dumps({
                "post_id": f"import:{digest}", "file": target.name, "url": "",
                "tags": [], "rating": "", "md5": digest, "dhash": hash_hex,
                "width": width, "height": height, "source": "import",
                "media": "image",
                "origin": f"{origin.rstrip('/')}/{path.name}" if origin else str(path),
            }) + "\n")
        kept.append(target.name)

    return {"imported": len(kept), "files": kept, "skipped": skipped,
            "txt_files": copied_txt}


# what may sit between a trigger word and its description: ASCII/Chinese
# comma, semicolon, colon, spaces. The exporter rebuilds the line with the
# canonical ", " (compose_txt), so a caption written "miku，sunset" or
# "miku,sunset" still ships as "miku, sunset".
TRIGGER_SEPARATORS = ",，;；:： \t"


def strip_trigger(text: str, trigger: str) -> tuple[str, bool]:
    """Split a leading trigger word (with its separator) off a caption line.

    ``"anime2real_v2, a girl"`` with trigger ``anime2real_v2`` becomes
    ``("a girl", True)``; a line that does not start with the trigger — or
    only looks like it (``anime2real_v2x``) — is returned untouched.
    """
    caption = (text or "").strip()
    trigger = (trigger or "").strip()
    if not trigger or not caption.lower().startswith(trigger.lower()):
        return caption, False
    rest = caption[len(trigger):]
    if rest and rest[0] not in TRIGGER_SEPARATORS:
        return caption, False
    return rest.lstrip(TRIGGER_SEPARATORS).strip(), True


def _read_caption(image: Path) -> str:
    """The same-stem ``.txt`` next to an image, or "" when there is none."""
    txt = image.with_suffix(".txt")
    if not txt.is_file():
        return ""
    try:
        return txt.read_text(errors="replace")
    except OSError:
        return ""


def _load_captions(raw_dir: Path) -> dict:
    path = raw_dir / "captions.json"
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def import_dataset(
    source: Path,
    raw_dir: Path,
    out_dir: Path,
    *,
    trigger: str = "",
    min_short: int = 0,
    dedupe: int = DHASH_THRESHOLD,
    origin: str = "",
    append: bool = False,
    progress=None,
) -> dict:
    """Import a kohya pair folder (image + same-name ``.txt``) as a dataset.

    Copies the pairs into a raw collection — captions become ``captions.json``
    entries, the images get ``meta.jsonl`` rows, exactly like a fetch — and
    then assembles ``out_dir`` with :func:`ldp.build.build_dataset`. The source
    folder is only read. A ``trigger`` that already leads a caption line is
    moved out of the description (rebuilding puts it back), so captions never
    end up with the trigger twice.

    Exact duplicates (md5) are skipped; perceptual near-duplicates are kept
    and only reported — a hand-picked set must not silently shrink. Refuses to
    touch a collection or dataset that already exists unless ``append=True``
    (the dataset start page's import), in which case new files are merged in
    and the assembled dataset is rebuilt from the full raw collection.

    ``origin`` labels where the pixels came from when the source is a staging
    copy (a browser upload, an unpacked archive): ``meta.jsonl`` records
    ``<origin>/<file>`` instead of the throwaway staging path.
    """
    source = Path(source).expanduser()
    if not source.is_dir():
        raise ValueError(f"没有目录 {source}")
    raw_dir, out_dir = Path(raw_dir), Path(out_dir)
    if not append and raw_dir.is_dir() and any(raw_dir.iterdir()):
        raise ValueError(f"data/raw/{raw_dir.name} 已存在，不覆盖已有采集")
    if not append and out_dir.is_dir() and any(out_dir.iterdir()):
        raise ValueError(f"data/dataset/{out_dir.name} 已存在，不覆盖已有数据集")

    raw_dir.mkdir(parents=True, exist_ok=True)
    deduper = Deduper(threshold=dedupe)
    for row in _existing(raw_dir):
        deduper.register(row.get("md5", ""), row.get("dhash", ""))

    captions = _load_captions(raw_dir)
    kept: list[str] = []
    rows: list[dict] = []
    skipped: dict[str, int] = {}
    near: list[dict] = []
    captioned = 0

    for path in _collect(source, recursive=False):
        try:
            blob = path.read_bytes()
        except OSError:
            skipped["unreadable"] = skipped.get("unreadable", 0) + 1
            continue
        if len(blob) < 1024:
            skipped["too_small"] = skipped.get("too_small", 0) + 1
            continue
        try:
            with Image.open(path) as im:
                width, height = im.size
                hash_hex = dhash(im)
        except Exception:  # noqa: BLE001
            skipped["unreadable"] = skipped.get("unreadable", 0) + 1
            continue
        if min_short and min(width, height) < min_short:
            skipped["too_small"] = skipped.get("too_small", 0) + 1
            continue
        digest = hashlib.md5(blob).hexdigest()
        if deduper.md5_seen(digest):
            skipped["md5_duplicate"] = skipped.get("md5_duplicate", 0) + 1
            continue
        if hash_hex and any(hamming(seen, hash_hex) <= dedupe
                            for seen in deduper.hashes):
            near.append({"file": path.name, "reason": "perceptual duplicate"})
        deduper.register(digest, hash_hex)

        target = raw_dir / f"{_safe_stem(path.stem)}{path.suffix.lower()}"
        n = 1
        while target.exists():
            target = raw_dir / f"{_safe_stem(path.stem)}_{n}{path.suffix.lower()}"
            n += 1
        shutil.copyfile(path, target)

        caption, _ = strip_trigger(_read_caption(path), trigger)
        if caption:
            captions[target.name] = {"caption": caption, "mode": "import",
                                     "imported": True}
            captioned += 1
        rows.append({
            "post_id": f"import:{digest}", "file": target.name, "url": "",
            "tags": [], "rating": "", "md5": digest, "dhash": hash_hex,
            "width": width, "height": height, "source": "import",
            "media": "image",
            "origin": f"{origin.rstrip('/')}/{path.name}" if origin else str(path),
        })
        kept.append(target.name)

    with (raw_dir / "meta.jsonl").open("a") as meta:
        for row in rows:
            meta.write(json.dumps(row) + "\n")
    if captions:
        (raw_dir / "captions.json").write_text(
            json.dumps(captions, ensure_ascii=False, indent=1))
    if kept:
        build_dataset(raw_dir, out_dir, trigger=trigger, progress=progress)
    return {
        "imported": len(kept),
        "captioned": captioned,
        "uncaptioned": len(kept) - captioned,
        "files": kept,
        "skipped": skipped,
        "near_duplicates": near,
        "dataset": str(out_dir),
        "trigger": trigger,
    }


def _existing(raw_dir: Path) -> list[dict]:
    path = raw_dir / "meta.jsonl"
    rows = []
    if path.exists():
        with path.open() as fh:
            for line in fh:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    return rows
