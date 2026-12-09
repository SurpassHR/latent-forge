"""Pi Agent session and sidecar protocol tests (no model or network calls)."""

from __future__ import annotations

import json
import os
import stat
import sys
import time

from pathlib import Path

import pytest

from ldp.agent import AgentManager


FAKE_PI = r'''#!/usr/bin/env python3
import json
import os
import sys
import time

def send(value):
    sys.stdout.write(json.dumps(value, ensure_ascii=False) + "\n")
    sys.stdout.flush()

state_path = ""
init_log = os.environ.get("FAKE_PI_INIT_LOG")

def persist_state():
    if not state_path:
        return
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    with open(state_path, "w", encoding="utf-8") as handle:
        json.dump({"schema": 1, "messages": [
            {"role": "system", "content": "test"},
        ]}, handle)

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
        if init_log:
            with open(init_log, "w", encoding="utf-8") as handle:
                json.dump(command, handle)
        state_path = command.get("state_file") or ""
        persist_state()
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
        if "multi" in text:
            send({"type": "thinking_delta", "run_id": run_id, "text": "first thought"})
            send({"type": "assistant_delta", "run_id": run_id, "text": "checking"})
            send({"type": "assistant_message", "run_id": run_id, "text": "checking",
                  "thinking": "first thought", "stop_reason": "stop", "error": ""})
            send({"type": "tool_start", "run_id": run_id, "call_id": "multi-1",
                  "tool": "mcp__latent_forge__ldp_list_datasets", "arguments": {}})
            send({"type": "tool_end", "run_id": run_id, "call_id": "multi-1",
                  "tool": "mcp__latent_forge__ldp_list_datasets",
                  "preview": '{"datasets": 1}', "is_error": False, "details": {}})
            send({"type": "thinking_delta", "run_id": run_id, "text": "second thought"})
            send({"type": "assistant_delta", "run_id": run_id, "text": "final answer"})
            send({"type": "assistant_message", "run_id": run_id, "text": "final answer",
                  "thinking": "second thought", "stop_reason": "stop", "error": ""})
            send({"type": "settled", "run_id": run_id, "aborted": False})
            persist_state()
            continue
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
        persist_state()
    elif kind == "abort":
        send({"type": "abort_ack"})
    elif kind == "shutdown":
        persist_state()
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


def test_interleaves_thinking_tools_and_assistant_segments(tmp_path, monkeypatch):
    data = tmp_path / "data"
    node, entry = make_runtime(tmp_path, monkeypatch)
    manager = AgentManager(tmp_path, lambda: data, probe=probe, node=str(node),
                           runtime_entry=entry)
    try:
        session = manager.create_session({}, "多段")
        manager.send_message(session["id"], "multi step", {}, "http://127.0.0.1:8000")
        final = wait_for(lambda: (lambda s: s if s["status"] == "idle" else None)(
            manager.get_session(session["id"])))
        messages = final["messages"]
        roles = [message["role"] for message in messages]
        assert roles == ["user", "thinking", "assistant", "tool", "thinking", "assistant"]
        assert messages[1]["text"] == "first thought"
        assert messages[2]["text"] == "checking"
        assert messages[3]["tool"] == "ldp_list_datasets"
        assert messages[4]["text"] == "second thought"
        assert messages[5]["text"] == "final answer"
        assert len({message["id"] for message in messages if message["role"] == "assistant"}) == 2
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


def test_context_available_tracks_the_runtime_snapshot(tmp_path):
    data = tmp_path / "data"
    sessions = data / "agent" / "sessions"
    sessions.mkdir(parents=True)
    session_id = "legacy-with-reply"
    (sessions / f"{session_id}.json").write_text(json.dumps({
        "id": session_id,
        "title": "legacy",
        "created": 1,
        "updated": 1,
        "status": "idle",
        "messages": [
            {"id": "u1", "role": "user", "text": "hello", "ts": 1},
            {"id": "a1", "role": "assistant", "text": "hi", "ts": 2},
        ],
    }), encoding="utf-8")
    first_turn = "first-turn"
    (sessions / f"{first_turn}.json").write_text(json.dumps({
        "id": first_turn,
        "title": "new",
        "created": 1,
        "updated": 1,
        "status": "idle",
        "messages": [{"id": "u1", "role": "user", "text": "hello", "ts": 1}],
    }), encoding="utf-8")
    failed_start = "failed-start"
    (sessions / f"{failed_start}.json").write_text(json.dumps({
        "id": failed_start,
        "title": "retry",
        "created": 1,
        "updated": 1,
        "status": "error",
        "messages": [
            {"id": "u1", "role": "user", "text": "hello", "ts": 1},
            {"id": "e1", "role": "error", "text": "runtime unavailable", "ts": 2},
        ],
    }), encoding="utf-8")
    manager = AgentManager(tmp_path, lambda: data, probe=probe)

    assert manager.get_session(session_id)["context_available"] is False
    assert manager.get_session(first_turn)["context_available"] is True
    assert manager.get_session(failed_start)["context_available"] is True
    assert {item["id"]: item["context_available"] for item in manager.list_sessions()} == {
        session_id: False,
        first_turn: True,
        failed_start: True,
    }

    state = data / "agent" / "pi_sessions" / f"{session_id}.json"
    state.parent.mkdir(parents=True)
    state.write_text("{}", encoding="utf-8")
    assert manager.get_session(session_id)["context_available"] is True
    state.unlink()
    assert manager.get_session(session_id)["context_available"] is False


def test_delete_removes_the_snapshot_after_the_sidecar_stops(tmp_path):
    data = tmp_path / "data"
    manager = AgentManager(tmp_path, lambda: data, probe=probe)
    session = manager.create_session({}, "删除")
    state = data / "agent" / "pi_sessions" / f"{session['id']}.json"
    state.parent.mkdir(parents=True)
    state.write_text("{}", encoding="utf-8")
    stopped = []

    class Runtime:
        def shutdown(self, timeout=2.0):
            stopped.append(timeout)
            # The real sidecar writes its final snapshot during shutdown.
            state.write_text('{"messages": []}', encoding="utf-8")

        def terminate(self):
            stopped.append("terminated")

    manager._runtimes[session["id"]] = Runtime()
    assert manager.delete_session(session["id"]) == {"ok": True, "id": session["id"]}
    assert stopped == [1.0]
    assert not state.exists()
    assert not (data / "agent" / "sessions" / f"{session['id']}.json").exists()


def test_ready_surfaces_a_model_fallback_notice_once(tmp_path):
    manager = AgentManager(tmp_path, lambda: tmp_path / "data", probe=probe)
    session = manager.create_session({}, "模型回退")
    event = {
        "available": True,
        "model": {"provider_id": "fallback", "model_id": "default", "model_name": "Default"},
        "model_warning": "保存的会话模型 old/model 不可用，已回退到 fallback/default",
        "mcp": {"connected": False, "tools": 0, "error": "boom"},
    }
    manager._on_ready(session["id"], event)
    manager._on_ready(session["id"], event)
    notices = [
        message for message in manager.get_session(session["id"])["messages"]
        if message.get("role") == "notice" and "已回退" in message.get("text", "")
    ]
    assert len(notices) == 1
    assert manager.get_session(session["id"])["runtime_model"]["model_id"] == "default"
    mcp_notices = [
        message for message in manager.get_session(session["id"])["messages"]
        if message.get("role") == "notice" and message.get("text", "").startswith("MCP 未连接")
    ]
    assert len(mcp_notices) == 1
    assert manager.get_session(session["id"])["mcp"]["connected"] is False


def test_send_rejects_a_history_only_session(tmp_path):
    data = tmp_path / "data"
    sessions = data / "agent" / "sessions"
    sessions.mkdir(parents=True)
    session_id = "history-only"
    (sessions / f"{session_id}.json").write_text(json.dumps({
        "id": session_id,
        "title": "旧对话",
        "created": 1,
        "updated": 1,
        "status": "idle",
        "messages": [
            {"id": "u1", "role": "user", "text": "hello", "ts": 1},
            {"id": "a1", "role": "assistant", "text": "hi", "ts": 2},
        ],
    }), encoding="utf-8")
    manager = AgentManager(tmp_path, lambda: data, probe=probe)

    with pytest.raises(ValueError, match="只能查看历史"):
        manager.send_message(session_id, "继续", {}, "http://127.0.0.1:8000")


def test_runtime_passes_the_venv_python_to_the_mcp_child(tmp_path, monkeypatch):
    data = tmp_path / "data"
    node, entry = make_runtime(tmp_path, monkeypatch)
    init_log = tmp_path / "init.json"
    monkeypatch.setenv("FAKE_PI_INIT_LOG", str(init_log))
    manager = AgentManager(tmp_path, lambda: data, probe=probe, node=str(node),
                           runtime_entry=entry)
    try:
        session = manager.create_session({}, "MCP python")
        manager.send_message(session["id"], "hello", {}, "http://127.0.0.1:8000")
        wait_for(lambda: init_log.is_file())
        command = json.loads(init_log.read_text())
        assert command["python"] == str(Path(sys.executable).absolute())
        assert command["agent_dir"] == str(data / "agent" / "runtime")
    finally:
        manager.close_all()


def test_ready_marks_an_empty_restore_as_lost_until_messages_return(tmp_path):
    data = tmp_path / "data"
    manager = AgentManager(tmp_path, lambda: data, probe=probe)
    session = manager.create_session({}, "恢复")
    manager._sessions[session["id"]]["messages"].append({
        "id": "a-old", "role": "assistant", "text": "旧回复", "ts": 1,
    })
    state = data / "agent" / "pi_sessions" / f"{session['id']}.json"
    state.parent.mkdir(parents=True)
    state.write_text('{"messages": []}', encoding="utf-8")
    ready = {
        "available": True,
        "model": {"provider_id": "deepseek", "model_id": "deepseek-v4-pro",
                  "model_name": "DeepSeek V4 Pro"},
    }

    manager._on_ready(session["id"], {**ready, "state_message_count": 0})
    lost = manager.get_session(session["id"])
    assert lost["context_lost"] is True
    assert lost["context_available"] is False

    manager._on_ready(session["id"], {**ready, "state_message_count": 2})
    restored = manager.get_session(session["id"])
    assert restored["context_lost"] is False
    assert restored["context_available"] is True
