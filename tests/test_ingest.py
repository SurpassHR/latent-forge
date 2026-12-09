"""Local folder import: copies land once, duplicates collapse, meta rows exist."""

import json

from PIL import Image, ImageOps

from ldp.ingest import import_dataset, import_dir


def make(path, size=(700, 900), variant=0):
    """A textured still: flat colours all dhash to 0 and would look identical."""
    base = Image.linear_gradient("L").rotate(90).resize(size)  # horizontal ramp
    if variant % 2:
        base = ImageOps.invert(base)
    if variant % 4 >= 2:
        base = base.rotate(180)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.merge("RGB", (base, ImageOps.invert(base), base)).save(path)


def test_import_copies_images_and_writes_meta(tmp_path):
    src = tmp_path / "picked"
    make(src / "a.jpg", variant=0)
    make(src / "nested" / "b.png", variant=2)
    raw = tmp_path / "raw"
    out = import_dir(src, raw)
    assert out["imported"] == 2 and sorted(out["files"]) == ["a.jpg", "b.png"]
    rows = [json.loads(line) for line in (raw / "meta.jsonl").read_text().splitlines()]
    assert {r["source"] for r in rows} == {"import"}
    assert all(r["width"] and r["dhash"] for r in rows)


def test_import_dedupes_identical_and_existing_files(tmp_path):
    src = tmp_path / "picked"
    make(src / "a.jpg")
    make(src / "copy.jpg")  # same pixels -> same md5
    raw = tmp_path / "raw"
    first = import_dir(src, raw)
    assert first["imported"] == 1
    second = import_dir(src, raw)  # re-import after a top-up: nothing new
    assert second["imported"] == 0
    assert second["skipped"]


def test_import_skips_tiny_files_and_reports_reasons(tmp_path):
    src = tmp_path / "picked"
    make(src / "ok.jpg")
    (src / "tiny.jpg").write_bytes(b"x" * 10)
    out = import_dir(src, tmp_path / "raw")
    assert out["imported"] == 1
    assert out["skipped"]["too_small"] == 1


def test_import_honours_min_short(tmp_path):
    src = tmp_path / "picked"
    make(src / "small.jpg", size=(300, 400))
    make(src / "big.jpg", size=(900, 1200))
    out = import_dir(src, tmp_path / "raw", min_short=700)
    assert out["files"] == ["big.jpg"]


def test_import_can_copy_same_stem_captions(tmp_path):
    src = tmp_path / "picked"
    make(src / "a.jpg")
    (src / "a.txt").write_text("edit a\n", encoding="utf-8")
    raw = tmp_path / "raw"
    out = import_dir(src, raw, include_txt=True)
    assert out["txt_files"] == 1
    assert (raw / "a.txt").read_text(encoding="utf-8") == "edit a\n"

    other = tmp_path / "raw_without_txt"
    import_dir(src, other)
    assert not (other / "a.txt").exists()


# ------------------------------------------------ kohya pair folders (a whole
# dataset handed over as 01.jpg + 01.txt): copy in, keep the captions, assemble.

def pair(folder, stem, caption=None, variant=0):
    make(folder / f"{stem}.jpg", variant=variant)
    if caption is not None:
        (folder / f"{stem}.txt").write_text(caption + "\n")


def flat(folder, name, color):
    """A solid-colour still: every flat image dhashes to the same hash."""
    folder.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (700, 900), color).save(folder / name)


def test_import_dataset_copies_pairs_and_builds_kohya_files(tmp_path):
    src = tmp_path / "anime2real_v2_start"
    pair(src, "01", "a girl standing in a field")
    pair(src, "02", None, variant=1)  # no .txt: legitimately uncaptioned
    raw, out = tmp_path / "raw", tmp_path / "dataset"
    summary = import_dataset(src, raw, out)

    assert summary["imported"] == 2
    assert summary["captioned"] == 1 and summary["uncaptioned"] == 1
    rows = [json.loads(line) for line in (raw / "meta.jsonl").read_text().splitlines()]
    assert {r["file"] for r in rows} == {"01.jpg", "02.jpg"}
    assert all(r["md5"] and r["dhash"] and r["width"] for r in rows)
    caps = json.loads((raw / "captions.json").read_text())
    assert caps["01.jpg"]["caption"] == "a girl standing in a field"
    assert "02.jpg" not in caps

    # the assembled pair set carries the .txt caption as-is when no trigger set
    assert (out / "0000.txt").read_text().strip() == "a girl standing in a field"
    assert (out / "0001.txt").read_text().strip() == ""
    info = json.loads((out / "dataset_info.json").read_text())
    assert info["images"] == 2 and info["captioned"] == 1
    items = json.loads((out / "items.json").read_text())
    assert items[0]["caption"] == "a girl standing in a field"
    assert summary["dataset"] == str(out)


def test_import_dataset_moves_a_leading_trigger_into_the_trigger_field(tmp_path):
    src = tmp_path / "start"
    pair(src, "a", "anime2real_v2, a photo of a girl")
    pair(src, "b", "a boy, no trigger here", variant=2)
    raw, out = tmp_path / "raw", tmp_path / "dataset"
    import_dataset(src, raw, out, trigger="anime2real_v2")

    caps = json.loads((raw / "captions.json").read_text())
    assert caps["a.jpg"]["caption"] == "a photo of a girl"
    assert caps["b.jpg"]["caption"] == "a boy, no trigger here"
    # rebuild re-composes trigger + description, so nothing is lost (and the
    # file that never had the trigger gets it, like any other build)
    assert (out / "0000.txt").read_text().strip() == "anime2real_v2, a photo of a girl"
    assert (out / "0001.txt").read_text().strip() == "anime2real_v2, a boy, no trigger here"


def test_import_dataset_skips_exact_duplicates_but_keeps_near_matches(tmp_path):
    src = tmp_path / "start"
    pair(src, "a", "kept")
    pair(src, "copy", "exact copy")       # same pixels -> same md5
    flat(src, "flat1.png", (10, 20, 30))
    flat(src, "flat2.png", (90, 90, 90))  # different md5, same dhash
    raw, out = tmp_path / "raw", tmp_path / "dataset"
    summary = import_dataset(src, raw, out)

    assert summary["imported"] == 3
    assert summary["skipped"]["md5_duplicate"] == 1
    assert [n["file"] for n in summary["near_duplicates"]] == ["flat2.png"]
    assert (raw / "flat2.png").is_file(), "近重复只报告，不悄悄丢图"
    assert (raw / "copy.jpg").exists() is False


def test_import_dataset_refuses_a_name_that_already_exists(tmp_path):
    src = tmp_path / "start"
    pair(src, "01", "x")
    raw, out = tmp_path / "raw", tmp_path / "dataset"
    import_dataset(src, raw, out)
    try:
        import_dataset(src, raw, out)
    except ValueError as exc:
        assert "已存在" in str(exc)
    else:
        raise AssertionError("重复导入必须报错，不能覆盖已有数据集")


def test_import_dataset_records_where_an_upload_came_from(tmp_path):
    src = tmp_path / "staging"
    pair(src, "01", "x")
    raw, out = tmp_path / "raw", tmp_path / "dataset"
    import_dataset(src, raw, out, origin="zip:anime2real_v2_start.zip")
    rows = [json.loads(line) for line in (raw / "meta.jsonl").read_text().splitlines()]
    assert rows[0]["origin"] == "zip:anime2real_v2_start.zip/01.jpg"
