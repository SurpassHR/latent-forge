"""Geometry stage (normalize), training-base presets and the kohya training pack."""

import json

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import server as server_mod
from ldp import normalize as norm_mod
from ldp import presets as preset_mod
from ldp import trainpack
from ldp.build import build_dataset
from tests.test_filters import make_png


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def _bordered(size=(400, 300), border=10, inner=None):
    """White canvas with a coloured block in the middle (a fake scan border)."""
    img = Image.new("RGB", size, (255, 255, 255))
    inner = inner or (size[0] - 2 * border, size[1] - 2 * border)
    box = (border, border, border + inner[0], border + inner[1])
    img.paste(Image.new("RGB", inner, (30, 90, 200)), box)
    return img


def _write(path: Path, img: Image.Image, fmt: str = "PNG"):
    img.save(path, format=fmt)


class TestPresets:
    def test_unknown_or_empty_falls_back_to_default(self):
        assert preset_mod.resolve("").id == preset_mod.DEFAULT_PRESET
        assert preset_mod.resolve("nope").id == preset_mod.DEFAULT_PRESET
        assert preset_mod.resolve("SD15").id == "sd15"
        assert not preset_mod.is_known("")
        assert preset_mod.is_known("flux")
        assert preset_mod.is_known("krea2")
        assert preset_mod.resolve("krea2").upscale_short_edge == 1536

    def test_bucket_values_are_multiples_of_the_step(self):
        for preset in preset_mod.PRESETS.values():
            assert preset.bucket_min % preset.bucket_steps == 0
            assert preset.bucket_max % preset.bucket_steps == 0
            assert preset.bucket_min <= preset.resolution <= preset.bucket_max

    def test_upscale_gate_only_touches_below_training_resolution(self):
        sdxl = preset_mod.resolve("sdxl")
        assert preset_mod.upscale_decision(sdxl, 512, 768)[0] is True
        assert preset_mod.upscale_decision(sdxl, 512, 768)[1] == sdxl.upscale_short_edge
        assert preset_mod.upscale_decision(sdxl, 1024, 1024)[0] is False
        assert preset_mod.upscale_decision(sdxl, 2000, 1500)[0] is False
        assert preset_mod.upscale_decision(sdxl, 0, 0)[0] is False


class TestNormalize:
    def test_trims_border_and_caps_long_edge(self, tmp_path):
        raw = tmp_path / "raw_a"
        raw.mkdir()
        _write(raw / "bordered.png", _bordered())
        _write(raw / "huge.png", Image.effect_noise((4000, 3000), 64).convert("RGB"))
        _write(raw / "small.png", Image.effect_noise((300, 200), 64).convert("RGB"))

        preset = preset_mod.resolve("sd15")  # long edge cap = 1024
        summary = norm_mod.normalize_dir(raw, preset)

        trimmed = Image.open(raw / "_norm" / "bordered.png")
        assert trimmed.size[0] < 400 and trimmed.size[1] < 300  # margin gone (±1% margin)
        assert trimmed.size[0] >= 380 and trimmed.size[1] >= 280
        capped = Image.open(raw / "_norm" / "huge.png")
        assert max(capped.size) == preset.bucket_max
        # never upscale: a small image is left alone and stays a source variant
        assert not (raw / "_norm" / "small.png").exists()
        assert summary["normalized"] == 2 and summary["unchanged"] == 1
        journal = json.loads((raw / "normalize.json").read_text())
        assert journal["files"]["bordered.png"]["actions"] == ["trim-border"]
        assert journal["files"]["huge.png"]["actions"] == ["cap-long-edge:1024"]
        assert norm_mod.variant_for(raw, "small.png")[1] == "src"
        assert norm_mod.variant_for(raw, "huge.png")[1] == "norm"

    def test_a_tiny_subject_on_a_huge_canvas_is_not_trimmed(self, tmp_path):
        # sanity guard: a "border" that covers most of the image is not a
        # border, it is content — leave it alone and let preflight flag it
        raw = tmp_path / "raw_guard"
        raw.mkdir()
        _write(raw / "tiny.png", _bordered(size=(400, 300), border=170, inner=(60, 60)))
        summary = norm_mod.normalize_dir(raw, preset_mod.resolve("sd15"))
        assert summary["unchanged"] == 1
        assert not (raw / "_norm" / "tiny.png").exists()

    def test_idsempotent_and_overwrite(self, tmp_path):
        raw = tmp_path / "raw_b"
        raw.mkdir()
        _write(raw / "img.png", _bordered())
        preset = preset_mod.resolve("sdxl")
        first = norm_mod.normalize_dir(raw, preset)
        assert first["normalized"] == 1
        mtime = (raw / "_norm" / "img.png").stat().st_mtime_ns
        second = norm_mod.normalize_dir(raw, preset)
        assert second["cached"] == 1 and second["normalized"] == 0
        assert (raw / "_norm" / "img.png").stat().st_mtime_ns == mtime
        norm_mod.normalize_dir(raw, preset, overwrite=True)
        assert (raw / "_norm" / "img.png").stat().st_mtime_ns != mtime

    def test_flattens_alpha_masks(self, tmp_path):
        raw = tmp_path / "raw_c"
        raw.mkdir()
        img = Image.new("RGBA", (200, 200), (255, 0, 0, 0))  # fully transparent
        img.paste(Image.new("RGBA", (100, 100), (0, 128, 255, 255)), (50, 50))
        img.save(raw / "alpha.png")

        norm_mod.normalize_dir(raw, preset_mod.resolve("sd15"))
        out = Image.open(raw / "_norm" / "alpha.png")
        assert out.mode == "RGB"
        # transparent margin trimmed too (± the 1% safety margin)
        assert 100 <= out.size[0] <= 106 and 100 <= out.size[1] <= 106

    def test_hr_variant_wins_over_norm(self, tmp_path):
        raw = tmp_path / "raw_d"
        raw.mkdir()
        _write(raw / "img.png", _bordered())
        (raw / "_norm").mkdir()
        _write(raw / "_norm" / "img.png", Image.new("RGB", (50, 50), (1, 2, 3)))
        (raw / "_hr").mkdir()
        _write(raw / "_hr" / "img.png", Image.new("RGB", (77, 77), (9, 9, 9)))
        path, tag = norm_mod.variant_for(raw, "img.png")
        assert tag == "hr" and path.parent.name == "_hr"
        assert norm_mod.variant_counts(raw) == {"src": 0, "norm": 0, "hr": 1}


class TestBuildRecordsShippedSize:
    def test_items_json_describes_the_variant_pixels(self, tmp_path):
        raw = tmp_path / "raw_size"
        raw.mkdir()
        _write(raw / "a.png", Image.new("RGB", (640, 480), (10, 10, 10)))
        (raw / "_norm").mkdir()
        _write(raw / "_norm" / "a.png", Image.new("RGB", (320, 200), (10, 10, 10)))
        (raw / "meta.jsonl").write_text(json.dumps(
            {"file": "a.png", "tags": ["1girl"], "source": "danbooru",
             "width": 640, "height": 480}) + "\n")
        out = tmp_path / "dataset" / "sized"
        build_dataset(raw, out, trigger="t")
        item = json.loads((out / "items.json").read_text())[0]
        assert item["variant"] == "norm"
        assert (item["width"], item["height"]) == (320, 200)  # not the meta.jsonl size
        with Image.open(out / item["file"]) as im:
            assert im.size == (item["width"], item["height"])


class TestBuildUsesDerivative:
    def test_dataset_gets_the_normalized_pixels(self, tmp_path):
        raw = tmp_path / "raw_e"
        raw.mkdir()
        _write(raw / "a.png", Image.effect_noise((640, 600), 64).convert("RGB"))
        (raw / "meta.jsonl").write_text(json.dumps(
            {"file": "a.png", "tags": ["1girl"], "source": "danbooru"}) + "\n")
        (raw / "_norm").mkdir()
        _write(raw / "_norm" / "a.png", Image.new("RGB", (256, 128), (7, 8, 9)))

        out = tmp_path / "dataset" / "demo"
        build_dataset(raw, out, trigger="t")
        items = json.loads((out / "items.json").read_text())
        assert items[0]["variant"] == "norm"
        assert items[0]["src"] == "a.png"
        copied = Image.open(out / items[0]["file"])
        assert copied.size == (256, 128)


class TestTrainPack:
    def test_train_config_has_bucket_options(self, tmp_path):
        preset = preset_mod.resolve("sdxl")
        path = trainpack.write_train_config(tmp_path, preset, num_repeats=5, batch_size=2,
                                            tag_dropout=0.1, random_crop=True)
        text = path.read_text()
        assert "[general]" in text and "[[datasets]]" in text
        assert "[[datasets.subsets]]" in text
        assert f"resolution = {preset.resolution}" in text
        assert f"min_bucket_reso = {preset.bucket_min}" in text
        assert f"max_bucket_reso = {preset.bucket_max}" in text
        assert f"bucket_reso_steps = {preset.bucket_steps}" in text
        assert "enable_bucket = true" in text
        assert "num_repeats = 5" in text
        assert "batch_size = 2" in text
        assert "caption_tag_dropout_rate = 0.1" in text
        assert "random_crop = true" in text
        assert f"image_dir = '{tmp_path.resolve()}'" in text

    def test_preflight_flags_missing_captions_and_duplicates(self, tmp_path):
        ds = tmp_path / "ds"
        ds.mkdir()
        _write(ds / "0000.png", Image.new("RGB", (512, 512), (10, 20, 30)))
        _write(ds / "0001.png", Image.new("RGB", (512, 512), (10, 20, 30)))  # same md5
        (ds / "0000.txt").write_text("miku, 1girl\n")
        (ds / "0001.txt").write_text("")  # empty caption
        (ds / "items.json").write_text(json.dumps([
            {"file": "0000.png", "src": "a.png", "tags": ["1girl"], "caption": "miku, 1girl"},
            {"file": "0001.png", "src": "b.png", "tags": ["1girl"], "caption": ""},
        ]))
        report = trainpack.preflight(ds, preset_mod.resolve("sdxl"), trigger="miku")
        assert report["images"] == 2
        assert report["duplicate_groups"] == 1
        assert report["captions"]["coverage"] == 0.5
        assert report["captions"]["trigger_first"] == 1.0  # of the captioned one
        assert any("md5" in w for w in report["warnings"])
        assert any("caption" in w for w in report["warnings"])
        md = trainpack.report_markdown(report)
        assert "训练前自检报告" in md and "md5" in md

    def test_preflight_reports_corrupt_files_and_bucket_crop(self, tmp_path):
        ds = tmp_path / "ds2"
        ds.mkdir()
        (ds / "0000.png").write_bytes(b"not an image at all")
        _write(ds / "0001.png", Image.new("RGB", (4096, 512), (5, 5, 5)))  # 8:1 panorama
        (ds / "0001.txt").write_text("miku\n")
        report = trainpack.preflight(ds, preset_mod.resolve("sd15"))
        assert report["status"] == "fail"
        assert len(report["corrupt"]) == 1
        assert report["bucket"]["crop_max"] > 0.03  # a panorama cannot fit a square bucket

    def test_write_pack_creates_all_artifacts(self, tmp_path):
        ds = tmp_path / "ds3"
        ds.mkdir()
        _write(ds / "0000.png", Image.new("RGB", (600, 600), (10, 10, 10)))
        (ds / "0000.txt").write_text("miku\n")
        report = trainpack.write_pack(ds, preset_mod.resolve("sd15"), trigger="miku")
        assert (ds / "train_network.toml").is_file()
        assert (ds / "preflight.json").is_file()
        assert (ds / "preflight.md").is_file()
        assert report["train_config"] == "train_network.toml"
        assert json.loads((ds / "preflight.json").read_text())["images"] == 1

    def test_trigger_check_reads_the_txt_the_trainer_actually_gets(self, tmp_path):
        """items.json keeps the bare caption; the .txt carries the trigger."""
        raw = tmp_path / "raw"
        raw.mkdir()
        _write(raw / "a.png", Image.new("RGB", (600, 600), (10, 10, 10)))
        (raw / "captions.json").write_text(json.dumps(
            {"a.png": {"caption": "a girl in a red coat", "mode": "long"}}))
        ds = tmp_path / "ds_trigger"
        build_dataset(raw, ds, trigger="mt_test")
        assert (ds / "0000.txt").read_text().startswith("mt_test,")

        report = trainpack.write_pack(ds, preset_mod.resolve("sd15"),
                                      raw_dir=raw, trigger="mt_test")
        assert report["captions"]["trigger_first"] == 1.0
        assert not [w for w in report["warnings"] if "触发词" in w]


class TestPresetApi:
    def test_preset_list_endpoint(self, client):
        body = client.get("/api/presets").json()
        ids = [p["id"] for p in body["presets"]]
        assert body["default"] in ids and {"sd15", "sdxl", "flux"} <= set(ids)
        assert all("resolution" in p for p in body["presets"])

    def test_unknown_preset_is_rejected_on_job_create(self, client):
        r = client.post("/api/jobs", json={
            "name": "bad_preset", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 1, "preset": "sd99"})
        assert r.status_code == 400 and "预设" in r.json()["error"]
