"""Fetch stage: search a source, download, validate, dedupe, and record metadata."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import threading
import time

from pathlib import Path

from PIL import Image

from .filters import Deduper, dhash
from .sources import get_source
from .sources.base import ALLOWED_EXTS

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

# serializes meta.jsonl appends across parallel source threads
_META_LOCK = threading.Lock()


def _save_image(img_bytes: bytes) -> Image.Image | None:
    try:
        return Image.open(io.BytesIO(img_bytes))
    except Exception:
        return None


def count_images(out_dir: Path) -> int:
    if not out_dir.exists():
        return 0
    return sum(1 for p in out_dir.iterdir() if p.suffix.lower() in IMAGE_EXTS and p.is_file())


def _tags_for_source(source_name: str, tags: list[str]) -> list[str]:
    """Booru-only meta tags make no sense as web-search keywords."""
    if source_name == "bing":
        return [t.replace("_", " ") for t in tags if not t.startswith("rating:")]
    return tags


def fetch(
    source_name: str,
    tags: list[str],
    limit: int,
    out_dir: Path,
    ratings: str = "",
    min_size: int = 512,
    full_res: bool = False,
    api_key: str = "",
    user_id: str = "",
    progress=None,
    deduper: Deduper | None = None,
) -> Path:
    """Download up to `limit` unique valid images into out_dir. Returns out_dir.

    Writes meta.jsonl (one JSON object per successfully saved image).
    Resume-safe: posts already recorded in meta.jsonl are skipped.
    `progress` optionally receives structured event dicts for UIs.
    `deduper` may be shared across calls (fetch_multi) for cross-source dedupe.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_path = out_dir / "meta.jsonl"

    done_ids: set[str] = set()
    if meta_path.exists():
        with meta_path.open() as fh:
            for line in fh:
                try:
                    done_ids.add(json.loads(line)["post_id"])
                except (ValueError, KeyError):
                    continue

    ratings_filter = {r.strip().lower() for r in ratings.split(",") if r.strip()}

    source = get_source(source_name, api_key=api_key, user_id=user_id,
                        prefer_sample=not full_res)
    tags = _tags_for_source(source_name, tags)
    print(f"[fetch] searching {source_name} for tags={tags} (limit {limit}) ...")
    if progress:
        progress({"type": "fetch_start", "source": source_name, "tags": tags, "limit": limit})
    posts = source.search(tags, limit)
    print(f"[fetch] {len(posts)} candidate posts")

    if deduper is None:
        deduper = Deduper()
    kept = skipped = 0
    session = source.http.session

    with meta_path.open("a") as meta_fh:
        for post in posts:
            if kept >= limit:
                break
            post_key = f"{post.source}:{post.id}"
            if post_key in done_ids:
                continue
            if post.ext not in ALLOWED_EXTS:
                skipped += 1
                continue
            if ratings_filter and post.rating and post.rating not in ratings_filter:
                skipped += 1
                continue
            if deduper.md5_seen(post.md5):
                # md5-only pre-check before spending bandwidth
                skipped += 1
                continue

            url = post.url
            try:
                headers = {"Referer": "https://www.bing.com/"} if post.source == "bing" else {}
                resp = session.get(url, timeout=60, headers=headers)
                resp.raise_for_status()
                img_bytes = resp.content
                if len(img_bytes) < 10_000:
                    raise ValueError("suspiciously small response")
            except Exception as exc:
                print(f"  [skip] {post_key}: download failed ({exc})", file=sys.stderr)
                skipped += 1
                time.sleep(0.3)
                continue

            img = _save_image(img_bytes)
            if img is None or img.width < min_size or img.height < min_size:
                print(f"  [skip] {post_key}: invalid or below {min_size}px", file=sys.stderr)
                skipped += 1
                time.sleep(0.3)
                continue

            digest = hashlib.md5(img_bytes).hexdigest()
            hash_hex = dhash(img)
            dup = deduper.is_duplicate(digest, hash_hex)
            if dup:
                print(f"  [skip] {post_key}: {dup}", file=sys.stderr)
                skipped += 1
                continue

            name = f"{post.source}_{post.id}.{post.ext}"
            (out_dir / name).write_bytes(img_bytes)
            with _META_LOCK:
                meta_fh.write(
                    json.dumps(
                        {
                            "post_id": post_key,
                            "file": name,
                            "url": post.url,
                            "tags": post.tags,
                            "rating": post.rating,
                            "md5": digest,
                            "dhash": hash_hex,
                            "width": img.width,
                            "height": img.height,
                            "source": post.source,
                        }
                    )
                    + "\n"
                )
                meta_fh.flush()
            kept += 1
            print(f"  [ok] {name} {img.width}x{img.height} tags={len(post.tags)}")
            if progress:
                progress({"type": "fetch_image", "kept": kept, "limit": limit,
                          "file": name, "size": f"{img.width}x{img.height}"})
            time.sleep(0.3)

    print(f"[fetch] kept {kept}, skipped {skipped} -> {out_dir}")
    if progress:
        progress({"type": "fetch_done", "kept": kept, "skipped": skipped, "out": str(out_dir)})
    return out_dir


def fetch_multi(
    source_names: list[str],
    tags: list[str],
    limit: int,
    out_dir: Path,
    progress=None,
    tags_map: dict[str, list[str]] | None = None,
    **kwargs,
) -> Path:
    """Fetch from several sources concurrently, one thread per source.

    The target limit is split evenly between sources; a shared Deduper keeps
    the same image from appearing twice across sources. Sources that return
    fewer than their share simply contribute less (re-run to top up; resume
    is per post id). `tags_map` optionally gives each source its own
    keywords, overriding the shared `tags` (bing still gets booru meta-tags
    stripped). Source errors are reported via progress events, not raised,
    so one failing source doesn't sink the others.
    """
    deduper = Deduper()
    names = list(source_names)
    total_before = count_images(out_dir)

    if len(names) == 1:
        fetch(names[0], (tags_map or {}).get(names[0]) or tags, limit, out_dir,
              progress=progress, deduper=deduper, **kwargs)
    else:
        base, extra = divmod(limit, len(names))
        shares = [base + (1 if i < extra else 0) for i in range(len(names))]
        errors: dict[str, str] = {}

        def worker(name: str, share: int):
            try:
                fetch(name, (tags_map or {}).get(name) or tags, share, out_dir,
                      progress=progress, deduper=deduper, **kwargs)
            except Exception as exc:  # noqa: BLE001 - isolate per-source failures
                errors[name] = str(exc)

        threads = [
            threading.Thread(target=worker, args=(n, s), daemon=True)
            for n, s in zip(names, shares)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for name, message in errors.items():
            print(f"[fetch] source {name} failed: {message}", file=sys.stderr)
            if progress:
                progress({"type": "fetch_source_error", "source": name, "message": message})

    total = count_images(out_dir) - total_before
    print(f"[fetch] multi-source total kept {total} / target {limit}")
    if progress:
        progress({"type": "fetch_all_done", "total": total, "target": limit})
    return out_dir
