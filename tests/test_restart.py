"""Studio restart API: local-only, guarded, asynchronous, and test-injectable."""

import threading

import pytest
from fastapi.testclient import TestClient

import server as server_mod


@pytest.fixture(autouse=True)
def restart_state(monkeypatch):
    def forbidden_spawn(_env):
        raise AssertionError("test unexpectedly spawned a real restart helper")

    monkeypatch.setattr(server_mod, "_RESTART_IN_PROGRESS", False)
    monkeypatch.setattr(server_mod, "_RESTART_DELAY_SECONDS", 0.05)
    monkeypatch.setattr(server_mod, "_RESTART_SPAWN", forbidden_spawn)
    monkeypatch.delenv("LDS_RELOAD", raising=False)
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.delenv("HOST", raising=False)


def _client(host: str = "testclient", *, base_url: str = "http://testserver") -> TestClient:
    return TestClient(server_mod.app, base_url=base_url, client=(host, 50000))


def _add_job(job_id: str, status: str, *, dormant: bool = False) -> None:
    job = server_mod.Job(job_id, None)
    job.status = status
    job.dormant = dormant
    server_mod.manager.jobs[job_id] = job


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost", "testclient"])
def test_restart_accepts_loopback_and_schedules_once(host, monkeypatch):
    calls = []
    fired = threading.Event()

    def fake_spawn(env):
        calls.append(env)
        fired.set()

    monkeypatch.setattr(server_mod, "_RESTART_SPAWN", fake_spawn)
    response = _client(host).post("/api/restart")
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    assert response.json()["restarting"] is True
    assert fired.wait(2)
    assert len(calls) == 1
    assert calls[0]["PORT"] == "8000"
    assert calls[0]["HOST"] == "127.0.0.1"


@pytest.mark.parametrize("host", ["192.168.1.20", "203.0.113.9", "testserver", ""])
def test_restart_rejects_non_loopback_clients(host, monkeypatch):
    called = []
    monkeypatch.setattr(server_mod, "_RESTART_SPAWN", lambda env: called.append(env))
    response = _client(host).post("/api/restart")
    assert response.status_code == 403
    assert response.json()["code"] == "local_only"
    assert "本机" in response.json()["error"]
    assert called == []


def test_restart_does_not_allow_remote_agent_override(monkeypatch):
    monkeypatch.setenv("LDS_AGENT_ALLOW_REMOTE", "1")
    called = []
    monkeypatch.setattr(server_mod, "_RESTART_SPAWN", lambda env: called.append(env))
    response = _client("192.168.1.20").post("/api/restart")
    assert response.status_code == 403
    assert called == []


def test_restart_refuses_active_jobs_without_spawning(monkeypatch):
    _add_job("queued-job", "queued")
    _add_job("running-job", "running")
    _add_job("review-job", "review")
    _add_job("dormant-review", "review", dormant=True)
    called = []
    monkeypatch.setattr(server_mod, "_RESTART_SPAWN", lambda env: called.append(env))

    response = _client().post("/api/restart")
    assert response.status_code == 409
    payload = response.json()
    assert payload["code"] == "active_jobs"
    assert payload["active_jobs"] == 3
    assert payload["reasons"] == {"queued": 1, "review": 1, "running": 1}
    assert "3 个活跃 Studio 任务" in payload["error"]
    assert "--force" in payload["error"]
    assert called == []


def test_restart_ignores_dormant_jobs(monkeypatch):
    _add_job("recovered-review", "review", dormant=True)
    fired = threading.Event()
    monkeypatch.setattr(server_mod, "_RESTART_SPAWN", lambda env: fired.set())
    response = _client().post("/api/restart")
    assert response.status_code == 200, response.text
    assert fired.wait(2)


def test_restart_refuses_hot_reload_mode(monkeypatch):
    monkeypatch.setenv("LDS_RELOAD", "1")
    called = []
    monkeypatch.setattr(server_mod, "_RESTART_SPAWN", lambda env: called.append(env))
    response = _client().post("/api/restart")
    assert response.status_code == 409
    assert response.json()["code"] == "reload_enabled"
    assert "热重载" in response.json()["error"]
    assert called == []


def test_restart_is_reentrant_safe_and_returns_before_spawn(monkeypatch):
    monkeypatch.setattr(server_mod, "_RESTART_DELAY_SECONDS", 0.2)
    calls = []
    fired = threading.Event()

    def fake_spawn(env):
        calls.append(env)
        fired.set()

    monkeypatch.setattr(server_mod, "_RESTART_SPAWN", fake_spawn)
    client = _client()
    first = client.post("/api/restart")
    assert first.status_code == 200, first.text
    assert not fired.is_set(), "restart helper ran before the HTTP response returned"

    second = client.post("/api/restart")
    assert second.status_code == 409
    assert second.json()["code"] == "restart_in_progress"
    assert "进行中" in second.json()["error"]

    assert fired.wait(2)
    assert len(calls) == 1


def test_restart_preserves_custom_port_and_host_env(monkeypatch):
    monkeypatch.setenv("PORT", "8765")
    monkeypatch.setenv("HOST", "127.0.0.1")
    fired = threading.Event()
    calls = []

    def fake_spawn(env):
        calls.append(env)
        fired.set()

    monkeypatch.setattr(server_mod, "_RESTART_SPAWN", fake_spawn)
    response = _client(base_url="http://127.0.0.1:8765").post("/api/restart")
    assert response.status_code == 200, response.text
    assert fired.wait(2)
    assert calls[0]["PORT"] == "8765"
    assert calls[0]["HOST"] == "127.0.0.1"
    assert "LDS_RELOAD" not in calls[0]


def test_restart_derives_port_when_env_is_missing(monkeypatch):
    fired = threading.Event()
    calls = []

    def fake_spawn(env):
        calls.append(env)
        fired.set()

    monkeypatch.setattr(server_mod, "_RESTART_SPAWN", fake_spawn)
    response = _client(base_url="http://127.0.0.1:9123").post("/api/restart")
    assert response.status_code == 200, response.text
    assert fired.wait(2)
    assert calls[0]["PORT"] == "9123"
    assert calls[0]["HOST"] == "127.0.0.1"


def test_restart_schedule_failure_clears_gate(monkeypatch):
    def fail_schedule(_env):
        raise RuntimeError("timer unavailable")

    monkeypatch.setattr(server_mod, "_schedule_restart", fail_schedule)
    response = _client().post("/api/restart")
    assert response.status_code == 500
    assert response.json()["code"] == "schedule_failed"
    assert server_mod._RESTART_IN_PROGRESS is False


def test_spawn_uses_detached_start_script(monkeypatch):
    captured = {}

    def fake_popen(args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(server_mod, "_RESTART_SPAWN", None)
    monkeypatch.setattr(server_mod.subprocess, "Popen", fake_popen)
    env = {"HOST": "127.0.0.1", "PORT": "9001"}
    server_mod._spawn_restart(env)

    assert captured["args"] == [str(server_mod.ROOT / "start.sh"), "restart"]
    assert captured["kwargs"]["cwd"] == str(server_mod.ROOT)
    assert captured["kwargs"]["env"] == env
    assert captured["kwargs"]["start_new_session"] is True
