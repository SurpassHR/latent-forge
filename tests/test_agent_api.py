"""HTTP and WebSocket surface for the in-app agent task panel."""

from fastapi.testclient import TestClient

import server as server_mod
from ldp.agent import AgentManager


def make_client(tmp_path, monkeypatch):
    manager = AgentManager(server_mod.ROOT, lambda: tmp_path / "data")
    monkeypatch.setattr(server_mod, "agent_manager", manager)
    return TestClient(server_mod.app), manager


def test_agent_session_crud_and_validation(tmp_path, monkeypatch):
    client, _ = make_client(tmp_path, monkeypatch)
    status = client.get("/api/agent/status")
    assert status.status_code == 200
    assert set(status.json()) >= {"available", "codex_path", "error", "running"}

    created = client.post("/api/agent/sessions", json={
        "title": "整理 miku",
        "context": {"route": "/project/miku/curate", "project": "miku"},
    })
    assert created.status_code == 200
    session = created.json()
    assert session["title"] == "整理 miku"
    assert session["messages"] == []

    listing = client.get("/api/agent/sessions").json()
    assert [item["id"] for item in listing] == [session["id"]]
    assert "messages" not in listing[0]
    detail = client.get(f"/api/agent/sessions/{session['id']}")
    assert detail.status_code == 200
    assert detail.json()["context"]["project"] == "miku"
    assert client.get("/api/agent/sessions/..%2Fescape").status_code == 404


def test_agent_message_endpoint_and_socket_snapshot(tmp_path, monkeypatch):
    client, manager = make_client(tmp_path, monkeypatch)
    session = client.post("/api/agent/sessions", json={"context": {}}).json()
    def fake_send(session_id, text, context=None, studio_url=""):
        # Do not launch Codex in this endpoint test; assert the HTTP contract
        # with a deterministic, already-finished snapshot.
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
