"""HTTP and WebSocket surface for the Pi Agent task panel."""

from fastapi.testclient import TestClient
import json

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
