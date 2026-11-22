"""Modal Fizgig client: auth handshake, dataset upload and training plan."""

from __future__ import annotations

import json
import threading

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.fizgig import (FizgigClient, FizgigError, build_dataset_zip,
                        build_train_values, load_config, make_upload_zip,
                        save_config)


SCHEMA = {
    "families": [{
        "key": "krea2", "display_name": "Krea 2", "media": ["photo"],
        "presets": [{"name": "Krea 2 · 1024", "values": {"NETWORK_DIM": "8"}}],
        "form": {"sections": [{"title": "Output", "rows": [
            {"key": "LORA_NAME", "kind": "entry", "default": ""},
            {"key": "MAX_TRAIN_EPOCHS", "kind": "entry", "default": "12"},
            {"key": "DATASET_MEGAPIXELS", "kind": "choice", "default": "0.25"},
            {"key": "SAMPLE_PROMPT", "kind": "entry", "default": "A high quality photo"},
            {"key": "FAMILY_KIND", "kind": "choice", "default": "standard"},
            {"key": "TRAIN_SUBFOLDERS", "kind": "check", "default": False},
            {"key": "DATASET_CAPTION_EXT", "kind": "entry", "default": ".txt"},
            {"key": "ENABLE_BUCKET", "kind": "check", "default": True},
            {"key": "SAMPLE_ENABLED", "kind": "check", "default": True},
            {"key": "NOTE", "kind": "note", "default": "ignored"},
        ]}]},
    }],
    "order": ["krea2"],
}


class FakeFizgig:
    token = "page-token"
    password = "hunter2"
    auth = "Bearer wk-test.ws-test"

    def __init__(self):
        self.requests: list[tuple[str, str, bytes]] = []
        self.plan_warnings: list[str] = []
        self.plan_problems: list[str] = []
        self.started = False
        self.stopped = False
        self.uploaded_bytes = 0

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
                if self.path.startswith("/api/") and self.path != "/api/login":
                    if self.headers.get("X-Fizgig-Token") != outer.token:
                        self._json({"error": "bad token"}, 403)
                        return False
                    if "fizgig_session=ok" not in (self.headers.get("Cookie") or ""):
                        self._json({"error": "login required"}, 401)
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
                    self._json({"root": "/uploads", "datasets": [
                        {"name": "miku", "path": "/uploads/miku"},
                        {"name": "demo", "path": "/uploads/demo"},
                    ]})
                elif path == "/api/stats":
                    self._json({"device_name": "NVIDIA L4"})
                elif path == "/api/run":
                    self._json({"state": "running" if outer.started else "idle", "progress": {"percent": 12}})
                elif path == "/api/outputs":
                    self._json({"runs": [{"name": "miku", "folder": "/out", "files": [
                        {"name": "miku.safetensors", "path": "/out/miku.safetensors", "size": 123}
                    ]}], "folders": ["/out"]})
                elif path == "/api/download":
                    self._send(200, b"safetensors-bytes", "application/octet-stream")
                elif path == "/api/log":
                    self._send(200, b"id: 1\ndata: \"hello\"\n\n", "text/event-stream")
                else:
                    self._json({"error": "not found"}, 404)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                outer.requests.append(("POST", self.path, body))
                path = self.path.split("?", 1)[0]
                if path == "/api/login":
                    if self.headers.get("Authorization") != outer.auth or self.headers.get("X-Fizgig-Token") != outer.token:
                        self._json({"error": "bad auth"}, 401)
                        return
                    try:
                        data = json.loads(body or b"{}")
                    except ValueError:
                        data = {}
                    if data.get("password") != outer.password:
                        self._json({"error": "Wrong password."}, 401)
                        return
                    self._json({"ok": True}, extra=[("Set-Cookie", "fizgig_session=ok; Path=/")])
                    return
                if not self._authed():
                    return
                if path == "/api/upload":
                    outer.uploaded_bytes = len(body)
                    folder = parse_qs(urlparse(self.path).query).get("folder", ["miku"])[0]
                    self._json({"folder": f"/uploads/{folder}", "saved": ["0000.jpg", "0000.txt"]})
                elif path == "/api/plan":
                    self._json({"problems": outer.plan_problems, "warnings": outer.plan_warnings,
                                "stages": [{"name": "Cache"}, {"name": "Training"}]})
                elif path == "/api/start":
                    outer.started = True
                    self._json({"ok": True, "stages": ["Cache", "Training"]})
                elif path == "/api/stop":
                    outer.stopped = True
                    outer.started = False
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


def client_for(fake: FakeFizgig, password: str = "hunter2") -> FizgigClient:
    return FizgigClient(fake.url, password, "wk-test.ws-test", timeout=5)


def test_client_handshake_schema_and_auth_errors(fake):
    client = client_for(fake)
    assert client.schema()["families"][0]["key"] == "krea2"
    assert client.log_lines(0, wait=2)["lines"][0]["text"] == "hello"

    wrong = client_for(fake, password="nope")
    with pytest.raises(FizgigError, match="密码错误"):
        wrong.schema()

    no_proxy = FizgigClient(fake.url, "hunter2", "", timeout=5)
    with pytest.raises(FizgigError, match="Modal 代理认证失败"):
        no_proxy.schema()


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
    save_config(tmp_path, {"url": "https://example.modal.run/", "password": "pw",
                          "proxy_token": "wk-a.ws-b", "epochs": 7})
    config = load_config(tmp_path)
    assert config["url"] == "https://example.modal.run"
    assert config["password"] == "pw"
    assert config["proxy_token"] == "wk-a.ws-b"
    assert config["epochs"] == 7
    # None means keep; the connection modal sends untouched secrets as absent.
    save_config(tmp_path, {"url": "https://next.modal.run", "password": None})
    assert load_config(tmp_path)["password"] == "pw"


@pytest.fixture()
def api_client(tmp_path, monkeypatch, dataset, fake):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    save_config(tmp_path, {"url": fake.url, "password": fake.password,
                          "proxy_token": "wk-test.ws-test", "epochs": 3})
    server_mod._reset_fizgig_client()
    try:
        yield TestClient(server_mod.app), fake
    finally:
        server_mod._reset_fizgig_client()


def test_fizgig_state_hides_secrets_and_reports_connection(api_client):
    client, fake = api_client
    body = client.get("/api/fizgig").json()
    assert body["connected"] is True
    assert body["has_password"] is True and body["has_proxy_token"] is True
    assert "password" not in body and "proxy_token" not in body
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
