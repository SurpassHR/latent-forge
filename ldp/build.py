"""Build stage: assemble a kohya sd-scripts style dataset (image + same-name .txt)."""

from __future__ import annotations

import json
import shutil

from pathlib import Path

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


def build_dataset(
    raw_dir: Path,
    out_dir: Path,
    trigger: str = "",
    with_tags: bool = True,
    keep_underscores: bool = False,
    captions_file: str = "captions.json",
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

    out_dir.mkdir(parents=True, exist_ok=True)
    n = 0
    used_caption = 0
    items: list[dict] = []
    for image in sorted(raw_dir.iterdir()):
        if image.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"} or not image.is_file():
            continue
        row = meta.get(image.name, {})
        tags = _clean_tags(row.get("tags", []), keep_underscores) if with_tags else []
        cap = captions.get(image.name, {}).get("caption", "")
        parts: list[str] = []
        if trigger:
            parts.append(trigger)
        parts.extend(tags)
        if cap:
            parts.append(cap.strip())
            used_caption += 1
        # every reviewed-in image enters the dataset, captioned or not — the
        # gallery flags uncaptioned ones so they can be re-captioned later
        dest = out_dir / f"{n:04d}{image.suffix.lower()}"
        shutil.copy2(image, dest)
        dest.with_suffix(".txt").write_text(", ".join(parts) + "\n")
        items.append({
            "file": dest.name,
            "src": image.name,
            "tags": tags,
            "caption": cap.strip(),
            "captioned": bool(cap),
        })
        n += 1

    info = {
        "images": n,
        "trigger": trigger,
        "with_source_tags": with_tags,
        "captioned": used_caption,
        "uncaptioned": n - used_caption,
        "from": str(raw_dir),
    }
    (out_dir / "dataset_info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2))
    (out_dir / "items.json").write_text(json.dumps(items, ensure_ascii=False, indent=1))
    print(
        f"[build] {n} image/txt pairs -> {out_dir} "
        f"(captions on {used_caption}, uncaptioned {n - used_caption})"
    )
    if progress:
        progress({"type": "build_done", "images": n, "out": str(out_dir)})
    return out_dir
