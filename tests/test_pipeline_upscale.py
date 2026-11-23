"""The pipeline's automatic upscale step: caption → 等比放大 → build.

Opt-in (JobConfig.upscale) and best-effort: a missing preset or an unreachable
ComfyUI logs why the step skipped and the flow still assembles the reviewed
set. The results land in ``_hr/`` and win at build time — sourced from the
geometry-normalized copy when there is one, so the normalize pass is never
thrown away. The step runs against the stub ComfyUI HTTP server from
tests.test_upscale (no GPU, no network).
"""

import json

from PIL import Image

import server as server_mod
from ldp import normalize as norm_mod
from ldp import presets as preset_mod
from ldp import upscale as up_mod
from tests.test_filters import make_png
from tests.test_stages import (client, mark_crop_done,  # noqa: F401
                               stub_caption, stub_fetch, stub_llama,
                               wait_status)
from tests.test_upscale import stub_comfy  # noqa: F401


def start_job(client, tmp_path, name="ups_a", count=2, **cfg_extra):
    """Create a pipeline job (upscale flagged as requested) and park it at review."""
    r = client.post("/api/jobs", json={
        "name": name,
        "sources": [{"name": "danbooru", "tags": "miku"}],
        "limit": count,
        **cfg_extra,
    })
    assert r.status_code == 200
    job = server_mod.manager.jobs[r.json()["id"]]
    wait_status(job, "review")
    return job


def approve(client, job):
    mark_crop_done(client, job)  # 审核门禁：打标前先在裁剪页标记完成
    r = client.post(f"/api/jobs/{job.id}/review",
                    json={"rejected": [], "action": "approve"})
    assert r.status_code == 200


def job_log(job) -> str:
    return "\n".join(ev.get("message", "") for ev in job.events
                     if ev.get("message"))


class TestPipelineUpscaleStep:
    def test_step_runs_between_caption_and_build(self, client, tmp_path,
                                                 stub_fetch, stub_caption,
                                                 stub_llama, stub_comfy):
        url, state = stub_comfy
        (tmp_path / "ui_settings.json").write_text(json.dumps({"comfyuiUrl": url}))
        job = start_job(client, tmp_path, upscale=True)
        # the training base is picked at the review gate (the collect form no
        # longer asks for one) and the step targets whatever it says
        assert client.post(f"/api/jobs/{job.id}/preset",
                           json={"preset": "sdxl"}).status_code == 200
        approve(client, job)
        wait_status(job, "done")

        raw = tmp_path / "raw" / "ups_a"
        # the gated images went through ComfyUI into _hr/
        assert (raw / "_hr" / "danbooru_1.png").is_file()
        assert (raw / "_hr" / "danbooru_2.png").is_file()
        assert state["resolution"] == preset_mod.resolve("sdxl").upscale_short_edge
        # and build shipped the upscaled pixels
        items = json.loads((tmp_path / "dataset" / "ups_a" / "items.json").read_text())
        assert [i["variant"] for i in items] == ["hr", "hr"]
        log = job_log(job)
        assert "等比放大完成" in log
        # the step really sits before assembling
        ups = next(i for i, ev in enumerate(job.events)
                   if ev.get("type") == "upscale_start")
        build = next(i for i, ev in enumerate(job.events)
                     if ev.get("type") == "build_start")
        assert ups < build

    def test_unreachable_comfyui_is_a_logged_skip(self, client, tmp_path,
                                                  stub_fetch, stub_caption,
                                                  stub_llama):
        (tmp_path / "ui_settings.json").write_text(
            json.dumps({"comfyuiUrl": "http://127.0.0.1:1"}))
        job = start_job(client, tmp_path, upscale=True)
        assert client.post(f"/api/jobs/{job.id}/preset",
                           json={"preset": "sdxl"}).status_code == 200
        approve(client, job)
        # the reviewed set survives an unavailable external GPU
        wait_status(job, "done")
        raw = tmp_path / "raw" / "ups_a"
        assert not (raw / "_hr_src").exists()
        log = job_log(job)
        assert "等比放大跳过" in log and "ComfyUI 不可达" in log
        assert (tmp_path / "dataset" / "ups_a" / "items.json").is_file()

    def test_missing_preset_is_a_logged_skip(self, client, tmp_path,
                                             stub_fetch, stub_caption,
                                             stub_llama):
        job = start_job(client, tmp_path, upscale=True)
        approve(client, job)
        wait_status(job, "done")
        raw = tmp_path / "raw" / "ups_a"
        assert not (raw / "_hr_src").exists()
        assert "等比放大跳过：未选训练底座" in job_log(job)

    def test_plain_jobs_never_touch_the_step(self, client, tmp_path,
                                             stub_fetch, stub_caption,
                                             stub_llama):
        job = start_job(client, tmp_path)          # no upscale flag
        assert client.post(f"/api/jobs/{job.id}/preset",
                           json={"preset": "sdxl"}).status_code == 200
        approve(client, job)
        wait_status(job, "done")
        assert not (tmp_path / "raw" / "ups_a" / "_hr_src").exists()
        assert "等比放大" not in job_log(job)


class TestVariantChaining:
    def test_plan_and_worker_use_the_normalized_copy(self, tmp_path, stub_comfy):
        url, _state = stub_comfy
        raw = tmp_path / "raw"
        (raw / "_norm").mkdir(parents=True)
        # alone the source needs no upscale (short edge 1400 ≥ 1024) — the
        # trimmed normalized copy does (800x560), and that is what counts
        Image.new("RGB", (2000, 1400), (12, 34, 56)).save(raw / "big.png")
        Image.new("RGB", (800, 560), (12, 34, 56)).save(raw / "_norm" / "big.png")
        plan = up_mod.plan_upscale(raw, preset_mod.resolve("sdxl"))
        entry = {e["file"]: e for e in plan["entries"]}["big.png"]
        assert entry["needed"] is True
        assert entry["src_variant"] == "norm"
        assert entry["size"] == [800, 560]

        summary = up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"),
                                     client=up_mod.ComfyUIClient(url))
        assert summary["upscaled"] == 1
        manifest = json.loads((raw / "_hr" / "manifest.json").read_text())
        record = manifest["files"]["big.png"]
        assert record["src_variant"] == "norm"
        assert record["src_size"] == [800, 560]

    def test_geometry_rerun_drops_stale_upsc(self, tmp_path):
        raw = tmp_path / "raw"
        (raw / "_hr").mkdir(parents=True)
        # white canvas with a red centre: a trimmable 20px border
        img = Image.new("RGB", (200, 200), (255, 255, 255))
        img.paste(Image.new("RGB", (160, 160), (200, 30, 40)), (20, 20))
        img.save(raw / "a.png")
        (raw / "_hr" / "a.png").write_bytes(b"stale upscale of older pixels")

        summary = norm_mod.normalize_dir(raw, preset_mod.resolve("sdxl"))
        assert summary["normalized"] == 1
        # build prefers _hr, so a derivative of the old pixels must not survive
        assert not (raw / "_hr" / "a.png").exists()
        entry = json.loads((raw / "normalize.json").read_text())["files"]["a.png"]
        assert entry["dropped_hr"] is True

    def test_variant_for_falls_back_to_the_source(self, tmp_path):
        raw = tmp_path / "raw"
        raw.mkdir()
        (raw / "x.png").write_bytes(make_png())
        assert norm_mod.variant_for(raw, "x.png")[1] == "src"
