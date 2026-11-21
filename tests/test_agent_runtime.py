"""AgentManager tests use a fake Codex executable; no model is contacted."""

import json
import sys
import time
import tomllib
from pathlib import Path

import pytest

from ldp.agent import AgentManager


FAKE = r'''#!{python}
import json, os, sys, time

args = sys.argv[1:]
log = os.environ.get("FAKE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({{
            "args": args,
            "cwd": os.getcwd(),
            "env": {{
                "LDS_CODEX_CLI": os.environ.get("LDS_CODEX_CLI"),
                "LDP_DATA_DIR": os.environ.get("LDP_DATA_DIR"),
            }},
        }}, ensure_ascii=False) + "\n")

def emit(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)

scenario = os.environ.get("FAKE_SCENARIO", "normal")
resume = len(args) > 1 and args[0] == "exec" and args[1] == "resume"
emit({{"type": "thread.started", "thread_id": "thread-abc"}})

if scenario == "mcp":
    emit({{"type": "item.started", "item": {{
        "id": "tool-1", "type": "mcp_tool_call", "server": "lora-dataset-studio",
        "tool": "ldp_fetch", "arguments": {{"name": "demo", "limit": 3}},
        "status": "in_progress",
    }}}})
    emit({{"type": "item.completed", "item": {{
        "id": "tool-1", "type": "mcp_tool_call", "server": "lora-dataset-studio",
        "tool": "ldp_fetch", "arguments": {{"name": "demo", "limit": 3}},
        "status": "completed", "result": {{"added": 3, "blob": "x" * 8000}},
    }}}})
elif scenario == "noise":
    emit({{"type": "item.completed", "item": {{
        "id": "noise-1", "type": "error",
        "message": "unrecognized configuration setting 'foo'",
    }}}})
    emit({{"type": "item.completed", "item": {{
        "id": "noise-2", "type": "error", "message": "preferred_auth_method warning",
    }}}})
elif scenario == "slow":
    time.sleep(60)
    sys.exit(1)

message_id = "msg-turn-2" if resume else "msg-turn-1"
message = "第二轮完成" if resume else "第一轮完成"
emit({{"type": "item.completed", "item": {{
    "id": message_id, "type": "agent_message", "text": message,
}}}})
emit({{"type": "item.completed", "item": {{
    "id": "cmd-1", "type": "command_execution", "command": "git status --short",
    "status": "completed", "exit_code": 0,
}}}})
emit({{"type": "turn.completed", "usage": {{"input_tokens": 1}}}})
'''.replace("{python}", sys.executable).replace("{{", "{").replace("}}", "}")


def make_manager(tmp_path, monkeypatch, scenario="normal"):
    fake = tmp_path / "fake-codex"
    fake.write_text(FAKE, encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("LDS_CODEX_CLI", str(fake))
    monkeypatch.setenv("FAKE_SCENARIO", scenario)
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "fake.log"))
    data = tmp_path / "data"
    manager = AgentManager(tmp_path, lambda: data)
    return manager, fake


def wait_for(predicate, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.03)
    raise AssertionError("condition did not become true")


def test_create_list_get_and_persistence(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch)
    try:
        first = manager.create_session({"route": "/library"}, "会话一")
        second = manager.create_session({"route": "/collect", "project": "demo"})
        assert first["status"] == "idle"
        assert first["thread_id"] is None
        assert first["context"] == {"route": "/library"}
        assert second["title"] == "demo · 任务助手"
        listed = manager.list_sessions()
        assert len(listed) == 2
        assert "messages" not in listed[0]
        assert listed[0]["message_count"] == 0
        assert listed[0]["preview"] == "尚无消息"
        assert manager.list_sessions(limit=1)[0]["id"] == listed[0]["id"]
        assert manager.get_session(first["id"])["title"] == "会话一"
        with pytest.raises(KeyError):
            manager.get_session("../escape")

        reloaded = AgentManager(tmp_path, lambda: tmp_path / "data")
        assert reloaded.get_session(first["id"])["context"] == {"route": "/library"}
        assert len(reloaded.list_sessions()) == 2
    finally:
        manager.close_all()


def test_send_is_immediate_and_background_turn_completes(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch)
    try:
        session = manager.create_session({"route": "/library", "project": "demo"})
        sent = manager.send_message(session["id"], "请检查数据集")
        assert sent["status"] == "running"
        assert sent["messages"][-1]["role"] == "user"
        assert sent["messages"][-1]["text"] == "请检查数据集"

        done = wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "idle" and s)
        assert done["thread_id"] == "thread-abc"
        assert [m["role"] for m in done["messages"]] == ["user", "assistant", "command"]
        assert done["messages"][1]["text"] == "第一轮完成"
        assert done["messages"][2]["command"] == "git status --short"
        assert done["messages"][2]["exit_code"] == 0
        persisted = json.loads((tmp_path / "data" / "agent" / "sessions" / f"{session['id']}.json").read_text())
        assert persisted["thread_id"] == "thread-abc"
        assert persisted["status"] == "idle"
        reloaded = AgentManager(tmp_path, lambda: tmp_path / "data")
        restored = reloaded.get_session(session["id"])
        assert restored["thread_id"] == "thread-abc"
        assert [m["role"] for m in restored["messages"]] == ["user", "assistant", "command"]
        assert restored["messages"][1]["text"] == "第一轮完成"
    finally:
        manager.close_all()


def test_prompt_and_cli_configuration(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch)
    try:
        session = manager.create_session({"route": "/project/demo/curate", "project": "demo"})
        manager.send_message(session["id"], "列出当前项目", studio_url="http://127.0.0.1:9123")
        wait_for(lambda: manager.get_session(session["id"])["status"] == "idle")
        invocation = json.loads((tmp_path / "fake.log").read_text().splitlines()[0])
        args = invocation["args"]
        assert args[:5] == ["exec", "--json", "--skip-git-repo-check", "--approve-for-me", "-C"]
        assert "--approve-for-me" in args
        assert invocation["cwd"].endswith(str(session["id"]))
        assert "列出当前项目" in args[-1]
        assert '"route": "/project/demo/curate"' in args[-1]
        assert "只使用 lora-dataset-studio MCP 工具" in args[-1]
        assert "ldp_contact_sheet(inline=True)" in args[-1]
        assert any(value.startswith("mcp_servers.lora-dataset-studio.command=") for value in args)
        assert any("LDP_STUDIO_URL" in value and "9123" in value for value in args)
        assert any("LDP_DATA_DIR" in value for value in args)
        config = "\n".join(value for index, value in enumerate(args)
                           if index and args[index - 1] == "-c")
        parsed = tomllib.loads(config)["mcp_servers"]["lora-dataset-studio"]
        assert parsed["env"]["LDP_STUDIO_URL"] == "http://127.0.0.1:9123"
        assert parsed["env"]["LDP_DATA_DIR"] == str(tmp_path / "data")
        assert parsed["tool_timeout_sec"] == 1800
    finally:
        manager.close_all()


def test_mcp_tool_message_updates_in_place_instead_of_duplicating(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch, "mcp")
    try:
        session = manager.create_session()
        stream = manager.subscribe(session["id"])
        manager.send_message(session["id"], "进行采集")
        done = wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "idle" and s)
        tools = [m for m in done["messages"] if m["role"] == "tool"]
        assert len(tools) == 1
        assert tools[0]["item_id"] == "tool-1"
        assert tools[0]["status"] == "completed"
        assert tools[0]["server"] == "lora-dataset-studio"
        assert tools[0]["tool"] == "ldp_fetch"
        assert tools[0]["arguments"]["limit"] == 3
        assert len(tools[0]["result_preview"]) <= 6000
        events = []
        while not stream.empty():
            events.append(stream.get_nowait())
        assert events and all(event["type"] == "session" for event in events)
        assert any(any(m["role"] == "tool" for m in event["session"]["messages"])
                   for event in events)
        manager.unsubscribe(session["id"], stream)
    finally:
        manager.close_all()


def test_follow_up_resumes_and_appends_assistant_message(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch)
    try:
        session = manager.create_session()
        manager.send_message(session["id"], "第一轮")
        wait_for(lambda: manager.get_session(session["id"])["status"] == "idle")
        manager.send_message(session["id"], "第二轮")
        done = wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "idle" and len([m for m in s["messages"] if m["role"] == "assistant"]) == 2 and s)
        assistants = [m["text"] for m in done["messages"] if m["role"] == "assistant"]
        assert assistants == ["第一轮完成", "第二轮完成"]
        invocations = [json.loads(line) for line in (tmp_path / "fake.log").read_text().splitlines()]
        assert len(invocations) == 2
        second = invocations[1]["args"]
        assert second[:3] == ["exec", "resume", "thread-abc"]
        assert "--approve-for-me" not in second
        assert "--json" in second and "--skip-git-repo-check" in second
        assert "第二轮" in second[-1]
        assert sum(1 for m in done["messages"] if m["role"] == "assistant") == 2
        # Codex item ids restart at item_N on every exec invocation. They must
        # not overwrite the prior turn's command/tool cards.
        commands = [m for m in done["messages"] if m["role"] == "command"]
        assert len(commands) == 2
        assert len({m["id"] for m in commands}) == 2
    finally:
        manager.close_all()


def test_rejects_second_send_while_running_and_cancel_stops_it(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch, "slow")
    try:
        session = manager.create_session()
        manager.send_message(session["id"], "慢任务")
        with pytest.raises(ValueError, match="正在执行"):
            manager.send_message(session["id"], "再来一条")
        wait_for(lambda: (tmp_path / "fake.log").exists())
        canceled = manager.cancel(session["id"])
        assert canceled["status"] == "idle"
        assert canceled["messages"][-1]["role"] == "error"
        assert "取消" in canceled["messages"][-1]["text"]
        time.sleep(0.1)
        assert manager.get_session(session["id"])["status"] == "idle"
    finally:
        manager.close_all()


def test_noisy_cli_warnings_are_filtered(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch, "noise")
    try:
        session = manager.create_session()
        manager.send_message(session["id"], "检查")
        done = wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "idle" and s)
        assert not [m for m in done["messages"] if m["role"] == "error"]
        assert [m["text"] for m in done["messages"] if m["role"] == "assistant"] == ["第一轮完成"]
    finally:
        manager.close_all()


def test_missing_cli_sets_error_status(tmp_path, monkeypatch):
    monkeypatch.setenv("LDS_CODEX_CLI", str(tmp_path / "does-not-exist"))
    manager = AgentManager(tmp_path, lambda: tmp_path / "data")
    try:
        assert manager.status()["available"] is False
        assert manager.status()["error"]
        session = manager.create_session()
        manager.send_message(session["id"], "你好")
        done = wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "error" and s)
        assert done["messages"][-1]["role"] == "error"
    finally:
        manager.close_all()
