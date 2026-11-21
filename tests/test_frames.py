"""Local-video extraction: skip unusable files, land real metadata, stay rerunnable."""

import json
import shutil
import subprocess

from pathlib import Path

import pytest

from ldp import frames as frames_mod

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def _pattern(size, variant: int):
    """Textured, non-flat still: flat frames are (correctly) rejected as title cards."""
    from PIL import Image, ImageOps
    base = Image.linear_gradient("L").rotate(90).resize(size)  # horizontal ramp
    if variant % 2:
        base = ImageOps.invert(base)
    if variant % 4 >= 2:
        base = base.rotate(180)
    return Image.merge("RGB", (base, ImageOps.invert(base), base))


@pytest.fixture
def clip(tmp_path) -> Path:
    """A 4-second video with four distinct 1-second shots (clean scene cuts)."""
    frames_dir = tmp_path / "src"
    frames_dir.mkdir()
    for i in range(4):
        _pattern((320, 240), i).save(frames_dir / f"{i:02d}.png")
    out = tmp_path / "S01E01.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-framerate", "1", "-i", str(frames_dir / "%02d.png"),
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)],
        check=True, capture_output=True, timeout=120)
    return out


def test_videos_in_skips_partial_and_empty_files(clip, tmp_path):
    (tmp_path / "ep02.mp4").write_bytes(b"")          # 0-byte placeholder
    (tmp_path / "ep03.mp4.part").write_bytes(b"x" * 5000)
    (tmp_path / "notes.txt").write_text("hi")
    found = frames_mod.videos_in([str(tmp_path)])
    assert [p.name for p in found] == ["S01E01.mp4"]


def test_probe_reports_duration_and_size(clip):
    info = frames_mod.probe(clip)
    assert info and info["duration"] == pytest.approx(4.0, abs=0.6)
    assert (info["width"], info["height"]) == (320, 240)


def test_extract_lands_frames_with_real_metadata(clip, tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    summary = frames_mod.extract(raw, [str(clip)], max_frames=6, interval=1.0, scene=0.001)
    assert summary["frames"] >= 2
    rows = [json.loads(line) for line in (raw / "meta.jsonl").read_text().splitlines()]
    assert rows and all(r["width"] > 0 and r["height"] > 0 for r in rows)
    assert all(r["dhash"] for r in rows)
    assert rows[0]["episode"] == 1
    assert (raw / "_frames" / "provenance.jsonl").exists()


def test_extract_is_idempotent(clip, tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    assert frames_mod.extract(raw, [str(clip)], max_frames=6, interval=1.0)["frames"] >= 1
    again = frames_mod.extract(raw, [str(clip)], max_frames=6, interval=1.0)
    assert again["frames"] == 0
    assert again["skipped"][0]["skipped"] == "already_extracted"


def test_probe_dir_writes_evenly_spaced_stills(clip, tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    out = frames_mod.probe_dir(raw, [str(clip)], count=4)
    assert len(out["files"]) >= 3
    assert all((raw / "_probe" / name).exists() for name in out["files"])


def test_episode_number_from_chinese_names():
    assert frames_mod.episode_of("03 - 第一季03.mp4") == 3
    assert frames_mod.episode_of("S02E11.mkv") == 11
    assert frames_mod.episode_of("nope.mp4") is None


def test_spread_picks_across_the_episode_not_the_opening_minutes(tmp_path):
    """Scene cuts outnumber the stills we want; the picks must cover the runtime."""
    cuts = [tmp_path / f"scene_{i:05d}.png" for i in range(600)]
    picked = frames_mod._spread(cuts, 20)
    assert len(picked) == 20
    assert picked[0] == cuts[0]
    assert picked == sorted(picked)                     # chronological order kept
    assert cuts.index(picked[-1]) > len(cuts) * 0.9     # reaches the end, not minute 1
    assert picked[1] != cuts[1]                         # not simply the first twenty
    # fewer candidates than the limit: nothing is dropped
    assert frames_mod._spread(cuts[:5], 20) == cuts[:5]
