"""Fetch stage: search a source, download, validate, dedupe, and record metadata."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import threading
import time

from pathlib import Path

from .filters import Deduper
from .media import IMAGE_EXTS, ImageValidationError, probe_image
from .sources import get_source
from .sources.base import ALLOWED_EXTS, VIDEO_EXTS as _VIDEO_EXTS_NO_DOT

VIDEO_EXTS = {f".{e}" for e in _VIDEO_EXTS_NO_DOT}
MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS

# sources searching the open web instead of a booru: their keywords are natural
# language, and the origin hosts often only serve the image with a Referer
WEB_KEYWORD_SOURCES = {"bing", "google"}
# image hosts that refuse a hotlink without their own site as Referer. The
# booru image CDNs do this for original files reached outside the API path
# (the chrome relay hands out those same original URLs).
WEB_REFERERS = {
    "bing": "https://www.bing.com/",
    "google": "https://www.google.com/",
    "x": "https://x.com/",
    "gelbooru": "https://gelbooru.com/",
    "rule34xxx": "https://rule34.xxx/",
    "rule34world": "https://rule34.world/",
}

# serializes meta.jsonl appends across parallel source threads
_META_LOCK = threading.Lock()


def _faststart(path: Path) -> None:
    """Move an mp4/mov's moov atom to the front (stream copy, no re-encode).

    Many booru videos have the moov atom at the tail, which forces browsers
    to download the whole file before playback/seeking works. Best-effort:
    silently skipped when ffmpeg is missing or the remux fails.
    """
    if path.suffix.lower() == ".webm":
        return
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return
    tmp = path.with_suffix(".faststart" + path.suffix)
    try:
        r = subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", "-i", str(path),
             "-c", "copy", "-movflags", "+faststart", str(tmp)],
            timeout=180, capture_output=True)
        if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
            tmp.replace(path)
        else:
            tmp.unlink(missing_ok=True)
    except Exception:
        tmp.unlink(missing_ok=True)


def count_images(out_dir: Path) -> int:
    if not out_dir.exists():
        return 0
    return sum(1 for p in out_dir.iterdir() if p.suffix.lower() in IMAGE_EXTS and p.is_file())


def _tags_for_source(source_name: str, tags: list[str]) -> list[str]:
    """Booru-only meta tags make no sense as web-search keywords."""
    if source_name in WEB_KEYWORD_SOURCES:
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
    # over-search by the number of already-seen posts so a re-run of the fetch
    # stage (reject + refetch replacement) digs past them for fresh candidates
    posts = source.search(tags, limit + len(done_ids))
    print(f"[fetch] {len(posts)} candidate posts")

    if deduper is None:
        deduper = Deduper()
    kept = 0
    skip_reasons: dict[str, int] = {}

    def skip(reason: str):
        skip_reasons[reason] = skip_reasons.get(reason, 0) + 1

    session = source.http.session

    with meta_path.open("a") as meta_fh:
        for post in posts:
            if kept >= limit:
                break
            post_key = f"{post.source}:{post.id}"
            if post_key in done_ids:
                skip("seen")
                continue
            if post.ext not in ALLOWED_EXTS and post.ext not in _VIDEO_EXTS_NO_DOT:
                skip("ext")
                continue
            if ratings_filter and post.rating and post.rating not in ratings_filter:
                skip("rating")
                continue
            if deduper.md5_seen(post.md5):
                # md5-only pre-check before spending bandwidth
                skip("md5")
                continue

            url = post.url
            try:
                referer = WEB_REFERERS.get(post.source)
                headers = {"Referer": referer} if referer else {}
                resp = session.get(url, timeout=60, headers=headers)
                resp.raise_for_status()
                img_bytes = resp.content
                if len(img_bytes) < 10_000:
                    raise ValueError("suspiciously small response")
            except Exception as exc:
                print(f"  [skip] {post_key}: download failed ({exc})", file=sys.stderr)
                skip("download")
                time.sleep(0.3)
                continue

            is_video = post.ext in _VIDEO_EXTS_NO_DOT
            if is_video:
                # videos skip image validation/size/dhash: they are kept as
                # source material for the review stage's frame extraction
                digest = hashlib.md5(img_bytes).hexdigest()
                hash_hex = ""
                width, height = post.width, post.height
            else:
                try:
                    info = probe_image(
                        img_bytes,
                        min_short=min_size,
                        with_md5=True,
                        with_dhash=True,
                        require_extension=False,
                    )
                except ImageValidationError:
                    print(f"  [skip] {post_key}: invalid or below {min_size}px", file=sys.stderr)
                    skip("min_size")
                    time.sleep(0.3)
                    continue
                digest, hash_hex = info.md5, info.dhash
                width, height = info.width, info.height

            dup = deduper.is_duplicate(digest, hash_hex)
            if dup:
                print(f"  [skip] {post_key}: {dup}", file=sys.stderr)
                skip("duplicate")
                continue

            name = f"{post.source}_{post.id}.{post.ext}"
            (out_dir / name).write_bytes(img_bytes)
            if is_video:
                _faststart(out_dir / name)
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
                            "width": width,
                            "height": height,
                            "source": post.source,
                            "media": "video" if is_video else "image",
                        }
                    )
                    + "\n"
                )
                meta_fh.flush()
            kept += 1
            kind = "video" if is_video else f"{width}x{height}"
            print(f"  [ok] {name} {kind} tags={len(post.tags)}")
            if progress:
                progress({"type": "fetch_image", "kept": kept, "limit": limit,
                          "file": name, "size": kind})
            time.sleep(0.3)

    skipped = sum(skip_reasons.values())
    print(f"[fetch] kept {kept}, skipped {skipped} {skip_reasons} -> {out_dir}")
    if progress:
        progress({"type": "fetch_done", "kept": kept, "skipped": skipped,
                  "skip_reasons": skip_reasons, "out": str(out_dir)})
    return out_dir


def _meta_post_ids(out_dir: Path) -> dict[str, str]:
    """post_id -> source name, parsed from meta.jsonl (missing file = empty)."""
    ids: dict[str, str] = {}
    meta_path = out_dir / "meta.jsonl"
    if meta_path.exists():
        with meta_path.open() as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                    ids[row["post_id"]] = row.get("source", "")
                except (ValueError, KeyError):
                    continue
    return ids


def fetch_multi(
    source_names: list[str],
    tags: list[str],
    limit: int,
    out_dir: Path,
    progress=None,
    tags_map: dict[str, list[str]] | None = None,
    deduper: Deduper | None = None,
    **kwargs,
) -> Path:
    """Fetch from several sources concurrently, one thread per source.

    The target limit is split evenly between sources; a shared Deduper keeps
    the same image from appearing twice across sources. Sources that return
    fewer than their share simply contribute less (re-run to top up; resume
    is per post id). `tags_map` optionally gives each source its own
    keywords, overriding the shared `tags` (bing still gets booru meta-tags
    stripped). Source errors are reported via progress events, not raised,
    so one failing source doesn't sink the others. `deduper` may be passed
    pre-seeded when topping up a directory that already holds images.
    """
    deduper = deduper or Deduper()
    names = list(source_names)
    errors: dict[str, str] = {}
    total_before = count_images(out_dir)
    before_ids = _meta_post_ids(out_dir)

    if len(names) == 1:
        fetch(names[0], (tags_map or {}).get(names[0]) or tags, limit, out_dir,
              progress=progress, deduper=deduper, **kwargs)
    else:
        base, extra = divmod(limit, len(names))
        shares = [base + (1 if i < extra else 0) for i in range(len(names))]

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

    counts = {name: 0 for name in names}
    for pid, src in _meta_post_ids(out_dir).items():
        if pid not in before_ids and src in counts:
            counts[src] += 1
    print(f"[fetch] per-source kept: {counts}" + (f", errors: {errors}" if errors else ""))
    if progress:
        progress({"type": "fetch_sources_summary", "counts": counts, "errors": errors})

    total = count_images(out_dir) - total_before
    print(f"[fetch] multi-source total kept {total} / target {limit}")
    if progress:
        progress({"type": "fetch_all_done", "total": total, "target": limit})
    return out_dir
