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


def test_import_rejects_unsupported_real_format_and_corrupt_files(tmp_path):
    src = tmp_path / "picked"
    src.mkdir(parents=True)
    Image.effect_noise((700, 900), 64).convert("RGB").save(
        src / "animated.jpg", format="GIF")
    (src / "broken.jpg").write_bytes(b"<html>not an image</html>" * 100)

    raw = tmp_path / "raw"
    out = import_dir(src, raw)

    assert out["imported"] == 0
    assert out["skipped"]["unreadable"] == 2
    assert not (raw / "animated.jpg").exists()
    assert not (raw / "broken.jpg").exists()


def test_import_dataset_rejects_unsupported_real_format(tmp_path):
    src = tmp_path / "pairs"
    src.mkdir(parents=True)
    Image.effect_noise((700, 900), 64).convert("RGB").save(
        src / "animated.jpg", format="GIF")
    (src / "broken.jpg").write_bytes(b"<html>not an image</html>" * 100)

    raw, out = tmp_path / "raw", tmp_path / "dataset"
    summary = import_dataset(src, raw, out)

    assert summary["imported"] == 0
    assert summary["skipped"]["unreadable"] == 2
    assert not (raw / "animated.jpg").exists()
    assert not (raw / "broken.jpg").exists()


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


def test_import_include_txt_ignores_orphans_and_rejected_images(tmp_path):
    src = tmp_path / "picked"
    make(src / "ok.jpg")
    (src / "ok.txt").write_text("keep me\n", encoding="utf-8")
    (src / "tiny.jpg").write_bytes(b"x" * 10)
    (src / "tiny.txt").write_text("too small\n", encoding="utf-8")
    (src / "orphan.txt").write_text("no image\n", encoding="utf-8")
    make(src / "zz_copy.jpg")  # identical bytes to ok.jpg -> deduped
    (src / "zz_copy.txt").write_text("duplicate\n", encoding="utf-8")

    raw = tmp_path / "raw"
    out = import_dir(src, raw, include_txt=True)

    assert out["imported"] == 1 and out["files"] == ["ok.jpg"]
    assert out["txt_files"] == 1
    assert (raw / "ok.txt").read_text(encoding="utf-8") == "keep me\n"
    for name in ("tiny.txt", "orphan.txt", "zz_copy.txt"):
        assert not (raw / name).exists(), name


def test_import_include_txt_preserves_caption_bytes(tmp_path):
    src = tmp_path / "picked"
    make(src / "a.jpg")
    payload = "原始编码，不重写\r\n".encode("gb18030")
    (src / "a.txt").write_bytes(payload)

    raw = tmp_path / "raw"
    import_dir(src, raw, include_txt=True)

    assert (raw / "a.txt").read_bytes() == payload


def test_import_include_txt_does_not_overwrite_an_existing_caption(tmp_path):
    src = tmp_path / "picked"
    make(src / "a.jpg")
    (src / "a.txt").write_text("new caption\n", encoding="utf-8")
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "a.txt").write_text("old caption\n", encoding="utf-8")

    out = import_dir(src, raw, include_txt=True)

    assert out["imported"] == 1 and out["files"] == ["a_1.jpg"]
    assert out["txt_files"] == 1
    assert (raw / "a.txt").read_text(encoding="utf-8") == "old caption\n"
    assert (raw / "a_1.txt").read_text(encoding="utf-8") == "new caption\n"


def test_import_include_txt_renames_an_image_that_would_overwrite(tmp_path):
    src = tmp_path / "picked"
    make(src / "a.jpg", variant=0)
    (src / "a.txt").write_text("new pair\n", encoding="utf-8")
    raw = tmp_path / "raw"
    make(raw / "a.jpg", variant=1)
    original = (raw / "a.jpg").read_bytes()

    out = import_dir(src, raw, include_txt=True)

    assert out["files"] == ["a_1.jpg"] and out["txt_files"] == 1
    assert (raw / "a.jpg").read_bytes() == original
    assert (raw / "a_1.txt").read_text(encoding="utf-8") == "new pair\n"


def test_import_include_txt_keeps_pairs_when_source_names_collide(tmp_path):
    src = tmp_path / "picked"
    make(src / "one" / "1.jpg", variant=0)
    (src / "one" / "1.txt").write_text("first\n", encoding="utf-8")
    make(src / "two" / "1.jpg", variant=1)
    (src / "two" / "1.txt").write_text("second\n", encoding="utf-8")

    raw = tmp_path / "raw"
    out = import_dir(src, raw, include_txt=True)

    assert out["imported"] == 2 and out["files"] == ["1.jpg", "1_1.jpg"]
    assert out["txt_files"] == 2
    assert (raw / "1.txt").read_text(encoding="utf-8") == "first\n"
    assert (raw / "1_1.txt").read_text(encoding="utf-8") == "second\n"


def test_import_include_txt_backfills_caption_on_exact_reimport(tmp_path):
    src = tmp_path / "picked"
    make(src / "a.jpg")
    raw = tmp_path / "raw"
    first = import_dir(src, raw)
    assert first["imported"] == 1 and not (raw / "a.txt").exists()

    (src / "a.txt").write_text("late caption\n", encoding="utf-8")
    second = import_dir(src, raw, include_txt=True)

    assert second["imported"] == 0 and second["txt_files"] == 1
    assert second["skipped"]["md5 duplicate"] == 1
    assert (raw / "a.txt").read_text(encoding="utf-8") == "late caption\n"

    (src / "a.txt").write_text("newer caption\n", encoding="utf-8")
    third = import_dir(src, raw, include_txt=True)
    assert third["txt_files"] == 0
    assert (raw / "a.txt").read_text(encoding="utf-8") == "late caption\n"


def test_import_include_txt_does_not_attach_a_duplicate_to_another_name(tmp_path):
    first = tmp_path / "first"
    make(first / "ok.jpg")
    raw = tmp_path / "raw"
    import_dir(first, raw)

    second = tmp_path / "second"
    make(second / "copy.jpg")  # identical bytes, different basename
    (second / "copy.txt").write_text("wrong image\n", encoding="utf-8")
    out = import_dir(second, raw, include_txt=True)

    assert out["imported"] == 0 and out["txt_files"] == 0
    assert not (raw / "copy.txt").exists()
    assert not (raw / "ok.txt").exists()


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
