"""i2i core: inbox import, manual pairs, finalize and the Fizgig build layout."""

from __future__ import annotations

import io
import json

import pytest

from PIL import Image

from ldp import i2i


def blob(width=800, height=1000, color=(120, 80, 160)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def gif_blob(width=800, height=1000) -> bytes:
    buf = io.BytesIO()
    Image.effect_noise((width, height), 64).convert("RGB").save(buf, format="GIF")
    return buf.getvalue()


def setup_pair(tmp_path, *, start_size=(800, 1000), end_size=(800, 1000)):
    raw = tmp_path / "pairs"
    i2i.create_i2i(raw, trigger="pair", edit_instruction="make it photo-real")
    i2i.import_side(raw, "start", [("a.png", blob(*start_size))])
    i2i.import_side(raw, "end", [("b.png", blob(*end_size, color=(10, 200, 30)))])
    return raw


def test_import_dedupes_by_md5_and_keeps_side_names(tmp_path):
    raw = tmp_path / "pairs"
    i2i.create_i2i(raw)
    result = i2i.import_side(raw, "start", [
        ("same.png", blob()),
        ("same.png", blob()),
        ("other.png", blob(color=(1, 2, 3))),
    ])
    assert len(result["imported"]) == 2
    assert result["skipped"] == {"duplicate": 1}
    assert i2i.is_i2i(raw)
    assert len(i2i.available(raw, "start")) == 2


def test_import_side_rejects_unknown_extension_without_renaming(tmp_path):
    raw = tmp_path / "pairs"
    i2i.create_i2i(raw)

    result = i2i.import_side(raw, "start", [("clip.gif", blob())])

    assert i2i._safe_filename("clip.GIF") == "clip.gif"
    assert result["imported"] == []
    assert result["skipped"] == {}
    assert len(result["errors"]) == 1
    assert ".gif" in result["errors"][0]["error"]
    assert "不支持" in result["errors"][0]["error"]
    inbox = i2i.inbox_dir(raw, "start")
    assert not list(inbox.iterdir())
    assert not (inbox / "clip.jpg").exists()


def test_import_side_rejects_unsupported_real_format_and_corrupt(tmp_path):
    raw = tmp_path / "pairs"
    i2i.create_i2i(raw)

    result = i2i.import_side(raw, "start", [
        ("animated.jpg", gif_blob()),
        ("broken.png", b"<html>not an image</html>" * 100),
    ])

    assert result["imported"] == []
    assert result["skipped"] == {}
    assert len(result["errors"]) == 2
    assert "GIF" in result["errors"][0]["error"]
    assert "不支持" in result["errors"][0]["error"]
    assert "不是有效图片" in result["errors"][1]["error"]
    inbox = i2i.inbox_dir(raw, "start")
    assert not list(inbox.iterdir())


def test_pair_rejects_mismatched_aspect(tmp_path):
    raw = setup_pair(tmp_path, end_size=(1600, 900))
    with pytest.raises(ValueError, match="长宽比"):
        i2i.add_pair(raw, "a.png", "b.png")


def test_pair_finalize_and_build(tmp_path):
    raw = setup_pair(tmp_path)
    pair = i2i.add_pair(raw, "a.png", "b.png")
    assert pair["id"] == "0001"
    assert i2i.available(raw, "start") == []
    assert i2i.available(raw, "end") == []

    i2i.save_captions(raw, "end", {"b.png": {"caption": "a girl, portrait"}})
    i2i.save_captions(raw, "start", {"a.png": {"caption": "anime girl"}})
    summary = i2i.finalize(raw)
    assert summary == {"pairs": 1, "start": 1, "end": 1}
    assert (raw / "start" / "a.png").is_file()
    assert (raw / "end" / "b.png").is_file()
    state = i2i.state(raw)
    assert state["pairs"][0]["start_caption"] == "anime girl"
    assert state["pairs"][0]["end_caption"] == "a girl, portrait"
    assert state["pairs"][0]["start_captioned"] is True
    assert state["pairs"][0]["end_captioned"] is True

    out = tmp_path / "dataset"
    info = i2i.build_i2i(raw, out)
    assert info["type"] == "i2i"
    assert info["pairs"] == 1
    assert (out / "0000.png").is_file()
    assert (out / "0000.txt").read_text().strip() == "pair, a girl, portrait"
    assert (out / "_control" / "0000.png").is_file()
    items = __import__("json").loads((out / "items.json").read_text())
    assert items[0]["pair_id"] == "0001"
    assert items[0]["src_start"] == "a.png"


def test_json_writes_are_atomic_and_utf8_reads_fall_back(tmp_path):
    raw = setup_pair(tmp_path)
    marker_raw = (raw / "i2i.json").read_text(encoding="utf-8")
    assert marker_raw.startswith('{\n  "type": "i2i",')
    assert marker_raw.endswith("\n")

    i2i.add_pair(raw, "a.png", "b.png")
    pairs_raw = (raw / "pairs.json").read_text(encoding="utf-8")
    assert pairs_raw.startswith('{\n "pairs": [')
    assert pairs_raw.endswith("\n")

    i2i.save_captions(raw, "end", {"b.png": {"caption": "中文 caption"}})
    captions_raw = (raw / "end" / "captions.json").read_text(encoding="utf-8")
    assert captions_raw.startswith('{\n "b.png": {')
    assert "中文 caption" in captions_raw
    assert captions_raw.endswith("\n")
    assert not list(raw.rglob("*.part"))

    (raw / "_i2i" / "index.json").write_bytes(b"\xff")
    assert i2i.load_index(raw) == {"start": {}, "end": {}}
    (raw / "pairs.json").write_text("[]", encoding="utf-8")
    assert i2i.load_pairs(raw) == {"pairs": [], "next": 1}
    (raw / "i2i.json").write_bytes(b"\xff")
    assert i2i.read_marker(raw) == {}


def test_build_refuses_uncaptioned_end(tmp_path):
    raw = setup_pair(tmp_path)
    i2i.add_pair(raw, "a.png", "b.png")
    i2i.finalize(raw)
    with pytest.raises(ValueError, match="caption"):
        i2i.build_i2i(raw, tmp_path / "dataset")


def test_manual_pair_caption_update_writes_both_sides(tmp_path):
    raw = setup_pair(tmp_path)
    pair = i2i.add_pair(raw, "a.png", "b.png")
    i2i.finalize(raw)

    state = i2i.update_pair_caption(
        raw, pair["id"],
        start_caption="  manual start  ",
        end_caption="manual end",
        instruction=" Remove the mosaic. ",
    )
    row = state["pairs"][0]
    assert row["start_caption"] == "manual start"
    assert row["end_caption"] == "manual end"
    assert row["instruction"] == "Remove the mosaic."
    assert row["start_captioned"] is True
    assert row["end_captioned"] is True
    assert (raw / "start" / "a.txt").read_text().strip() == "Remove the mosaic."
    assert (raw / "end" / "b.txt").read_text().strip() == "Remove the mosaic."

    partial = i2i.update_pair_caption(raw, pair["id"], start_caption="only start")
    assert partial["pairs"][0]["start_caption"] == "only start"
    assert partial["pairs"][0]["end_caption"] == "manual end"
    assert partial["pairs"][0]["instruction"] == "Remove the mosaic."

    state = i2i.update_pair_caption(
        raw, pair["id"], end_caption="", instruction="",
    )
    row = state["pairs"][0]
    assert row["start_caption"] == "only start"
    assert row["end_caption"] == ""
    assert row["instruction"] == ""
    assert row["start_captioned"] is True
    assert row["end_captioned"] is False
    assert not (raw / "start" / "a.txt").exists()
    assert not (raw / "end" / "b.txt").exists()


def test_manual_pair_caption_requires_finalized_pair(tmp_path):
    raw = setup_pair(tmp_path)
    pair = i2i.add_pair(raw, "a.png", "b.png")
    with pytest.raises(ValueError, match="start/end"):
        i2i.update_pair_caption(raw, pair["id"], end_caption="too soon")
    i2i.finalize(raw)
    with pytest.raises(KeyError):
        i2i.update_pair_caption(raw, "9999", end_caption="missing")


def test_unpair_returns_images_to_panels(tmp_path):
    raw = setup_pair(tmp_path)
    pair = i2i.add_pair(raw, "a.png", "b.png")
    assert i2i.remove_pair(raw, pair["id"]) is True
    assert [row["file"] for row in i2i.available(raw, "start")] == ["a.png"]
    assert [row["file"] for row in i2i.available(raw, "end")] == ["b.png"]


def test_from_two_existing_collections(tmp_path):
    start = tmp_path / "raw" / "demo_start"
    end = tmp_path / "raw" / "demo_end"
    start.mkdir(parents=True)
    end.mkdir(parents=True)
    for index, name in enumerate(("0000", "0001")):
        (start / f"{name}.png").write_bytes(blob(color=(20 * index, 30, 40)))
        (end / f"{name}.png").write_bytes(blob(color=(4, 8, 12 + index)))
    # a mismatched pair is skipped, not fatal
    (start / "0002.png").write_bytes(blob())
    (end / "0002.png").write_bytes(blob(1600, 900))

    raw = tmp_path / "raw" / "pairs"
    summary = i2i.from_collections(raw, start, end, trigger="demo")
    assert len(summary["pairs"]) == 2
    assert any("长宽比" in warning for warning in summary["warnings"])
    assert len(i2i.load_pairs(raw)["pairs"]) == 2


def test_from_collections_reuses_captions_and_hr_source(tmp_path):
    start = tmp_path / "raw" / "demo_start"
    end = tmp_path / "raw" / "demo_end"
    for root, rgb in ((start, (20, 30, 40)), (end, (4, 8, 12))):
        (root / "_hr").mkdir(parents=True)
        captions = {}
        for index in range(2):
            name = f"{index:04d}.png"
            (root / "_hr" / name).write_bytes(
                blob(color=(rgb[0] + index * 20, rgb[1], rgb[2])))
            captions[name] = {"caption": f"caption {index}", "mode": "long"}
        (root / "captions.json").write_text(json.dumps(captions))

    raw = tmp_path / "raw" / "pairs"
    summary = i2i.from_collections(
        raw, start / "_hr", end / "_hr", trigger="demo", reuse_captions=True,
    )
    assert len(summary["pairs"]) == 2
    assert summary["captions_reused"] == 4
    i2i.finalize(raw)
    state = i2i.state(raw)
    assert state["sides"]["end"]["captioned"] == 2
    info = i2i.build_i2i(raw, tmp_path / "dataset")
    assert info["images"] == 2 and info["pairs"] == 2
