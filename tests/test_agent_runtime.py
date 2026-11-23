"""AgentManager tests use a fake Codex executable; no model is contacted."""

import json
import os
import sys
import time
import tomllib
from pathlib import Path

import pytest

from ldp.agent import AgentManager
from ldp.agent_models import CodexModelRegistry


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
                "provider_env": {{k: v for k, v in os.environ.items()
                                  if k.startswith("LDS_CODEX_PROVIDER_")}},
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
elif scenario == "stubborn":
    import signal
    pid_file = os.environ.get("FAKE_PID")
    if pid_file:
        with open(pid_file, "w", encoding="utf-8") as handle:
            handle.write(str(os.getpid()))
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(60)
    sys.exit(1)
elif scenario == "turn_failed_then_hang":
    emit({{"type": "turn.failed", "message": "automatic approval review failed"}})
    time.sleep(60)
    sys.exit(1)
elif scenario == "completed_then_sleep":
    emit({{"type": "item.completed", "item": {{
        "id": "done-1", "type": "agent_message", "text": "本轮完成"
    }}}})
    emit({{"type": "turn.completed", "usage": {{"input_tokens": 1}}}})
    time.sleep(3)
    sys.exit(0)
elif scenario == "model403":
    print('unexpected status 403 Forbidden: No usable Google account lists the model '
          '"missing/model" in its model discovery.', file=sys.stderr, flush=True)
    sys.exit(1)
elif scenario == "provider_switch" and resume:
    print("Error: thread/resume: thread/resume failed: failed to load configuration: "
          "Cannot change this thread's model provider from `command_provider` "
          "to `studio_provider` on resume. (code -32600)", file=sys.stderr, flush=True)
    sys.exit(1)
elif scenario == "active_writer_once" and resume:
    marker = os.environ.get("FAKE_RETRY_MARKER")
    if marker and not os.path.exists(marker):
        with open(marker, "w", encoding="utf-8") as handle:
            handle.write("1")
        print("Error: thread/resume: thread/resume failed: thread old-thread "
              "already has an active writer (code -32600)", file=sys.stderr, flush=True)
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


def make_registry(tmp_path):
    home = tmp_path / "codex-home"
    home.mkdir(exist_ok=True)
    (home / "config.toml").write_text(
        'model = "test/model"\nmodel_provider = "test"\n'
        '[model_providers.test]\nname = "Test"\n'
        'base_url = "http://127.0.0.1:9/v1"\nwire_api = "responses"\n'
    )
    return CodexModelRegistry(
        lambda: tmp_path / "data", codex_home=home,
        fetch_models=lambda provider: [{"id": "test/model", "display_name": "Test Model"}],
    )


def make_manager(tmp_path, monkeypatch, scenario="normal"):
    fake = tmp_path / "fake-codex"
    fake.write_text(FAKE, encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("LDS_CODEX_CLI", str(fake))
    monkeypatch.setenv("FAKE_SCENARIO", scenario)
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "fake.log"))
    data = tmp_path / "data"
    manager = AgentManager(tmp_path, lambda: data, model_registry=make_registry(tmp_path))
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
        assert args[:4] == ["exec", "--json", "--skip-git-repo-check", "-C"]
        assert "--approve-for-me" not in args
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
        root = tomllib.loads(config)
        assert root["approval_policy"] == "never"
        assert root["approvals_reviewer"] == "user"
        assert root["sandbox_mode"] == "workspace-write"
        parsed = root["mcp_servers"]["lora-dataset-studio"]
        assert parsed["default_tools_approval_mode"] == "approve"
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
        resumed_config = tomllib.loads("\n".join(
            value for index, value in enumerate(second)
            if index and second[index - 1] == "-c"
        ))
        assert resumed_config["approval_policy"] == "never"
        assert resumed_config["approvals_reviewer"] == "user"
        assert resumed_config["mcp_servers"]["lora-dataset-studio"][
            "default_tools_approval_mode"] == "approve"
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
        assert canceled["messages"][-1]["role"] == "notice"
        assert "取消" in canceled["messages"][-1]["text"]
        time.sleep(0.1)
        assert manager.get_session(session["id"])["status"] == "idle"
    finally:
        manager.close_all()


def test_cancel_force_kills_a_stubborn_process_group(tmp_path, monkeypatch):
    pid_file = tmp_path / "fake.pid"
    monkeypatch.setenv("FAKE_PID", str(pid_file))
    manager, _ = make_manager(tmp_path, monkeypatch, "stubborn")
    try:
        session = manager.create_session()
        manager.send_message(session["id"], "顽固任务")
        pid = int(wait_for(lambda: pid_file.exists() and pid_file.read_text()).strip())
        canceled = manager.cancel(session["id"])
        assert canceled["status"] == "idle"
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("cancelled Codex process is still alive")
    finally:
        manager.close_all()


def test_turn_failure_keeps_session_running_until_the_process_exits(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch, "turn_failed_then_hang")
    try:
        session = manager.create_session()
        manager.send_message(session["id"], "触发失败")
        def has_error():
            current = manager.get_session(session["id"])
            return current if any(
                m.get("role") == "error" for m in current["messages"]
            ) else None
        failed = wait_for(has_error)
        assert failed["status"] == "running"
        canceled = manager.cancel(session["id"])
        assert canceled["status"] == "idle"
        assert canceled["messages"][-1]["text"] == "任务已取消。"
    finally:
        manager.close_all()


def test_turn_completion_keeps_the_thread_busy_until_process_exit(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch, "completed_then_sleep")
    try:
        session = manager.create_session()
        manager.send_message(session["id"], "完成但别急着退出")
        def finished_text():
            current = manager.get_session(session["id"])
            return current if any(
                m.get("role") == "assistant" for m in current["messages"]
            ) else None
        running = wait_for(finished_text)
        assert running["status"] == "running"
        with pytest.raises(ValueError, match="正在执行"):
            manager.send_message(session["id"], "不应并发")
        def is_idle():
            current = manager.get_session(session["id"])
            return current if current["status"] == "idle" else None
        done = wait_for(is_idle)
        assert done["status"] == "idle"
    finally:
        manager.close_all()


def test_active_writer_error_waits_and_retries_the_same_thread(tmp_path, monkeypatch):
    marker = tmp_path / "retried.marker"
    monkeypatch.setenv("FAKE_RETRY_MARKER", str(marker))
    manager, _ = make_manager(tmp_path, monkeypatch, "active_writer_once")
    try:
        session = manager.create_session()
        with manager._lock:
            stored = manager._read_locked(session["id"])
            stored["thread_id"] = "old-thread"
            stored["thread_provider"] = "test"
            manager._save_locked(stored)
        manager.send_message(session["id"], "继续")
        done = wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "idle" and s)
        assert [m["text"] for m in done["messages"] if m["role"] == "assistant"] == ["第二轮完成"]
        invocations = [json.loads(line) for line in (tmp_path / "fake.log").read_text().splitlines()]
        assert len(invocations) == 2
        assert all(inv["args"][:3] == ["exec", "resume", "old-thread"] for inv in invocations)
        assert marker.exists()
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
    manager = AgentManager(tmp_path, lambda: tmp_path / "data",
                           model_registry=make_registry(tmp_path))
    try:
        assert manager.status()["available"] is False
        assert manager.status()["error"]
        session = manager.create_session()
        manager.send_message(session["id"], "你好")
        done = wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "error" and s)
        assert done["messages"][-1]["role"] == "error"
    finally:
        manager.close_all()


def test_session_model_override_reaches_codex_without_secret_in_argv(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch)
    try:
        provider = manager.model_registry.create_provider({
            "name": "Custom", "base_url": "http://127.0.0.1:9000/v1",
            "api_key": "sk-provider-secret",
        })
        session = manager.create_session()
        updated = manager.set_session_model(session["id"], provider["id"], "test/model")
        assert updated["model_selection"]["provider_id"] == provider["id"]
        manager.send_message(session["id"], "检查")
        done = wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "idle" and s)
        assert any(message["role"] == "assistant" for message in done["messages"])
        invocation = json.loads((tmp_path / "fake.log").read_text().splitlines()[0])
        joined = " ".join(invocation["args"])
        assert "sk-provider-secret" not in joined
        assert f"model_provider=\"{provider['id']}\"" in joined
        assert invocation["env"]["provider_env"]
        assert next(iter(invocation["env"]["provider_env"].values())) == "sk-provider-secret"
    finally:
        manager.close_all()


def test_invalid_model_is_blocked_before_user_message_is_added(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch)
    try:
        session = manager.create_session()
        with pytest.raises(Exception, match="模型列表"):
            manager.set_session_model(session["id"], "test", "missing/model")
        assert not manager.get_session(session["id"])["messages"]
    finally:
        manager.close_all()


def test_codex_model_403_is_normalized_with_settings_action(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch, "model403")
    try:
        session = manager.create_session()
        manager.send_message(session["id"], "检查")
        done = wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "error" and s)
        error = done["messages"][-1]
        assert error["role"] == "error"
        assert error["code"] == "model_unavailable"
        assert error["settings_route"] == "#/settings"
        assert "403" not in error["text"]
    finally:
        manager.close_all()


def test_send_preflight_blocks_a_stale_invalid_default_model(tmp_path, monkeypatch):
    settings = tmp_path / "data" / "agent_settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({
        "provider_id": "test", "model_id": "missing/model",
    }))
    manager, _ = make_manager(tmp_path, monkeypatch)
    try:
        session = manager.create_session()
        with pytest.raises(Exception, match="模型列表"):
            manager.send_message(session["id"], "不应被写入")
        assert manager.get_session(session["id"])["messages"] == []
    finally:
        manager.close_all()


def test_provider_switch_starts_a_new_thread_with_recent_context(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch)
    try:
        session = manager.create_session()
        manager.send_message(session["id"], "第一轮")
        wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "idle" and s)
        first = manager.get_session(session["id"])
        assert first["thread_provider"] == "test"

        provider = manager.model_registry.create_provider({
            "name": "Studio", "base_url": "http://127.0.0.1:9000/v1",
            "api_key": "sk-provider-secret",
        })
        manager.set_session_model(session["id"], provider["id"], "test/model")
        manager.send_message(session["id"], "第二轮")
        done = wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "idle" and s)
        assert any(message["role"] == "notice" for message in done["messages"])
        invocations = [json.loads(line) for line in (tmp_path / "fake.log").read_text().splitlines()]
        assert len(invocations) == 2
        assert "resume" not in invocations[0]["args"]
        assert "resume" not in invocations[1]["args"]
        assert "第一轮完成" in invocations[1]["args"][-1]
    finally:
        manager.close_all()


def test_provider_change_resume_error_falls_back_to_a_new_thread(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch, "provider_switch")
    try:
        session = manager.create_session()
        with manager._lock:
            stored = manager._read_locked(session["id"])
            stored["thread_id"] = "old-thread"
            stored["thread_provider"] = None
            manager._save_locked(stored)
        provider = manager.model_registry.create_provider({
            "name": "Studio", "base_url": "http://127.0.0.1:9000/v1",
            "api_key": "sk-provider-secret",
        })
        manager.set_session_model(session["id"], provider["id"], "test/model")
        manager.send_message(session["id"], "继续")
        done = wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "idle" and s)
        assert any(message["role"] == "notice" for message in done["messages"])
        assert any(message["role"] == "assistant" for message in done["messages"])
        invocations = [json.loads(line) for line in (tmp_path / "fake.log").read_text().splitlines()]
        assert len(invocations) == 2
        assert "resume" in invocations[0]["args"]
        assert "resume" not in invocations[1]["args"]
    finally:
        manager.close_all()


def test_existing_provider_resume_error_is_used_to_switch_before_retry(tmp_path, monkeypatch):
    manager, _ = make_manager(tmp_path, monkeypatch)
    try:
        session = manager.create_session()
        provider = manager.model_registry.create_provider({
            "name": "Studio", "base_url": "http://127.0.0.1:9000/v1",
            "api_key": "sk-provider-secret",
        })
        with manager._lock:
            stored = manager._read_locked(session["id"])
            stored["thread_id"] = "old-thread"
            stored["thread_provider"] = None
            stored["model_selection"] = {"provider_id": provider["id"], "model_id": "test/model"}
            stored["messages"].append({
                "id": "old-error", "role": "error", "ts": 1,
                "text": ("Codex 退出码 1：Error: thread/resume: thread/resume failed: "
                         "failed to load configuration: Cannot change this thread's model "
                         "provider from `command_code` to `studio_old` on resume. (code -32600)"),
            })
            manager._save_locked(stored)
        manager.send_message(session["id"], "继续")
        done = wait_for(lambda: (s := manager.get_session(session["id"]))["status"] == "idle" and s)
        assert any(message["role"] == "notice" for message in done["messages"])
        invocation = json.loads((tmp_path / "fake.log").read_text().splitlines()[0])
        assert "resume" not in invocation["args"]
    finally:
        manager.close_all()
