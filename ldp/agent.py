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

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows fallback
    fcntl = None  # type: ignore[assignment]

from .agent_models import CodexModelRegistry, ModelUnavailableError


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


def _is_provider_change_error(text: str) -> bool:
    lowered = (text or "").lower()
    return "cannot change this thread's model provider" in lowered


def _is_active_writer_error(text: str) -> bool:
    return "already has an active writer" in (text or "").lower()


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

    def __init__(self, root: Path, data_dir: Callable[[], Path],
                 model_registry: CodexModelRegistry | None = None):
        self.root = Path(root).resolve()
        self._data_dir = data_dir
        self.model_registry = model_registry or CodexModelRegistry(data_dir)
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
        selection = self.model_registry.default_selection()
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
            "model_selection": selection,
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
            "thread_provider": None,
            "context": context,
            "messages": [],
            "model_selection": None,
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
        session.setdefault("thread_provider", None)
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

    def set_session_model(self, session_id: str, provider_id: str,
                          model_id: str) -> dict:
        session = self.get_session(session_id)
        if session.get("status") == "running":
            raise ValueError("Agent 正在执行任务，等本轮结束后再切换模型")
        selection = self.model_registry.set_session_selection(
            session, provider_id, model_id,
        )
        with self._lock:
            current = self._read_locked(session_id)
            current["model_selection"] = selection
            self._save_locked(current)
            self._broadcast_locked(current)
            return copy.deepcopy(current)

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
  studio_train_approve(confirm_user_approval=true) 排正式高分辨率训练。不要自动 approve，也不要跳过测试直接正式训练，
  除非用户明确要求直接正式。
- 用户要求“从采集/已有数据集一路跑到训练并归档”时，优先用 studio_workflow_start
  创建持久工作流；用 studio_workflow_status 汇报步骤和人工等待点。工作流停在
  waiting_review 时让用户去浏览器审核；停在 waiting_test_approval 时先把样例给用户看，
  用户明确确认后才调用 studio_workflow_approve_test(confirm_user_approval=true)。
- 启动 Modal GPU 必须同时满足：用户明确要求启动/训练、当前步骤确实需要 Modal，并且调用
  studio_modal_start 或 studio_workflow_resume 时传 confirm_spend=true。不要自行假设用户
  同意付费；连接地址和代理令牌仍只能在 Web 启动配置里填写。
- workflow 的失败步骤用 studio_workflow_retry 继续，不要重复创建训练队列项；取消流程用
  studio_workflow_cancel。审核 approve 和 crop-done 仍不是你的工具。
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

    @staticmethod
    def _handoff_context(session: dict) -> str:
        """Replay recent local transcript when Codex cannot resume a thread."""
        messages = session.get("messages") or []
        lines: list[str] = []
        for message in messages[-28:]:
            role = str(message.get("role") or "")
            if role == "tool":
                text = f"tool {message.get('tool', '?')} · {message.get('status', '')}"
            elif role == "command":
                text = f"command {message.get('command', '')} · {message.get('status', '')}"
            else:
                text = str(message.get("text") or "").strip()
            if not text:
                continue
            lines.append(f"{role}: {text[:1800]}")
        if not lines:
            return ""
        body = "\n".join(lines)
        if len(body) > 12000:
            body = body[-12000:]
        return (
            "以下是同一 Studio 对话在切换模型 Provider 前的最近记录。"
            "请把它作为上下文继续当前任务，不要重复已完成的操作：\n"
            + body
        )

    @staticmethod
    def _infer_thread_provider(session: dict) -> str:
        pattern = re.compile(
            r"cannot change this thread's model provider from `([^`]+)`",
            re.I,
        )
        for message in reversed(session.get("messages") or []):
            text = str(message.get("text") or "")
            match = pattern.search(text)
            if match:
                return match.group(1)
        return ""

    def _config_args(self, studio_url: str, selection: dict) -> list[str]:
        data_dir = str(self._root())
        values = {
            "command": sys.executable,
            "args": ["-m", "ldp.mcp_server"],
            "cwd": str(self.root),
            "startup_timeout_sec": 30,
            "tool_timeout_sec": 1800,
            # The Studio MCP server is the agent's only sanctioned way to
            # mutate datasets.  Its tools enforce their own confirmation
            # gates, so they do not need a second model-based approval pass.
            "default_tools_approval_mode": "approve",
            "env": {
                "LDP_STUDIO_URL": studio_url,
                "LDP_DATA_DIR": data_dir,
            },
        }
        result: list[str] = []
        # Do not use ``--approve-for-me`` here.  Auto-review always asks for
        # the OpenAI ``codex-auto-review`` model, which third-party providers
        # such as OpenCode Go do not expose.  Keep the agent in a workspace
        # sandbox and let the MCP server's explicit gates handle dangerous
        # operations instead.
        result.extend(["-c", "approval_policy=\"never\""])
        result.extend(["-c", "approvals_reviewer=\"user\""])
        result.extend(["-c", "sandbox_mode=\"workspace-write\""])
        for key, value in values.items():
            result.extend(["-c", f"mcp_servers.{MCP_SERVER}.{key}={_toml(value)}"])
        if selection.get("provider_id") and selection.get("model_id"):
            launch = self.model_registry.launch_config(selection)
            for item in launch.get("args") or []:
                result.extend(["-c", str(item)])
            catalog = self.model_registry.model_catalog_path(selection)
            if catalog is not None:
                result.extend(["-c", f"model_catalog_json={_toml(str(catalog))}"])
        return result

    def _selection_env(self, selection: dict) -> dict[str, str]:
        env = os.environ.copy()
        if selection.get("provider_id") and selection.get("model_id"):
            launch = self.model_registry.launch_config(selection)
            for key, value in (launch.get("env") or {}).items():
                env[str(key)] = str(value)
        return env

    def _command(self, codex: str, workspace: Path, thread_id: str | None,
                 studio_url: str, prompt: str, selection: dict) -> list[str]:
        config = self._config_args(studio_url, selection)
        if thread_id:
            return [
                codex, "exec", "resume", thread_id, "--json",
                "--skip-git-repo-check", *config, prompt,
            ]
        return [
            codex, "exec", "--json", "--skip-git-repo-check",
            "-C", str(workspace), *config, prompt,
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
            if self._busy(session_id, session):
                raise ValueError("Agent 正在执行上一条任务")
            selection = self.model_registry.session_selection(session)
        # Validate before appending the user message.  The provider probe may
        # use the network, so it runs outside the session lock.
        if selection.get("provider_id") and selection.get("model_id"):
            self.model_registry.require_available(
                selection["provider_id"], selection["model_id"],
            )
        with self._lock:
            session = self._read_locked(session_id)
            if self._busy(session_id, session):
                raise ValueError("Agent 正在执行上一条任务")

            history_prefix = self._handoff_context(session)
            thread_id = session.get("thread_id")
            thread_provider = str(session.get("thread_provider") or "")
            if thread_id and not thread_provider:
                inferred = self._infer_thread_provider(session)
                if inferred:
                    thread_provider = inferred
                    session["thread_provider"] = inferred
            provider_changed = bool(
                thread_id and thread_provider
                and thread_provider != selection.get("provider_id")
            )
            if provider_changed:
                session["thread_id"] = None
                session["thread_provider"] = None
                thread_id = None
                session["messages"].append({
                    "id": f"notice_{uuid.uuid4().hex[:16]}",
                    "role": "notice",
                    "text": (f"Provider 已从 {thread_provider} 切换到 "
                             f"{selection.get('provider_id')}。Codex 不支持跨 Provider "
                             "resume，已携带最近对话上下文开启新 thread。"),
                    "ts": _now(),
                })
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
            if provider_changed and history_prefix:
                prompt = history_prefix + "\n\n" + prompt

        worker = threading.Thread(
            target=self._run_turn,
            args=(session_id, token, prompt, studio_url, thread_id, selection,
                  history_prefix),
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

    def _busy(self, session_id: str, session: dict) -> bool:
        """A turn still owns the Codex thread until its worker fully exits."""
        return bool(
            session.get("status") == "running"
            or session_id in self._procs
            or session_id in self._threads
        )

    def _wait_thread_writer_unlock(self, thread_id: str,
                                   timeout: float = 6.0) -> bool:
        """Wait for Codex's per-thread writer lock to be released.

        ``codex exec resume`` fails fast when another Codex process is still
        writing the thread.  A previous turn can be in its final cleanup for a
        fraction of a second, so probe the same lock file instead of surfacing
        a transient conflict to the user.
        """
        if fcntl is None:
            return False
        lock = (self.model_registry.home() / "thread-writer-locks"
                / f"{thread_id}.lock")
        deadline = time.monotonic() + timeout
        while True:
            if not lock.exists():
                return True
            try:
                with lock.open("a+") as handle:
                    try:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        pass
                    else:
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                        return True
            except OSError:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.2)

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

    def _append_error(self, session_id: str, token: int, text: str,
                      mark_status: bool = True) -> None:
        text = (text or "Agent 执行失败").strip()
        if not text or _is_noisy_error(text):
            return
        selection = None
        try:
            with self._lock:
                selection = self.model_registry.session_selection(
                    self._read_locked(session_id))
        except KeyError:
            pass
        model_error = self.model_registry.failure_payload(text, selection)
        if model_error:
            text = model_error["error"]

        def add(session: dict) -> bool:
            message = {
                "id": f"err_{uuid.uuid4().hex[:16]}",
                "role": "error",
                "text": text,
                "ts": _now(),
            }
            if model_error:
                message.update({key: value for key, value in model_error.items()
                                if key != "error"})
            session["messages"].append(message)
            # ``turn.failed`` can arrive while Codex is still retrying or
            # unwinding.  Keep the session marked running until the process
            # actually exits so the UI keeps offering a way to stop it.
            if mark_status:
                session["status"] = "error"
            return True

        self._mutate(session_id, token, add)

    def _finish(self, session_id: str, token: int, returncode: int,
                completed: bool, stderr_tail: str, selection: dict) -> None:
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
                if _is_active_writer_error(detail):
                    text = "上一轮 Codex 进程仍在写入该对话；已阻止并发执行，请稍等几秒再发一次。"
                    extra = None
                else:
                    model_error = self.model_registry.failure_payload(detail, selection)
                    if model_error:
                        text = model_error["error"]
                        extra = model_error
                    else:
                        text = f"Codex 退出码 {returncode}"
                        if detail:
                            text += f"：{detail[-2000:]}"
                        extra = None
                if not _is_noisy_error(text):
                    message = {
                        "id": f"err_{uuid.uuid4().hex[:16]}",
                        "role": "error",
                        "text": text,
                        "ts": _now(),
                    }
                    if extra:
                        message.update({key: value for key, value in extra.items()
                                        if key != "error"})
                    session["messages"].append(message)
                session["status"] = "error"
                changed = True
            elif session.get("status") != "idle":
                session["status"] = "idle"
                changed = True
            if changed:
                self._save_locked(session)

    def _run_turn(self, session_id: str, token: int, prompt: str,
                  studio_url: str, thread_id: str | None,
                  selection: dict, history_prefix: str = "") -> None:
        proc = None
        try:
            codex, error = self._resolve_codex()
            if not codex:
                self._append_error(session_id, token, error or "Codex CLI 不可用")
                return
            workspace = self._workspace(session_id)
            current_thread = thread_id
            current_prompt = prompt
            active_writer_retried = False
            while True:
                stderr_tail: list[str] = []
                completed = False
                command = self._command(
                    codex, workspace, current_thread, studio_url,
                    current_prompt, selection,
                )
                proc = subprocess.Popen(
                    command, cwd=str(workspace), stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace", bufsize=1,
                    start_new_session=True, env=self._selection_env(selection),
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
                        session_id, token, event, selection
                    ):
                        completed = True
                # ``cancel`` may have raced with process registration, or a
                # token may have been invalidated by shutdown.  Never leave a
                # live Codex process behind just because stdout closed.
                if not self._current(session_id, token):
                    self._terminate(proc)
                    return
                returncode = proc.wait()
                stderr_thread.join(timeout=1.0)
                with self._lock:
                    if self._procs.get(session_id) is proc:
                        self._procs.pop(session_id, None)
                if (returncode != 0 and not completed and current_thread
                        and not active_writer_retried
                        and _is_active_writer_error("".join(stderr_tail))):
                    active_writer_retried = True
                    if self._wait_thread_writer_unlock(current_thread):
                        continue
                if (returncode != 0 and not completed and current_thread
                        and _is_provider_change_error("".join(stderr_tail))):
                    def reset_thread(session: dict) -> bool:
                        session["thread_id"] = None
                        session["thread_provider"] = None
                        session["messages"].append({
                            "id": f"notice_{uuid.uuid4().hex[:16]}",
                            "role": "notice",
                            "text": ("当前 Codex thread 不能切换 Provider；"
                                     "已携带最近对话上下文开启新 thread。"),
                            "ts": _now(),
                        })
                        return True
                    self._mutate(session_id, token, reset_thread)
                    current_thread = None
                    current_prompt = ((history_prefix + "\n\n") if history_prefix else "") + prompt
                    continue
                break
            self._finish(
                session_id, token, returncode, completed,
                "".join(stderr_tail), selection,
            )
        except Exception as exc:
            self._append_error(session_id, token, f"Agent 启动或执行失败：{exc}")
        finally:
            if proc is not None:
                if proc.poll() is None:
                    self._terminate(proc)
                with self._lock:
                    if self._procs.get(session_id) is proc:
                        self._procs.pop(session_id, None)
            with self._lock:
                if self._threads.get(session_id) is threading.current_thread():
                    self._threads.pop(session_id, None)

    def _handle_event(self, session_id: str, token: int, event: dict,
                      selection: dict | None = None) -> bool:
        kind = str(event.get("type") or event.get("event") or "")
        if kind == "thread.started":
            thread_id = (event.get("thread_id") or event.get("threadId")
                         or (event.get("thread") or {}).get("id"))
            if thread_id:
                def set_thread(session: dict) -> bool:
                    provider_id = (selection or {}).get("provider_id") or ""
                    if (session.get("thread_id") == thread_id
                            and session.get("thread_provider") == provider_id):
                        return False
                    session["thread_id"] = str(thread_id)
                    session["thread_provider"] = provider_id or None
                    return True
                self._mutate(session_id, token, set_thread)
            return False

        if kind == "turn.completed":
            # Keep the session running until the Codex process actually
            # exits.  Marking idle here lets a second turn start while the
            # old process still owns the thread writer lock, which surfaces
            # as ``thread ... already has an active writer`` on resume.
            return True

        if kind in ("turn.failed", "error"):
            detail = (event.get("message") or event.get("error")
                      or (event.get("item") or {}).get("message") or kind)
            text = _text_of(detail)
            if _is_provider_change_error(text):
                return False
            self._append_error(session_id, token, text, mark_status=False)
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

        def signal_group(sig: int) -> None:
            try:
                os.killpg(os.getpgid(proc.pid), sig)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.send_signal(sig)
                except OSError:
                    pass

        # Give Codex a chance to persist an interrupted turn before forcing
        # the process group down.  This keeps a cancelled thread resumable.
        signal_group(signal.SIGINT)
        try:
            proc.wait(timeout=2.0)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            signal_group(signal.SIGTERM)
        except Exception:
            pass
        try:
            proc.wait(timeout=1.0)
            return
        except subprocess.TimeoutExpired:
            pass
        signal_group(signal.SIGKILL)
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass

    def cancel(self, session_id: str) -> dict:
        session_id = _session_id(session_id)
        with self._lock:
            session = self._read_locked(session_id)
            self._tokens[session_id] = self._tokens.get(session_id, 0) + 1
            proc = self._procs.pop(session_id, None)
            thread = self._threads.get(session_id)
            was_running = bool(
                session.get("status") == "running" or proc is not None or thread is not None
            )
            if was_running:
                session["messages"].append({
                    "id": f"cancel_{uuid.uuid4().hex[:16]}",
                    "role": "notice",
                    "text": "任务已取消。",
                    "ts": _now(),
                })
                session["status"] = "idle"
                self._save_locked(session)
            snapshot = copy.deepcopy(session)
        if proc is not None:
            self._terminate(proc)
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3.0)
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
