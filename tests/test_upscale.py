"""Upscale stage: gating, the ComfyUI client contract, and idempotent landing.

Everything runs against a stub ComfyUI HTTP server (no GPU, no network), so the
whole /upload/image -> /prompt -> /history -> /view contract is exercised.
"""

import http.server
import io
import json
import threading
import time

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import server as server_mod
from ldp import presets as preset_mod
from ldp import upscale as up_mod


class _StubComfy(http.server.BaseHTTPRequestHandler):
    """Minimal ComfyUI: system_stats, upload/image, prompt, history, view."""

    state: dict = {}

    def log_message(self, *args):  # keep pytest output clean
        pass

    def _json(self, body: dict, code: int = 200):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        _StubComfy.state.setdefault("auth", []).append(self.headers.get("Authorization"))
        if self.path.startswith("/system_stats"):
            return self._json({"devices": [{"name": "stub-gpu", "vram_total": 24 * 2**30}]})
        if self.path.startswith("/history/"):
            prompt_id = self.path.rsplit("/", 1)[-1]
            return self._json({prompt_id: {
                "status": {"status_str": "success"},
                "outputs": {"5": {"images": [{"filename": f"lds_{prompt_id}.png",
                                              "subfolder": "", "type": "output"}]}},
            }})
        if self.path.startswith("/view"):
            return self._png()
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if self.path.startswith("/upload/image"):
            name = "uploaded.png"
            marker = b'filename="'
            if marker in raw:
                name = raw.split(marker, 1)[1].split(b'"', 1)[0].decode()
            _StubComfy.state.setdefault("uploads", []).append(name)
            return self._json({"name": name, "subfolder": "lds"})
        if self.path.startswith("/prompt"):
            body = json.loads(raw.decode())
            workflow = body["prompt"]
            _StubComfy.state.setdefault("workflows", []).append(workflow)
            # the built-in graph is a single SeedVR2 node; a custom export has
            # no fixed shape, so fall back to whatever it declares (or 256)
            reso = (workflow.get("4") or {}).get("inputs", {}).get("resolution")
            if reso is None:
                reso = next((n["inputs"].get("resolution") for n in workflow.values()
                             if isinstance(n, dict)
                             and isinstance(n.get("inputs"), dict)
                             and n["inputs"].get("resolution")), 256)
            _StubComfy.state["resolution"] = reso
            prefix = (workflow.get("5") or {}).get("inputs", {}).get("filename_prefix")
            if prefix is None:
                prefix = next((n["inputs"].get("filename_prefix") for n in workflow.values()
                               if isinstance(n, dict) and n.get("class_type") == "SaveImage"), "")
            _StubComfy.state["prefix"] = prefix
            _StubComfy.state["prompt_id"] = "p1"
            return self._json({"prompt_id": "p1"})
        return self._json({"error": "not found"}, 404)

    def _png(self):
        reso = int(_StubComfy.state.get("resolution") or 256)
        buf = io.BytesIO()
        Image.new("RGB", (reso, reso), (12, 34, 56)).save(buf, format="PNG")
        raw = buf.getvalue()
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def stub_comfy():
    _StubComfy.state = {}
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StubComfy)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    yield url, _StubComfy.state
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def _img(path: Path, size, fmt: str = "JPEG"):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (200, 30, 40)).save(path, format=fmt)


def _tiled_workflow() -> dict:
    """A miniature stand-in for a real export: LoadImage → upscaler → preview."""
    return {
        "18": {"class_type": "LoadImage",
               "inputs": {"image": "pasted/image (174).png"},
               "_meta": {"title": "Load Image"}},
        "15": {"class_type": "SeedVR2VideoUpscaler",
               "inputs": {"resolution": 1080, "image": ["18", 0]},
               "_meta": {"title": "SeedVR2 Video Upscaler (v2.5.17)"}},
        "10": {"class_type": "PreviewImage",
               "inputs": {"images": ["15", 0]},
               "_meta": {"title": "Preview Image"}},
    }


class TestPlan:
    def test_only_below_training_resolution_is_queued(self, tmp_path):
        raw = tmp_path / "raw"
        _img(raw / "small.jpg", (400, 300))
        _img(raw / "big.png", (1400, 1100), fmt="PNG")
        plan = up_mod.plan_upscale(raw, preset_mod.resolve("sdxl"))
        assert plan["total"] == 2 and plan["needed"] == 1
        by_name = {e["file"]: e for e in plan["entries"]}
        assert by_name["small.jpg"]["needed"] is True
        assert by_name["small.jpg"]["target_short_edge"] == 1280
        assert by_name["big.png"]["needed"] is False

    def test_workflow_is_the_four_endpoint_contract(self):
        wf = up_mod.compose_workflow("lds/a.png", 1280, filename_prefix="lds_a")
        assert wf["1"] == {"class_type": "LoadImage", "inputs": {"image": "lds/a.png"}}
        assert wf["4"]["inputs"]["resolution"] == 1280
        assert wf["4"]["inputs"]["batch_size"] == 1
        assert wf["4"]["inputs"]["image"] == ["1", 0]
        assert wf["4"]["inputs"]["dit"] == ["2", 0]
        assert wf["4"]["inputs"]["vae"] == ["3", 0]
        assert wf["5"]["class_type"] == "SaveImage"  # not PreviewImage: we need a file
        assert wf["5"]["inputs"]["filename_prefix"] == "lds_a"
        assert wf["2"]["class_type"] == "SeedVR2LoadDiTModel"
        assert wf["3"]["inputs"]["encode_tiled"] is True

    def test_builtin_workflow_has_no_third_party_tiling_nodes(self):
        wf = up_mod.compose_workflow("lds/a.png", 1536)
        classes = {node["class_type"] for node in wf.values()}
        assert classes == {"LoadImage", "SeedVR2LoadDiTModel",
                           "SeedVR2LoadVAEModel", "SeedVR2VideoUpscaler",
                           "SaveImage"}
        assert not any(name.startswith("TTP_") for name in classes)
        assert wf["4"]["inputs"]["resolution"] == 1280


class TestWorker:
    def test_modal_proxy_token_is_sent_as_bearer(self, stub_comfy):
        url, state = stub_comfy
        client = up_mod.ComfyUIClient(url, proxy_token="wk-test.ws-secret")
        assert client.reachable()[0] is True
        assert state["auth"][0] == "Bearer wk-test.ws-secret"

    def test_upload_queue_wait_view_save(self, tmp_path, stub_comfy):
        url, state = stub_comfy
        raw = tmp_path / "raw"
        _img(raw / "small.jpg", (400, 300))
        events: list[dict] = []
        summary = up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"),
                                     client=up_mod.ComfyUIClient(url),
                                     progress=events.append)
        assert summary["upscaled"] == 1 and summary["failed"] == 0
        out = raw / "_hr" / "small.jpg"
        assert out.is_file()
        with Image.open(out) as im:  # re-encoded to the source format, at the target size
            assert im.format == "JPEG" and im.size == (1280, 1280)
        assert state["uploads"] == ["small.jpg"]
        assert state["resolution"] == 1280
        assert state["prefix"].startswith("lds_small")
        image_event = next(e for e in events if e.get("type") == "upscale_image")
        assert image_event["url"] == "/data/raw/raw/_hr_src/small.jpg"
        assert image_event["size"] == [1280, 1280]
        manifest = json.loads((raw / "_hr" / "manifest.json").read_text())
        assert manifest["files"]["small.jpg"]["status"] == "ok"
        assert manifest["files"]["small.jpg"]["prompt_id"] == "p1"

    def test_uploads_land_in_a_per_dataset_subfolder(self, tmp_path, stub_comfy, monkeypatch):
        # two datasets both start at 01.png; they must not overwrite each other
        url, _state = stub_comfy
        raw = tmp_path / "raw" / "end"
        _img(raw / "01.png", (400, 300), fmt="PNG")

        seen: dict = {}
        original = up_mod.ComfyUIClient.upload_image

        def spy(self, path, *, subfolder="lds"):
            seen["subfolder"] = subfolder
            return original(self, path, subfolder=subfolder)

        monkeypatch.setattr(up_mod.ComfyUIClient, "upload_image", spy)
        up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"),
                           client=up_mod.ComfyUIClient(url))
        assert seen["subfolder"] == "lds_end"
    def test_png_source_keeps_png(self, tmp_path, stub_comfy):
        url, _state = stub_comfy
        raw = tmp_path / "raw"
        _img(raw / "pic.png", (300, 300), fmt="PNG")
        up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"), client=up_mod.ComfyUIClient(url))
        with Image.open(raw / "_hr" / "pic.png") as im:
            assert im.format == "PNG"

    def test_idempotent_unless_forced(self, tmp_path, stub_comfy):
        url, state = stub_comfy
        raw = tmp_path / "raw"
        _img(raw / "small.jpg", (400, 300))
        comfy = up_mod.ComfyUIClient(url)
        first = up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"), client=comfy)
        assert first["upscaled"] == 1
        second = up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"), client=comfy)
        assert second["skipped"] == 1 and second["upscaled"] == 0
        assert len(state["workflows"]) == 1  # no second queue call
        forced = up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"), client=comfy, force=True)
        assert forced["upscaled"] == 1
        assert len(state["workflows"]) == 2
        # the original is never touched
        with Image.open(raw / "small.jpg") as im:
            assert im.size == (400, 300)

    def test_nothing_to_do(self, tmp_path, stub_comfy):
        url, state = stub_comfy
        raw = tmp_path / "raw"
        _img(raw / "big.jpg", (1600, 1200))
        summary = up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"),
                                     client=up_mod.ComfyUIClient(url))
        assert summary["total"] == 0 and "没有需要放大" in summary["message"]
        assert not state.get("workflows")

    def test_unreachable_comfyui_raises_readable_error(self, tmp_path):
        raw = tmp_path / "raw"
        _img(raw / "small.jpg", (400, 300))
        dead = up_mod.ComfyUIClient("http://127.0.0.1:9", timeout=1.0)
        with pytest.raises(up_mod.ComfyUIError) as exc:
            up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"), client=dead)
        assert "ComfyUI 不可达" in str(exc.value)
        assert not (raw / "_hr" / "small.jpg").exists()

    def test_failed_prompt_is_recorded_and_other_images_continue(self, tmp_path, stub_comfy, monkeypatch):
        url, state = stub_comfy
        raw = tmp_path / "raw"
        _img(raw / "a.jpg", (400, 300))
        _img(raw / "b.jpg", (400, 300))
        calls = {"n": 0}
        original_wait = up_mod.ComfyUIClient.wait

        def flaky_wait(self, prompt_id, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                raise up_mod.ComfyUIError("ComfyUI 执行失败: 模拟 OOM")
            return original_wait(self, prompt_id, **kw)

        monkeypatch.setattr(up_mod.ComfyUIClient, "wait", flaky_wait)
        summary = up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"),
                                     client=up_mod.ComfyUIClient(url))
        assert summary["failed"] == 1 and summary["upscaled"] == 1
        manifest = json.loads((raw / "_hr" / "manifest.json").read_text())
        failed = [f for f in manifest["files"].values() if f["status"] == "failed"]
        assert failed and "OOM" in failed[0]["error"]

    def test_custom_workflow_is_patched_not_replaced(self, tmp_path, stub_comfy):
        url, state = stub_comfy
        raw = tmp_path / "raw"
        _img(raw / "small.jpg", (400, 300))
        wf_path = tmp_path / "SeedVR2-API.json"
        wf_path.write_text(json.dumps(_tiled_workflow()))

        summary = up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"),
                                     client=up_mod.ComfyUIClient(url),
                                     workflow=wf_path)
        assert summary["upscaled"] == 1 and summary["failed"] == 0
        queued = state["workflows"][-1]
        # only the image input is ours; the author's graph survives untouched
        assert queued["18"]["inputs"]["image"] == "lds/small.jpg"
        assert set(queued) == set(_tiled_workflow())
        assert queued["15"]["class_type"] == "SeedVR2VideoUpscaler"
        assert queued["15"]["inputs"]["resolution"] == 1080
        assert queued["10"]["inputs"]["images"] == ["15", 0]
        manifest = json.loads((raw / "_hr" / "manifest.json").read_text())
        assert manifest["workflow"] == str(wf_path)
        assert manifest["files"]["small.jpg"]["workflow"] == str(wf_path)
        assert "dit_model" not in manifest  # the built-in model choice does not apply


class TestWorkflowTemplate:
    def test_build_patches_the_load_image_node_and_keeps_the_source_clean(self):
        source = _tiled_workflow()
        template = up_mod.WorkflowTemplate.load(source)
        graph = template.build("lds/other.png", filename_prefix="lds_other")
        assert graph["18"]["inputs"]["image"] == "lds/other.png"
        assert template.data["18"]["inputs"]["image"] == "pasted/image (174).png"
        assert source["18"]["inputs"]["image"] == "pasted/image (174).png"

    def test_save_image_prefix_is_readable(self):
        source = _tiled_workflow()
        source["10"] = {"class_type": "SaveImage",
                        "inputs": {"images": ["15", 0], "filename_prefix": "ComfyUI"}}
        graph = up_mod.WorkflowTemplate.load(source).build("lds/x.png",
                                                           filename_prefix="lds_x")
        assert graph["10"]["inputs"]["filename_prefix"] == "lds_x"

    def test_missing_file_is_a_readable_error(self, tmp_path):
        with pytest.raises(ValueError) as exc:
            up_mod.WorkflowTemplate.load(tmp_path / "nope.json")
        assert "找不到工作流文件" in str(exc.value)

    def test_workflow_without_an_image_input_is_rejected(self, tmp_path):
        path = tmp_path / "wf.json"
        path.write_text(json.dumps({"10": {"class_type": "PreviewImage",
                                           "inputs": {"images": ["15", 0]}}}))
        with pytest.raises(ValueError) as exc:
            up_mod.WorkflowTemplate.load(path)
        assert "LoadImage" in str(exc.value)

    def test_two_image_inputs_are_rejected_by_name(self):
        source = _tiled_workflow()
        source["19"] = {"class_type": "LoadImage", "inputs": {"image": "b.png"},
                        "_meta": {"title": "第二张参考图"}}
        with pytest.raises(ValueError) as exc:
            up_mod.WorkflowTemplate.load(source)
        assert "多个 LoadImage" in str(exc.value) and "第二张参考图" in str(exc.value)

    def test_workflow_without_an_output_node_is_rejected(self):
        source = _tiled_workflow()
        del source["10"]
        with pytest.raises(ValueError) as exc:
            up_mod.WorkflowTemplate.load(source)
        assert "SaveImage / PreviewImage" in str(exc.value)

    def test_upscale_dir_rejects_a_broken_workflow_before_any_upload(self, tmp_path, stub_comfy):
        url, state = stub_comfy
        raw = tmp_path / "raw"
        _img(raw / "small.jpg", (400, 300))
        with pytest.raises(ValueError):
            up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"),
                               client=up_mod.ComfyUIClient(url),
                               workflow={"10": {"class_type": "PreviewImage",
                                                "inputs": {"images": ["15", 0]}}})
        assert not state.get("workflows") and not (raw / "_hr" / "small.jpg").exists()


class TestUpscaleApi:
    def test_status_endpoint_reports_reachability(self, client, stub_comfy):
        url, _state = stub_comfy
        body = client.get(f"/api/comfyui/status?url={url}").json()
        assert body["reachable"] is True and "stub-gpu" in body["detail"]
        dead = client.get("/api/comfyui/status?url=http://127.0.0.1:9").json()
        assert dead["reachable"] is False and "不可达" in dead["detail"]

    def test_upscale_stage_runs_as_a_job(self, client, tmp_path, stub_comfy):
        url, state = stub_comfy
        raw = tmp_path / "raw" / "demo"
        _img(raw / "small.jpg", (400, 300))
        ds = tmp_path / "dataset" / "demo"
        ds.mkdir(parents=True)
        (ds / "dataset_info.json").write_text(json.dumps({"images": 0, "trigger": "miku"}))

        r = client.post("/api/datasets/demo/stages/upscale",
                        json={"preset": "sdxl", "base_url": url})
        assert r.status_code == 200
        body = r.json()
        assert body["needed"] == 1 and body["target_short_edge"] == 1280
        job = server_mod.manager.jobs[body["job_id"]]
        for _ in range(100):
            if job.status in {"done", "error"}:
                break
            time.sleep(0.05)
        assert job.status == "done", job.events
        assert (raw / "_hr" / "small.jpg").is_file()
        assert state["resolution"] == 1280
        assert any(e.get("type") == "upscale_image" for e in job.events)

    def test_upscale_stage_without_targets_is_a_noop(self, client, tmp_path):
        raw = tmp_path / "raw" / "demo2"
        _img(raw / "big.jpg", (1600, 1200))
        (tmp_path / "dataset" / "demo2").mkdir(parents=True)
        body = client.post("/api/datasets/demo2/stages/upscale",
                           json={"preset": "sdxl"}).json()
        assert body["ok"] is True and body["needed"] == 0

    def test_unreachable_comfyui_makes_the_job_fail_with_a_message(self, client, tmp_path):
        raw = tmp_path / "raw" / "demo3"
        _img(raw / "small.jpg", (400, 300))
        (tmp_path / "dataset" / "demo3").mkdir(parents=True)
        r = client.post("/api/datasets/demo3/stages/upscale",
                        json={"preset": "sdxl", "base_url": "http://127.0.0.1:9"})
        assert r.status_code == 200
        job = server_mod.manager.jobs[r.json()["job_id"]]
        for _ in range(100):
            if job.status in {"done", "error"}:
                break
            time.sleep(0.05)
        assert job.status == "error"
        assert "ComfyUI 不可达" in job.error

    def test_upscale_stage_runs_a_custom_workflow(self, client, tmp_path, stub_comfy):
        url, state = stub_comfy
        raw = tmp_path / "raw" / "demo4"
        _img(raw / "small.jpg", (400, 300))
        (tmp_path / "dataset" / "demo4").mkdir(parents=True)
        wf = tmp_path / "SeedVR2-API.json"
        wf.write_text(json.dumps(_tiled_workflow()))

        r = client.post("/api/datasets/demo4/stages/upscale",
                        json={"preset": "sdxl", "base_url": url, "workflow": str(wf)})
        assert r.status_code == 200
        assert r.json()["workflow"] == str(wf)
        job = server_mod.manager.jobs[r.json()["job_id"]]
        for _ in range(100):
            if job.status in {"done", "error"}:
                break
            time.sleep(0.05)
        assert job.status == "done", job.events
        assert state["workflows"][-1]["18"]["inputs"]["image"] == "lds/small.jpg"
        manifest = json.loads((raw / "_hr" / "manifest.json").read_text())
        assert manifest["workflow"] == str(wf)

    def test_stored_workflow_setting_is_used_when_the_body_is_silent(self, client, tmp_path,
                                                                     stub_comfy):
        url, state = stub_comfy
        raw = tmp_path / "raw" / "demo5"
        _img(raw / "small.jpg", (400, 300))
        (tmp_path / "dataset" / "demo5").mkdir(parents=True)
        wf = tmp_path / "from-settings.json"
        wf.write_text(json.dumps(_tiled_workflow()))
        client.put("/api/comfyui", json={"url": url, "workflow": str(wf)})

        r = client.post("/api/datasets/demo5/stages/upscale",
                        json={"preset": "sdxl", "base_url": url})
        job = server_mod.manager.jobs[r.json()["job_id"]]
        for _ in range(100):
            if job.status in {"done", "error"}:
                break
            time.sleep(0.05)
        assert job.status == "done", job.events
        assert state["workflows"][-1]["18"]["class_type"] == "LoadImage"

    def test_broken_workflow_is_refused_before_a_job_is_queued(self, client, tmp_path):
        raw = tmp_path / "raw" / "demo6"
        _img(raw / "small.jpg", (400, 300))
        (tmp_path / "dataset" / "demo6").mkdir(parents=True)
        bad = tmp_path / "bad.json"
        bad.write_text(json.dumps({"10": {"class_type": "PreviewImage",
                                          "inputs": {"images": ["15", 0]}}}))
        r = client.post("/api/datasets/demo6/stages/upscale",
                        json={"preset": "sdxl", "workflow": str(bad)})
        assert r.status_code == 400 and "LoadImage" in r.json()["error"]
        missing = client.post("/api/datasets/demo6/stages/upscale",
                              json={"preset": "sdxl", "workflow": str(tmp_path / "nope.json")})
        assert missing.status_code == 400 and "找不到工作流文件" in missing.json()["error"]

    def test_upscale_status_reads_the_manifest_after_a_restart(self, client, tmp_path):
        """The job log is in memory; _hr/manifest.json is what survives."""
        raw = tmp_path / "raw" / "demo7"
        _img(raw / "small.jpg", (400, 300))
        _img(raw / "_hr" / "small.jpg", (800, 600))
        (raw / "_hr" / "manifest.json").write_text(json.dumps({
            "preset": "moss-image-1536", "workflow": "/tmp/wf.json", "finished": 1234.0,
            "summary": {"total": 1, "upscaled": 1, "skipped": 0, "failed": 1},
            "files": {"small.jpg": {"status": "ok"},
                      "gone.jpg": {"status": "failed", "error": "模拟 OOM"}},
        }))
        (tmp_path / "dataset" / "demo7").mkdir(parents=True)

        body = client.get("/api/datasets/demo7/stages/upscale").json()
        assert body["preset"] == "moss-image-1536"  # from the manifest, not the dataset
        assert body["hr_files"] == 1 and body["workflow"] == "/tmp/wf.json"
        assert body["finished"] == 1234.0 and body["summary"]["upscaled"] == 1
        assert body["needed"] == 1 and body["pending"] == 0
        assert body["failures"] == [{"file": "gone.jpg", "error": "模拟 OOM"}]
        assert client.get("/api/datasets/nope/stages/upscale").status_code == 404

    def test_status_points_at_hr_when_only_the_legacy_dir_has_pixels(self, client, tmp_path):
        """A cropped collection keeps its pixels in ``_hr``; the grid must not link at _hr_src."""
        raw = tmp_path / "raw" / "legacy"
        _img(raw / "small.jpg", (400, 300))
        _img(raw / "_hr" / "small.jpg", (800, 600))
        (raw / "crop_state.json").write_text(json.dumps(
            {"done": True, "files": {"small.jpg": {"cropped": True}}}))
        (tmp_path / "dataset" / "legacy").mkdir(parents=True)

        body = client.get("/api/datasets/legacy/stages/upscale").json()
        assert body["hr_variant"] == "hr"
        assert body["files"] == ["small.jpg"]

    def test_status_points_at_hr_src_for_the_new_layout(self, client, tmp_path):
        raw = tmp_path / "raw" / "fresh"
        _img(raw / "small.jpg", (400, 300))
        _img(raw / "_hr_src" / "small.jpg", (800, 600))
        (tmp_path / "dataset" / "fresh").mkdir(parents=True)

        body = client.get("/api/datasets/fresh/stages/upscale").json()
        assert body["hr_variant"] == "hr_src"


class TestStageCompletion:
    """`upscale_done` decides the green tick on 放大 — not the raw _hr_src count."""

    def _record_preset(self, tmp_path, name: str, preset: str = "sd15") -> None:
        folder = tmp_path / "dataset" / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "dataset_info.json").write_text(json.dumps({"preset": preset}))

    def test_nothing_to_upscale_counts_as_done(self, client, tmp_path):
        raw = tmp_path / "raw" / "big_enough"
        _img(raw / "big.jpg", (900, 700))
        self._record_preset(tmp_path, "big_enough")

        body = client.get("/api/datasets/big_enough").json()
        assert body["upscale_needed"] == 0
        assert body["upscale_done"] is True

    def test_pending_upscale_is_not_done_until_the_pixels_land(self, client, tmp_path):
        raw = tmp_path / "raw" / "small_ds"
        _img(raw / "small.jpg", (300, 400))
        self._record_preset(tmp_path, "small_ds")

        body = client.get("/api/datasets/small_ds").json()
        assert body["upscale_needed"] == 1 and body["upscale_ready"] == 0
        assert body["upscale_done"] is False

        _img(raw / "_hr_src" / "small.jpg", (800, 600))
        body = client.get("/api/datasets/small_ds").json()
        assert body["upscale_done"] is True

    def test_legacy_hr_outputs_also_satisfy_the_gate(self, client, tmp_path):
        raw = tmp_path / "raw" / "legacy_done"
        _img(raw / "small.jpg", (300, 400))
        _img(raw / "_hr" / "small.jpg", (800, 600))
        (raw / "crop_state.json").write_text(json.dumps(
            {"done": False, "files": {"small.jpg": {"cropped": False}}}))
        self._record_preset(tmp_path, "legacy_done")

        body = client.get("/api/datasets/legacy_done").json()
        assert body["upscale_done"] is True


class TestPresets:
    def test_moss_image_is_a_training_base(self, client):
        body = client.get("/api/presets").json()
        ids = [p["id"] for p in body["presets"]]
        assert "moss-image" in ids
        moss = next(p for p in body["presets"] if p["id"] == "moss-image")
        assert moss["resolution"] == 1024 and moss["upscale_short_edge"] == 1536

    def test_short_spelling_resolves(self):
        assert preset_mod.resolve("moss").id == "moss-image"
        assert preset_mod.is_known("Moss-Image") is True

    def test_moss_1536_tier_widens_the_gate(self, client):
        body = client.get("/api/presets").json()
        tier = next(p for p in body["presets"] if p["id"] == "moss-image-1536")
        assert tier["resolution"] == 1536 and tier["bucket_max"] == 3072
        assert tier["upscale_short_edge"] == 2048
        # 1024×1024 is below the 1536 training resolution: this tier queues it
        assert up_mod.upscale_decision(preset_mod.resolve("moss-image"), 1024, 1024)[0] is False
        assert up_mod.upscale_decision(preset_mod.resolve("moss-image-1536"), 1024, 1024)[0] is True
        assert preset_mod.resolve("moss-1536").id == "moss-image-1536"
