"""Pi Agent session and sidecar protocol tests (no model or network calls)."""

from __future__ import annotations

import json
import os
import stat
import sys
import time

from pathlib import Path

from ldp.agent import AgentManager


FAKE_PI = r'''#!/usr/bin/env python3
import json
import os
import sys
import time

def send(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=False) + "\n")
    sys.stdout.flush()

log = os.environ.get("FAKE_PI_START_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write("start\n")

send({"type": "hello", "runtime": "pi-agent", "runtime_version": "1.7.0"})
for raw in sys.stdin:
    try:
        command = json.loads(raw)
    except ValueError:
        continue
    kind = command.get("type")
    if kind == "init":
        send({
            "type": "ready", "available": True, "runtime_version": "1.7.0",
            "node_version": "v24.20.0", "agent_dir": "/tmp/pi-agent",
            "model": {"provider_id": "deepseek", "model_id": "deepseek-v4-pro",
                      "model_name": "DeepSeek V4 Pro"},
            "shell": {"available": True, "reason": ""},
            "warnings": [],
        })
    elif kind == "prompt":
        run_id = command.get("id") or "run"
        text = command.get("message") or ""
        send({"type": "accepted", "run_id": run_id})
        send({"type": "thinking_delta", "run_id": run_id, "text": "先分析"})
        if "slow" in text:
            time.sleep(2.0)
        send({"type": "assistant_delta", "run_id": run_id, "text": "检查"})
        send({"type": "tool_start", "run_id": run_id, "call_id": "call-1",
              "tool": "mcp__latent_forge__ldp_list_datasets", "arguments": {}})
        send({"type": "tool_end", "run_id": run_id, "call_id": "call-1",
              "tool": "mcp__latent_forge__ldp_list_datasets",
              "preview": '{"datasets": 1}', "is_error": False, "details": {}})
        send({"type": "tool_start", "run_id": run_id, "call_id": "call-2",
              "tool": "bash", "arguments": {"command": "pwd"}})
        send({"type": "tool_end", "run_id": run_id, "call_id": "call-2",
              "tool": "bash", "preview": "/tmp/workspace", "is_error": False,
              "details": {"exit_code": 0}})
        send({"type": "assistant_message", "run_id": run_id, "text": "完成",
              "thinking": "先分析",
              "stop_reason": "stop", "error": ""})
        send({"type": "settled", "run_id": run_id, "aborted": False})
    elif kind == "abort":
        send({"type": "abort_ack"})
    elif kind == "shutdown":
        send({"type": "bye", "reason": "requested"})
        break
'''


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


def make_runtime(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    fake = tmp_path / "fake-pi.py"
    fake.write_text(FAKE_PI, encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    wrapper = tmp_path / "fake-node"
    wrapper.write_text(
        f'#!/bin/sh\nexec {json.dumps(sys.executable)} {json.dumps(str(fake))} "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)
    entry = tmp_path / "main.mjs"
    entry.write_text("// fake runtime entry\n", encoding="utf-8")
    log = tmp_path / "starts.log"
    monkeypatch.setenv("FAKE_PI_START_LOG", str(log))
    return wrapper, entry


def wait_for(predicate, timeout: float = 4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("condition was not met before timeout")


def test_create_list_get_and_persistence(tmp_path, monkeypatch):
    data = tmp_path / "data"
    manager = AgentManager(tmp_path, lambda: data, probe=probe)
    created = manager.create_session({"route": "/project/miku/curate"}, "整理 miku")
    assert created["title"] == "整理 miku"
    assert created["messages"] == []
    assert created["runtime_model"]["model_id"] == "deepseek-v4-pro"
    assert [item["id"] for item in manager.list_sessions()] == [created["id"]]
    reloaded = AgentManager(tmp_path, lambda: data, probe=probe)
    assert reloaded.get_session(created["id"])["context"]["route"] == "/project/miku/curate"


def test_send_maps_events_and_reuses_one_runtime(tmp_path, monkeypatch):
    data = tmp_path / "data"
    node, entry = make_runtime(tmp_path, monkeypatch)
    manager = AgentManager(tmp_path, lambda: data, probe=probe, node=str(node),
                           runtime_entry=entry)
    try:
        session = manager.create_session({}, "测试")
        manager.send_message(session["id"], "检查", {}, "http://127.0.0.1:8000")
        final = wait_for(lambda: (lambda s: s if s["status"] != "running" else None)(
            manager.get_session(session["id"])))
        roles = [item["role"] for item in final["messages"]]
        assert roles[0] == "user"
        assert "thinking" in roles
        assistant = next(item for item in final["messages"] if item["role"] == "assistant")
        assert assistant["text"] == "完成"
        thinking = next(item for item in final["messages"] if item["role"] == "thinking")
        assert thinking["text"] == "先分析"
        assert thinking["status"] == "completed"
        assert "先分析" not in assistant["text"]
        tool = next(item for item in final["messages"] if item.get("tool") == "ldp_list_datasets")
        assert tool["server"] == "latent-forge"
        assert tool["status"] == "completed"
        command = next(item for item in final["messages"] if item.get("role") == "command")
        assert command["command"] == "pwd"
        assert command["exit_code"] == 0

        manager.send_message(session["id"], "再看一次", {}, "http://127.0.0.1:8000")
        wait_for(lambda: manager.get_session(session["id"])["status"] == "idle")
        assert (tmp_path / "starts.log").read_text().count("start") == 1
    finally:
        manager.close_all()


def test_cancel_is_immediate_and_invalidates_stale_events(tmp_path, monkeypatch):
    data = tmp_path / "data"
    node, entry = make_runtime(tmp_path, monkeypatch)
    manager = AgentManager(tmp_path, lambda: data, probe=probe, node=str(node),
                           runtime_entry=entry)
    try:
        session = manager.create_session({}, "取消")
        manager.send_message(session["id"], "slow task", {}, "http://127.0.0.1:8000")
        wait_for(lambda: manager.get_session(session["id"])["status"] == "running")
        stopped = manager.cancel(session["id"])
        assert stopped["status"] == "idle"
        assert stopped["messages"][-1]["role"] == "notice"
        assert "任务已取消" in stopped["messages"][-1]["text"]
    finally:
        manager.close_all()


def test_missing_runtime_surfaces_an_error_card(tmp_path, monkeypatch):
    data = tmp_path / "data"
    entry = tmp_path / "main.mjs"
    entry.write_text("// fake\n", encoding="utf-8")
    manager = AgentManager(tmp_path, lambda: data, probe=probe,
                           node=str(tmp_path / "missing-node"), runtime_entry=entry)
    try:
        session = manager.create_session({}, "失败")
        manager.send_message(session["id"], "hello", {}, "http://127.0.0.1:8000")
        final = wait_for(lambda: (lambda s: s if s["status"] == "error" else None)(
            manager.get_session(session["id"])))
        assert any(item["role"] == "error" for item in final["messages"])
        # A startup failure must release the run token; otherwise every later
        # message is rejected as "still running" forever.
        manager.send_message(session["id"], "retry", {}, "http://127.0.0.1:8000")
        retried = wait_for(lambda: (lambda s: s if s["status"] == "error" else None)(
            manager.get_session(session["id"])))
        assert sum(item["role"] == "error" for item in retried["messages"]) >= 2
    finally:
        manager.close_all()


def test_legacy_codex_session_fields_are_removed(tmp_path):
    data = tmp_path / "data"
    sessions = data / "agent" / "sessions"
    sessions.mkdir(parents=True)
    session_id = "legacy-session"
    (sessions / f"{session_id}.json").write_text(json.dumps({
        "id": session_id,
        "title": "legacy",
        "created": 1,
        "updated": 1,
        "status": "running",
        "thread_id": "thread-1",
        "thread_provider": "deepseek",
        "model_selection": {"provider_id": "deepseek", "model_id": "old"},
        "messages": [],
    }), encoding="utf-8")
    manager = AgentManager(tmp_path, lambda: data, probe=probe)
    loaded = manager.get_session(session_id)
    assert "thread_id" not in loaded
    assert "model_selection" not in loaded
    assert loaded["status"] == "error"
    assert "服务重启" in loaded["messages"][-1]["text"]
