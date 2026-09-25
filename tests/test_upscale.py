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
            reso = workflow["4"]["inputs"]["resolution"]
            _StubComfy.state["resolution"] = reso
            _StubComfy.state["prefix"] = workflow["5"]["inputs"]["filename_prefix"]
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


class TestWorker:
    def test_upload_queue_wait_view_save(self, tmp_path, stub_comfy):
        url, state = stub_comfy
        raw = tmp_path / "raw"
        _img(raw / "small.jpg", (400, 300))
        summary = up_mod.upscale_dir(raw, preset_mod.resolve("sdxl"),
                                     client=up_mod.ComfyUIClient(url))
        assert summary["upscaled"] == 1 and summary["failed"] == 0
        out = raw / "_hr" / "small.jpg"
        assert out.is_file()
        with Image.open(out) as im:  # re-encoded to the source format, at the target size
            assert im.format == "JPEG" and im.size == (1280, 1280)
        assert state["uploads"] == ["small.jpg"]
        assert state["resolution"] == 1280
        assert state["prefix"].startswith("lds_small")
        manifest = json.loads((raw / "_hr" / "manifest.json").read_text())
        assert manifest["files"]["small.jpg"]["status"] == "ok"
        assert manifest["files"]["small.jpg"]["prompt_id"] == "p1"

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
