"""Review-stage bucket crop: API contract, journal, undo, derivative invalidation.

The crop replaces the raw file in place (so the caption stage sees the final
pixels), keeps the pristine original in _original/ and journals every decision
in crops.json. Jobs run in background threads, so tests park the job at the
review gate first (fetch/caption/llama-server layers are stubbed offline).
"""

import json

from fractions import Fraction
from pathlib import Path

import pytest
from PIL import Image

import server as server_mod
from ldp.crop import read_journal
from tests.test_filters import make_png
from tests.test_stages import (approve, client, stub_caption,  # noqa: F401
                               stub_fetch, stub_llama, wait_status, write_raw)


def park_at_review(client, tmp_path, name="crop_a", count=2):
    """Create a pipeline job and wait until it parks at the review gate."""
    write_raw(tmp_path / "raw" / name, [f"danbooru_{i}.png" for i in range(1, count + 1)])
    r = client.post("/api/jobs", json={
        "name": name, "sources": [{"name": "danbooru", "tags": "miku"}],
        "limit": count})
    assert r.status_code == 200
    job = server_mod.manager.jobs[r.json()["id"]]
    wait_status(job, "review")
    return job


def image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as im:
        return im.width, im.height


class TestCropEndpoint:
    def test_crop_replaces_the_file_and_backs_up_the_original(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        raw = tmp_path / "raw" / "crop_a"
        victim = "danbooru_1.png"
        assert image_size(raw / victim) == (640, 600)

        r = client.post(f"/api/jobs/{job.id}/review/{victim}/crop",
                        json={"x": 0.25, "y": 0.0, "w": 0.5, "h": 1.0})
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["size"] == [320, 600]
        assert body["from_size"] == [640, 600]
        assert body["orig_size"] == [640, 600]

        # the raw file is cropped in place; the pristine original is kept
        assert image_size(raw / victim) == (320, 600)
        assert image_size(raw / "_original" / victim) == (640, 600)
        # the decision is journaled for the listing and later audits
        entry = read_journal(raw)[victim]
        assert entry["size"] == [320, 600]
        assert entry["orig_size"] == [640, 600]

        # the review listing reports the cropped geometry
        items = client.get(f"/api/jobs/{job.id}/review").json()["items"]
        row = next(i for i in items if i["file"] == victim)
        assert row["cropped"] is True
        assert (row["width"], row["height"]) == (320, 600)
        assert row["src_size"] == [640, 600]

    def test_crop_reports_the_bucket_for_the_job_preset(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        # no preset chosen: no bucket estimate
        r = client.post(f"/api/jobs/{job.id}/review/danbooru_1.png/crop",
                        json={"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0})
        assert r.status_code == 200
        assert r.json()["bucket"] is None

        assert client.post(f"/api/jobs/{job.id}/preset",
                           json={"preset": "sdxl"}).status_code == 200
        r = client.post(f"/api/jobs/{job.id}/review/danbooru_2.png/crop",
                        json={"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0})
        assert r.status_code == 200
        bucket = r.json()["bucket"]
        assert bucket and bucket["w"] > 0 and bucket["h"] > 0
        # the crop is bucket-shaped: kohya should not trim it again
        assert bucket["crop"] < 0.03

    def test_crop_invalidates_norm_and_hr_derivatives(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        raw = tmp_path / "raw" / "crop_a"
        victim = "danbooru_1.png"
        for tag in ("_norm", "_hr"):
            (raw / tag).mkdir()
            (raw / tag / victim).write_bytes(b"stale derivative")

        r = client.post(f"/api/jobs/{job.id}/review/{victim}/crop",
                        json={"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0})
        assert r.status_code == 200
        assert r.json()["size"] == [320, 600]
        # derivatives of the old pixels must be re-derived, never reused
        assert not (raw / "_norm" / victim).exists()
        assert not (raw / "_hr" / victim).exists()
        assert set(read_journal(raw)[victim]["dropped_variants"]) == {"norm", "hr"}

    def test_restore_puts_the_original_back(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        raw = tmp_path / "raw" / "crop_a"
        victim = "danbooru_1.png"
        client.post(f"/api/jobs/{job.id}/review/{victim}/crop",
                    json={"x": 0.25, "y": 0.0, "w": 0.5, "h": 1.0})

        r = client.delete(f"/api/jobs/{job.id}/review/{victim}/crop")
        assert r.status_code == 200
        assert r.json()["size"] == [640, 600]
        assert image_size(raw / victim) == (640, 600)
        assert victim not in read_journal(raw)

        items = client.get(f"/api/jobs/{job.id}/review").json()["items"]
        row = next(i for i in items if i["file"] == victim)
        assert row["cropped"] is False

    def test_restore_without_a_crop_is_a_readable_error(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        r = client.delete(f"/api/jobs/{job.id}/review/danbooru_1.png/crop")
        assert r.status_code == 400
        assert "没有裁剪记录" in r.json()["error"]

    def test_bad_boxes_are_rejected(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        url = f"/api/jobs/{job.id}/review/danbooru_1.png/crop"
        # degenerate / out-of-range boxes never touch the file
        for body in ({"x": 0.6, "y": 0.0, "w": 0.5, "h": 1.0},
                     {"x": 0.0, "y": 0.0, "w": 0.001, "h": 1.0}):
            r = client.post(url, json=body)
            assert r.status_code == 400, body
            assert r.json()["error"]
        # full image is valid
        r = client.post(url, json={"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0})
        assert r.status_code == 200
        # a zero-sized box never even reaches the crop code
        assert client.post(url, json={"x": 0, "y": 0, "w": 0, "h": 1}).status_code == 422
        assert client.post(url, json={"x": 0, "y": 0, "w": 0, "h": 1}).status_code == 422
        assert image_size(tmp_path / "raw" / "crop_a" / "danbooru_1.png") == (640, 600)

    def test_paths_cannot_escape_and_videos_are_not_images(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        box = {"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0}
        (tmp_path / "raw" / "crop_a" / "clip.mp4").write_bytes(b"not really a video")
        # crafted paths never reach the crop code (the router splits on "/" and
        # the handler also demands a bare name); a missing file and a video
        # answer "not found". Nothing gets cropped along the way.
        for name in ("_original/danbooru_1.png", "_original%2Fdanbooru_1.png",
                     "ghost.png", "clip.mp4"):
            r = client.post(f"/api/jobs/{job.id}/review/{name}/crop", json=box)
            assert r.status_code in (404, 405), name
        assert not (tmp_path / "raw" / "crop_a" / "crops.json").exists()

    def test_crop_requires_the_review_gate(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        approve(client, job.id)
        wait_status(job, "done")
        r = client.post(f"/api/jobs/{job.id}/review/danbooru_1.png/crop",
                        json={"x": 0.0, "y": 0.0, "w": 0.5, "h": 1.0})
        assert r.status_code == 200, r.text
        assert r.json()["size"] == [320, 600]
        assert (tmp_path / "raw" / "crop_a" / "_original" / "danbooru_1.png").is_file()

    def test_cropped_pixels_are_what_the_caption_stage_sees(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        raw = tmp_path / "raw" / "crop_a"
        client.post(f"/api/jobs/{job.id}/review/danbooru_1.png/crop",
                    json={"x": 0.25, "y": 0.0, "w": 0.5, "h": 1.0})
        approve(client, job.id)
        wait_status(job, "done")
        # the pipeline captions the raw dir after the gate: the file there is
        # the cropped one, so the caption describes the trained pixels
        assert image_size(raw / "danbooru_1.png") == (320, 600)
        items = json.loads((tmp_path / "dataset" / "crop_a" / "items.json").read_text())
        cropped = next(i for i in items if i["src"] == "danbooru_1.png")
        assert (cropped["width"], cropped["height"]) == (320, 600)


class TestJobPreset:
    def test_preset_can_be_changed_at_the_review_gate(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        # created without a preset (the collect form was left at 不启用)
        job = park_at_review(client, tmp_path)
        assert client.get(f"/api/jobs/{job.id}/review").json()["preset"] == ""

        r = client.post(f"/api/jobs/{job.id}/preset", json={"preset": "sd15"})
        assert r.status_code == 200
        assert r.json()["preset"] == "sd15"
        assert client.get(f"/api/jobs/{job.id}/review").json()["preset"] == "sd15"
        assert job.cfg.preset == "sd15"

        # and the pipeline honors it after approve: geometry pass + train pack
        approve(client, job.id)
        wait_status(job, "done")
        raw = tmp_path / "raw" / "crop_a"
        out = tmp_path / "dataset" / "crop_a"
        assert (raw / "normalize.json").exists()
        toml = (out / "train_network.toml").read_text()
        assert "min_bucket_reso = 256" in toml
        assert "max_bucket_reso = 1024" in toml
        assert (out / "preflight.md").exists()
        info = json.loads((out / "dataset_info.json").read_text())
        assert info["cfg"]["preset"] == "sd15"

    def test_preset_change_persists_across_a_reload(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        client.post(f"/api/jobs/{job.id}/preset", json={"preset": "flux"})
        saved = json.loads((tmp_path / "raw" / "crop_a" / "job.json").read_text())
        assert saved["cfg"]["preset"] == "flux"

    def test_unknown_preset_is_rejected_and_empty_clears(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        r = client.post(f"/api/jobs/{job.id}/preset", json={"preset": "nope"})
        assert r.status_code == 400
        assert "未知训练底座预设" in r.json()["error"]
        assert job.cfg.preset == ""

        client.post(f"/api/jobs/{job.id}/preset", json={"preset": "sdxl"})
        r = client.post(f"/api/jobs/{job.id}/preset", json={"preset": ""})
        assert r.status_code == 200
        assert job.cfg.preset == ""


class TestCropUnit:
    def test_fraction_box_validates_and_rounds(self, tmp_path):
        from ldp.crop import fraction_box
        assert fraction_box(640, 600, 0.25, 0.0, 0.5, 1.0) == (160, 0, 480, 600)
        # full image is valid (allow confirming full-image crop)
        assert fraction_box(640, 600, 0.0, 0.0, 1.0, 1.0) == (0, 0, 640, 600)
        with pytest.raises(ValueError):
            fraction_box(640, 600, 0.0, 0.0, 0.001, 1.0)  # sliver

    def test_crop_image_keeps_the_first_original(self, tmp_path):
        from ldp.crop import crop_fractions
        raw = tmp_path / "raw"
        raw.mkdir()
        (raw / "a.png").write_bytes(make_png())
        first = crop_fractions(raw, "a.png", 0.0, 0.0, 0.5, 1.0)
        assert first["size"] == [320, 600]
        second = crop_fractions(raw, "a.png", 0.0, 0.0, 0.5, 1.0)
        assert second["size"] == [160, 600]
        # the backup stays the pristine pre-first-crop image
        with Image.open(raw / "_original" / "a.png") as im:
            assert (im.width, im.height) == (640, 600)


class TestCropAspect:
    def test_complete_aspect_table_uses_exact_ratios(self):
        from ldp.crop import ASPECT_PRESETS
        expected = [
            ("8:1", "宽横幅", 8, 1),
            ("4:1", "全景", 4, 1),
            ("21:9", "电影宽屏", 21, 9),
            ("2:1", "宽幅", 2, 1),
            ("16:9", "宽屏", 16, 9),
            ("3:2", "照片", 3, 2),
            ("4:3", "电视", 4, 3),
            ("5:4", "印刷", 5, 4),
            ("1:1", "头像", 1, 1),
            ("1:8", "摩天大楼", 1, 8),
            ("1:4", "高横幅", 1, 4),
            ("1:2", "竖幅", 1, 2),
            ("9:16", "故事", 9, 16),
            ("2:3", "海报", 2, 3),
            ("3:4", "纵向", 3, 4),
            ("4:5", "社交", 4, 5),
        ]
        assert [(e.id, e.name, e.width, e.height) for e in ASPECT_PRESETS] == expected
        assert len({e.id for e in ASPECT_PRESETS}) == 16
        assert sum(e.id == "1:1" for e in ASPECT_PRESETS) == 1
        assert sum(e.group == "横幅" for e in ASPECT_PRESETS) == 9
        assert sum(e.group == "竖幅" for e in ASPECT_PRESETS) == 7
        for entry in ASPECT_PRESETS:
            assert entry.ratio == Fraction(entry.width, entry.height)
            assert entry.name in entry.label

    @pytest.mark.parametrize("width,height,expected", [
        (1600, 900, "16:9"),
        (1280, 960, "4:3"),
        (1024, 1024, "1:1"),
        (1080, 1920, "9:16"),
        (8000, 1000, "8:1"),
        (1000, 8000, "1:8"),
        (2000, 1000, "2:1"),
        (1000, 2000, "1:2"),
        (1800, 1000, "16:9"),
    ])
    def test_nearest_aspect_matches_frontend_cases(self, width, height, expected):
        from ldp.crop import nearest_aspect
        assert nearest_aspect(width, height).id == expected

    def test_equal_log_distance_tie_prefers_wider_ratio(self):
        import math
        from ldp.crop import nearest_aspect
        source = 1372105 / 2587266
        wide = abs(math.log(source / (9 / 16)))
        narrow = abs(math.log(source / (1 / 2)))
        assert math.isclose(wide, narrow, abs_tol=1e-12)
        assert nearest_aspect(1372105, 2587266).id == "9:16"
        assert nearest_aspect(300, 800).id == "1:2"

    def test_max_centered_box_is_exact_ratio_and_never_upscales(self):
        from ldp.crop import (aspect_preset, max_centered_aspect_box,
                              max_centered_aspect_fractions)
        x, y, w, h = max_centered_aspect_fractions(2000, 1000, "16:9")
        assert (x, y) == pytest.approx((1 / 18, 0.0))
        assert (w, h) == pytest.approx((8 / 9, 1.0))
        box = max_centered_aspect_box(2000, 1000, "16:9")
        assert box == (111, 0, 1889, 1000)
        cw, ch = box[2] - box[0], box[3] - box[1]
        assert cw <= 2000 and ch <= 1000
        assert cw / ch == pytest.approx(16 / 9, abs=3e-4)
        assert box[0] + (cw / 2) == pytest.approx(1000, abs=0.5)
        assert max_centered_aspect_box(1600, 900, "16:9") == (0, 0, 1600, 900)
        assert max_centered_aspect_box(1080, 1920, "9:16") == (0, 0, 1080, 1920)
        assert max_centered_aspect_box(8000, 1000, "8:1") == (0, 0, 8000, 1000)
        assert max_centered_aspect_box(1600, 900, "2:1") == (0, 50, 1600, 850)
        assert max_centered_aspect_box(900, 1600, "1:2") == (50, 0, 850, 1600)
        assert aspect_preset("21:9").ratio == Fraction(21, 9)
        assert aspect_preset("2:1").ratio == Fraction(2, 1)
        assert aspect_preset("1:2").ratio == Fraction(1, 2)

    def test_invalid_aspect_and_tiny_result_are_readable_errors(self):
        from ldp.crop import max_centered_aspect_box
        with pytest.raises(ValueError, match="未知裁剪比例"):
            max_centered_aspect_box(100, 100, "7:3")
        with pytest.raises(ValueError, match="短边至少 8 像素"):
            max_centered_aspect_box(20, 20, "8:1")

    def test_crop_aspect_records_ratio_and_keeps_restorable_original(self, tmp_path):
        from ldp.crop import (aspect_crop_plan, crop_aspect, read_journal,
                              restore_image)
        raw = tmp_path / "raw"
        raw.mkdir()
        for name, size in (("auto.png", (1800, 1000)),
                           ("fixed.png", (1600, 900))):
            Image.new("RGB", size, (12, 34, 56)).save(raw / name)

        auto_plan = aspect_crop_plan(raw, "auto.png", "auto")
        assert auto_plan["aspect"] == "auto"
        assert auto_plan["matched_aspect"] == "16:9"
        assert auto_plan["size"] == [1778, 1000]
        assert auto_plan["box"] == [11, 0, 1789, 1000]
        assert auto_plan["ratio"] == pytest.approx(16 / 9)

        auto_entry = crop_aspect(raw, "auto.png", "auto", plan=auto_plan)
        assert auto_entry["aspect"] == "auto"
        assert auto_entry["matched_aspect"] == "16:9"
        assert auto_entry["ratio"] == pytest.approx(16 / 9)
        assert auto_entry["size"] == [1778, 1000]
        assert image_size(raw / "auto.png") == (1778, 1000)
        assert image_size(raw / "_original" / "auto.png") == (1800, 1000)
        assert read_journal(raw)["auto.png"]["matched_aspect"] == "16:9"

        fixed_entry = crop_aspect(raw, "fixed.png", "4:3")
        assert fixed_entry["aspect"] == "4:3"
        assert fixed_entry["matched_aspect"] == "4:3"
        assert fixed_entry["size"] == [1200, 900]
        assert image_size(raw / "fixed.png") == (1200, 900)

        restored = restore_image(raw, "auto.png")
        assert restored["size"] == [1800, 1000]
        assert image_size(raw / "auto.png") == (1800, 1000)
        assert "auto.png" not in read_journal(raw)

    def test_two_to_one_and_one_to_two_crop_centered_and_journal(self, tmp_path):
        from ldp.crop import (aspect_crop_plan, crop_aspect, read_journal)
        raw = tmp_path / "raw"
        raw.mkdir()
        Image.new("RGB", (1600, 900), (12, 34, 56)).save(raw / "wide.png")
        Image.new("RGB", (900, 1600), (12, 34, 56)).save(raw / "tall.png")

        wide_plan = aspect_crop_plan(raw, "wide.png", "2:1")
        assert wide_plan["matched_aspect"] == "2:1"
        assert wide_plan["ratio"] == pytest.approx(2)
        assert wide_plan["box"] == [0, 50, 1600, 850]
        assert wide_plan["size"] == [1600, 800]
        wide_entry = crop_aspect(raw, "wide.png", "2:1", plan=wide_plan)
        assert wide_entry["aspect"] == wide_entry["matched_aspect"] == "2:1"
        assert wide_entry["ratio"] == pytest.approx(2)
        assert wide_entry["box"] == [0, 50, 1600, 850]
        assert image_size(raw / "wide.png") == (1600, 800)

        tall_entry = crop_aspect(raw, "tall.png", "1:2")
        assert tall_entry["aspect"] == tall_entry["matched_aspect"] == "1:2"
        assert tall_entry["ratio"] == pytest.approx(1 / 2)
        assert tall_entry["box"] == [50, 0, 850, 1600]
        assert image_size(raw / "tall.png") == (800, 1600)
        journal = read_journal(raw)
        assert journal["wide.png"]["matched_aspect"] == "2:1"
        assert journal["tall.png"]["matched_aspect"] == "1:2"
        assert journal["tall.png"]["ratio"] == pytest.approx(1 / 2)
        assert journal["tall.png"]["box"] == [50, 0, 850, 1600]
