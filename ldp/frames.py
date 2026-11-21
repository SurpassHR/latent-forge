"""Frame extraction from local video (anime episodes) for datasets without tags.

The booru route cannot serve an "anime-version only" character LoRA: Danbooru's
``screenshot`` tag is empty for these characters and ``official_art`` is mostly
light-novel illustration. So the source is the episode itself, and this module
turns a local video into candidate stills:

* scene cuts (``scene>threshold``) give one frame per shot,
* an interval pass tops up long shots,
* flat/black frames are dropped, near-duplicates collapse by dhash,
* OP/ED/next-episode ranges are skipped by the caller's measured offsets,
* every frame is recorded in ``meta.jsonl`` (real width/height and dhash, unlike
  the studio's job-bound extractor) plus a provenance line for re-extraction.

Re-running is safe: a video whose frames already landed is skipped.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile

from pathlib import Path

from PIL import Image, ImageStat

from .filters import dhash, hamming

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".m4v", ".webm", ".avi", ".ts"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
MIN_VIDEO_BYTES = 2048  # a still-downloading .mp4 is a 0-byte placeholder
MIN_SCENE_SPAN = 30.0  # shorter than this and skip_start/skip_end ate the episode

#: scene cuts are trimmed to this multiple of ``max_frames`` before hashing, so a
#: whole episode is sampled without hashing every cut in it
CANDIDATE_POOL = 8


# ----------------------------------------------------------------- videos
def videos_in(paths: list[str]) -> list[Path]:
    """Expand files/directories into real videos, skipping .part and 0-byte files."""
    found: list[Path] = []
    for raw in paths or []:
        path = Path(raw).expanduser()
        if path.is_dir():
            found.extend(sorted(p for p in path.iterdir() if p.is_file()))
        elif path.is_file():
            found.append(path)
    keep = []
    for path in found:
        if path.name.startswith(".") or path.suffix.lower() not in VIDEO_EXTS:
            continue
        if path.name.lower().endswith(".part"):
            continue
        try:
            if path.stat().st_size < MIN_VIDEO_BYTES:
                continue
        except OSError:
            continue
        keep.append(path)
    return keep


def probe(path: Path) -> dict | None:
    """Duration and the first video stream's size, via ffprobe."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-show_entries", "stream=width,height,codec_type", "-of", "json", str(path)],
            timeout=60, capture_output=True, check=True)
        data = json.loads(result.stdout or b"{}")
    except Exception:  # noqa: BLE001 - unreadable video is a skip, not a crash
        return None
    try:
        duration = float(data["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        return None
    stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    return {"duration": duration, "width": int(stream.get("width") or 0),
            "height": int(stream.get("height") or 0)}


def probe_stills(path: Path, count: int = 12, width: int = 384) -> list[bytes]:
    """Evenly spaced JPEG stills for the OP/ED + subtitle probe sheet."""
    ffmpeg = shutil.which("ffmpeg")
    info = probe(path)
    if not ffmpeg or not info or info["duration"] <= 1:
        return []
    stills = []
    for i in range(count):
        at = info["duration"] * (i + 0.5) / count
        try:
            result = subprocess.run(
                [ffmpeg, "-v", "error", "-ss", f"{at:.3f}", "-i", str(path),
                 "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4",
                 "-f", "mjpeg", "-"],
                timeout=60, capture_output=True, check=True)
        except Exception:  # noqa: BLE001
            continue
        if len(result.stdout) > 1024:
            stills.append(result.stdout)
    return stills


def episode_of(name: str) -> int | None:
    """Episode number from names like ``03 - 第一季03.mp4`` / ``S01E03.mkv``."""
    for pattern in (r"第[一二三四五六七八九十]季\s*(\d{1,3})",
                    r"[Ss]\d{1,2}[Ee](\d{1,3})", r"^\s*(\d{1,3})\b"):
        match = re.search(pattern, name)
        if match:
            return int(match.group(1))
    return None


def _safe_stem(path: Path) -> str:
    stem = re.sub(r"[^\w\-]+", "_", path.stem).strip("_")
    return stem or "video"


def _frame_files(tmp: Path) -> list[Path]:
    return sorted(p for p in tmp.iterdir() if p.suffix.lower() in IMAGE_EXTS)


def _spread(frames: list[Path], limit: int) -> list[Path]:
    """Evenly sample ``limit`` frames across the timeline, keeping order.

    Taking the first ``limit`` cuts looks right on a short clip and wrong on a
    23-minute episode: every still lands in the opening scene, which is how a
    whole collection ends up being one conversation in a carriage.
    """
    if limit <= 0 or len(frames) <= limit:
        return list(frames)
    step = len(frames) / limit
    return [frames[min(len(frames) - 1, int(i * step))] for i in range(limit)]


def _usable(path: Path, min_short: int) -> tuple[bool, str]:
    try:
        with Image.open(path) as im:
            width, height = im.size
            gray = im.convert("L")
            stat = ImageStat.Stat(gray)
    except Exception:  # noqa: BLE001
        return False, "unreadable"
    if min_short and min(width, height) < min_short:
        return False, "too_small"
    if stat.mean[0] < 8 or stat.stddev[0] < 6:
        return False, "flat"  # black frame, white flash, or a solid title card
    return True, ""


def _run(cmd: list[str]) -> None:
    try:
        subprocess.run(cmd, timeout=1800, capture_output=True, check=False)
    except Exception:  # noqa: BLE001 - a failed pass just contributes no frames
        pass


def extract_video(path: Path, raw_dir: Path, *, skip_start: float = 0.0,
                  skip_end: float = 0.0, scene: float = 0.28, interval: float = 8.0,
                  max_frames: int = 40, min_short: int = 0, dedupe: int = 8,
                  force: bool = False) -> dict:
    """Extract up to ``max_frames`` stills from one video into ``raw_dir``."""
    ffmpeg = shutil.which("ffmpeg")
    info = probe(path)
    name = path.name
    if not ffmpeg:
        return {"video": name, "frames": [], "skipped": "no_ffmpeg"}
    if not info:
        return {"video": name, "frames": [], "skipped": "unreadable"}
    stem = _safe_stem(path)
    existing = sum(1 for p in raw_dir.glob(f"{stem}_*") if p.suffix.lower() in IMAGE_EXTS)
    if existing and not force:
        return {"video": name, "frames": [], "skipped": "already_extracted"}

    start = max(0.0, skip_start)
    end = max(start, info["duration"] - max(0.0, skip_end))
    span = end - start
    if span <= 0 or (info["duration"] >= 2 * MIN_SCENE_SPAN and span < MIN_SCENE_SPAN):
        return {"video": name, "frames": [], "skipped": "too_short_after_trim"}

    tmp = Path(tempfile.mkdtemp(dir=raw_dir, prefix=".frames-"))
    try:
        scale = "scale='min(1920,iw)':-2"
        # PNG stills: the mjpeg encoder refuses limited-range YUV on some builds
        _run([ffmpeg, "-v", "error", "-ss", f"{start:.3f}", "-i", str(path),
              "-t", f"{span:.3f}", "-vf", f"select='gt(scene,{scene})',{scale}",
              "-fps_mode", "vfr", str(tmp / "scene_%05d.png")])
        cuts = _frame_files(tmp)
        if len(cuts) < max_frames:
            # same temp dir: the frames must outlive this pass
            _run([ffmpeg, "-v", "error", "-ss", f"{start:.3f}", "-i", str(path),
                  "-t", f"{span:.3f}", "-vf", f"fps=1/{max(1.0, interval)},{scale}",
                  str(tmp / "tick_%05d.png")])
            cuts = _frame_files(tmp)

        # Scene cuts are chronological and an episode holds far more of them than
        # we want stills: cap the pool, then spread the final pick over the whole
        # runtime instead of filling every slot from the opening minutes.
        pool = _spread(cuts, max_frames * CANDIDATE_POOL) if max_frames > 0 else cuts

        kept: list[Path] = []
        hashes: list[str] = []
        seen_md5: set[str] = set()
        skipped = {"flat": 0, "too_small": 0, "duplicate": 0, "unreadable": 0}
        for frame in pool:
            ok, reason = _usable(frame, min_short)
            if not ok:
                skipped[reason] = skipped.get(reason, 0) + 1
                continue
            digest = hashlib.md5(frame.read_bytes()).hexdigest()
            if digest in seen_md5:
                skipped["duplicate"] += 1
                continue
            with Image.open(frame) as im:
                hash_hex = dhash(im)
                width, height = im.size
            if any(hamming(hash_hex, other) <= dedupe for other in hashes):
                skipped["duplicate"] += 1
                continue
            seen_md5.add(digest)
            hashes.append(hash_hex)
            kept.append(frame)
        kept = _spread(kept, max_frames)

        saved = []
        episode = episode_of(name)
        with (raw_dir / "meta.jsonl").open("a") as meta:
            for index, frame in enumerate(kept, 1):
                dst = raw_dir / f"{stem}_{index:04d}.jpg"
                while dst.exists():
                    dst = raw_dir / f"{stem}_{index:04d}_{len(saved)}.jpg"
                with Image.open(frame) as im:
                    im.convert("RGB").save(dst, "JPEG", quality=92)
                raw = dst.read_bytes()
                with Image.open(dst) as im:
                    width, height = im.size
                    hash_hex = dhash(im)
                meta.write(json.dumps({
                    "post_id": f"frame:{name}:{index}", "file": dst.name, "url": "",
                    "tags": [], "rating": "", "md5": hashlib.md5(raw).hexdigest(),
                    "dhash": hash_hex, "width": width, "height": height,
                    "source": "frames", "media": "image",
                    "episode": episode, "video": name,
                }) + "\n")
                saved.append(dst.name)

        provenance = raw_dir / "_frames"
        provenance.mkdir(exist_ok=True)
        with (provenance / "provenance.jsonl").open("a") as fh:
            fh.write(json.dumps({
                "video": name, "path": str(path), "episode": episode,
                "skip_start": start, "skip_end": skip_end, "scene": scene,
                "interval": interval, "max_frames": max_frames,
                "frames": saved, "skipped": skipped,
            }, ensure_ascii=False) + "\n")
        return {"video": name, "frames": saved, "skipped": "", "counts": skipped}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def extract(raw_dir: Path, paths: list[str], *, force: bool = False, **options) -> dict:
    """Run :func:`extract_video` over every usable video; returns a summary."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    videos = videos_in(paths)
    results = [extract_video(path, raw_dir, force=force, **options) for path in videos]
    return {
        "videos": [str(p) for p in videos],
        "results": results,
        "frames": sum(len(r["frames"]) for r in results),
        "skipped": [r for r in results if r.get("skipped")],
    }


def probe_dir(raw_dir: Path, paths: list[str], *, count: int = 12) -> dict:
    """One probe sheet's worth of stills per video, into ``raw/_probe/``."""
    out = raw_dir / "_probe"
    out.mkdir(parents=True, exist_ok=True)
    written, skipped = [], []
    for path in videos_in(paths):
        stem = _safe_stem(path)
        stills = probe_stills(path, count=count)
        if not stills:
            skipped.append(path.name)
            continue
        for index, raw in enumerate(stills, 1):
            target = out / f"{stem}_{index:02d}.jpg"
            target.write_bytes(raw)
            written.append(target.name)
    return {"files": written, "videos": len(videos_in(paths)), "skipped": skipped,
            "dir": str(out)}
