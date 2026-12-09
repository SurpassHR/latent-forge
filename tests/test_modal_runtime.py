"""Modal/Fizgig runtime: config, launch phases and automatic GPU release."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.modal_runtime import (
    ModalRuntime,
    _modal_env,
    build_deploy_command,
    build_deploy_env,
    load_config,
    public_config,
    save_config,
)


def _project(tmp_path: Path) -> tuple[Path, Path]:
    project = tmp_path / "modal-fizgig"
    project.mkdir()
    (project / "app.py").write_text("# fake modal app\n")
    cli = project / ".venv" / "bin" / "modal"
    cli.parent.mkdir(parents=True)
    cli.write_text("#!/bin/sh\nexit 0\n")
    cli.chmod(0o755)
    return project, cli


def test_modal_config_defaults_and_command_environment(tmp_path):
    project, cli = _project(tmp_path)
    cfg = save_config(tmp_path, {
        "project_dir": str(project),
        "app_name": "my-fizgig",
        "profile": "work",
        "environment": "production",
        "gpu": "L4->A10G",
        "min_containers": 0,
        "prefetch_models": True,
        "auto_stop": False,
        "stop_grace_seconds": 45,
    })
    assert cfg["project_dir"] == str(project)
    assert cfg["min_containers"] == 0
    assert cfg["auto_stop"] is False
    assert cfg["prefetch_models"] is True
    assert load_config(tmp_path)["stop_grace_seconds"] == 45

    public = public_config(tmp_path, cfg)
    assert public["configured"] is True
    assert public["cli_resolved"] == str(cli)
    assert public["cli_found"] is True
    assert public["project_exists"] is True

    command = build_deploy_command(public)
    assert command[:4] == [str(cli), "deploy", "--profile", "work"]
    assert "--env" in command and "production" in command
    assert command[-1].endswith("app.py")

    env = build_deploy_env(public)
    assert env["FIZGIG_APP_NAME"] == "my-fizgig"
    assert env["MODAL_GPU"] == "L4->A10G"
    assert env["FIZGIG_MIN_CONTAINERS"] == "0"
    assert env["FIZGIG_PREFETCH_MODELS"] == "1"
    assert env["FIZGIG_SCALEDOWN_SECONDS"] == "3600"
    assert "api.modal.com" in env["NO_PROXY"]
    assert ".modal.run" in env["NO_PROXY"]


def test_modal_config_rejects_unsafe_resource_values(tmp_path):
    cfg = save_config(tmp_path, {"min_containers": 7, "scaledown_seconds": 9000,
                                "startup_timeout_seconds": 10})
    assert cfg["min_containers"] == 1
    assert cfg["scaledown_seconds"] == 3600
    assert cfg["startup_timeout_seconds"] == 60


def test_ready_state_allows_direct_fizgig_without_modal(tmp_path):
    runtime = ModalRuntime(
        lambda: tmp_path,
        queue_summary=lambda: {"jobs": []},
        fizgig_config=lambda: {"url": "https://example.modal.run"},
        save_fizgig=lambda patch: None,
        autostart=False,
    )
    runtime._config = lambda: {"configured": True}
    runtime._phase = "stopped"
    assert runtime.ready_state() == (True, "")

    runtime._fizgig_config = lambda: {"url": ""}
    ready, detail = runtime.ready_state()
    assert ready is False
    assert "Modal" in detail


def test_modal_env_bypasses_local_proxy_without_dropping_entries(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "example.com")
    monkeypatch.delenv("no_proxy", raising=False)
    env = _modal_env()
    entries = env["NO_PROXY"].split(",")
    assert "example.com" in entries
    assert "api.modal.com" in entries
    assert ".modal.run" in entries
    assert env["no_proxy"] == env["NO_PROXY"]
    monkeypatch.setenv("NO_PROXY", "*")
    assert _modal_env()["NO_PROXY"] == "*"


def test_start_deploys_creates_token_warms_fizgig_and_updates_url(tmp_path):
    project, cli = _project(tmp_path)
    save_config(tmp_path, {"project_dir": str(project), "cli_path": str(cli)})
    fizgig = {"url": "https://old--modal-fizgig-fizgigui-ui.us-east.modal.run",
              "proxy_token": ""}
    saved: list[dict] = []
    calls: list[str] = []

    def save_fizgig(patch):
        saved.append(dict(patch))
        fizgig.update(patch)

    def deploy(cfg, on_line):
        calls.append("deploy")
        on_line("Building image...")
        on_line("Created web endpoint https://new--modal-fizgig-fizgigui-ui.us-east.modal.run")
        return 0, "App deployed"

    def token(cfg):
        calls.append("token")
        return "Bearer wk-new.ws-secret"

    def probe(url, proxy_token):
        calls.append(f"probe:{url}:{proxy_token}")
        return True, "NVIDIA L4"

    runtime = ModalRuntime(
        lambda: tmp_path,
        queue_summary=lambda: {"jobs": []},
        fizgig_config=lambda: dict(fizgig),
        save_fizgig=save_fizgig,
        deploy=deploy,
        ensure_token=token,
        probe=probe,
        autostart=False,
    )
    runtime.start(wait=True)
    status = runtime.status()
    assert status["phase"] == "ready"
    assert status["owned"] is True
    assert status["fizgig_url"].startswith("https://new--")
    assert status["has_proxy_token"] is True
    assert calls == ["token", "deploy",
                     "probe:https://new--modal-fizgig-fizgigui-ui.us-east.modal.run:Bearer wk-new.ws-secret"]
    assert saved[0]["proxy_token"] == "Bearer wk-new.ws-secret"
    assert saved[-1]["url"].startswith("https://new--")
    assert all("wk-new" not in line and "ws-secret" not in line for line in status["logs"])


def test_start_keeps_queued_jobs_waiting_then_stops_after_formal_finishes(tmp_path):
    project, cli = _project(tmp_path)
    save_config(tmp_path, {"project_dir": str(project), "cli_path": str(cli),
                           "stop_grace_seconds": 30})
    fizgig = {"url": "https://demo--modal-fizgig-fizgigui-ui.us-east.modal.run",
              "proxy_token": "Bearer wk-test.ws-test"}
    clock = [1000.0]
    queue = {"jobs": [{"id": "test", "status": "waiting_approval"}]}
    stopped: list[str] = []
    runtime = ModalRuntime(
        lambda: tmp_path,
        queue_summary=lambda: dict(queue),
        fizgig_config=lambda: dict(fizgig),
        save_fizgig=lambda patch: fizgig.update(patch),
        deploy=lambda cfg, on_line: (0, "deployed"),
        ensure_token=lambda cfg: "Bearer wk-test.ws-test",
        probe=lambda url, token: (True, "NVIDIA L4"),
        stop_app=lambda cfg: (stopped.append(cfg["app_name"]) or (0, "stopped")),
        clock=lambda: clock[0],
        autostart=False,
    )
    runtime.start(wait=True)
    queue["jobs"] = [
        {"id": "test", "status": "waiting_approval", "approved_job": "formal"},
        {"id": "formal", "status": "completed"},
    ]
    runtime.auto_tick()
    assert runtime.status()["phase"] == "ready"  # no grace elapsed yet
    clock[0] += 31
    runtime.auto_tick(wait=True)
    status = runtime.status()
    assert status["phase"] == "stopped"
    assert status["owned"] is False
    assert status["auto_stopped"] is True
    assert stopped == ["modal-fizgig"]


def test_auto_stop_holds_gpu_for_unreviewed_test(tmp_path):
    project, cli = _project(tmp_path)
    save_config(tmp_path, {"project_dir": str(project), "cli_path": str(cli),
                           "stop_grace_seconds": 1})
    queue = {"jobs": [{"id": "test", "status": "waiting_approval"}]}
    stopped: list[str] = []
    runtime = ModalRuntime(
        lambda: tmp_path,
        queue_summary=lambda: dict(queue),
        fizgig_config=lambda: {"url": "https://demo.modal.run", "proxy_token": "Bearer wk-a.ws-b"},
        save_fizgig=lambda patch: None,
        deploy=lambda cfg, on_line: (0, "deployed"),
        ensure_token=lambda cfg: "Bearer wk-a.ws-b",
        probe=lambda url, token: (True, "NVIDIA L4"),
        stop_app=lambda cfg: (stopped.append(cfg["app_name"]) or (0, "stopped")),
        clock=lambda: 500.0,
        autostart=False,
    )
    runtime.start(wait=True)
    runtime.auto_tick(wait=True)
    assert runtime.status()["phase"] == "ready"
    assert stopped == []
    assert runtime.status()["queue"]["pending_approval"] == 1


def test_workflow_hold_blocks_auto_stop_until_released(tmp_path):
    project, cli = _project(tmp_path)
    save_config(tmp_path, {"project_dir": str(project), "cli_path": str(cli),
                           "stop_grace_seconds": 1})
    queue = {"jobs": [{"id": "formal", "status": "completed"}]}
    clock = [10.0]
    stopped: list[str] = []
    runtime = ModalRuntime(
        lambda: tmp_path,
        queue_summary=lambda: dict(queue),
        fizgig_config=lambda: {"url": "https://demo.modal.run", "proxy_token": "Bearer wk-a.ws-b"},
        save_fizgig=lambda patch: None,
        deploy=lambda cfg, on_line: (0, "deployed"),
        ensure_token=lambda cfg: "Bearer wk-a.ws-b",
        probe=lambda url, token: (True, "NVIDIA L4"),
        stop_app=lambda cfg: (stopped.append(cfg["app_name"]) or (0, "stopped")),
        clock=lambda: clock[0],
        autostart=False,
    )
    runtime.start(wait=True)
    queue["jobs"] = [{"id": "formal", "status": "completed"}]
    runtime.hold_runtime("wf_1", "workflow demo")
    runtime.auto_tick()
    clock[0] += 10
    runtime.auto_tick(wait=True)
    assert runtime.status()["phase"] == "ready"
    assert runtime.status()["holds"] == [{"id": "wf_1", "reason": "workflow demo"}]

    runtime.release_runtime("wf_1")
    runtime.auto_tick()
    clock[0] += 2
    runtime.auto_tick(wait=True)
    assert runtime.status()["phase"] == "stopped"
    assert stopped == ["modal-fizgig"]


def test_failed_fizgig_wakeup_reclaims_the_deployed_app(tmp_path):
    project, cli = _project(tmp_path)
    save_config(tmp_path, {"project_dir": str(project), "cli_path": str(cli),
                           "startup_timeout_seconds": 60})
    clock = [0.0]
    stopped: list[str] = []

    def probe(_url, _token):
        clock[0] = 61.0
        return False, "Fizgig 没有响应"

    runtime = ModalRuntime(
        lambda: tmp_path,
        queue_summary=lambda: {"jobs": []},
        fizgig_config=lambda: {"url": "https://demo.modal.run", "proxy_token": "Bearer wk-a.ws-b"},
        save_fizgig=lambda patch: None,
        deploy=lambda cfg, on_line: (0, "deployed"),
        ensure_token=lambda cfg: "Bearer wk-a.ws-b",
        probe=probe,
        stop_app=lambda cfg: (stopped.append(cfg["app_name"]) or (0, "stopped")),
        clock=lambda: clock[0],
        autostart=False,
        probe_interval=0.001,
    )
    runtime.start(wait=True)
    status = runtime.status()
    assert status["phase"] == "error"
    # a failed wake-up leaves the deployment alone: Modal bills per request,
    # so tearing the app down only costs another cold start next time
    assert stopped == []
    assert "已自动停止" not in status["error"]


def test_restart_after_interrupted_launch_keeps_a_manual_stop_path(tmp_path):
    project, cli = _project(tmp_path)
    save_config(tmp_path, {"project_dir": str(project), "cli_path": str(cli)})
    (tmp_path / "modal_state.json").write_text(
        '{"phase": "starting_fizgig", "owned": false, "logs": ["waiting"]}'
    )
    runtime = ModalRuntime(
        lambda: tmp_path,
        queue_summary=lambda: {"jobs": []},
        fizgig_config=lambda: {"url": "https://demo.modal.run", "proxy_token": "Bearer wk-a.ws-b"},
        save_fizgig=lambda patch: None,
        autostart=False,
    )
    status = runtime.status()
    assert status["phase"] == "error"
    assert status["owned"] is True
    assert "先停止并释放" in status["detail"]


class FakeRuntime:
    def __init__(self):
        self.saved = None
        self.started = 0
        self.stopped = 0

    def status(self):
        return {"phase": "stopped", "configured": True, "app_name": "modal-fizgig"}

    def save(self, patch):
        self.saved = patch
        return self.status()

    def start(self):
        self.started += 1
        return self.status()

    def stop(self):
        self.stopped += 1
        return self.status()


class ConfigRuntime:
    def __init__(self):
        self.config = {
            "phase": "stopped", "configured": True, "gpu": "L4",
            "allowed_gpus": ["L4", "A10G", "L40S"], "auto_stop": True,
            "min_containers": 0, "scaledown_seconds": 300,
        }

    def status(self):
        return dict(self.config)

    def save(self, patch):
        self.config.update(patch)
        return self.status()


def test_modal_runtime_api_contract(monkeypatch, tmp_path):
    fake = FakeRuntime()
    monkeypatch.setattr(server_mod, "modal_runtime", fake)
    client = TestClient(server_mod.app)
    assert client.get("/api/modal").json()["phase"] == "stopped"

    saved = client.put("/api/modal", json={"app_name": "next-app", "min_containers": 0}).json()
    assert saved["phase"] == "stopped"
    assert fake.saved["app_name"] == "next-app"
    assert client.post("/api/modal/start").json()["phase"] == "stopped"
    assert client.post("/api/modal/stop").json()["phase"] == "stopped"
    assert fake.started == 1 and fake.stopped == 1


def test_modal_api_saves_fizgig_endpoint_and_token_separately(monkeypatch):
    fake = FakeRuntime()
    saved: list[dict] = []
    monkeypatch.setattr(server_mod, "modal_runtime", fake)
    monkeypatch.setattr(server_mod, "_save_fizgig_connection", lambda patch: saved.append(patch))
    client = TestClient(server_mod.app)

    response = client.put("/api/modal", json={
        "app_name": "modal-fizgig",
        "fizgig_url": "https://new--modal-fizgig-fizgigui-ui.us-east.modal.run/",
        "proxy_token": "Bearer wk-new.ws-secret",
    })
    assert response.status_code == 200
    assert fake.saved["app_name"] == "modal-fizgig"
    assert saved == [{
        "url": "https://new--modal-fizgig-fizgigui-ui.us-east.modal.run",
        "proxy_token": "Bearer wk-new.ws-secret",
    }]
    assert "proxy_token" not in response.json()


def test_modal_config_update_validates_gpu_and_reports_resident_cost(monkeypatch):
    fake = ConfigRuntime()
    monkeypatch.setattr(server_mod, "modal_runtime", fake)
    client = TestClient(server_mod.app)

    rejected = client.post("/api/modal/config", json={"gpu": "T4"}).json()
    assert rejected["ok"] is False
    assert rejected["error"] == "gpu_not_allowed"
    assert "L4" in rejected["allowed"]

    saved = client.post("/api/modal/config", json={
        "gpu": "L4", "auto_stop": False, "min_containers": 1,
        "scaledown_seconds": 1800,
    }).json()
    assert saved["ok"] is True
    assert saved["config"]["gpu"] == "L4"
    assert saved["config"]["vram_gb"] == 24
    assert saved["config"]["usd_per_hour"] == 0.8
    assert saved["config"]["scaledown_seconds"] == 1800
    assert saved["requires_redeploy"] is False
    assert "常驻计费" in saved["cost_note"]

    changed = client.post("/api/modal/config", json={"gpu": "A10G"}).json()
    assert changed["ok"] is True
    assert changed["requires_redeploy"] is True


def test_modal_start_keeps_the_active_local_fizgig_url(tmp_path, monkeypatch):
    project, cli = _project(tmp_path)
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    modal = server_mod.create_fizgig_instance(
        tmp_path, {"url": "https://old--modal-fizgig.modal.run"}, name="modal",
    )["instances"][0]
    local = server_mod.create_fizgig_instance(
        tmp_path, {"url": "http://127.0.0.1:18081"}, name="myhost",
    )["instances"][1]
    server_mod.select_fizgig_instance(tmp_path, local["id"])
    save_config(tmp_path, {"project_dir": str(project), "cli_path": str(cli)})

    runtime = ModalRuntime(
        lambda: tmp_path,
        queue_summary=lambda: {"jobs": []},
        fizgig_config=lambda: server_mod.load_config(tmp_path),
        save_fizgig=server_mod._save_fizgig_connection,
        deploy=lambda cfg, on_line: (
            0, "Created web endpoint https://new--modal-fizgig.modal.run"),
        ensure_token=lambda cfg: "Bearer wk-new.ws-secret",
        probe=lambda url, token: (True, "NVIDIA L4"),
        autostart=False,
    )
    runtime.start(wait=True)

    payload = server_mod.fizgig_public_instances(tmp_path)
    by_id = {item["id"]: item for item in payload["instances"]}
    assert payload["active_id"] == local["id"]
    assert by_id[local["id"]]["url"] == "http://127.0.0.1:18081"
    assert by_id[modal["id"]]["url"] == "https://new--modal-fizgig.modal.run"
    assert by_id[modal["id"]]["has_proxy_token"] is True
