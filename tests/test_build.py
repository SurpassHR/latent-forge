"""Tests for dataset assembly (build stage)."""

import json

import pytest

from ldp.build import build_dataset
from tests.test_filters import make_png

IMG = {".jpg", ".jpeg", ".png", ".webp"}


@pytest.fixture
def raw_dir(tmp_path):
    """Raw run dir: two images, meta with junk tags, one captioned one not."""
    d = tmp_path / "raw_run"
    d.mkdir()
    (d / "danbooru_1.jpg").write_bytes(make_png(color=(10, 20, 30)))
    (d / "bing_2.png").write_bytes(make_png(color=(200, 100, 50)))
    (d / "meta.jsonl").write_text("\n".join([
        json.dumps({"post_id": "danbooru:1", "file": "danbooru_1.jpg",
                    "tags": ["1girl", "hatsune_miku", "highres", "absurdres"],
                    "rating": "g", "md5": "a" * 32, "dhash": "0" * 16,
                    "width": 640, "height": 480, "source": "danbooru"}),
        json.dumps({"post_id": "bing:2", "file": "bing_2.png",
                    "tags": ["sunset"], "rating": "", "md5": "b" * 32,
                    "dhash": "f" * 16, "width": 640, "height": 480,
                    "source": "bing"}),
    ]))
    (d / "captions.json").write_text(json.dumps({
        "danbooru_1.jpg": {"caption": "A girl with teal hair sings.",
                            "mode": "long", "model": "joycaption"},
    }))
    return d


def test_all_images_enter_dataset_even_uncaptioned(raw_dir, tmp_path):
    out = build_dataset(raw_dir, tmp_path / "ds", trigger="miku")
    files = sorted(p.name for p in out.iterdir() if p.suffix.lower() in IMG)
    assert len(files) == 2  # uncaptioned bing image must NOT be dropped
    assert (out / "items.json").exists()


def test_txt_is_trigger_plus_caption_only(raw_dir, tmp_path):
    out = build_dataset(raw_dir, tmp_path / "ds", trigger="miku")
    # alphabetical order: bing_2.png -> 0000, danbooru_1.jpg -> 0001
    txt0 = (out / "0000.txt").read_text().strip()
    assert txt0 == "miku"  # uncaptioned image still gets the trigger
    txt1 = (out / "0001.txt").read_text().strip()
    # search tags/keywords never enter the caption — trigger + description only
    assert txt1 == "miku, A girl with teal hair sings."
    # ...but they stay recorded as provenance chips (junk filtered, _ -> space)
    items = json.loads((out / "items.json").read_text())
    tags = {i["src"]: i["tags"] for i in items}
    assert tags["danbooru_1.jpg"] == ["1girl", "hatsune miku"]
    assert tags["bing_2.png"] == ["sunset"]


def test_search_keywords_stay_out_of_the_caption(raw_dir, tmp_path):
    # "hatsune_miku" is both the trigger and a fetched tag: only the trigger
    # belongs in the .txt, and it lands exactly once
    out = build_dataset(raw_dir, tmp_path / "ds", trigger="Hatsune_Miku")
    txt1 = (out / "0001.txt").read_text().strip()
    assert txt1 == "Hatsune_Miku, A girl with teal hair sings."


def test_compose_txt_trims_and_handles_blanks():
    from ldp.build import compose_txt
    assert compose_txt("", "") == ""
    assert compose_txt(" miku ", " A girl. ") == "miku, A girl."
    assert compose_txt("miku", "") == "miku"


def test_items_json_manifest(raw_dir, tmp_path):
    out = build_dataset(raw_dir, tmp_path / "ds", trigger="miku")
    items = json.loads((out / "items.json").read_text())
    by_src = {i["src"]: i for i in items}
    assert by_src["danbooru_1.jpg"]["captioned"] is True
    assert by_src["bing_2.png"]["captioned"] is False
    assert by_src["danbooru_1.jpg"]["tags"] == ["1girl", "hatsune miku"]
    assert by_src["bing_2.png"]["caption"] == ""


def test_dataset_info_counts(raw_dir, tmp_path):
    out = build_dataset(raw_dir, tmp_path / "ds", trigger="miku")
    info = json.loads((out / "dataset_info.json").read_text())
    assert info["images"] == 2
    assert info["captioned"] == 1
    assert info["uncaptioned"] == 1


def test_rejected_subdir_not_included(raw_dir, tmp_path):
    rej = raw_dir / "_rejected"
    rej.mkdir()
    (rej / "bad.jpg").write_bytes(make_png(color=(1, 2, 3)))
    out = build_dataset(raw_dir, tmp_path / "ds", trigger="miku")
    items = json.loads((out / "items.json").read_text())
    assert len(items) == 2  # rejected subdir images never enter the dataset
    assert all(i["file"] != "bad.jpg" for i in items)
