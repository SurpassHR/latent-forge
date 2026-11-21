"""Contact sheets: paging, ordering, and the HTML twin."""

import pytest

from PIL import Image

from ldp import sheet as sheet_mod


def write_images(folder, count, size=(640, 960)):
    folder.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        Image.new("RGB", size, (30 + i * 5, 60, 90)).save(folder / f"f{i:02d}.jpg")


def test_collect_pages_and_reports_totals(tmp_path):
    raw = tmp_path / "raw"
    write_images(raw, 25)
    page = sheet_mod.collect(raw, page=2, per_page=12)
    assert len(page["files"]) == 12
    assert (page["page"], page["pages"], page["total"]) == (2, 3, 25)
    last = sheet_mod.collect(raw, page=99, per_page=12)  # clamped, not an error
    assert last["page"] == 3 and len(last["files"]) == 1


def test_collect_reads_probe_subdir_and_filters_by_video(tmp_path):
    raw = tmp_path / "raw"
    write_images(raw / "_probe", 3)
    page = sheet_mod.collect(raw, source="probe", video="f00")
    assert [p.name for p in page["files"]] == ["f00.jpg"]


def test_build_writes_jpg_and_html_with_the_same_order(tmp_path):
    raw = tmp_path / "raw"
    write_images(raw, 5)
    out = sheet_mod.build(raw, tmp_path, "demo", page=1, per_page=4)
    assert out["files"] == ["f00.jpg", "f01.jpg", "f02.jpg", "f03.jpg"]
    assert out["pages"] == 2 and out["page"] == 1
    sheet = Image.open(out["sheet"])
    assert sheet.width == 3 * 384 + 4 * 8
    html = open(out["html"], encoding="utf-8").read()
    assert "f00.jpg" in html and "f03.jpg" in html
    assert out["url"] == "/data/review/demo/sheet-raw-1.html"


def test_build_rejects_a_bad_source(tmp_path):
    raw = tmp_path / "raw"
    write_images(raw, 1)
    with pytest.raises(ValueError):
        sheet_mod.build(raw, tmp_path, "demo", source="nope")
