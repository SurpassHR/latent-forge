"""Background chat sessions backed by the Codex CLI.

The web UI talks to :class:`AgentManager`; this module owns the small amount of
state that must survive a page reload (sessions and their transcripts) and runs
one ``codex exec`` process per active turn.  The process is deliberately kept
outside the FastAPI request thread so a long dataset job never blocks the UI.

The CLI is launched with a private MCP server configuration.  In particular it
does not inherit the desktop app's MCP configuration: dataset changes must go
through the ``lora-dataset-studio`` server whose environment points back at this
Studio instance and its data directory.
"""

from __future__ import annotations

import copy
import json
import os
import queue
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from pathlib import Path
from typing import Callable


DEFAULT_CODEX = Path(
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/"
    "Contents/MacOS/codex"
)
MCP_SERVER = "lora-dataset-studio"
MAX_PREVIEW = 6000
NOISY_ERRORS = (
    "unrecognized configuration setting",
    "preferred_auth_method",
)


def _now() -> float:
    """Seconds since epoch, matching the browser's ``Date.now()/1000``."""
    return round(time.time(), 3)


def _session_id(session_id: str) -> str:
    """Session ids become filenames; never let a request escape the directory."""
    if not isinstance(session_id, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", session_id
    ):
        raise KeyError(f"未知会话 {session_id!r}")
    return session_id


def _jsonable(value):
    """Round-trip a value so a persisted session is always valid JSON."""
    return json.loads(json.dumps(value, ensure_ascii=False))


def _toml(value) -> str:
    """Serialize the small config values passed through ``codex -c``."""
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_toml(item) for item in value) + "]"
    if isinstance(value, dict):
        pairs = []
        for key, item in value.items():
            quoted = json.dumps(str(key), ensure_ascii=False)
            pairs.append(f"{quoted}={_toml(item)}")
        return "{" + ",".join(pairs) + "}"
    raise TypeError(f"无法写入 Codex 配置：{type(value).__name__}")


def _text_of(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("message", "text", "error", "detail"):
            if value.get(key) is not None:
                return _text_of(value[key])
    if isinstance(value, list):
        chunks = []
        for part in value:
            if isinstance(part, dict):
                chunks.append(_text_of(part.get("text") or part.get("message") or part))
            else:
                chunks.append(_text_of(part))
        return "\n".join(chunk for chunk in chunks if chunk)
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _is_noisy_error(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in NOISY_ERRORS)


def _preview(value) -> str | None:
    if value is None:
        return None
    # MCP results normally arrive as a content array.  Showing the text blocks
    # is much more useful than a JSON wrapper around an already-JSON payload.
    if isinstance(value, dict) and isinstance(value.get("content"), list):
        pieces = []
        for block in value["content"]:
            if isinstance(block, dict) and block.get("type") == "text":
                pieces.append(str(block.get("text", "")))
            else:
                pieces.append(_text_of(block))
        text = "\n".join(piece for piece in pieces if piece)
        if not text:
            text = _text_of(value)
    else:
        text = _text_of(value)
    if len(text) > MAX_PREVIEW:
        return text[:MAX_PREVIEW - 1] + "…"
    return text


def _arguments(value) -> dict:
    if isinstance(value, dict):
        return _jsonable(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
        return {"input": value}
    if value is None:
        return {}
    return {"input": _jsonable(value)}


def _compact_command(value) -> str:
    if isinstance(value, (list, tuple)):
        text = shlex.join(str(part) for part in value)
    else:
        text = _text_of(value)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 1000:
        text = text[:999] + "…"
    return text


class AgentManager:
    """Persist and run the Studio's Codex-backed chat sessions."""

    def __init__(self, root: Path, data_dir: Callable[[], Path]):
        self.root = Path(root).resolve()
        self._data_dir = data_dir
        self._lock = threading.RLock()
        self._sessions: dict[str, dict] = {}
        self._subscribers: dict[str, set[queue.Queue]] = {}
        self._procs: dict[str, subprocess.Popen] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._tokens: dict[str, int] = {}

    # --------------------------------------------------------------- paths
    def _root(self) -> Path:
        return Path(self._data_dir()).resolve()

    def _sessions_dir(self) -> Path:
        path = self._root() / "agent" / "sessions"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _workspace(self, session_id: str) -> Path:
        path = self._root() / "agent" / "workspaces" / session_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _path(self, session_id: str) -> Path:
        return self._sessions_dir() / f"{_session_id(session_id)}.json"

    # --------------------------------------------------------------- status
    @staticmethod
    def _resolve_codex() -> tuple[str | None, str | None]:
        env = (os.environ.get("LDS_CODEX_CLI") or "").strip()
        if env:
            candidates = [env]
        else:
            candidates = [shutil.which("codex"), str(DEFAULT_CODEX)]
        for candidate in candidates:
            if not candidate:
                continue
            path = Path(candidate).expanduser()
            if path.is_file() and os.access(path, os.X_OK):
                return str(path.resolve()), None
        wanted = env or candidates[-1] or "codex"
        return None, f"找不到可执行的 Codex CLI：{wanted}（可设置 LDS_CODEX_CLI）"

    def status(self) -> dict:
        codex_path, error = self._resolve_codex()
        with self._lock:
            self._load_all_locked()
            running = sum(
                1 for session in self._sessions.values()
                if session.get("status") == "running"
            )
        return {
            "available": codex_path is not None,
            "codex_path": codex_path,
            "error": error,
            "running": running,
        }

    # ------------------------------------------------------------- sessions
    @staticmethod
    def _new_session(session_id: str, context, title: str) -> dict:
        stamp = _now()
        return {
            "id": session_id,
            "title": title,
            "created": stamp,
            "updated": stamp,
            "status": "idle",
            "thread_id": None,
            "context": context,
            "messages": [],
        }

    def create_session(self, context: dict | None = None, title: str = "") -> dict:
        if context is not None and not isinstance(context, dict):
            raise ValueError("context 必须是 JSON 对象")
        clean_context = _jsonable(context) if context is not None else None
        clean_title = " ".join(str(title or "").split()).strip()[:120]
        if not clean_title:
            project = clean_context.get("project") if clean_context else None
            clean_title = f"{project} · 任务助手" if project else "新任务"
        with self._lock:
            session_id = uuid.uuid4().hex
            session = self._new_session(session_id, clean_context, clean_title)
            self._sessions[session_id] = session
            self._write_locked(session)
            self._broadcast_locked(session)
            return copy.deepcopy(session)

    def _read_locked(self, session_id: str) -> dict:
        session_id = _session_id(session_id)
        cached = self._sessions.get(session_id)
        if cached is not None:
            return cached
        path = self._path(session_id)
        if not path.is_file():
            raise KeyError(f"未知会话 {session_id}")
        try:
            with path.open("r", encoding="utf-8") as handle:
                session = json.load(handle)
        except (OSError, ValueError) as exc:
            raise KeyError(f"会话 {session_id} 无法读取：{exc}") from exc
        if not isinstance(session, dict) or not isinstance(session.get("messages"), list):
            raise KeyError(f"会话 {session_id} 文件格式无效")
        session.setdefault("id", session_id)
        session.setdefault("title", "新任务")
        session.setdefault("created", _now())
        session.setdefault("updated", session["created"])
        session.setdefault("status", "idle")
        session.setdefault("thread_id", None)
        session.setdefault("context", None)
        self._sessions[session_id] = session
        return session

    def _load_all_locked(self) -> None:
        directory = self._sessions_dir()
        for path in directory.glob("*.json"):
            if path.stem in self._sessions:
                continue
            try:
                self._read_locked(path.stem)
            except KeyError:
                continue

    def list_sessions(self, limit: int = 20) -> list[dict]:
        try:
            limit = max(0, int(limit))
        except (TypeError, ValueError):
            limit = 20
        with self._lock:
            self._load_all_locked()
            sessions = sorted(
                self._sessions.values(),
                key=lambda item: float(item.get("updated") or 0),
                reverse=True,
            )[:limit]
            summaries = []
            for session in sessions:
                assistant = next(
                    (message for message in reversed(session.get("messages", []))
                     if message.get("role") == "assistant"),
                    None,
                )
                summaries.append({
                    "id": session.get("id"),
                    "title": session.get("title", "新任务"),
                    "created": session.get("created"),
                    "updated": session.get("updated"),
                    "status": session.get("status", "idle"),
                    "message_count": len(session.get("messages", [])),
                    "preview": (assistant.get("text", "")[:120]
                                if assistant else "尚无消息"),
                })
            return summaries

    def get_session(self, session_id: str) -> dict:
        with self._lock:
            return copy.deepcopy(self._read_locked(session_id))

    # --------------------------------------------------------------- streams
    def subscribe(self, session_id: str) -> queue.Queue:
        session_id = _session_id(session_id)
        with self._lock:
            self._read_locked(session_id)
            listener: queue.Queue = queue.Queue()
            self._subscribers.setdefault(session_id, set()).add(listener)
            return listener

    def unsubscribe(self, session_id: str, q: queue.Queue) -> None:
        session_id = _session_id(session_id)
        with self._lock:
            listeners = self._subscribers.get(session_id)
            if not listeners:
                return
            listeners.discard(q)
            if not listeners:
                self._subscribers.pop(session_id, None)

    def _broadcast_locked(self, session: dict) -> None:
        listeners = self._subscribers.get(session["id"])
        if not listeners:
            return
        for listener in list(listeners):
            try:
                listener.put_nowait({
                    "type": "session",
                    "session": copy.deepcopy(session),
                })
            except Exception:
                # A disconnected WebSocket must not be able to stop a turn.
                listeners.discard(listener)

    # ------------------------------------------------------------ persistence
    def _write_locked(self, session: dict) -> None:
        path = self._path(session["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_name = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.stem}.", suffix=".tmp", delete=False,
            ) as handle:
                tmp_name = handle.name
                json.dump(session, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, path)
        finally:
            if tmp_name:
                try:
                    Path(tmp_name).unlink(missing_ok=True)
                except OSError:
                    pass

    def _save_locked(self, session: dict) -> None:
        session["updated"] = _now()
        self._write_locked(session)
        self._broadcast_locked(session)

    # --------------------------------------------------------------- prompts
    @staticmethod
    def _prompt(text: str, context: dict | None) -> str:
        current = json.dumps(
            context or {}, ensure_ascii=False, indent=2, sort_keys=True, default=str
        )
        return f"""你是 LoRA Dataset Studio 的数据集制作 agent。

当前 UI 上下文（JSON）：
{current}

工作规则：
- 只使用 lora-dataset-studio MCP 工具进行数据集变更。
- 不要编辑仓库代码，不要运行 git 命令。
- 用户说采集 / 抓取 / 收集 / 补图时，默认新建 studio_create_job，让任务停在人工审核门；
  只有用户明确说「全自动 / 跳过人工审核 / 无人值守」时才使用 ldp_fetch 全流程。
  不要因为 studio 流程多一步就自行改走离线全自动。
- 人工审核门只能由用户在浏览器里完成：你不要 approve、不要标记 crop-done，也不要在
  审核完成前开始打标、放大或组装。你负责采集、报告审核清单、按用户指示排除/恢复，
  然后把「去审核」的入口留给用户。
- 如果 UI 上下文在 caption/package，但项目的 built=false 且没有进行中的审核任务，
  说明这批采集还没经过人工审核：先提示用户返回审核，不要直接补打标或组装。
- 训练阶段连接 Modal 上的 Fizgig，用 studio_fizgig_* 工具查看连接、上传数据集、
  启动/停止训练和读取输出。开始训练会占用 GPU 并产生费用，只有用户明确要求时才启动；
  连接地址和 Modal 代理令牌只能在训练页的连接弹窗里填写，不要向用户索要密码；
  Fizgig 本身没有单独的登录密码，认证由 Modal 代理完成。
- 训练默认先加入全局队列的低分辨率 test（0.25 MP / 2 epochs）。test 完成后会停在
  waiting_approval；必须先把生成样例交给用户查看，用户明确说“可以/通过”后再用
  studio_train_approve 排正式高分辨率训练。不要自动 approve，也不要跳过测试直接正式训练，
  除非用户明确要求直接正式。
- 标签命中不等于画面对题。涉及表情、构图、分镜、角色识别或视觉质量时，必须调用
  ldp_contact_sheet(inline=True) 查看实际图像，再通过 ldp_label/ldp_curate 处理；
  不得只凭 meta.jsonl 标签下视觉结论。
  这条只适用于离线全自动路线；Studio 采集的最终保留/排除由用户在审核页完成，
  不要用 ldp_label/ldp_curate 代替人工审核。
- 撤回误删不要读源码或手写 mv：离线数据集调用 ldp_restore；Web 审核队列调用
  studio_restore_review。需要排除文件时用 ldp_reject / studio_reject_review。
- 执行破坏性操作前先询问用户。
- 用中文回答。简洁报告结果、路径、数量和下一步。

用户请求：
{text}
""".strip()

    def _config_args(self, studio_url: str) -> list[str]:
        data_dir = str(self._root())
        values = {
            "command": sys.executable,
            "args": ["-m", "ldp.mcp_server"],
            "cwd": str(self.root),
            "startup_timeout_sec": 30,
            "tool_timeout_sec": 1800,
            "env": {
                "LDP_STUDIO_URL": studio_url,
                "LDP_DATA_DIR": data_dir,
            },
        }
        result: list[str] = []
        for key, value in values.items():
            result.extend(["-c", f"mcp_servers.{MCP_SERVER}.{key}={_toml(value)}"])
        return result

    def _command(self, codex: str, workspace: Path, thread_id: str | None,
                 studio_url: str, prompt: str) -> list[str]:
        config = self._config_args(studio_url)
        if thread_id:
            return [
                codex, "exec", "resume", thread_id, "--json",
                "--skip-git-repo-check", *config, prompt,
            ]
        return [
            codex, "exec", "--json", "--skip-git-repo-check",
            "--approve-for-me", "-C", str(workspace), *config, prompt,
        ]

    # ---------------------------------------------------------------- sending
    def send_message(self, session_id: str, text: str, context: dict | None = None,
                     studio_url: str = "http://127.0.0.1:8000") -> dict:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("消息不能为空")
        if context is not None and not isinstance(context, dict):
            raise ValueError("context 必须是 JSON 对象")
        clean_context = _jsonable(context) if context is not None else None
        with self._lock:
            session = self._read_locked(session_id)
            if session.get("status") == "running":
                raise ValueError("Agent 正在执行上一条任务")

            if clean_context is not None:
                session["context"] = clean_context
            session["messages"].append({
                "id": f"u_{uuid.uuid4().hex[:16]}",
                "role": "user",
                "text": text,
                "ts": _now(),
            })
            session["status"] = "running"
            token = self._tokens.get(session_id, 0) + 1
            self._tokens[session_id] = token
            self._save_locked(session)
            snapshot = copy.deepcopy(session)
            prompt = self._prompt(text, session.get("context"))
            thread_id = session.get("thread_id")

        worker = threading.Thread(
            target=self._run_turn,
            args=(session_id, token, prompt, studio_url, thread_id),
            name=f"lds-agent-{session_id}",
            daemon=True,
        )
        with self._lock:
            self._threads[session_id] = worker
        worker.start()
        return snapshot

    # --------------------------------------------------------------- running
    def _current(self, session_id: str, token: int) -> bool:
        return self._tokens.get(session_id) == token

    def _mutate(self, session_id: str, token: int, fn: Callable[[dict], bool]) -> bool:
        with self._lock:
            if not self._current(session_id, token):
                return False
            try:
                session = self._read_locked(session_id)
            except KeyError:
                return False
            changed = fn(session)
            if changed is False:
                return False
            self._save_locked(session)
            return True

    def _append_error(self, session_id: str, token: int, text: str) -> None:
        text = (text or "Agent 执行失败").strip()
        if not text or _is_noisy_error(text):
            return

        def add(session: dict) -> bool:
            session["messages"].append({
                "id": f"err_{uuid.uuid4().hex[:16]}",
                "role": "error",
                "text": text,
                "ts": _now(),
            })
            session["status"] = "error"
            return True

        self._mutate(session_id, token, add)

    def _finish(self, session_id: str, token: int, returncode: int,
                completed: bool, stderr_tail: str) -> None:
        with self._lock:
            if not self._current(session_id, token):
                return
            try:
                session = self._read_locked(session_id)
            except KeyError:
                return
            changed = False
            if returncode != 0 and not completed:
                detail = stderr_tail.strip()
                text = f"Codex 退出码 {returncode}"
                if detail:
                    text += f"：{detail[-2000:]}"
                if not _is_noisy_error(text):
                    session["messages"].append({
                        "id": f"err_{uuid.uuid4().hex[:16]}",
                        "role": "error",
                        "text": text,
                        "ts": _now(),
                    })
                session["status"] = "error"
                changed = True
            elif not completed and session.get("status") == "running":
                session["status"] = "idle"
                changed = True
            if changed:
                self._save_locked(session)

    def _run_turn(self, session_id: str, token: int, prompt: str,
                  studio_url: str, thread_id: str | None) -> None:
        proc = None
        stderr_tail: list[str] = []
        completed = False
        try:
            codex, error = self._resolve_codex()
            if not codex:
                self._append_error(session_id, token, error or "Codex CLI 不可用")
                return
            workspace = self._workspace(session_id)
            command = self._command(codex, workspace, thread_id, studio_url, prompt)
            proc = subprocess.Popen(
                command, cwd=str(workspace), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                start_new_session=True, env=os.environ.copy(),
            )
            with self._lock:
                if not self._current(session_id, token):
                    self._terminate(proc)
                    return
                self._procs[session_id] = proc

            def drain():
                try:
                    assert proc.stderr is not None
                    for line in proc.stderr:
                        stderr_tail.append(line)
                        if len(stderr_tail) > 100:
                            del stderr_tail[:50]
                except Exception:
                    pass

            stderr_thread = threading.Thread(target=drain, daemon=True)
            stderr_thread.start()
            assert proc.stdout is not None
            for raw in proc.stdout:
                if not self._current(session_id, token):
                    break
                line = raw.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict) and self._handle_event(
                    session_id, token, event
                ):
                    completed = True
            returncode = proc.wait()
            stderr_thread.join(timeout=1.0)
            self._finish(
                session_id, token, returncode, completed, "".join(stderr_tail)
            )
        except Exception as exc:
            self._append_error(session_id, token, f"Agent 启动或执行失败：{exc}")
        finally:
            if proc is not None:
                with self._lock:
                    if self._procs.get(session_id) is proc:
                        self._procs.pop(session_id, None)
            with self._lock:
                if self._threads.get(session_id) is threading.current_thread():
                    self._threads.pop(session_id, None)

    def _handle_event(self, session_id: str, token: int, event: dict) -> bool:
        kind = str(event.get("type") or event.get("event") or "")
        if kind == "thread.started":
            thread_id = (event.get("thread_id") or event.get("threadId")
                         or (event.get("thread") or {}).get("id"))
            if thread_id:
                def set_thread(session: dict) -> bool:
                    if session.get("thread_id") == thread_id:
                        return False
                    session["thread_id"] = str(thread_id)
                    return True
                self._mutate(session_id, token, set_thread)
            return False

        if kind == "turn.completed":
            def finish_turn(session: dict) -> bool:
                if session.get("status") == "idle":
                    return False
                session["status"] = "idle"
                return True
            self._mutate(session_id, token, finish_turn)
            return True

        if kind in ("turn.failed", "error"):
            detail = (event.get("message") or event.get("error")
                      or (event.get("item") or {}).get("message") or kind)
            self._append_error(session_id, token, _text_of(detail))
            return False

        if kind not in ("item.started", "item.completed"):
            return False
        item = event.get("item")
        if not isinstance(item, dict):
            return False
        item_type = str(item.get("type") or "")
        item_id = str(item.get("id") or "") or f"item_{uuid.uuid4().hex[:12]}"
        # Codex restarts item numbering for every exec/resume invocation.
        # Scope it to the turn token so a follow-up cannot overwrite the
        # previous turn's tool/command cards.
        item_key = f"t{token}_{item_id}"
        started = kind == "item.started"

        if item_type == "mcp_tool_call":
            self._tool_message(session_id, token, item, item_key, item_id, started)
            return False
        if item_type == "command_execution":
            self._command_message(session_id, token, item, item_key, item_id, started)
            return False
        if item_type == "agent_message" and not started:
            text = _text_of(item.get("text") or item.get("content") or item.get("message"))
            if text:
                message_id = f"msg_{item_key}"
                def add_assistant(session: dict) -> bool:
                    for index, message in enumerate(session["messages"]):
                        if message.get("id") == message_id:
                            if message.get("text") == text:
                                return False
                            session["messages"][index] = {
                                "id": message_id, "role": "assistant",
                                "text": text, "ts": _now(),
                            }
                            return True
                    session["messages"].append({
                        "id": message_id, "role": "assistant",
                        "text": text, "ts": _now(),
                    })
                    return True
                self._mutate(session_id, token, add_assistant)
            return False
        if item_type == "error" and not started:
            detail = item.get("message") or item.get("error") or item.get("text")
            text = _text_of(detail)
            if text and not _is_noisy_error(text):
                message_id = f"err_{item_key}"
                def add_error(session: dict) -> bool:
                    for index, message in enumerate(session["messages"]):
                        if message.get("id") == message_id:
                            if message.get("text") == text:
                                return False
                            session["messages"][index] = {
                                "id": message_id, "role": "error",
                                "text": text, "ts": _now(),
                            }
                            break
                    else:
                        session["messages"].append({
                            "id": message_id, "role": "error",
                            "text": text, "ts": _now(),
                        })
                    session["status"] = "error"
                    return True
                self._mutate(session_id, token, add_error)
        return False

    def _tool_message(self, session_id: str, token: int, item: dict,
                      item_key: str, item_id: str, started: bool) -> None:
        status = "in_progress" if started else str(item.get("status") or "completed")
        server_value = item.get("server") or item.get("server_name")
        tool_value = item.get("tool") or item.get("tool_name")
        argument_value = item.get("arguments")
        if argument_value is None:
            argument_value = item.get("input")
        result = item.get("result")
        if result is None and "output" in item:
            result = item.get("output")
        preview = _preview(result) if not started else None
        error_value = item.get("error")

        def update(session: dict) -> bool:
            for index, message in enumerate(session["messages"]):
                if (message.get("role") == "tool"
                        and message.get("message_key") == item_key):
                    message["status"] = status
                    message["ts"] = _now()
                    if server_value is not None:
                        message["server"] = str(server_value)
                    if tool_value is not None:
                        message["tool"] = str(tool_value)
                    if argument_value is not None:
                        message["arguments"] = _arguments(argument_value)
                    if preview is not None:
                        message["result_preview"] = preview
                    if error_value is not None:
                        message["error"] = _text_of(error_value)
                    elif "error" in message and not message["error"]:
                        message.pop("error", None)
                    session["messages"][index] = message
                    return True
            message = {
                "id": f"tool_{item_key}",
                "role": "tool",
                "item_id": item_id,
                "message_key": item_key,
                "server": str(server_value or MCP_SERVER),
                "tool": str(tool_value or "unknown"),
                "arguments": _arguments(argument_value),
                "status": status,
                "ts": _now(),
            }
            if preview is not None:
                message["result_preview"] = preview
            if error_value is not None:
                message["error"] = _text_of(error_value)
            session["messages"].append(message)
            return True

        self._mutate(session_id, token, update)

    def _command_message(self, session_id: str, token: int, item: dict,
                         item_key: str, item_id: str, started: bool) -> None:
        status = "in_progress" if started else str(item.get("status") or "completed")
        command_value = item.get("command")
        if command_value is None:
            command_value = item.get("cmd")
        command = _compact_command(command_value) if command_value is not None else None
        exit_code = item.get("exit_code")

        def update(session: dict) -> bool:
            for index, message in enumerate(session["messages"]):
                if (message.get("role") == "command"
                        and message.get("message_key") == item_key):
                    message["status"] = status
                    message["ts"] = _now()
                    if command is not None:
                        message["command"] = command
                    if exit_code is not None:
                        message["exit_code"] = exit_code
                    session["messages"][index] = message
                    return True
            message = {
                "id": f"cmd_{item_key}", "role": "command", "item_id": item_id,
                "message_key": item_key,
                "command": command or "", "status": status, "ts": _now(),
            }
            if exit_code is not None:
                message["exit_code"] = exit_code
            session["messages"].append(message)
            return True

        self._mutate(session_id, token, update)

    # ---------------------------------------------------------------- cancel
    @staticmethod
    def _terminate(proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=1.5)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass

    def cancel(self, session_id: str) -> dict:
        session_id = _session_id(session_id)
        with self._lock:
            session = self._read_locked(session_id)
            was_running = session.get("status") == "running"
            self._tokens[session_id] = self._tokens.get(session_id, 0) + 1
            proc = self._procs.pop(session_id, None)
            if was_running:
                session["messages"].append({
                    "id": f"cancel_{uuid.uuid4().hex[:16]}",
                    "role": "error",
                    "text": "任务已取消。",
                    "ts": _now(),
                })
                session["status"] = "idle"
                self._save_locked(session)
            snapshot = copy.deepcopy(session)
        if proc is not None:
            self._terminate(proc)
        return snapshot

    def close_all(self) -> None:
        """Stop every live turn; used by FastAPI shutdown and tests."""
        with self._lock:
            procs = list(self._procs.values())
            for session_id in list(self._procs):
                self._tokens[session_id] = self._tokens.get(session_id, 0) + 1
            self._procs.clear()
            # A worker may have been launched but not have reached Popen yet.
            # Invalidate those turns too, and leave a truthful persisted state.
            for session_id, session in self._sessions.items():
                if session.get("status") != "running":
                    continue
                self._tokens[session_id] = self._tokens.get(session_id, 0) + 1
                session["messages"].append({
                    "id": f"err_{uuid.uuid4().hex[:16]}",
                    "role": "error",
                    "text": "服务关闭，任务已中断。",
                    "ts": _now(),
                })
                session["status"] = "error"
                self._save_locked(session)
            threads = list(self._threads.values())
        for proc in procs:
            self._terminate(proc)
        for thread in threads:
            if thread is not threading.current_thread():
                thread.join(timeout=1.0)
        with self._lock:
            self._threads.clear()
            self._subscribers.clear()
