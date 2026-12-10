"""Modal Fizgig client: auth handshake, dataset upload and training plan."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.fizgig import (FizgigClient, FizgigError, build_dataset_zip,
                        build_train_values, load_config, make_upload_zip,
                        plan_train_cmd, public_config, resolve_train_overrides,
                        save_config)
from ldp.trainqueue import TrainingConflictError, TrainingQueue
from tests.test_filters import make_png


SCHEMA = {
    "families": [{
        "key": "krea2", "display_name": "Krea 2", "media": ["photo"],
        "edit_training": True,
        "presets": [{"name": "Krea 2 · 1024", "values": {"NETWORK_DIM": "8"}}],
        "n_blocks": 28,
        "form": {"sections": [{"title": "Output", "rows": [
            {"key": "LORA_NAME", "kind": "entry", "default": ""},
            {"key": "MAX_TRAIN_EPOCHS", "kind": "entry", "default": "12"},
            {"key": "DATASET_MEGAPIXELS", "kind": "choice", "default": "0.25"},
            {"key": "SAMPLE_PROMPT", "kind": "entry", "default": "A high quality photo"},
            {"key": "FAMILY_KIND", "kind": "radio", "default": "Standard",
             "choices": ["Standard", "Edit LoRA"],
             "sets": {"Edit LoRA": {"FAMILY_EDIT": True}}},
            {"key": "TRAIN_SUBFOLDERS", "kind": "check", "default": False},
            {"key": "DATASET_CAPTION_EXT", "kind": "entry", "default": ".txt"},
            {"key": "ENABLE_BUCKET", "kind": "check", "default": True},
            {"key": "SAMPLE_ENABLED", "kind": "check", "default": True},
            {"key": "FAMILY_PRECISION", "kind": "choice", "default": "Auto (fits your free VRAM)",
             "choices": ["Auto (fits your free VRAM)", "bf16 (full precision)",
                         "INT8 (8-bit, fastest)", "4-bit NF4 (smallest)"]},
            {"key": "OPTIMIZER_TYPE", "kind": "choice", "default": "adamw8bit",
             "choices": ["adamw8bit", "adamw", "adafactor", "muon"]},
            {"key": "LEARNING_RATE", "kind": "entry", "default": "4e-4"},
            {"key": "NETWORK_DIM", "kind": "entry", "default": "4"},
            {"key": "NETWORK_ALPHA", "kind": "entry", "default": "4"},
            {"key": "SAVE_EVERY_N_EPOCHS", "kind": "cadence", "default": "1"},
            {"key": "COMPILE_BLOCKS", "kind": "choice", "default": "Auto",
             "choices": ["Auto", "On", "Off"]},
            {"key": "BLOCKS_SWAP", "kind": "combo", "default": "Auto (detect from GPU)",
             "choices": ["Auto (detect from GPU)", "0  (No swap)", "4  (Light)",
                         "8  (Moderate)", "0", "1", "2", "4", "8"]},
            {"key": "GRADIENT_ACCUMULATION", "kind": "entry", "default": "1"},
            {"key": "STAGE_MP", "kind": "choice", "default": "Off",
             "choices": ["Off", "0.25", "0.37", "0.5", "0.75"]},
            {"key": "MASKED_TRAINING", "kind": "check", "default": False},
            {"key": "SAMPLE_EVERY_N_EPOCHS", "kind": "cadence", "default": "1"},
            {"key": "NOTE", "kind": "note", "default": "ignored"},
        ]}]},
    }],
    "order": ["krea2"],
}


_FAKE_PRECISION = {
    "Auto (fits your free VRAM)": "auto",
    "bf16 (full precision)": "bf16",
    "INT8 (8-bit, fastest)": "int8",
    "4-bit NF4 (smallest)": "nf4",
}


def fake_train_cmd(values: dict) -> list[str]:
    """The small slice of Fizgig's train command the override tests need."""
    cmd = ["python", "train.py"]
    for flag, key in (("--network_dim", "NETWORK_DIM"),
                      ("--network_alpha", "NETWORK_ALPHA"),
                      ("--learning_rate", "LEARNING_RATE"),
                      ("--save_every_n_epochs", "SAVE_EVERY_N_EPOCHS"),
                      ("--optimizer_type", "OPTIMIZER_TYPE"),
                      ("--sample_every_n_epochs", "SAMPLE_EVERY_N_EPOCHS")):
        if key in values and values[key] != "":
            cmd += [flag, str(values[key])]
    compile_blocks = str(values.get("COMPILE_BLOCKS") or "").lower()
    if compile_blocks in {"auto", "on", "off"}:
        cmd += ["--compile_blocks", compile_blocks]
    blocks = str(values.get("BLOCKS_SWAP") or "")
    if blocks and not blocks.lower().startswith("auto"):
        match = re.match(r"\d+", blocks)
        if match:
            cmd += ["--blocks_to_swap", match.group()]
    try:
        accumulation = int(str(values.get("GRADIENT_ACCUMULATION") or 1))
    except ValueError:
        accumulation = 1
    if accumulation > 1:
        cmd += ["--gradient_accumulation_steps", str(accumulation)]
    cmd += ["--precision", _FAKE_PRECISION.get(str(values.get("FAMILY_PRECISION") or ""), "auto")]
    if values.get("MASKED_TRAINING") is True:
        cmd.append("--masked_training")
    reference_dir = str(values.get("SAMPLE_REFERENCE_DIR") or "").strip()
    if reference_dir:
        pairing = str(values.get("SAMPLE_PAIRING") or "first_only").strip()
        if pairing not in {"first_only", "one_to_one", "matrix"}:
            pairing = "first_only"
        max_outputs = str(values.get("SAMPLE_MAX_OUTPUTS") or "12").strip()
        if not (max_outputs.isdigit() and int(max_outputs) > 0):
            max_outputs = "12"
        lora = re.sub(r'[\\/:*?"<>|]+', "_",
                      str(values.get("LORA_NAME") or "lora")).strip(". ") or "lora"
        cmd += ["--sample_reference_dir", reference_dir,
                "--sample_pairing", pairing,
                "--sample_max_outputs", max_outputs,
                # Fizgig's per-run prompt file: keyed by the run's LORA_NAME,
                # never the shared sample/<family>_edit_prompt.txt file.
                "--sample_prompts", f"/out/sample/{lora}_prompts.txt"]
    elif values.get("SAMPLE_REFERENCE"):
        cmd += ["--sample_reference", str(values["SAMPLE_REFERENCE"])]
    return cmd


class FakeFizgig:
    token = "page-token"
    auth = "Bearer wk-test.ws-test"

    def __init__(self):
        self.requests: list[tuple[str, str, bytes]] = []
        self.plan_warnings: list[str] = []
        self.plan_problems: list[str] = []
        self.plan_values: dict = {}
        self.dataset_toml = "resolution = [1024, 1024]\nimage_directory = \"/uploads/demo\""
        self.output_runs: list[dict] = [
            {"name": "miku", "folder": "/out", "files": [
                {"name": "miku.safetensors", "path": "/out/miku.safetensors",
                 "size": 123},
            ]},
        ]
        self.started = False
        self.stopped = False
        self.uploaded_bytes = 0
        self.uploads: list[dict] = []
        self.uploaded_folders: set[str] = set()
        self.run_state = "idle"
        self.run_lora = "miku_test"
        self.run_id = "fr_demo"
        self.continue_calls: list[dict] = []
        self.sample_overrides: list[dict] = []
        self.continue_available = True
        self.run_result = ""
        self.sample_name = "demo_e000001_01.jpg"
        self.sample_epoch = 1
        self.sample_prompt = "demo, portrait"

        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def _send(self, status: int, body: bytes, content_type="application/json", extra=()):
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                for key, value in extra:
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)

            def _json(self, value, status=200, extra=()):
                self._send(status, json.dumps(value).encode(), extra=extra)

            def _authed(self):
                if self.headers.get("Authorization") != outer.auth:
                    self._json({"error": "missing Modal proxy auth"}, 401)
                    return False
                if self.path.startswith("/api/"):
                    if self.headers.get("X-Fizgig-Token") != outer.token:
                        self._json({"error": "bad token"}, 403)
                        return False
                return True

            def do_GET(self):
                outer.requests.append(("GET", self.path, b""))
                if not self._authed():
                    return
                path = self.path.split("?", 1)[0]
                if path == "/":
                    body = (f'<html><meta name="fizgig-token" content="{outer.token}"></html>')
                    self._send(200, body.encode(), "text/html")
                elif path == "/api/schema":
                    self._json(SCHEMA)
                elif path == "/api/datasets":
                    datasets = [
                        {"name": "miku", "path": "/uploads/miku"},
                        {"name": "demo", "path": "/uploads/demo"},
                    ]
                    datasets += [
                        {"name": folder, "path": f"/uploads/{folder}"}
                        for folder in sorted(outer.uploaded_folders)
                        if folder not in {"miku", "demo"}
                    ]
                    self._json({"root": "/uploads", "datasets": datasets})
                elif path == "/api/stats":
                    self._json({"device_name": "NVIDIA L4"})
                elif path == "/api/run":
                    self._json({"state": outer.run_state, "progress": {"percent": 12},
                                "output_dir": "/out", "lora": outer.run_lora,
                                "history_id": outer.run_id,
                                "image_folder": "/uploads/demo"})
                elif path == "/api/runs":
                    self._json({"runs": [{
                        "id": outer.run_id, "lora": outer.run_lora, "output_dir": "/out",
                        "family": "krea2",
                        "result": outer.run_result or (
                            "running" if outer.run_state in {"starting", "running"} else "finished"
                        ),
                        "values": {"MAX_TRAIN_EPOCHS": "12"},
                        "continue": ({
                            "kind": "state", "path": "/out/demo-000003-state",
                            "done": 3, "of": 12, "key": "MAX_TRAIN_EPOCHS", "unit": "epoch",
                        } if outer.continue_available else None),
                    }]})
                elif path == "/api/outputs":
                    self._json({"runs": outer.output_runs, "folders": ["/out"]})
                elif path == "/api/download":
                    self._send(200, b"safetensors-bytes", "application/octet-stream")
                elif path == "/api/media":
                    self._send(200, b"preview-image", "image/png")
                elif path == "/api/samples":
                    self._json({"items": [
                        {"name": outer.sample_name,
                         "path": f"/out/sample/{outer.sample_name}",
                         "epoch": outer.sample_epoch, "time": 123,
                         "prompt": outer.sample_prompt},
                    ]})
                elif path == "/api/log":
                    self._send(200, b"id: 1\ndata: \"hello\"\n\n", "text/event-stream")
                else:
                    self._json({"error": "not found"}, 404)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer.requests.append(("POST", self.path, body))
                path = self.path.split("?", 1)[0]
                if not self._authed():
                    return
                if path == "/api/upload":
                    outer.uploaded_bytes = len(body)
                    folder = parse_qs(urlparse(self.path).query).get("folder", ["miku"])[0]
                    outer.uploads.append({"folder": folder, "bytes": len(body)})
                    outer.uploaded_folders.add(folder)
                    self._json({"folder": f"/uploads/{folder}", "saved": ["0000.jpg", "0000.txt"]})
                elif path == "/api/plan":
                    outer.plan_values = json.loads(body or b"{}").get("values") or {}
                    self._json({"problems": outer.plan_problems, "warnings": outer.plan_warnings,
                                "dataset_toml": outer.dataset_toml,
                                "stages": [{"name": "Cache"},
                                           {"name": "Training",
                                            "cmd": fake_train_cmd(outer.plan_values)}]})
                elif path == "/api/start":
                    outer.started = True
                    outer.run_state = "running"
                    self._json({"ok": True, "stages": ["Cache", "Training"]})
                elif path == "/api/stop":
                    outer.stopped = True
                    outer.started = False
                    outer.run_state = "stopped"
                    self._json({"ok": True})
                elif path == "/api/runs/continue":
                    payload = json.loads(body or b"{}")
                    outer.continue_calls.append(payload)
                    outer.run_state = "running"
                    outer.started = True
                    self._json({"ok": True})
                elif path == "/api/run/sample_override":
                    payload = json.loads(body or b"{}")
                    outer.sample_overrides.append(payload)
                    self._json({"ok": True})
                else:
                    self._json({"error": "not found"}, 404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def fake():
    server = FakeFizgig()
    yield server
    server.close()


def client_for(fake: FakeFizgig) -> FizgigClient:
    return FizgigClient(fake.url, "wk-test.ws-test", timeout=5)


def test_client_handshake_schema_and_auth_errors(fake):
    client = client_for(fake)
    assert client.schema()["families"][0]["key"] == "krea2"
    assert client.log_lines(0, wait=2)["lines"][0]["text"] == "hello"
    assert all(path != "/api/login" for _method, path, _body in fake.requests)

    no_proxy = FizgigClient(fake.url, "", timeout=5)
    with pytest.raises(FizgigError, match="Modal 代理认证失败"):
        no_proxy.schema()


def test_probe_keeps_an_open_page_online_when_stats_times_out(fake, monkeypatch):
    client = client_for(fake)

    def timeout(method, path, **_kwargs):
        assert method == "GET" and path == "/api/stats"
        raise FizgigError("Read timed out (read timeout=5.0)")

    monkeypatch.setattr(client, "json", timeout)
    result = client.probe()
    assert result["reachable"] is True
    assert result["device"] == ""
    assert "页面可达" in result["detail"]


def test_client_lists_runs_and_continues_from_the_newest_checkpoint(fake):
    client = client_for(fake)
    runs = client.runs()["runs"]
    assert runs[0]["id"] == fake.run_id
    assert runs[0]["continue"]["done"] == 3
    result = client.continue_run(fake.run_id, more_epochs=18)
    assert result["ok"] is True
    assert fake.continue_calls == [{"id": fake.run_id, "more": "18"}]


def test_dataset_zip_and_upload(fake, tmp_path):
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    (dataset / "0000.jpg").write_bytes(b"jpg")
    (dataset / "0000.txt").write_text("miku, a portrait")
    (dataset / "items.json").write_text("ignored")
    zip_path = make_upload_zip(dataset)
    try:
        result = client_for(fake).upload_dataset(zip_path, "miku")
    finally:
        zip_path.unlink(missing_ok=True)
    assert result["folder"] == "/uploads/miku"
    assert fake.uploaded_bytes > 0
    with pytest.raises(FizgigError, match="没有可上传的图片"):
        empty = tmp_path / "empty"
        empty.mkdir()
        build_dataset_zip(empty, tmp_path / "empty.zip")


def test_train_values_merge_preset_and_overrides():
    family, values = build_train_values(
        SCHEMA, "krea2", lora_name="miku_v1", epochs=9,
        megapixels="0.5", preset="Krea 2 · 1024",
        sample_prompt="miku, soft light",
    )
    assert family["key"] == "krea2"
    assert values["LORA_NAME"] == "miku_v1"
    assert values["MAX_TRAIN_EPOCHS"] == "9"
    assert values["NETWORK_DIM"] == "8"
    assert values["DATASET_MEGAPIXELS"] == "0.5"
    assert values["SAMPLE_PROMPT"] == "miku, soft light"
    assert "NOTE" not in values


def test_train_values_join_multiple_prompts_for_fizgig():
    _family, values = build_train_values(
        SCHEMA, "krea2", lora_name="miku_v1", epochs=4,
        sample_prompt=["miku, portrait", "miku, night street", "miku, portrait"],
    )
    assert values["SAMPLE_PROMPT"] == "miku, portrait\nmiku, night street"


def test_config_roundtrips_prompt_lists(tmp_path):
    save_config(tmp_path, {"sample_prompts": ["miku, portrait", "miku, night"]})
    config = load_config(tmp_path)
    assert config["sample_prompts"] == ["miku, portrait", "miku, night"]
    assert config["sample_prompt"] == "miku, portrait\nmiku, night"
    # The legacy string field still updates the list representation.
    save_config(tmp_path, {"sample_prompt": "ayaka, garden\nayaka, rain"})
    assert load_config(tmp_path)["sample_prompts"] == ["ayaka, garden", "ayaka, rain"]


def test_plan_warnings_are_returned_and_start_can_be_forced(fake):
    client = client_for(fake)
    fake.plan_warnings = ["2 pictures have no caption"]
    plan = client.plan("krea2", {"LORA_NAME": "miku"}, "/uploads/miku")
    assert plan["warnings"] == fake.plan_warnings
    assert not fake.started
    client.start("krea2", {"LORA_NAME": "miku"}, "/uploads/miku", anyway=True)
    assert fake.started
    client.stop()
    assert fake.stopped


def test_config_never_returns_secrets(tmp_path):
    save_config(tmp_path, {"url": "https://example.modal.run/", "password": "legacy",
                          "proxy_token": "wk-a.ws-b", "epochs": 7})
    config = load_config(tmp_path)
    assert config["url"] == "https://example.modal.run"
    # A password-protected Fizgig keeps its password in the 0600 config file,
    # but the browser/MCP payload must never carry it or the proxy token.
    public = public_config(config)
    assert "password" not in public
    assert "proxy_token" not in public
    assert public["has_proxy_token"] is True
    assert config["proxy_token"] == "wk-a.ws-b"
    assert config["epochs"] == 7
    saved = json.loads((tmp_path / "fizgig.json").read_text())
    assert saved["instances"][0]["password"] == "legacy"
    assert "password" not in saved
    # None means keep; the connection modal sends an untouched token as absent.
    save_config(tmp_path, {"url": "https://next.modal.run", "proxy_token": None})
    assert load_config(tmp_path)["proxy_token"] == "wk-a.ws-b"


@pytest.fixture()
def api_client(tmp_path, monkeypatch, dataset, fake):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    save_config(tmp_path, {"url": fake.url, "proxy_token": "wk-test.ws-test",
                          "epochs": 3})
    server_mod._reset_fizgig_client()
    try:
        yield TestClient(server_mod.app), fake
    finally:
        server_mod._reset_fizgig_client()


def test_fizgig_state_hides_secrets_and_reports_connection(api_client):
    client, fake = api_client
    body = client.get("/api/fizgig").json()
    assert body["connected"] is True
    assert "has_password" not in body and "password" not in body
    assert body["has_proxy_token"] is True and "proxy_token" not in body
    assert body["schema"]["families"][0]["key"] == "krea2"
    assert body["stats"]["device_name"] == "NVIDIA L4"


def test_fizgig_upload_and_train_endpoint(api_client):
    client, fake = api_client
    uploaded = client.post("/api/fizgig/upload", json={"name": "demo"}).json()
    assert uploaded["ok"] is True
    assert uploaded["folder"] == "/uploads/demo"
    assert fake.uploaded_bytes > 0

    fake.plan_warnings = ["2 pictures have no caption"]
    warned = client.post("/api/fizgig/train", json={
        "name": "demo", "family": "krea2", "epochs": 4,
        "lora_name": "demo_lora", "upload": False,
    }).json()
    assert warned["ok"] is False
    assert warned["warnings"] == fake.plan_warnings
    assert fake.started is False

    forced = client.post("/api/fizgig/train", json={
        "name": "demo", "family": "krea2", "epochs": 4,
        "lora_name": "demo_lora", "upload": False, "force": True,
    }).json()
    assert forced["ok"] is True and fake.started is True


def test_fizgig_upload_uses_and_records_the_explicit_control_name(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    dataset = tmp_path / "dataset" / "demo"
    control = dataset / "_control"
    control.mkdir(parents=True)
    (dataset / "0000.jpg").write_bytes(make_png(color=(10, 20, 30)))
    (dataset / "0000.txt").write_text("photo, portrait\n")
    (control / "0000.jpg").write_bytes(make_png(color=(30, 20, 10)))
    (dataset / "dataset_info.json").write_text(json.dumps({
        "type": "i2i", "control_dir": "_control",
    }))
    raw = tmp_path / "raw" / "demo"
    raw.mkdir(parents=True)
    (raw / "i2i.json").write_text(json.dumps({"type": "i2i"}))

    class UploadClient:
        def __init__(self):
            self.folders: list[str] = []

        def upload_dataset(self, _zip_path, folder):
            self.folders.append(folder)
            return {"folder": f"/uploads/{folder}", "saved": ["0000.jpg"]}

        def datasets(self):
            return {"datasets": [
                {"name": folder, "path": f"/uploads/{folder}"}
                for folder in self.folders
            ]}

    client = UploadClient()
    monkeypatch.setattr(server_mod, "_fizgig_client", lambda: client)
    result = server_mod._fizgig_upload("demo", control_dataset="pairs_start")
    assert client.folders == ["demo", "pairs_start"]
    assert result["control_dataset"]["name"] == "pairs_start"
    info = json.loads((dataset / "dataset_info.json").read_text())
    assert info["control_dataset"] == "pairs_start"


def test_fizgig_train_endpoint_accepts_multiple_prompts(api_client):
    client, fake = api_client
    result = client.post("/api/fizgig/train", json={
        "name": "demo", "family": "krea2", "epochs": 2,
        "lora_name": "demo_lora", "upload": False, "force": True,
        "sample_prompts": ["portrait", "night street"],
    }).json()
    assert result["ok"] is True
    start = next(body for method, path, body in fake.requests
                 if method == "POST" and path == "/api/start")
    assert json.loads(start)["values"]["SAMPLE_PROMPT"] == (
        "miku, portrait\nmiku, night street"
    )


def test_fizgig_outputs_and_download_are_proxied(api_client):
    client, _fake = api_client
    outputs = client.get("/api/fizgig/outputs").json()
    item = outputs["runs"][0]["files"][0]
    assert item["download"].startswith("/api/fizgig/download?path=")
    download = client.get(item["download"])
    assert download.status_code == 200
    assert download.content == b"safetensors-bytes"


def test_fizgig_download_rejects_paths_outside_outputs(api_client):
    client, _fake = api_client
    assert client.get("/api/fizgig/download", params={"path": "/etc/passwd"}).status_code == 404


def _queue(tmp_path, fake):
    return TrainingQueue(
        lambda: tmp_path / "train_queue.json",
        client_factory=lambda: client_for(fake),
        dataset_check=lambda name: name == "demo",
        upload_dataset=lambda name: {"dataset": {"name": name, "path": f"/uploads/{name}"}},
        interval=0.01,
        autostart=False,
    )


def test_training_queue_tests_then_waits_for_approval_then_formal(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    job = queue.enqueue({"name": "demo", "strategy": "test", "family": "krea2",
                         "lora_name": "demo", "epochs": 9, "megapixels": "0.5"})
    assert job["status"] == "queued"
    assert job["lora_name"] == "demo_test"
    # A test strategy uses the low-resolution/short defaults; the body's
    # epochs/MP describe the formal run that approval will queue.
    assert job["epochs"] == 2 and job["megapixels"] == "0.25"
    assert job["formal_epochs"] == 9 and job["formal_megapixels"] == "0.5"

    queue.tick()
    assert queue.list()[0]["status"] == "running"
    assert fake.started is True

    fake.run_state = "completed"
    queue.tick()
    waiting = queue.list()[0]
    assert waiting["status"] == "waiting_approval"
    assert waiting["samples"][0]["name"] == "demo_e000001_01.jpg"
    assert waiting["samples"][0]["local"]
    local_sample = queue.sample_file(waiting["id"], waiting["samples"][0]["path"])
    assert local_sample is not None and local_sample.read_bytes() == b"preview-image"

    formal = queue.approve(waiting["id"], epochs=5, megapixels="1.0")
    assert formal["strategy"] == "formal"
    assert formal["lora_name"] == "demo"
    assert formal["epochs"] == 5 and formal["megapixels"] == "1.0"
    assert queue.list()[0]["status"] == "approved"

    fake.run_state = "idle"
    fake.run_lora = "demo"
    queue.tick()
    assert queue.list()[-1]["status"] == "running"
    fake.run_state = "completed"
    queue.tick()
    assert queue.list()[-1]["status"] == "completed"


def test_training_queue_blocks_on_warnings_and_retries_with_force(fake, tmp_path):
    fake.plan_warnings = ["2 pictures have no caption"]
    queue = _queue(tmp_path, fake)
    job = queue.enqueue({"name": "demo", "strategy": "formal"})
    queue.tick()
    blocked = queue.list()[0]
    assert blocked["status"] == "blocked"
    assert blocked["warnings"] == fake.plan_warnings

    queue.retry(job["id"])
    queue.tick()
    assert queue.list()[0]["status"] == "running"
    assert fake.started is True


def test_training_queue_rechecks_a_name_conflict_before_starting(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    queue.enqueue({"name": "demo", "strategy": "formal", "lora_name": "demo"})
    fake.output_runs = [{"name": "demo", "folder": "/out", "files": []}]

    queue.tick()

    blocked = queue.list()[0]
    assert blocked["status"] == "blocked"
    assert blocked["conflict_details"][0]["code"] == "lora_name_in_outputs"
    assert fake.started is False


def test_training_queue_sends_multiple_sample_prompts(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    job = queue.enqueue({
        "name": "demo", "strategy": "test", "family": "krea2",
        "sample_prompts": ["miku, portrait", "miku, night street", "miku, portrait"],
    })
    assert job["sample_prompts"] == ["miku, portrait", "miku, night street"]
    assert job["sample_prompt"] == "miku, portrait\nmiku, night street"
    queue.tick()
    start = next(body for method, path, body in fake.requests
                 if method == "POST" and path == "/api/start")
    values = json.loads(start)["values"]
    assert values["SAMPLE_PROMPT"] == "miku, portrait\nmiku, night street"


def test_training_queue_preserves_exact_sample_prompt_order(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    job = queue.enqueue({
        "name": "demo", "strategy": "formal", "family": "krea2",
        "sample_prompts_exact": ["same edit", "same edit", ""],
    })
    assert job["sample_prompts"] == ["same edit", "same edit", ""]
    queue.tick()
    assert fake.plan_values["SAMPLE_PROMPT"] == "same edit\nsame edit\n"


def test_training_queue_collects_previews_while_running(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                   "lora_name": "demo", "epochs": 4})
    queue.tick()
    queue.tick()
    running = queue.list()[0]
    assert running["status"] == "running"
    assert running["samples"][0]["name"] == "demo_e000001_01.jpg"
    assert running["samples"][0]["local"]


def test_training_queue_resolves_each_preview_prompt(fake, tmp_path):
    fake.sample_prompt = ""
    fake.sample_name = "demo_e000001_01.jpg"
    queue = _queue(tmp_path, fake)
    queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                   "lora_name": "demo", "epochs": 4,
                   "sample_prompts": ["miku, portrait", "miku, night street"]})
    queue.tick()
    queue.tick()
    sample = queue.list()[0]["samples"][0]
    assert sample["prompt"] == "miku, night street"


def test_training_queue_i2i_sends_edit_values(fake, tmp_path):
    queue = TrainingQueue(
        lambda: tmp_path / "train_queue.json",
        client_factory=lambda: client_for(fake),
        dataset_check=lambda name: name == "demo",
        upload_dataset=lambda name: {
            "dataset": {"name": name, "path": f"/uploads/{name}"},
            "control_dataset": {"name": f"{name}_start", "path": f"/uploads/{name}_start"},
        },
        interval=0.01,
        autostart=False,
    )
    queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                   "lora_name": "a2r", "epochs": 2, "train_mode": "i2i",
                   "edit_instruction": "make it photoreal"})
    queue.tick()
    assert fake.started is True
    assert fake.plan_values["FAMILY_KIND"] == "Edit LoRA"
    assert fake.plan_values["FAMILY_EDIT_DIR"] == "/uploads/demo_start"
    assert fake.plan_values["FAMILY_EDIT_CAPTION"] == "make it photoreal"


def test_training_queue_i2i_uses_the_explicit_control_dataset(fake, tmp_path):
    uploads: list[tuple[str, str]] = []

    def upload(name: str, control_dataset: str = ""):
        uploads.append((name, control_dataset))
        return {
            "dataset": {"name": name, "path": f"/uploads/{name}"},
            "control_dataset": {"name": control_dataset,
                                "path": f"/uploads/{control_dataset}"},
        }

    queue = TrainingQueue(
        lambda: tmp_path / "train_queue.json",
        client_factory=lambda: client_for(fake),
        dataset_check=lambda name: name == "demo",
        upload_dataset=upload,
        interval=0.01,
        autostart=False,
    )
    job = queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                         "lora_name": "a2r", "epochs": 2, "train_mode": "i2i",
                         "control_dataset": "pairs_start",
                         "edit_instruction": "make it photoreal"})
    assert job["train_mode"] == "i2i"
    assert job["control_dataset"] == "pairs_start"
    queue.tick()
    assert fake.started is True
    assert uploads == [("demo", "pairs_start")]
    assert fake.plan_values["FAMILY_EDIT_DIR"] == "/uploads/pairs_start"


def test_training_queue_i2i_without_a_control_dataset_fails_explicitly(fake, tmp_path):
    queue = TrainingQueue(
        lambda: tmp_path / "train_queue.json",
        client_factory=lambda: client_for(fake),
        dataset_check=lambda name: name == "demo",
        upload_dataset=lambda name: {"dataset": {"name": name,
                                                "path": f"/uploads/{name}"}},
        interval=0.01,
        autostart=False,
    )
    queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                   "lora_name": "a2r", "epochs": 2, "train_mode": "i2i"})
    queue.tick()
    failed = queue.list()[0]
    assert failed["status"] == "failed"
    assert "i2i 控制集" in failed["error"]
    assert fake.started is False


def test_build_train_values_i2i_selects_edit_kind():
    schema = {"families": [{
        "key": "qwen", "display_name": "Qwen",
        "presets": [{"name": "Edit", "values": {"FAMILY_KIND": "Standard"}}],
        "form": {"sections": [{"rows": [
            {"key": "LORA_NAME", "kind": "entry", "default": ""},
            {"key": "MAX_TRAIN_EPOCHS", "kind": "entry", "default": "12"},
            {"key": "FAMILY_KIND", "kind": "radio", "default": "Standard",
             "choices": ["Standard", "Edit LoRA"],
             "sets": {"Edit LoRA": {"FAMILY_EDIT": True}}},
            {"key": "FAMILY_EDIT_DIR", "kind": "folder", "default": ""},
            {"key": "FAMILY_EDIT_CAPTION", "kind": "text", "default": ""},
            {"key": "FAMILY_EDIT_PICTURES", "kind": "radio", "default": "The photo only"},
        ]}]},
    }]}
    _, values = build_train_values(
        schema, "qwen", lora_name="a2r", epochs=12,
        train_mode="i2i", edit_instruction="make it photo-real",
        edit_dir="datasets/a2r_start",
    )
    assert values["FAMILY_KIND"] == "Edit LoRA"
    assert values["FAMILY_EDIT"] is True
    assert values["FAMILY_EDIT_DIR"] == "datasets/a2r_start"
    assert values["FAMILY_EDIT_CAPTION"] == "make it photo-real"
    assert values["FAMILY_EDIT_PICTURES"] == "The photo only"


def test_build_train_values_i2i_requires_edit_support():
    schema = {"families": [{"key": "krea2", "display_name": "Krea 2",
                             "presets": [], "form": {"sections": [{"rows": []}]}}]}
    with pytest.raises(FizgigError, match="Edit LoRA"):
        build_train_values(schema, "krea2", lora_name="x", epochs=1,
                           train_mode="i2i", edit_dir="datasets/x_start")


def test_training_queue_continues_from_checkpoint_after_current_run(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    parent = queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                            "lora_name": "demo", "epochs": 12, "megapixels": "1.0",
                            "sample_prompt": "miku, portrait"})
    queue.tick()
    assert queue.list()[0]["status"] == "running"
    assert queue.list()[0]["epochs"] == 12

    child = queue.continue_job(parent["id"], target_epochs=18)
    assert child["strategy"] == "continue"
    assert child["epochs"] == 18 and child["target_epochs"] == 18
    assert child["parent_job"] == parent["id"]
    # The running job is untouched; no continue request is sent yet.
    assert queue.list()[0]["epochs"] == 12
    assert fake.continue_calls == []

    fake.run_state = "completed"
    queue.tick()
    assert queue.list()[0]["status"] == "completed"
    queue.tick()
    assert fake.continue_calls == [{"id": "fr_demo", "more": "18"}]
    assert queue.list()[-1]["status"] == "running"
    queue.tick()
    assert fake.sample_overrides[-1]["prompts"] == "miku, portrait"

    fake.run_state = "completed"
    queue.tick()
    assert queue.list()[-1]["status"] == "completed"


def test_training_queue_continue_now_requires_confirmation_then_stops_parent(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    parent = queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                            "lora_name": "demo", "epochs": 12})
    queue.tick()
    with pytest.raises(ValueError, match="confirm_stop"):
        queue.continue_job(parent["id"], target_epochs=18, mode="now")
    assert fake.stopped is False

    child = queue.continue_job(parent["id"], target_epochs=18, mode="now", confirm_stop=True)
    assert fake.stopped is True
    assert queue.list()[0]["status"] == "stopped"
    assert queue.list()[0]["epochs"] == 12
    assert child["status"] == "queued"

    queue.tick()
    assert fake.continue_calls == [{"id": "fr_demo", "more": "18"}]
    assert queue.list()[-1]["status"] == "running"


def test_training_queue_waits_for_the_checkpoint_after_stopping(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    parent = queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                            "lora_name": "demo", "epochs": 12})
    queue.tick()
    fake.continue_available = False
    fake.run_result = "running"
    queue.continue_job(parent["id"], target_epochs=18, mode="now", confirm_stop=True)
    queue.tick()
    child = queue.list()[-1]
    assert child["status"] == "queued"
    assert "checkpoint" in child["error"]
    assert fake.continue_calls == []

    fake.continue_available = True
    fake.run_result = "stopped"
    queue.tick()
    assert fake.continue_calls == [{"id": "fr_demo", "more": "18"}]
    assert queue.list()[-1]["status"] == "running"


def test_training_queue_reattaches_a_live_run_after_studio_restart(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    job = queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                         "lora_name": "demo", "epochs": 12})
    queue._jobs[0]["status"] = "interrupted"
    fake.run_state = "running"
    fake.run_lora = "demo"
    fake.run_id = "fr_live"
    queue.tick()
    adopted = queue.list()[0]
    assert adopted["id"] == job["id"]
    assert adopted["status"] == "running"
    assert adopted["fizgig_run_id"] == "fr_live"


def test_training_queue_reconciles_a_run_that_finished_while_studio_was_down(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    job = queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                         "lora_name": "demo", "epochs": 12})
    queue._jobs[0]["status"] = "interrupted"
    fake.run_state = "completed"
    fake.run_lora = "demo"
    fake.run_id = "fr_live"
    queue.tick()
    done = queue.list()[0]
    assert done["id"] == job["id"]
    assert done["status"] == "completed"
    assert done["fizgig_run_id"] == "fr_live"
    assert done["progress"]["percent"] == 12


def test_training_queue_continue_now_stops_an_adopted_live_run(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    parent = queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                            "lora_name": "demo", "epochs": 12})
    queue._jobs[0]["status"] = "interrupted"
    fake.run_state = "running"
    fake.run_lora = "demo"
    with pytest.raises(ValueError, match="confirm_stop"):
        queue.continue_job(parent["id"], target_epochs=18, mode="now")
    queue.continue_job(parent["id"], target_epochs=18, mode="now", confirm_stop=True)
    assert fake.stopped is True
    assert queue.list()[0]["status"] == "stopped"


def test_training_queue_continues_a_paused_run(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    parent = queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                            "lora_name": "demo", "epochs": 12})
    queue.tick()
    fake.run_state = "paused"
    queue.tick()
    assert queue.list()[0]["status"] == "paused"
    queue.continue_job(parent["id"], target_epochs=18)
    queue.tick()
    assert fake.continue_calls == [{"id": "fr_demo", "more": "18"}]
    assert queue.list()[-1]["status"] == "running"


def test_training_queue_stop_and_sample_proxy(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    job = queue.enqueue({"name": "demo", "strategy": "test"})
    queue.tick()
    stopped = queue.stop(job["id"])
    assert stopped["status"] == "stopped" and fake.stopped is True

    # A finished test's sample list can be fetched and its media proxied.
    fake.run_state = "completed"
    fake.started = True
    queue.retry(job["id"])
    queue.tick()
    fake.run_state = "completed"
    queue.tick()
    sample = queue.samples(job["id"])["items"][0]
    assert sample["local"]
    assert queue.sample_file(job["id"], sample["path"]) is not None
    response = queue.sample_response(job["id"], sample["path"])
    try:
        assert response.content == b"preview-image"
    finally:
        response.close()
    with pytest.raises(ValueError):
        queue.sample_response(job["id"], "/etc/passwd")


def test_completed_job_keeps_its_sample_snapshot(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    job = queue.enqueue({"name": "demo", "strategy": "formal", "family": "krea2",
                         "lora_name": "demo", "epochs": 12})
    queue.tick()
    fake.run_state = "completed"
    queue.tick()
    original = queue.samples(job["id"])["items"]
    assert [item["name"] for item in original] == ["demo_e000001_01.jpg"]

    # Fizgig keeps the same run id after a continuation.  Asking the parent
    # job for its samples must not pull the child's newer epochs into it.
    fake.sample_name = "demo_e000009_01.jpg"
    fake.sample_epoch = 9
    assert queue.samples(job["id"])["items"] == original


def test_sample_volume_fallback_recovers_when_fizgig_is_stopped(fake, tmp_path):
    class OfflineClient:
        def media(self, _path):
            raise FizgigError("container stopped")

    def fallback(_path, target):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"from-volume")
        return True

    queue = TrainingQueue(
        lambda: tmp_path / "train_queue.json",
        client_factory=lambda: OfflineClient(),
        dataset_check=lambda name: name == "demo",
        upload_dataset=lambda name: {},
        samples_dir=lambda: tmp_path / "train_samples",
        sample_fallback=fallback,
        autostart=False,
    )
    items = queue._cache_samples_locked({"id": "tq_volume"}, [{
        "name": "demo_e000002_00.png",
        "path": "/mnt/fizgig/output_loras/sample/demo_e000002_00.png",
        "epoch": 2,
    }])
    assert items[0]["local"]
    queue._loaded_path = str(queue._path())
    queue._jobs = [{"id": "tq_volume", "samples": items}]
    assert queue.sample_file("tq_volume", items[0]["path"]).read_bytes() == b"from-volume"


def test_removing_a_job_deletes_its_local_sample_cache(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    job = queue.enqueue({"name": "demo", "strategy": "test"})
    queue.tick()
    fake.run_state = "completed"
    queue.tick()
    sample_dir = tmp_path / "train_samples" / job["id"]
    assert sample_dir.is_dir() and any(sample_dir.iterdir())
    queue.remove(job["id"])
    assert not sample_dir.exists()


def test_training_queue_survives_a_restart(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    job = queue.enqueue({"name": "demo", "strategy": "test"})
    reloaded = _queue(tmp_path, fake)
    jobs = reloaded.list()
    assert jobs[0]["id"] == job["id"]
    assert jobs[0]["status"] == "queued"


def test_training_queue_waits_for_modal_runtime_without_failing(fake, tmp_path):
    ready = {"ok": False, "detail": "Modal 尚未启动"}
    queue = TrainingQueue(
        lambda: tmp_path / "train_queue.json",
        client_factory=lambda: client_for(fake),
        dataset_check=lambda name: name == "demo",
        upload_dataset=lambda name: {"dataset": {"name": name, "path": f"/uploads/{name}"}},
        ready_check=lambda: (ready["ok"], ready["detail"]),
        interval=0.01,
        autostart=False,
    )
    job = queue.enqueue({"name": "demo", "strategy": "formal"})
    queue.tick()
    waiting = queue.list()[0]
    assert waiting["status"] == "queued"
    assert waiting["waiting_for_runtime"] is True
    assert waiting["error"] == "Modal 尚未启动"
    assert fake.started is False

    ready["ok"] = True
    queue.tick()
    assert queue.list()[0]["status"] == "running"
    assert fake.started is True
    assert queue.list()[0]["waiting_for_runtime"] is False


@pytest.fixture()
def queue_api(tmp_path, monkeypatch, dataset, fake):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    save_config(tmp_path, {"url": fake.url, "proxy_token": "wk-test.ws-test",
                          "epochs": 3})
    server_mod._reset_fizgig_client()
    queue = TrainingQueue(
        lambda: tmp_path / "train_queue.json",
        client_factory=lambda: client_for(fake),
        dataset_check=lambda name: name == "demo",
        upload_dataset=lambda name: {"dataset": {"name": name, "path": f"/uploads/{name}"}},
        autostart=False,
    )
    monkeypatch.setattr(server_mod, "training_queue", queue)
    try:
        yield TestClient(server_mod.app), queue, fake
    finally:
        server_mod._reset_fizgig_client()


@pytest.fixture()
def dataset_cache_queue_api(tmp_path, monkeypatch, dataset, fake):
    """Queue wired to the real fingerprint/upload callbacks."""
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    save_config(tmp_path, {"url": fake.url, "proxy_token": "wk-test.ws-test",
                          "epochs": 3})
    server_mod._reset_fizgig_client()
    queue = TrainingQueue(
        lambda: tmp_path / "train_queue.sqlite3",
        client_factory=lambda: client_for(fake),
        dataset_check=lambda name: server_mod._dataset_dir(name) is not None,
        upload_dataset=lambda name, control_dataset="": server_mod._fizgig_upload(
            name, control_dataset=control_dataset),
        ensure_dataset=lambda name, control_dataset="": server_mod._ensure_fizgig_dataset(
            name, control_dataset=control_dataset),
        check_dataset=lambda name, control_dataset="": server_mod._ensure_fizgig_dataset(
            name, control_dataset=control_dataset, upload=False),
        autostart=False,
    )
    monkeypatch.setattr(server_mod, "training_queue", queue)
    try:
        yield TestClient(server_mod.app), queue, fake
    finally:
        server_mod._reset_fizgig_client()


def _make_cache_dataset(root: Path, count: int = 37) -> Path:
    dataset = root / "dataset" / "cache_demo"
    dataset.mkdir(parents=True)
    for index in range(count):
        (dataset / f"{index:04d}.png").write_bytes(
            make_png(color=(index, (index * 3) % 255, 40), size=(48, 48)))
        (dataset / f"{index:04d}.txt").write_text(
            f"cache_demo, picture {index}\n")
    (dataset / "dataset_info.json").write_text(json.dumps({"images": count}))
    return dataset


def _cache_enqueue(client: TestClient, on_conflict: str = "fail") -> dict:
    response = client.post("/api/train/queue", json={
        "name": "cache_demo", "strategy": "formal", "family": "krea2",
        "lora_name": "cache_demo", "epochs": 4, "on_conflict": on_conflict,
    })
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ok"] is True, payload
    return payload


def test_enqueue_reuploads_only_when_dataset_content_changes(
        dataset_cache_queue_api, tmp_path):
    client, _queue, fake = dataset_cache_queue_api
    dataset = _make_cache_dataset(tmp_path)
    txt = dataset / "0035.txt"

    first = _cache_enqueue(client)
    assert first["dataset_cached"] is False
    assert first["dataset_uploaded"]["files"] == 37
    assert first["dataset_uploaded"]["bytes"] > 0
    assert len(fake.uploads) == 1 and fake.uploads[0]["folder"] == "cache_demo"
    fingerprint = first["dataset_fingerprint"]
    assert fingerprint

    cached = _cache_enqueue(client, on_conflict="suffix")
    assert cached["dataset_cached"] is True
    assert cached["dataset_uploaded"] is None
    assert cached["dataset_fingerprint"] == fingerprint
    assert len(fake.uploads) == 1

    # A timestamp-only change is not content: the cached upload is still valid.
    stamp = 1_700_000_000
    for path in dataset.iterdir():
        os.utime(path, (stamp, stamp))
    touched = _cache_enqueue(client, on_conflict="suffix")
    assert touched["dataset_cached"] is True
    assert touched["dataset_uploaded"] is None
    assert len(fake.uploads) == 1

    txt.write_text("cache_demo, corrected picture 35\n")
    changed = _cache_enqueue(client, on_conflict="suffix")
    assert changed["dataset_cached"] is False
    assert changed["dataset_uploaded"]["files"] == 37
    assert changed["dataset_fingerprint"] != fingerprint
    assert len(fake.uploads) == 2
    assert fake.uploads[-1]["folder"] == "cache_demo"


def test_continue_rechecks_dataset_fingerprint(dataset_cache_queue_api, tmp_path):
    client, queue, fake = dataset_cache_queue_api
    dataset = _make_cache_dataset(tmp_path)
    parent = _cache_enqueue(client)["job"]
    queue._jobs[0]["status"] = "completed"
    queue._save_locked()

    cached = client.post(f"/api/train/queue/{parent['id']}/continue", json={
        "target_epochs": 8,
    }).json()
    assert cached["ok"] is True, cached
    assert cached["dataset_cached"] is True
    assert cached["dataset_uploaded"] is None
    assert len(fake.uploads) == 1

    (dataset / "0035.txt").write_text("cache_demo, continue with corrected 35\n")
    changed = client.post(f"/api/train/queue/{parent['id']}/continue", json={
        "target_epochs": 8,
    }).json()
    assert changed["ok"] is True, changed
    assert changed["dataset_cached"] is False
    assert changed["dataset_uploaded"]["files"] == 37
    assert len(fake.uploads) == 2


def test_continue_probe_does_not_upload_while_parent_runs(
        dataset_cache_queue_api, tmp_path):
    client, queue, fake = dataset_cache_queue_api
    _make_cache_dataset(tmp_path)
    parent = _cache_enqueue(client)["job"]
    queue.tick()
    assert queue.list()[0]["status"] == "running"

    response = client.post(f"/api/train/queue/{parent['id']}/continue", json={
        "target_epochs": 8,
    }).json()
    assert response["ok"] is True, response
    assert response["dataset_cached"] is True
    assert response["dataset_uploaded"] is None
    assert len(fake.uploads) == 1


def test_dataset_cache_survives_restart_and_legacy_jobs_recompute(
        dataset_cache_queue_api, tmp_path, fake):
    client, queue, _fake = dataset_cache_queue_api
    dataset = _make_cache_dataset(tmp_path)
    first = _cache_enqueue(client)
    assert len(fake.uploads) == 1

    # Drop the new fields to mirror a row written by an older Studio build.
    job = queue._jobs[0]
    for key in ("dataset_cached", "dataset_uploaded", "dataset_fingerprint",
                "dataset_remote", "control_dataset_cached",
                "control_dataset_fingerprint", "control_dataset_remote",
                "dataset_cache_error"):
        job.pop(key, None)
    job["status"] = "queued"
    queue._save_locked()

    restarted = TrainingQueue(
        lambda: tmp_path / "train_queue.sqlite3",
        client_factory=lambda: client_for(fake),
        dataset_check=lambda name: server_mod._dataset_dir(name) is not None,
        upload_dataset=lambda name, control_dataset="": server_mod._fizgig_upload(
            name, control_dataset=control_dataset),
        ensure_dataset=lambda name, control_dataset="": server_mod._ensure_fizgig_dataset(
            name, control_dataset=control_dataset),
        check_dataset=lambda name, control_dataset="": server_mod._ensure_fizgig_dataset(
            name, control_dataset=control_dataset, upload=False),
        autostart=False,
    )
    restarted.tick()
    refreshed = restarted.list()[0]
    assert refreshed["dataset_cached"] is True
    assert refreshed["dataset_fingerprint"] == first["dataset_fingerprint"]
    assert len(fake.uploads) == 1

    # The same legacy row must not reuse the remote copy after a local edit.
    (dataset / "0035.txt").write_text("cache_demo, restart sees a correction\n")
    restarted.stop_worker()
    fake.run_state = "idle"
    restarted._jobs[0]["status"] = "queued"
    for key in ("dataset_cached", "dataset_uploaded", "dataset_fingerprint",
                "dataset_remote", "dataset_cache_error"):
        restarted._jobs[0].pop(key, None)
    restarted._save_locked()
    restarted.tick()
    changed = restarted.list()[0]
    assert changed["dataset_cached"] is False
    assert changed["dataset_uploaded"]["files"] == 37
    assert len(fake.uploads) == 2


def test_training_queue_api_test_approve_and_samples(queue_api):
    client, queue, fake = queue_api
    created = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "test", "family": "krea2",
        "lora_name": "demo", "epochs": 6, "megapixels": "1.0",
    }).json()
    assert created["ok"] is True
    job = created["job"]
    assert job["epochs"] == 2 and job["megapixels"] == "0.25"
    assert job["formal_epochs"] == 6 and job["formal_megapixels"] == "1.0"

    queue.tick()
    fake.run_state = "completed"
    queue.tick()
    listing = client.get("/api/train/queue").json()
    waiting = next(item for item in listing["jobs"] if item["id"] == job["id"])
    assert waiting["status"] == "waiting_approval"

    samples = client.get(f"/api/train/queue/{job['id']}/samples").json()
    assert samples["items"][0]["url"].startswith("/api/train/queue/")
    image = client.get(samples["items"][0]["url"])
    assert image.status_code == 200 and image.content == b"preview-image"

    approved = client.post(f"/api/train/queue/{job['id']}/approve", json={
        "epochs": 8, "megapixels": "1.5",
    }).json()
    assert approved["ok"] is True
    assert approved["resolved_lora_name"] == "demo"
    assert approved["on_conflict"] == "fail"
    assert approved["conflict_resolution"]["action"] == "none"
    formal = next(item for item in approved["jobs"] if item["strategy"] == "formal")
    assert formal["status"] == "queued"
    assert formal["epochs"] == 8 and formal["megapixels"] == "1.5"


def test_training_queue_api_continue_creates_a_new_job(queue_api):
    client, queue, fake = queue_api
    parent = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "epochs": 12,
    }).json()["job"]
    queue.tick()
    fake.run_state = "completed"
    queue.tick()

    response = client.post(f"/api/train/queue/{parent['id']}/continue", json={
        "target_epochs": 18, "mode": "after_current",
    })
    assert response.status_code == 200, response.text
    child = response.json()["job"]
    assert child["strategy"] == "continue"
    assert child["epochs"] == 18 and child["parent_job"] == parent["id"]
    assert next(item for item in response.json()["jobs"] if item["id"] == parent["id"])["epochs"] == 12

    queue.tick()
    assert fake.continue_calls == [{"id": "fr_demo", "more": "18"}]


def test_training_queue_api_continue_inherits_sample_settings(queue_api, tmp_path):
    client, queue, _fake = queue_api
    refs = tmp_path / "raw" / "decensor_sample_refs"
    refs.mkdir(parents=True)
    for index, text in enumerate(("edit one", "edit two", "edit three"), start=1):
        (refs / f"{index}.png").write_bytes(make_png(size=(640, 640)))
        (refs / f"{index}.txt").write_text(text)
    parent = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "epochs": 12,
        "sample_reference_dataset": "decensor_sample_refs",
        "sample_pairing": "one_to_one", "sample_use_ref_captions": True,
        "overrides": {"SAMPLE_EVERY_N_EPOCHS": 3},
    }).json()["job"]
    assert parent["sample_prompts"] == ["edit one", "edit two", "edit three"]
    queue._jobs[0]["status"] = "completed"

    response = client.post(f"/api/train/queue/{parent['id']}/continue", json={
        "target_epochs": 18,
    })
    assert response.status_code == 200, response.text
    child = response.json()["job"]
    for key in (
        "sample_reference_dataset", "sample_reference_dir", "sample_references",
        "sample_pairing", "sample_use_ref_captions", "sample_max_outputs",
        "sample_every_n_epochs", "sample_outputs_per_epoch",
        "resolved_sample_references", "sample_warnings", "sample_prompts",
        "sample_prompts_exact", "sample_prompt", "sample_refs_remote_dir",
    ):
        assert child[key] == parent[key], key
    assert child["sample_pairing"] == "one_to_one"
    assert child["sample_every_n_epochs"] == 3
    assert [item["prompt"] for item in child["resolved_sample_references"]] == [
        "edit one", "edit two", "edit three",
    ]


def test_training_queue_api_continue_overrides_sample_settings(queue_api, tmp_path):
    client, queue, _fake = queue_api
    parent_refs = tmp_path / "raw" / "decensor_sample_refs"
    other_refs = tmp_path / "raw" / "other_refs"
    parent_refs.mkdir(parents=True)
    other_refs.mkdir(parents=True)
    for index, text in enumerate(("parent one", "parent two", "parent three"), start=1):
        (parent_refs / f"{index}.png").write_bytes(make_png(size=(640, 640)))
        (parent_refs / f"{index}.txt").write_text(text)
    for index, text in enumerate(("new one", "new two"), start=1):
        (other_refs / f"{index}.png").write_bytes(make_png(size=(720, 720)))
        (other_refs / f"{index}.txt").write_text(text)
    parent = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "epochs": 12,
        "sample_reference_dataset": "decensor_sample_refs",
        "sample_pairing": "one_to_one", "sample_use_ref_captions": True,
        "overrides": {"SAMPLE_EVERY_N_EPOCHS": 3},
    }).json()["job"]
    queue._jobs[0]["status"] = "completed"

    response = client.post(f"/api/train/queue/{parent['id']}/continue", json={
        "target_epochs": 18,
        "sample_reference_dataset": "other_refs",
        "sample_pairing": "one_to_one",
        "sample_use_ref_captions": False,
        "sample_max_outputs": 5,
        "sample_prompts_exact": ["new prompt one", "new prompt two"],
        "sample_every_n_epochs": 2,
    })
    assert response.status_code == 200, response.text
    child = response.json()["job"]
    assert child["sample_reference_dataset"] == "other_refs"
    assert all("other_refs" in item["local"] for item in child["resolved_sample_references"])
    assert child["sample_references"] != parent["sample_references"]
    assert child["sample_pairing"] == "one_to_one"
    assert child["sample_use_ref_captions"] is False
    assert child["sample_max_outputs"] == 5
    assert child["sample_every_n_epochs"] == 2
    assert child["sample_prompts"] == ["new prompt one", "new prompt two"]
    assert child["sample_prompts_exact"] == ["new prompt one", "new prompt two"]
    assert [item["prompt"] for item in child["resolved_sample_references"]] == [
        "new prompt one", "new prompt two",
    ]
    assert child["sample_refs_remote_dir"].endswith("/sample_refs/demo")


def test_training_queue_api_continue_reexplicit_same_dataset_matches_parent(
        queue_api, tmp_path):
    client, queue, _fake = queue_api
    refs = tmp_path / "raw" / "decensor_sample_refs"
    refs.mkdir(parents=True)
    for index, text in enumerate(("edit one", "edit two", "edit three"), start=1):
        (refs / f"{index}.png").write_bytes(make_png(size=(640, 640)))
        (refs / f"{index}.txt").write_text(text)
    parent = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "epochs": 12,
        "sample_reference_dataset": "decensor_sample_refs",
        "sample_pairing": "one_to_one", "sample_use_ref_captions": True,
    }).json()["job"]
    queue._jobs[0]["status"] = "completed"

    response = client.post(f"/api/train/queue/{parent['id']}/continue", json={
        "target_epochs": 18,
        "sample_reference_dataset": "decensor_sample_refs",
    })
    assert response.status_code == 200, response.text
    child = response.json()["job"]
    assert child["sample_reference_dataset"] == parent["sample_reference_dataset"]
    assert child["resolved_sample_references"] == parent["resolved_sample_references"]
    assert child["sample_prompts"] == parent["sample_prompts"]
    assert child["sample_refs_remote_dir"] == parent["sample_refs_remote_dir"]


def test_training_queue_api_continue_accepts_refs_for_a_legacy_parent(
        queue_api, tmp_path):
    client, queue, _fake = queue_api
    refs = tmp_path / "raw" / "decensor_sample_refs"
    refs.mkdir(parents=True)
    for index, text in enumerate(("edit one", "edit two", "edit three"), start=1):
        (refs / f"{index}.png").write_bytes(make_png(size=(640, 640)))
        (refs / f"{index}.txt").write_text(text)
    parent = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "epochs": 12,
        "sample_prompts_exact": ["old one", "old two", "old three", "old four"],
    }).json()["job"]
    # Mirror a pre-c8543ace row: prompts exist, but no sample reference keys.
    queue._jobs[0].update({
        "sample_reference_dataset": "",
        "sample_reference_dir": "",
        "sample_references": [],
        "sample_pairing": "first_only",
        "sample_use_ref_captions": False,
        "sample_max_outputs": 12,
        "sample_every_n_epochs": 0,
        "sample_outputs_per_epoch": 0,
        "resolved_sample_references": [],
        "sample_warnings": [],
        "sample_refs_remote_dir": "",
        "status": "completed",
        "run": {"values": {"SAMPLE_PROMPT": "\n".join(
            ["old one", "old two", "old three", "old four"])}},
    })

    response = client.post(f"/api/train/queue/{parent['id']}/continue", json={
        "target_epochs": 18,
        "sample_reference_dataset": "decensor_sample_refs",
    })
    assert response.status_code == 200, response.text
    child = response.json()["job"]
    assert child["sample_reference_dataset"] == "decensor_sample_refs"
    assert child["sample_pairing"] == "one_to_one"
    assert child["sample_prompts"] == ["old one", "old two", "old three", "old four"]
    assert len(child["resolved_sample_references"]) == 3
    assert [item["ref"] for item in child["resolved_sample_references"]] == [
        "1.png", "2.png", "3.png",
    ]
    assert [item["prompt"] for item in child["resolved_sample_references"]] == [
        "old one", "old two", "old three",
    ]


def test_training_queue_api_prefixes_the_dataset_trigger(queue_api):
    client, _queue, _fake = queue_api
    created = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "lora_name": "demo", "epochs": 4,
        "sample_prompt": "portrait, soft light",
    }).json()
    job = created["job"]
    assert job["sample_prompt"] == "miku, portrait, soft light"
    assert job["sample_prompts"] == ["miku, portrait, soft light"]


def test_training_queue_api_keeps_an_explicit_prompt_list_verbatim(queue_api):
    client, _queue, _fake = queue_api
    job = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "lora_name": "demo", "epochs": 4,
        "sample_prompts": ["portrait, soft light"],
    }).json()["job"]
    assert job["sample_prompts"] == ["portrait, soft light"]
    assert job["sample_prompt"] == "portrait, soft light"


def test_training_queue_api_resolves_i2i_from_dataset_info(queue_api, dataset):
    client, _queue, _fake = queue_api
    info = json.loads((dataset / "dataset_info.json").read_text())
    info.update({"type": "i2i", "control_dir": "_control"})
    (dataset / "dataset_info.json").write_text(json.dumps(info))

    created = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "lora_name": "demo", "epochs": 2,
    }).json()
    assert created["ok"] is True
    job = created["job"]
    assert job["train_mode"] == "i2i"
    assert job["control_dataset"] == "demo_start"

    forced = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "lora_name": "demo_t2i", "epochs": 2,
        "train_mode": "t2i", "control_dataset": "ignored_start",
    }).json()["job"]
    assert forced["train_mode"] == "t2i"
    assert forced["control_dataset"] == ""

    explicit = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "lora_name": "demo_i2i", "epochs": 2,
        "train_mode": "i2i", "control_dataset": "pairs_start",
    }).json()["job"]
    assert explicit["train_mode"] == "i2i"
    assert explicit["control_dataset"] == "pairs_start"


def test_enqueue_does_not_copy_dataset_captions_into_prompts(queue_api, dataset):
    client, _queue, _fake = queue_api
    # No explicit trigger anywhere: captions and 0000.txt must stay model
    # context only, never extra preview prompts.
    (dataset / "dataset_info.json").write_text(json.dumps({"images": 2}))
    long_caption = "miku, " + "a very detailed caption " * 20
    (dataset / "items.json").write_text(json.dumps([{
        "file": "0000.jpg", "caption": long_caption, "captioned": True,
    }]))
    (dataset / "0000.txt").write_text(long_caption + "\n")

    job = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "lora_name": "demo", "epochs": 2,
        "sample_prompts": ["portrait, soft light"],
    }).json()["job"]
    assert job["sample_prompts"] == ["portrait, soft light"]
    assert job["sample_prompt"] == "portrait, soft light"


def test_enqueue_echoes_resolved_i2i_overrides_and_estimate(queue_api, dataset):
    client, _queue, _fake = queue_api
    (dataset / "dataset_info.json").write_text(json.dumps({
        "type": "i2i", "images": 2, "trigger": "", "control_dir": "_control",
        "control_dataset": "demo_start", "instruction_mode": True,
    }))
    created = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo_lora", "epochs": 12, "megapixels": "1.05",
        "sample_prompts": ["portrait, soft light"],
        "overrides": {"NETWORK_DIM": 16, "FOO": 1},
    }).json()
    assert created["ok"] is True
    assert created["train_mode"] == "i2i"
    assert created["control_dataset"] == "demo_start"
    assert created["resolved_lora_name"] == "demo_lora"
    assert created["overrides_applied"]["NETWORK_DIM"] == 16
    assert created["overrides_ignored"] == ["FOO"]
    assert created["warnings"]
    assert created["estimate"]["total_steps"] == 24
    assert created["estimate"]["eta_seconds"] > 0
    assert created["job"]["sample_prompts"] == ["portrait, soft light"]
    assert created["job"]["sample_prompt"] == "portrait, soft light"


def test_override_types_and_enums_are_normalised():
    overrides = {
        "FAMILY_PRECISION": "bf16",
        "OPTIMIZER_TYPE": "adamw",
        "LEARNING_RATE": "1e-4",
        "NETWORK_DIM": "8.0",
        "NETWORK_ALPHA": "8",
        "SAVE_EVERY_N_EPOCHS": "2",
        "COMPILE_BLOCKS": "on",
        "BLOCKS_SWAP": "4",
        "GRADIENT_ACCUMULATION": "2",
        "STAGE_MP": "0.25",
        "MASKED_TRAINING": "false",
        "SAMPLE_EVERY_N_EPOCHS": "3",
    }
    _family, values = build_train_values(
        SCHEMA, "krea2", lora_name="demo", epochs=4, overrides=overrides)
    assert values["FAMILY_PRECISION"] == "bf16 (full precision)"
    assert values["OPTIMIZER_TYPE"] == "adamw"
    assert values["LEARNING_RATE"] == pytest.approx(1e-4)
    assert values["NETWORK_DIM"] == 8
    assert values["NETWORK_ALPHA"] == 8.0
    assert values["SAVE_EVERY_N_EPOCHS"] == 2
    assert values["COMPILE_BLOCKS"] == "On"
    assert values["BLOCKS_SWAP"] == "4"
    assert values["GRADIENT_ACCUMULATION"] == 2
    assert values["STAGE_MP"] == "0.25"
    assert values["MASKED_TRAINING"] is False
    assert values["SAMPLE_EVERY_N_EPOCHS"] == 3
    _family, truthy = build_train_values(
        SCHEMA, "krea2", lora_name="demo", epochs=4,
        overrides={"MASKED_TRAINING": "true"})
    assert truthy["MASKED_TRAINING"] is True
    _family, floats = build_train_values(
        SCHEMA, "krea2", lora_name="demo", epochs=4,
        overrides={"NETWORK_DIM": 8.0, "NETWORK_ALPHA": 8.0})
    assert floats["NETWORK_DIM"] == 8
    assert floats["NETWORK_ALPHA"] == 8.0
    _family, enum_labels = build_train_values(
        SCHEMA, "krea2", lora_name="demo", epochs=4,
        overrides={"BLOCKS_SWAP": "4  (Light)", "STAGE_MP": "Off",
                   "COMPILE_BLOCKS": "OFF"})
    assert enum_labels["BLOCKS_SWAP"] == "4  (Light)"
    assert enum_labels["STAGE_MP"] == "Off"
    assert enum_labels["COMPILE_BLOCKS"] == "Off"


def test_override_rejects_invalid_values_and_unsupported_keys():
    family = next(item for item in SCHEMA["families"] if item["key"] == "krea2")
    applied, ignored, warnings = resolve_train_overrides(family, {
        "FAMILY_PRECISION": "fp16",
        "OPTIMIZER_TYPE": "bogus",
        "LEARNING_RATE": "0",
        "NETWORK_DIM": 8.5,
        "NETWORK_ALPHA": "-1",
        "SAVE_EVERY_N_EPOCHS": "0",
        "COMPILE_BLOCKS": "sometimes",
        "BLOCKS_SWAP": "99",
        "GRADIENT_ACCUMULATION": "1.5",
        "STAGE_MP": "0.9",
        "MASKED_TRAINING": "maybe",
        "UNKNOWN_KEY": 1,
    })
    assert applied == {}
    assert set(ignored) == {
        "FAMILY_PRECISION", "OPTIMIZER_TYPE", "LEARNING_RATE", "NETWORK_DIM",
        "NETWORK_ALPHA", "SAVE_EVERY_N_EPOCHS", "COMPILE_BLOCKS", "BLOCKS_SWAP",
        "GRADIENT_ACCUMULATION", "STAGE_MP", "MASKED_TRAINING", "UNKNOWN_KEY",
    }
    assert any("UNKNOWN_KEY" in warning for warning in warnings)
    for key in set(ignored) - {"UNKNOWN_KEY"}:
        assert any(key in warning for warning in warnings), key


def test_override_key_missing_from_one_family_is_ignored():
    schema = {"families": [{
        "key": "acestep15xl", "display_name": "ACE-Step",
        "presets": [],
        "form": {"sections": [{"rows": [
            {"key": "NETWORK_DIM", "kind": "entry", "default": "4"},
            {"key": "FAMILY_PRECISION", "kind": "choice", "default": "Off",
             "choices": ["Off"]},
        ]}]},
    }]}
    family, values = build_train_values(
        schema, "acestep15xl", lora_name="demo", epochs=1,
        overrides={"NETWORK_DIM": 8, "COMPILE_BLOCKS": "On"})
    assert values["NETWORK_DIM"] == 8
    applied, ignored, warnings = resolve_train_overrides(family, {
        "NETWORK_DIM": 8, "COMPILE_BLOCKS": "On"})
    assert applied == {"NETWORK_DIM": 8}
    assert ignored == ["COMPILE_BLOCKS"]
    assert any("COMPILE_BLOCKS" in warning for warning in warnings)


def test_dry_run_precision_override_reaches_plan_train_cmd(queue_api):
    client, _queue, fake = queue_api
    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "epochs": 4, "dry_run": True,
        "overrides": {"FAMILY_PRECISION": "bf16"},
    }).json()
    assert response["ok"] is True
    assert response["overrides_applied"]["FAMILY_PRECISION"] == "bf16 (full precision)"
    assert response["overrides_ignored"] == []
    assert fake.plan_values["FAMILY_PRECISION"] == "bf16 (full precision)"
    assert "--precision bf16" in response["plan"]["train_cmd"]
    assert "--precision auto" not in response["plan"]["train_cmd"]
    assert "--precision bf16" in response["train_cmd"]
    assert plan_train_cmd(response["plan"]) == response["train_cmd"]


def test_dry_run_masked_training_string_true_reaches_plan(queue_api):
    client, _queue, _fake = queue_api
    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "epochs": 4, "dry_run": True,
        "overrides": {"MASKED_TRAINING": "true"},
    }).json()
    assert response["overrides_applied"]["MASKED_TRAINING"] is True
    assert "--masked_training" in response["plan"]["train_cmd"]


def test_queue_start_applies_normalised_overrides(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    job = queue.enqueue({
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "epochs": 4,
        "overrides": {
            "FAMILY_PRECISION": "bf16",
            "OPTIMIZER_TYPE": "adamw",
            "LEARNING_RATE": "1e-4",
            "NETWORK_DIM": "8",
            "NETWORK_ALPHA": "8",
            "SAVE_EVERY_N_EPOCHS": "2",
            "COMPILE_BLOCKS": "on",
            "BLOCKS_SWAP": "4",
            "GRADIENT_ACCUMULATION": "2",
            "STAGE_MP": "0.25",
            "MASKED_TRAINING": "false",
            "SAMPLE_EVERY_N_EPOCHS": 3,
        },
    })
    queue.tick()
    running = queue.list()[0]
    assert running["status"] == "running"
    assert fake.plan_values["FAMILY_PRECISION"] == "bf16 (full precision)"
    assert fake.plan_values["MASKED_TRAINING"] is False
    assert fake.plan_values["COMPILE_BLOCKS"] == "On"
    assert fake.plan_values["BLOCKS_SWAP"] == "4"
    assert fake.plan_values["SAMPLE_EVERY_N_EPOCHS"] == 3
    command = running["plan"]["train_cmd"]
    assert "--precision bf16" in command
    assert "--network_dim 8" in command
    assert "--network_alpha 8.0" in command
    assert "--learning_rate 0.0001" in command
    assert "--save_every_n_epochs 2" in command
    assert "--compile_blocks on" in command
    assert "--blocks_to_swap 4" in command
    assert "--gradient_accumulation_steps 2" in command
    assert "--optimizer_type adamw" in command
    assert "--masked_training" not in command
    assert "--sample_every_n_epochs 3" in command
    assert job["id"]


def test_enqueue_resolves_and_caches_sample_reference_dataset(queue_api, tmp_path):
    client, _queue, fake = queue_api
    refs = tmp_path / "raw" / "decensor_sample_refs"
    refs.mkdir(parents=True)
    for index, text in enumerate(("first edit", "second edit", "third edit"), start=1):
        (refs / f"{index}.png").write_bytes(make_png(size=(640, 640)))
        (refs / f"{index}.txt").write_text(text)
    body = {
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "sample_reference_dataset": "decensor_sample_refs",
        "sample_pairing": "one_to_one", "sample_use_ref_captions": True,
        "overrides": {"SAMPLE_EVERY_N_EPOCHS": 3},
    }
    created = client.post("/api/train/queue", json=body).json()
    assert created["ok"] is True
    assert created["sample_pairing"] == "one_to_one"
    assert created["sample_every_n_epochs"] == 3
    assert created["sample_outputs_per_epoch"] == 3
    assert created["sample_refs_uploaded"] == 3
    assert created["cached"] is False
    assert [item["prompt"] for item in created["resolved_sample_references"]] == [
        "first edit", "second edit", "third edit",
    ]
    assert all(item["remote"].startswith("/uploads/sample_refs/demo/")
               for item in created["resolved_sample_references"])
    assert created["job"]["sample_prompts"] == ["first edit", "second edit", "third edit"]
    assert len([call for call in fake.requests
                if call[0] == "POST" and call[1].startswith("/api/upload")]) == 1

    cached = client.post("/api/train/queue", json={**body, "on_conflict": "suffix"}).json()
    assert cached["cached"] is True
    assert cached["sample_refs_uploaded"] == 0
    assert cached["resolved_lora_name"] == "demo_2"
    assert cached["conflict_resolution"]["action"] == "suffix"
    assert len([call for call in fake.requests
                if call[0] == "POST" and call[1].startswith("/api/upload")]) == 1


def test_queue_start_sends_the_sample_reference_values(queue_api, tmp_path):
    client, queue, fake = queue_api
    refs = tmp_path / "raw" / "decensor_sample_refs"
    refs.mkdir(parents=True)
    for index, text in enumerate(("first edit", "second edit"), start=1):
        (refs / f"{index}.png").write_bytes(make_png(size=(640, 640)))
        (refs / f"{index}.txt").write_text(text)
    client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "sample_reference_dataset": "decensor_sample_refs",
        "sample_pairing": "one_to_one", "sample_use_ref_captions": True,
        "overrides": {"SAMPLE_EVERY_N_EPOCHS": 3},
    })
    queue.tick()
    assert fake.plan_values["SAMPLE_REFERENCE_DIR"] == "/uploads/sample_refs/demo"
    assert fake.plan_values["SAMPLE_PAIRING"] == "one_to_one"
    assert fake.plan_values["SAMPLE_MAX_OUTPUTS"] == "12"
    assert fake.plan_values["SAMPLE_PROMPT"] == "first edit\nsecond edit"


def _write_sample_refs(root: Path, captions: list[str]) -> Path:
    refs = root / "raw" / "sample_refs"
    refs.mkdir(parents=True)
    for index, caption in enumerate(captions, start=1):
        (refs / f"{index}.png").write_bytes(make_png(size=(640, 640)))
        (refs / f"{index}.txt").write_text(caption)
    return refs


def test_dry_run_plan_forwards_multi_reference_flags_and_a_run_prompt_file(
        queue_api, tmp_path):
    client, _queue, fake = queue_api
    _write_sample_refs(tmp_path, ["first edit", "second edit", "third edit"])

    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "dry_run": True,
        "sample_reference_dataset": "sample_refs",
        "sample_pairing": "one_to_one", "sample_use_ref_captions": True,
        "sample_max_outputs": 12,
    }).json()

    assert response["ok"] is True
    assert fake.plan_values["SAMPLE_REFERENCE_DIR"] == (
        "/mnt/fizgig/datasets/sample_refs/demo")
    assert fake.plan_values["SAMPLE_PAIRING"] == "one_to_one"
    assert fake.plan_values["SAMPLE_MAX_OUTPUTS"] == "12"
    assert fake.plan_values["SAMPLE_PROMPT"] == (
        "first edit\nsecond edit\nthird edit")

    stages = {stage["name"]: stage for stage in response["plan"]["stages"]}
    command = stages["Training"]["cmd"]
    assert command[command.index("--sample_reference_dir") + 1] == (
        "/mnt/fizgig/datasets/sample_refs/demo")
    assert command[command.index("--sample_pairing") + 1] == "one_to_one"
    assert command[command.index("--sample_max_outputs") + 1] == "12"
    prompts_file = command[command.index("--sample_prompts") + 1]
    assert prompts_file == "/out/sample/demo_prompts.txt"
    assert "moss_image_edit_prompt" not in prompts_file
    assert response["train_cmd"] == plan_train_cmd(response["plan"])


def test_queue_plan_uses_the_uploaded_reference_dir_without_the_shared_prompt(
        queue_api, tmp_path):
    client, queue, _fake = queue_api
    _write_sample_refs(tmp_path, ["first edit", "second edit", "third edit"])
    client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo",
        "sample_reference_dataset": "sample_refs",
        "sample_pairing": "one_to_one", "sample_use_ref_captions": True,
    })
    queue.tick()

    running = queue.list()[0]
    assert running["status"] == "running"
    command = running["plan"]["stages"][1]["cmd"]
    assert command[command.index("--sample_reference_dir") + 1] == (
        "/uploads/sample_refs/demo")
    prompts_file = command[command.index("--sample_prompts") + 1]
    assert prompts_file == "/out/sample/demo_prompts.txt"
    assert "moss_image_edit_prompt" not in prompts_file
    assert [item["remote"] for item in running["resolved_sample_references"]] == [
        "/uploads/sample_refs/demo/1.png",
        "/uploads/sample_refs/demo/2.png",
        "/uploads/sample_refs/demo/3.png",
    ]


@pytest.mark.parametrize("pairing, outputs", [
    ("one_to_one", 3),
    ("matrix", 9),
    ("first_only", 3),
])
def test_plan_keeps_pairing_reference_and_prompt_order(
        queue_api, tmp_path, pairing, outputs):
    client, _queue, fake = queue_api
    _write_sample_refs(tmp_path, ["one", "two", "three"])

    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "dry_run": True,
        "sample_reference_dataset": "sample_refs",
        "sample_pairing": pairing, "sample_use_ref_captions": True,
        "sample_max_outputs": 12,
    }).json()

    assert response["sample_pairing"] == pairing
    assert response["sample_outputs_per_epoch"] == outputs
    if pairing == "matrix":
        expected_refs = [name for name in ("1.png", "2.png", "3.png")
                         for _prompt in ("one", "two", "three")]
    elif pairing == "one_to_one":
        expected_refs = ["1.png", "2.png", "3.png"]
    else:
        expected_refs = ["1.png"] * 3
    assert [item["ref"] for item in response["resolved_sample_references"]] == (
        expected_refs)
    assert fake.plan_values["SAMPLE_PAIRING"] == pairing
    assert fake.plan_values["SAMPLE_MAX_OUTPUTS"] == "12"
    assert fake.plan_values["SAMPLE_PROMPT"] == "one\ntwo\nthree"


def test_explicit_reference_order_is_canonicalised_with_its_prompts(
        queue_api, tmp_path):
    client, _queue, fake = queue_api
    refs = tmp_path / "refs"
    refs.mkdir()
    (refs / "b.png").write_bytes(make_png(size=(640, 640)))
    (refs / "a.png").write_bytes(make_png(size=(640, 640)))

    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "dry_run": True,
        "sample_references": [str(refs / "b.png"), str(refs / "a.png")],
        "sample_prompts": ["B edit", "A edit"],
        "sample_pairing": "one_to_one",
    }).json()

    assert [item["ref"] for item in response["resolved_sample_references"]] == [
        "a.png", "b.png"]
    assert [item["prompt"] for item in response["resolved_sample_references"]] == [
        "A edit", "B edit"]
    assert fake.plan_values["SAMPLE_PROMPT"] == "A edit\nB edit"


def test_plan_matrix_truncates_to_sample_max_outputs(queue_api, tmp_path):
    client, _queue, fake = queue_api
    _write_sample_refs(tmp_path, ["one", "two", "three"])

    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "dry_run": True,
        "sample_reference_dataset": "sample_refs",
        "sample_pairing": "matrix", "sample_use_ref_captions": True,
        "sample_max_outputs": 5,
    }).json()

    assert response["sample_outputs_per_epoch"] == 5
    assert [item["ref"] for item in response["resolved_sample_references"]] == [
        "1.png", "1.png", "1.png", "2.png", "2.png"]
    assert [item["prompt"] for item in response["resolved_sample_references"]] == [
        "one", "two", "three", "one", "two"]
    assert fake.plan_values["SAMPLE_MAX_OUTPUTS"] == "5"
    assert any("sample_max_outputs=5" in warning
               for warning in response["sample_warnings"])


def test_plan_without_explicit_references_keeps_the_legacy_single_reference(
        queue_api, tmp_path):
    client, _queue, fake = queue_api
    dataset = tmp_path / "dataset" / "demo"
    (dataset / "_control").mkdir(parents=True)
    (dataset / "_control" / "0000.png").write_bytes(make_png(size=(640, 640)))

    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "dry_run": True,
        "sample_prompts": ["portrait"],
    }).json()

    command = response["plan"]["stages"][1]["cmd"]
    assert "--sample_reference_dir" not in command
    assert "--sample_pairing" not in command
    assert "--sample_max_outputs" not in command
    assert "SAMPLE_REFERENCE_DIR" not in fake.plan_values


def test_enqueue_dry_run_does_not_create_a_job_or_upload(queue_api):
    client, queue, fake = queue_api
    before = len(queue.list())
    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "dry_run": True,
        "sample_prompts": ["portrait"],
        "overrides": {"SAMPLE_EVERY_N_EPOCHS": 3},
    }).json()
    assert response["ok"] is True
    assert response["dry_run"] is True
    assert response["would_queue"] is True
    assert response["job"]["status"] == "dry_run"
    assert response["sample_every_n_epochs"] == 3
    for field in ("plan", "dataset_toml", "resource_plan", "estimate", "conflicts",
                  "resolved_sample_references", "overrides_applied", "overrides_ignored",
                  "sample_warnings"):
        assert field in response
    assert response["dataset_toml"].startswith("resolution =")
    assert not str(response["job"].get("id") or "").startswith("tq_")
    assert len(queue.list()) == before
    assert not any(call[0] == "POST" and call[1].startswith("/api/upload")
                   for call in fake.requests)


def test_enqueue_dry_run_resolves_references_without_uploading(queue_api, tmp_path):
    client, queue, fake = queue_api
    refs = tmp_path / "raw" / "refs"
    refs.mkdir(parents=True)
    (refs / "1.png").write_bytes(make_png(size=(640, 640)))
    (refs / "1.txt").write_text("edit one")
    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "sample_reference_dataset": "refs", "sample_pairing": "one_to_one",
        "sample_use_ref_captions": True, "dry_run": True,
    }).json()
    assert response["dry_run"] is True
    assert response["resolved_sample_references"][0]["prompt"] == "edit one"
    assert response["resolved_sample_references"][0]["remote"].startswith(
        "/mnt/fizgig/datasets/sample_refs/demo/")
    assert response["sample_refs_uploaded"] == 0
    assert not any(call[0] == "POST" and call[1].startswith("/api/upload")
                   for call in fake.requests)


def test_enqueue_dry_run_keeps_sqlite_rows_and_has_no_upload_side_effects(queue_api, tmp_path):
    client, queue, fake = queue_api
    queue.list()  # open the store before counting rows
    database = tmp_path / "train_queue.json"
    with sqlite3.connect(database) as conn:
        before = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    refs = tmp_path / "raw" / "refs"
    refs.mkdir(parents=True)
    (refs / "1.png").write_bytes(make_png(size=(640, 640)))
    (refs / "1.txt").write_text("edit one")

    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "sample_reference_dataset": "refs",
        "sample_pairing": "one_to_one", "sample_use_ref_captions": True,
        "dry_run": True,
    }).json()

    assert response["ok"] is True and response["would_queue"] is True
    assert not response["job"]["id"].startswith("tq_")
    with sqlite3.connect(database) as conn:
        after = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    assert after == before
    assert len(queue.list()) == before
    assert not (tmp_path / "sample_refs_uploads.json").exists()
    assert not any(call[0] == "POST" and call[1].startswith("/api/upload")
                   for call in fake.requests)
    assert not any(call[0] == "POST" and call[1].startswith("/api/start")
                   for call in fake.requests)
    assert fake.started is False


def test_enqueue_dry_run_reports_queue_and_remote_lora_conflicts(queue_api):
    client, _queue, fake = queue_api
    client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo",
    })
    fake.output_runs = [{"name": "demo", "folder": "/out", "files": []}]

    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "dry_run": True,
    }).json()

    codes = {item["code"] for item in response["conflict_details"]}
    assert "lora_name_in_queue" in codes
    assert "lora_name_in_outputs" in codes
    assert any("demo" in message for message in response["conflicts"])


def test_enqueue_on_conflict_fail_is_structured_and_creates_no_job(queue_api):
    client, queue, fake = queue_api
    fake.output_runs = [{"name": "demo", "folder": "/out", "files": [
        {"name": "demo.safetensors", "path": "/out/demo.safetensors", "size": 1},
    ]}]
    before = len(queue.list())

    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "on_conflict": "fail",
    })

    assert response.status_code == 409
    body = response.json()
    assert body["ok"] is False
    assert body["on_conflict"] == "fail"
    assert body["requested_lora_name"] == "demo"
    assert body["resolved_lora_name"] is None
    assert body["would_queue"] is False
    assert any(item["code"] == "lora_name_in_outputs"
               for item in body["conflict_details"])
    assert len(queue.list()) == before

    # A queued row with the same resolved name is a conflict too.
    fake.output_runs = []
    first = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo",
    })
    assert first.status_code == 200
    queued = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "on_conflict": "fail",
    })
    assert queued.status_code == 409
    assert any(item["code"] == "lora_name_in_queue"
               for item in queued.json()["conflict_details"])
    assert len(queue.list()) == before + 1


def test_enqueue_on_conflict_suffix_picks_next_available_name(queue_api):
    client, queue, fake = queue_api
    fake.output_runs = [{"name": "demo", "folder": "/out", "files": []}]

    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "on_conflict": "suffix",
    }).json()

    assert response["ok"] is True
    assert response["requested_lora_name"] == "demo"
    assert response["resolved_lora_name"] == "demo_2"
    assert response["on_conflict"] == "suffix"
    assert response["conflict_resolution"]["action"] == "suffix"
    assert response["conflict_resolution"]["suffix_index"] == 2
    assert response["job"]["target_lora"] == "demo_2"
    assert response["job"]["lora_name"] == "demo_2"
    assert any(item["code"] == "lora_name_in_outputs"
               for item in response["conflict_details"])

    again = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "on_conflict": "suffix",
    }).json()
    assert again["resolved_lora_name"] == "demo_3"
    assert len(queue.list()) == 2


def test_enqueue_on_conflict_overwrite_is_explicit_and_bypasses_conflict(queue_api):
    client, queue, fake = queue_api
    fake.output_runs = [{"name": "demo", "folder": "/out", "files": []}]
    fake.plan_warnings = ["demo already has files"]

    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "on_conflict": "overwrite",
    }).json()

    assert response["ok"] is True
    assert response["resolved_lora_name"] == "demo"
    assert response["overwrite"] is True
    assert response["conflict_resolution"]["action"] == "overwrite"
    assert response["job"]["force"] is True

    queue.tick()
    assert fake.started is True
    assert queue.list()[0]["status"] == "running"


def test_enqueue_rejects_an_unknown_on_conflict_policy(queue_api):
    client, queue, _fake = queue_api
    before = len(queue.list())

    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "lora_name": "demo",
        "on_conflict": "rename",
    })

    assert response.status_code == 400
    assert "on_conflict" in response.json()["error"]
    assert len(queue.list()) == before


def test_enqueue_dry_run_shows_conflict_policy_and_resolved_name(queue_api):
    client, _queue, fake = queue_api
    fake.output_runs = [{"name": "demo", "folder": "/out", "files": []}]

    failed = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "on_conflict": "fail", "dry_run": True,
    }).json()
    assert failed["ok"] is True and failed["would_queue"] is False
    assert failed["resolved_lora_name"] == "demo"
    assert failed["conflict_resolution"]["action"] == "fail"

    suffixed = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "on_conflict": "suffix", "dry_run": True,
    }).json()
    assert suffixed["would_queue"] is True
    assert suffixed["resolved_lora_name"] == "demo_2"
    assert suffixed["job"]["lora_name"] == "demo_2"

    overwritten = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "lora_name": "demo", "on_conflict": "overwrite", "dry_run": True,
    }).json()
    assert overwritten["overwrite"] is True
    assert overwritten["conflict_resolution"]["action"] == "overwrite"


def test_approve_applies_the_same_on_conflict_policy(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    test = queue.enqueue({"name": "demo", "strategy": "test",
                          "lora_name": "demo", "epochs": 4})
    queue._jobs[0]["status"] = "waiting_approval"
    queue.enqueue({"name": "demo", "strategy": "formal", "lora_name": "demo"})

    with pytest.raises(TrainingConflictError):
        queue.approve(test["id"])

    formal = queue.approve(test["id"], on_conflict="suffix")
    assert formal["target_lora"] == "demo_2"
    assert formal["lora_name"] == "demo_2"
    assert formal["requested_lora_name"] == "demo"
    assert formal["lora_resolution"]["action"] == "suffix"


def test_enqueue_dry_run_dataset_toml_includes_i2i_control(queue_api):
    client, _queue, fake = queue_api
    fake.dataset_toml = ""

    response = client.post("/api/train/queue", json={
        "name": "demo", "strategy": "formal", "family": "krea2",
        "train_mode": "i2i", "control_dataset": "demo_start", "dry_run": True,
    }).json()

    assert response["train_mode"] == "i2i"
    assert "resolution = [992, 992]" in response["dataset_toml"]
    assert 'image_directory = "/uploads/demo"' in response["dataset_toml"]
    assert ('control_directory = "/mnt/fizgig/datasets/demo_start"'
            in response["dataset_toml"])


def test_enqueue_dry_run_rejects_missing_dataset_without_a_job(queue_api):
    client, queue, fake = queue_api
    before = len(queue.list())

    result = client.post("/api/train/queue", json={
        "name": "missing", "strategy": "formal", "family": "krea2",
        "dry_run": True,
    })

    assert result.status_code == 400
    response = result.json()
    assert response["ok"] is False
    assert response["dry_run"] is True
    assert response["would_queue"] is False
    assert response["error"]
    assert response["conflicts"] == []
    assert len(queue.list()) == before
    assert not any(call[0] == "POST" and call[1].startswith("/api/start")
                   for call in fake.requests)


def test_training_queue_rename_updates_names_and_prompts(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    queue.enqueue({"name": "demo", "strategy": "formal", "lora_name": "demo",
                   "sample_prompt": "miku, portrait"})
    changed = queue.rename_dataset("demo", "renamed", old_trigger="miku", new_trigger="scream")
    assert changed == 1
    job = queue.list()[0]
    assert job["name"] == "renamed"
    assert job["sample_prompt"] == "scream, portrait"


def test_queue_keeps_mode_and_control_through_approve_continue_and_rename(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    test = queue.enqueue({"name": "demo", "strategy": "test",
                          "lora_name": "demo", "epochs": 4,
                          "train_mode": "i2i", "control_dataset": "demo_start"})
    queue._jobs[0]["status"] = "waiting_approval"
    formal = queue.approve(test["id"], epochs=4)
    assert formal["train_mode"] == "i2i"
    assert formal["control_dataset"] == "demo_start"

    # A continuation copies both fields; it never re-derives them from the
    # dataset name.
    queue._jobs[-1]["status"] = "completed"
    child = queue.continue_job(formal["id"], target_epochs=8)
    assert child["train_mode"] == "i2i"
    assert child["control_dataset"] == "demo_start"

    custom = queue.enqueue({"name": "demo", "strategy": "formal",
                            "lora_name": "custom", "epochs": 2,
                            "train_mode": "i2i", "control_dataset": "other_start"})
    queue.rename_dataset("demo", "renamed")
    by_id = {job["id"]: job for job in queue.list()}
    # A remote control folder is not renamed with the local dataset: keep the
    # exact stored name instead of re-deriving it from the old name.
    assert by_id[formal["id"]]["control_dataset"] == "demo_start"
    assert by_id[custom["id"]]["control_dataset"] == "other_start"
    assert all(job["train_mode"] == "i2i" for job in by_id.values())


def test_continue_inherits_legacy_sample_values_from_run_snapshot(fake, tmp_path):
    queue = _queue(tmp_path, fake)
    parent = queue.enqueue({"name": "demo", "strategy": "formal",
                            "lora_name": "demo", "epochs": 6})
    queue._jobs[0].pop("sample_prompts_exact", None)
    queue._jobs[0]["sample_prompts"] = []
    queue._jobs[0]["sample_prompt"] = ""
    queue._jobs[0].update({
        "sample_reference_dataset": "",
        "sample_reference_dir": "",
        "sample_references": [],
        "sample_pairing": "",
        "sample_use_ref_captions": False,
        "sample_max_outputs": 12,
        "sample_every_n_epochs": 0,
        "sample_outputs_per_epoch": 0,
        "resolved_sample_references": [],
        "sample_warnings": [],
        "sample_refs_remote_dir": "",
        "overrides": {},
        "run": {"values": {
            "SAMPLE_PROMPT": "legacy one\nlegacy two\nlegacy three",
            "SAMPLE_REFERENCE": "/remote/sample_refs/1.png",
            "SAMPLE_REFERENCE_DIR": "/remote/sample_refs",
            "SAMPLE_PAIRING": "one_to_one",
            "SAMPLE_EVERY_N_EPOCHS": 3,
            "SAMPLE_MAX_OUTPUTS": "12",
        }},
        "status": "completed",
    })

    child = queue.continue_job(parent["id"], target_epochs=12)
    assert child["sample_prompts"] == ["legacy one", "legacy two", "legacy three"]
    assert child["sample_pairing"] == "one_to_one"
    assert child["sample_every_n_epochs"] == 3
    assert child["sample_refs_remote_dir"] == "/remote/sample_refs"
    assert child["resolved_sample_references"] == [{
        "ref": "1.png", "local": "", "remote": "/remote/sample_refs/1.png",
        "prompt": "legacy one",
    }]
