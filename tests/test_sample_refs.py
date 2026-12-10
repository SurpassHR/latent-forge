"""Sample reference resolution: pairing, captions, warnings and legacy mode."""

import zipfile

from ldp.ingest import import_dir
from ldp.sample_refs import build_zip, resolve
from tests.test_filters import make_png


def _ref(directory, name, size=(640, 640)):
    path = directory / name
    path.write_bytes(make_png(size=size))
    return path


def test_one_to_one_uses_captions_and_reports_small_references(tmp_path):
    refs = tmp_path / "refs"
    refs.mkdir()
    _ref(refs, "1.png", (640, 640))
    _ref(refs, "2.png", (480, 640))
    (refs / "1.txt").write_text("first edit")
    (refs / "2.txt").write_text("second edit")

    result = resolve(
        tmp_path,
        name="demo",
        sample_reference_dir=str(refs),
        sample_pairing="one_to_one",
        sample_use_ref_captions=True,
    )

    assert result["sample_pairing"] == "one_to_one"
    assert result["sample_outputs_per_epoch"] == 2
    assert [item["prompt"] for item in result["resolved_sample_references"]] == [
        "first edit", "second edit",
    ]
    assert any("short side 480 < 512" in warning for warning in result["sample_warnings"])


def test_matrix_is_truncated_and_warned(tmp_path):
    refs = tmp_path / "refs"
    refs.mkdir()
    for index in range(3):
        _ref(refs, f"{index + 1}.png")
    result = resolve(
        tmp_path,
        name="demo",
        sample_reference_dir=str(refs),
        sample_pairing="matrix",
        sample_prompts=["a", "b", "c", "d"],
        sample_max_outputs=10,
    )
    assert result["sample_outputs_per_epoch"] == 10
    assert len(result["resolved_sample_references"]) == 10
    assert any("exceeds sample_max_outputs=10" in warning
               for warning in result["sample_warnings"])


def test_one_to_one_mismatch_uses_the_shorter_side(tmp_path):
    refs = tmp_path / "refs"
    refs.mkdir()
    _ref(refs, "1.png")
    _ref(refs, "2.png")
    result = resolve(
        tmp_path,
        name="demo",
        sample_reference_dir=str(refs),
        sample_pairing="one_to_one",
        sample_prompts=["a", "b", "c", "d"],
    )
    assert result["sample_outputs_per_epoch"] == 2
    assert "only 2 of 4 prompts will be used" in result["sample_warnings"]


def test_missing_reference_caption_falls_back_to_the_prompt(tmp_path):
    refs = tmp_path / "refs"
    refs.mkdir()
    _ref(refs, "1.png")
    _ref(refs, "2.png")
    (refs / "1.txt").write_text("first edit")
    result = resolve(
        tmp_path,
        name="demo",
        sample_reference_dir=str(refs),
        sample_pairing="one_to_one",
        sample_use_ref_captions=True,
        sample_prompts=["fallback one", "fallback two"],
    )
    assert [item["prompt"] for item in result["resolved_sample_references"]] == [
        "first edit", "fallback two",
    ]
    assert any("missing same-name .txt" in warning for warning in result["sample_warnings"])


def test_default_is_one_control_reference_and_first_only(tmp_path):
    control = tmp_path / "dataset" / "demo" / "_control"
    control.mkdir(parents=True)
    _ref(control, "0000.png")
    result = resolve(tmp_path, name="demo", sample_prompts=["portrait"])
    assert result["explicit"] is False
    assert result["sample_pairing"] == "first_only"
    assert result["sample_outputs_per_epoch"] == 1
    assert len(result["resolved_sample_references"]) == 1
    assert result["resolved_sample_references"][0]["ref"] == "0000.png"


def test_dataset_source_and_zip_keep_caption_files(tmp_path):
    raw = tmp_path / "raw" / "refs"
    raw.mkdir(parents=True)
    _ref(raw, "1.png")
    (raw / "1.txt").write_text("edit one")
    result = resolve(
        tmp_path,
        name="demo",
        sample_reference_dataset="refs",
        sample_pairing="one_to_one",
        sample_use_ref_captions=True,
    )
    archive = tmp_path / "refs.zip"
    build_zip(result["upload_paths"], archive)
    with zipfile.ZipFile(archive) as zipped:
        assert sorted(zipped.namelist()) == ["1.png", "1.txt"]


def test_explicit_reference_order_matches_fizgig_sorted_folder_scan(tmp_path):
    refs = tmp_path / "refs"
    refs.mkdir()
    _ref(refs, "b.png")
    _ref(refs, "a.png")

    result = resolve(
        tmp_path,
        name="demo",
        sample_references=[str(refs / "b.png"), str(refs / "a.png")],
        sample_prompts=["B edit", "A edit"],
        sample_pairing="one_to_one",
    )

    # Fizgig scans --sample_reference_dir with sorted(os.listdir()).  Keep the
    # positional prompt attached to its reference while moving both into that
    # order, so remote pairing cannot cross over.
    assert [item["ref"] for item in result["resolved_sample_references"]] == [
        "a.png", "b.png"]
    assert [item["prompt"] for item in result["resolved_sample_references"]] == [
        "A edit", "B edit"]
    assert result["prompts"] == ["A edit", "B edit"]
    assert result["sample_references"] == [str(refs / "a.png"), str(refs / "b.png")]


def test_imported_include_txt_captions_feed_sample_references(tmp_path):
    source = tmp_path / "sampling"
    source.mkdir()
    (source / "1.png").write_bytes(make_png())
    (source / "1.txt").write_text("first edit\n", encoding="utf-8")
    (source / "2.png").write_bytes(make_png(color=(20, 80, 40)))
    (source / "2.txt").write_text("second edit\n", encoding="utf-8")
    (source / "orphan.txt").write_text("not imported\n", encoding="utf-8")

    summary = import_dir(source, tmp_path / "raw" / "refs", include_txt=True)
    assert summary["imported"] == 2 and summary["txt_files"] == 2

    result = resolve(
        tmp_path,
        name="demo",
        sample_reference_dataset="refs",
        sample_pairing="one_to_one",
        sample_use_ref_captions=True,
    )

    assert [item["ref"] for item in result["resolved_sample_references"]] == [
        "1.png", "2.png",
    ]
    assert [item["prompt"] for item in result["resolved_sample_references"]] == [
        "first edit", "second edit",
    ]
    assert not any("missing same-name .txt" in warning
                   for warning in result["sample_warnings"])


def test_training_dataset_control_folder_can_be_the_reference_source(tmp_path):
    dataset = tmp_path / "dataset" / "demo"
    (dataset / "_control").mkdir(parents=True)
    _ref(dataset / "_control", "0000.png")
    _ref(dataset, "0001.png")
    result = resolve(
        tmp_path, name="demo", control_dataset="demo_start",
        sample_reference_dataset="demo", sample_pairing="first_only",
        sample_prompts=["edit"],
    )
    assert result["resolved_sample_references"][0]["ref"] == "0000.png"
