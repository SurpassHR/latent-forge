"""HTTP and WebSocket surface for the Pi Agent task panel."""

from fastapi.testclient import TestClient
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import stat
import threading

import server as server_mod
from ldp.agent import AgentManager
from ldp import pi_config
import ldp.mcp_server as mcp_server


def probe(*_args, **_kwargs):
    return {
        "ok": True,
        "runtime": "pi-agent",
        "runtime_path": "/tmp/pi_runtime/main.mjs",
        "runtime_version": "1.7.0",
        "node_version": "v24.20.0",
        "agent_dir": "/tmp/pi-agent",
        "model": {
            "provider_id": "deepseek",
            "model_id": "deepseek-v4-pro",
            "model_name": "DeepSeek V4 Pro",
        },
        "shell": {"available": True, "reason": ""},
        "warnings": [],
    }


def models_probe(*_args, **_kwargs):
    return {
        "ok": True,
        "runtime": "pi-agent",
        "runtime_path": "/tmp/pi_runtime/main.mjs",
        "runtime_version": "1.7.0",
        "node_version": "v24.20.0",
        "agent_dir": "/tmp/pi-agent",
        "models": [
            {"provider_id": "deepseek", "model_id": "deepseek-v4-pro",
             "model_name": "DeepSeek V4 Pro", "reasoning": True,
             "input": ["text"], "context_window": 1000000, "max_tokens": 384000},
            {"provider_id": "deepseek", "model_id": "deepseek-flash",
             "model_name": "DeepSeek V4.1 Flash", "reasoning": True,
             "input": ["text", "image"], "context_window": 1000000, "max_tokens": 384000},
        ],
        "warnings": [],
    }


def make_client(tmp_path, monkeypatch):
    manager = AgentManager(
        server_mod.ROOT, lambda: tmp_path / "data", probe=probe,
        models_probe=models_probe,
    )
    monkeypatch.setattr(server_mod, "agent_manager", manager)
    return TestClient(server_mod.app), manager


@contextmanager
def models_stub(rows, *, expected_auth=""):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.rstrip("/") != "/v1/models":
                self.send_response(404)
                self.end_headers()
                return
            seen.append(self.headers.get("Authorization", ""))
            if expected_auth and self.headers.get("Authorization") != expected_auth:
                self.send_response(401)
                self.end_headers()
                return
            body = json.dumps({"data": rows}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/v1", seen
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_agent_session_crud_and_status(tmp_path, monkeypatch):
    client, _ = make_client(tmp_path, monkeypatch)
    status = client.get("/api/agent/status")
    assert status.status_code == 200
    assert set(status.json()) >= {
        "available", "error", "running", "runtime", "runtime_version",
        "node_version", "agent_dir", "model", "shell_available", "warnings",
    }
    assert status.json()["runtime"] == "pi-agent"

    created = client.post("/api/agent/sessions", json={
        "title": "整理 miku",
        "context": {"route": "/project/miku/curate", "project": "miku"},
    })
    assert created.status_code == 200
    session = created.json()
    assert session["title"] == "整理 miku"
    assert session["messages"] == []
    assert session["context_available"] is True
    assert "thread_id" not in session
    assert "model_selection" not in session
    assert session["runtime_model"]["model_id"] == "deepseek-v4-pro"

    listing = client.get("/api/agent/sessions").json()
    assert [item["id"] for item in listing] == [session["id"]]
    assert "messages" not in listing[0]
    assert listing[0]["context_available"] is True
    detail = client.get(f"/api/agent/sessions/{session['id']}")
    assert detail.status_code == 200
    assert detail.json()["context"]["project"] == "miku"
    assert client.get("/api/agent/sessions/..%2Fescape").status_code == 404


def test_agent_model_selection_applies_to_new_sessions(tmp_path, monkeypatch):
    client, _ = make_client(tmp_path, monkeypatch)

    catalog = client.get("/api/agent/models").json()
    assert catalog["ok"] is True
    assert catalog["selected"] is None
    assert catalog["effective"]["model_id"] == "deepseek-v4-pro"
    assert {model["model_id"] for model in catalog["models"]} == {
        "deepseek-v4-pro", "deepseek-flash",
    }

    saved = client.put("/api/agent/model", json={
        "provider_id": "deepseek", "model_id": "deepseek-flash",
    })
    assert saved.status_code == 200, saved.text
    assert saved.json()["selected"]["model_id"] == "deepseek-flash"
    assert saved.json()["effective"]["model_id"] == "deepseek-flash"
    assert (tmp_path / "data" / "agent_model.json").is_file()

    session = client.post("/api/agent/sessions", json={"context": {}}).json()
    assert session["runtime_model"]["model_id"] == "deepseek-flash"
    status = client.get("/api/agent/status").json()
    assert status["model"]["model_id"] == "deepseek-flash"
    assert status["model_source"] == "studio"
    assert status["pi_default_model"]["model_id"] == "deepseek-v4-pro"

    cleared = client.delete("/api/agent/model")
    assert cleared.status_code == 200
    assert cleared.json()["selected"] is None
    fallback = client.post("/api/agent/sessions", json={"context": {}}).json()
    assert fallback["runtime_model"]["model_id"] == "deepseek-v4-pro"


def test_agent_model_selection_rejects_unknown_model(tmp_path, monkeypatch):
    client, _ = make_client(tmp_path, monkeypatch)
    response = client.put("/api/agent/model", json={
        "provider_id": "deepseek", "model_id": "missing-model",
    })
    assert response.status_code == 400
    assert "不在 Pi 可用列表" in response.json()["error"]


def test_agent_auth_is_studio_owned_and_never_returns_the_key(tmp_path, monkeypatch):
    global_dir = tmp_path / "global-pi"
    global_dir.mkdir()
    (global_dir / "models-store.json").write_text(json.dumps({
        "opencode-go": {"models": [{"id": "deepseek-v4.1-flash"}]},
    }))
    (global_dir / "settings.json").write_text(json.dumps({
        "defaultProvider": "opencode-go", "defaultModel": "deepseek-v4.1-flash",
    }))
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    client, _ = make_client(tmp_path, monkeypatch)

    initial = client.get("/api/agent/auth")
    assert initial.status_code == 200
    assert initial.json()["global_config_used"] is False
    assert initial.json()["agent_dir"].endswith("data/agent/runtime")
    assert initial.json()["providers"][0]["provider_id"] == "opencode-go"
    assert initial.json()["providers"][0]["configured"] is False

    saved = client.put("/api/agent/auth", json={
        "provider_id": "opencode-go", "method": "api_key",
        "api_key": "runtime-only-secret",
    })
    assert saved.status_code == 200, saved.text
    assert "runtime-only-secret" not in saved.text
    assert saved.json()["providers"][0]["configured"] is True
    own = tmp_path / "data" / "agent" / "runtime" / "auth.json"
    assert json.loads(own.read_text())["opencode-go"]["key"] == "runtime-only-secret"
    if (global_dir / "auth.json").exists():
        assert "runtime-only-secret" not in (global_dir / "auth.json").read_text()

    cleared = client.delete("/api/agent/auth/opencode-go")
    assert cleared.status_code == 200
    assert cleared.json()["providers"][0]["configured"] is False


def test_agent_custom_provider_without_key_round_trip(tmp_path, monkeypatch):
    global_dir = tmp_path / "global-pi"
    global_dir.mkdir()
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    client, _ = make_client(tmp_path, monkeypatch)

    with models_stub([{"id": "stub-chat", "name": "Stub Chat"}]) as (base_url, seen):
        saved = client.put("/api/agent/auth", json={
            "provider_id": "custom-local",
            "method": "api_key",
            "base_url": base_url,
            "api_key": "",
        })

    assert saved.status_code == 200, saved.text
    assert seen == [""]
    assert "no-key" not in saved.text
    payload = saved.json()
    row = next(item for item in payload["providers"] if item["provider_id"] == "custom-local")
    assert row["custom"] is True
    assert row["configured"] is True
    assert row["keyless"] is True
    assert row["base_url"] == base_url
    assert payload["custom_provider"]["models"] == ["stub-chat"]

    runtime = tmp_path / "data" / "agent" / "runtime"
    own_models = json.loads((runtime / "models.json").read_text())
    assert own_models["providers"]["custom-local"]["models"][0]["id"] == "stub-chat"
    assert "custom-local" not in json.loads((runtime / "auth.json").read_text())
    assert stat.S_IMODE((runtime / "models.json").stat().st_mode) == 0o600
    assert stat.S_IMODE((runtime / "auth.json").stat().st_mode) == 0o600

    listed = client.get("/api/agent/auth")
    assert listed.status_code == 200
    assert "no-key" not in listed.text
    listed_row = next(item for item in listed.json()["providers"]
                      if item["provider_id"] == "custom-local")
    assert listed_row["keyless"] is True


def test_agent_custom_provider_key_is_never_echoed(tmp_path, monkeypatch):
    global_dir = tmp_path / "global-pi"
    global_dir.mkdir()
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    client, _ = make_client(tmp_path, monkeypatch)
    secret = "custom-runtime-secret"

    with models_stub([{"id": "stub-chat"}],
                     expected_auth=f"Bearer {secret}") as (base_url, seen):
        saved = client.put("/api/agent/auth", json={
            "provider_id": "custom-local",
            "method": "api_key",
            "base_url": base_url,
            "api_key": secret,
        })

    assert saved.status_code == 200, saved.text
    assert seen == [f"Bearer {secret}"]
    assert secret not in saved.text
    runtime = tmp_path / "data" / "agent" / "runtime"
    assert json.loads((runtime / "auth.json").read_text())["custom-local"]["key"] == secret
    assert secret not in (runtime / "models.json").read_text()
    assert secret not in client.get("/api/agent/auth").text
    row = next(item for item in saved.json()["providers"]
               if item["provider_id"] == "custom-local")
    assert row["keyless"] is False
    assert row["configured"] is True


def test_agent_custom_provider_rejects_invalid_inputs(tmp_path, monkeypatch):
    global_dir = tmp_path / "global-pi"
    global_dir.mkdir()
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    client, _ = make_client(tmp_path, monkeypatch)

    missing = client.put("/api/agent/auth", json={
        "provider_id": "custom-local", "method": "custom",
    })
    assert missing.status_code == 400
    invalid_url = client.put("/api/agent/auth", json={
        "provider_id": "custom-local", "method": "api_key",
        "base_url": "ftp://127.0.0.1/v1", "api_key": "",
    })
    assert invalid_url.status_code == 400
    invalid_id = client.put("/api/agent/auth", json={
        "provider_id": "../escape", "method": "api_key",
        "base_url": "http://127.0.0.1:1234/v1", "api_key": "",
    })
    assert invalid_id.status_code == 400
    empty_id = client.put("/api/agent/auth", json={
        "provider_id": "", "method": "api_key",
        "base_url": "http://127.0.0.1:1234/v1", "api_key": "",
    })
    assert empty_id.status_code == 400
    empty_url = client.put("/api/agent/auth", json={
        "provider_id": "custom-local", "method": "api_key",
        "base_url": "", "api_key": "",
    })
    assert empty_url.status_code == 400


def test_agent_custom_provider_discovery_warning_is_not_swallowed(tmp_path, monkeypatch):
    global_dir = tmp_path / "global-pi"
    global_dir.mkdir()
    monkeypatch.setattr(pi_config, "global_agent_dir", lambda: global_dir)
    client, _ = make_client(tmp_path, monkeypatch)

    saved = client.put("/api/agent/auth", json={
        "provider_id": "custom-local", "method": "api_key",
        "base_url": "http://127.0.0.1:9/v1", "api_key": "",
    })
    assert saved.status_code == 200, saved.text
    assert any("模型发现失败" in warning for warning in saved.json()["warnings"])

    auth = client.get("/api/agent/auth")
    assert auth.status_code == 200
    assert any("模型发现失败" in warning for warning in auth.json()["warnings"])

    catalog = client.get("/api/agent/models")
    assert catalog.status_code == 200
    assert any("模型发现失败" in warning for warning in catalog.json()["warnings"])


def test_agent_mcp_catalog_lists_current_tools(tmp_path, monkeypatch):
    client, _ = make_client(tmp_path, monkeypatch)

    class Tool:
        def __init__(self, name: str, description: str):
            self.name = name
            self.description = description

    class FakeMcp:
        async def list_tools(self):
            return [
                Tool("ldp_list_datasets", "list datasets"),
                Tool("studio_create_job", "create job"),
            ]

    monkeypatch.setattr(mcp_server, "build_server", lambda **_kwargs: FakeMcp())
    server_mod._mcp_catalog_cache = None
    try:
        payload = client.get("/api/agent/mcp?refresh=true").json()
    finally:
        server_mod._mcp_catalog_cache = None
    assert payload["ok"] is True
    assert payload["studio_available"] is True
    assert payload["count"] == 2
    assert [(item["name"], item["group"]) for item in payload["tools"]] == [
        ("ldp_list_datasets", "ldp"),
        ("studio_create_job", "studio"),
    ]


def test_agent_message_endpoint_and_socket_snapshot(tmp_path, monkeypatch):
    client, manager = make_client(tmp_path, monkeypatch)
    session = client.post("/api/agent/sessions", json={"context": {}}).json()

    def fake_send(session_id, text, context=None, studio_url=""):
        current = manager.get_session(session_id)
        current["status"] = "idle"
        current["context"] = context
        current["messages"] = [
            {"id": "user-test", "role": "user", "text": text, "ts": 1},
            {"id": "assistant-test", "role": "assistant", "text": "完成", "ts": 2},
        ]
        return current

    monkeypatch.setattr(manager, "send_message", fake_send)
    response = client.post(f"/api/agent/sessions/{session['id']}/messages", json={
        "text": "检查数据集",
        "context": {"route": "/library"},
    })
    assert response.status_code == 200, response.text
    assert response.json()["messages"][0]["text"] == "检查数据集"

    with client.websocket_connect(f"/ws/agent/{session['id']}") as socket:
        event = socket.receive_json()
        assert event["type"] == "session"
        assert event["session"]["id"] == session["id"]


def test_agent_running_turn_is_reported_as_bad_request(tmp_path, monkeypatch):
    client, manager = make_client(tmp_path, monkeypatch)
    session = client.post("/api/agent/sessions", json={"context": {}}).json()

    def busy(*_args, **_kwargs):
        raise ValueError("Agent 正在执行上一条任务")

    monkeypatch.setattr(manager, "send_message", busy)
    response = client.post(f"/api/agent/sessions/{session['id']}/messages", json={
        "text": "再来一条", "context": {},
    })
    assert response.status_code == 400
    assert "正在执行" in response.json()["error"]


def test_cancel_unknown_session_is_404(tmp_path, monkeypatch):
    client, _ = make_client(tmp_path, monkeypatch)
    assert client.post("/api/agent/sessions/nope/cancel").status_code == 404


def test_agent_session_rename_and_delete_removes_both_records(tmp_path, monkeypatch):
    client, _ = make_client(tmp_path, monkeypatch)
    session = client.post("/api/agent/sessions", json={"context": {}}).json()
    state = tmp_path / "data" / "agent" / "pi_sessions" / f"{session['id']}.json"
    state.parent.mkdir(parents=True)
    state.write_text("{}", encoding="utf-8")

    renamed = client.patch(f"/api/agent/sessions/{session['id']}", json={"title": "新的标题"})
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "新的标题"
    assert client.get(f"/api/agent/sessions/{session['id']}").json()["title"] == "新的标题"
    assert client.patch(f"/api/agent/sessions/{session['id']}", json={"title": "  "}).status_code == 400

    deleted = client.delete(f"/api/agent/sessions/{session['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True, "id": session["id"]}
    assert client.get(f"/api/agent/sessions/{session['id']}").status_code == 404
    assert not state.exists()
    assert not (tmp_path / "data" / "agent" / "sessions" / f"{session['id']}.json").exists()


def test_agent_session_delete_rejects_a_running_turn(tmp_path, monkeypatch):
    client, manager = make_client(tmp_path, monkeypatch)
    session = client.post("/api/agent/sessions", json={"context": {}}).json()
    manager._sessions[session["id"]]["status"] = "running"

    response = client.delete(f"/api/agent/sessions/{session['id']}")
    assert response.status_code == 409
    assert "正在执行" in response.json()["error"]
    assert client.get(f"/api/agent/sessions/{session['id']}").status_code == 200


def test_old_agent_model_routes_are_gone(tmp_path, monkeypatch):
    client, _ = make_client(tmp_path, monkeypatch)
    assert client.get("/api/agent/settings").status_code == 404
    assert client.get("/api/agent/providers").status_code == 404
