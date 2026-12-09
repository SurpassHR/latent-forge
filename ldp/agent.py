"""Studio chat sessions backed by the Pi Agent sidecar.

The FastAPI process owns the browser-facing transcript. One long-lived Node
sidecar per Studio session owns the model conversation, MCP tools, and the
workspace-scoped shell. The sidecar speaks JSONL over stdin/stdout; its stderr
is diagnostic only.
"""

from __future__ import annotations

import copy
import json
import os
import re
import queue
import tempfile
import threading
import time
import uuid

from pathlib import Path
from typing import Callable

from .agent_prompt import SYSTEM_PROMPT, user_prompt
from . import pi_config
from .pi_runtime import (
    PiRuntimeError,
    PiRuntimeProcess,
    default_runtime_entry,
    probe_models,
    probe_runtime,
    redact,
    resolve_node,
)


PROBE_TTL = 30.0
IDLE_SECONDS = 30 * 60


class AgentSessionBusyError(RuntimeError):
    """A conversation cannot be deleted while a turn is active."""


def _now() -> float:
    """Seconds since epoch, matching the browser's ``Date.now()/1000``."""
    return round(time.time(), 3)


def _session_id(session_id: str) -> str:
    if not isinstance(session_id, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", session_id
    ):
        raise KeyError(f"未知会话 {session_id!r}")
    return session_id


def _jsonable(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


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
    text = str(value or "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 1000:
        text = text[:999] + "…"
    return text


def _is_context_error(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in (
        "context window", "context length", "too many tokens",
        "maximum context", "prompt is too long", "token limit",
    ))


def _tool_parts(name: str) -> tuple[str, str]:
    text = str(name or "")
    match = re.match(r"^mcp__(.+?)__(.+)$", text)
    if not match:
        return "", text
    server = match.group(1)
    if server in {"latent_forge", "latent-forge"}:
        server = "latent-forge"
    return server, match.group(2)


class AgentManager:
    """Persist Studio transcripts and manage one Pi Agent sidecar per session."""

    def __init__(
        self,
        root: Path,
        data_dir: Callable[[], Path],
        *,
        runtime_entry: Path | str | None = None,
        node: str | None = None,
        probe: Callable[..., dict] | None = None,
        models_probe: Callable[..., dict] | None = None,
        config_dir: Path | str | Callable[[], Path] | None = None,
        idle_seconds: float = IDLE_SECONDS,
    ):
        self.root = Path(root).resolve()
        self._data_dir = data_dir
        self._runtime_entry = Path(runtime_entry).resolve() if runtime_entry else default_runtime_entry(self.root)
        self._node = node or resolve_node()
        self._probe = probe or probe_runtime
        self._models_probe = models_probe or probe_models
        self._config_dir_source = config_dir
        self._idle_seconds = max(60.0, float(idle_seconds))
        self._lock = threading.RLock()
        self._probe_lock = threading.Lock()
        self._models_lock = threading.Lock()
        self._sessions: dict[str, dict] = {}
        self._subscribers: dict[str, set[queue.Queue]] = {}
        self._runtimes: dict[str, PiRuntimeProcess] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._tokens: dict[str, int] = {}
        self._runs: dict[str, str] = {}
        self._turn_seq: dict[str, int] = {}
        self._run_failed: set[str] = set()
        self._delta_broadcast_at: dict[str, float] = {}
        self._probe_cache: tuple[float, dict] | None = None
        self._models_cache: tuple[float, dict] | None = None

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

    def _runtime_state_path(self, session_id: str) -> Path:
        return self._root() / "agent" / "pi_sessions" / f"{_session_id(session_id)}.json"

    def _model_selection_path(self) -> Path:
        return self._root() / "agent_model.json"

    def _agent_config_dir(self) -> Path:
        if callable(self._config_dir_source):
            return Path(self._config_dir_source()).expanduser().resolve()
        if self._config_dir_source:
            return Path(self._config_dir_source).expanduser().resolve()
        return self._root() / "agent" / "runtime"

    def agent_auth_config(self) -> dict:
        return pi_config.public_config(self._root())

    def save_agent_auth(self, provider_id: str, method: str,
                        api_key: str = "", base_url: str | None = None) -> dict:
        if method in {"api_key", "custom"}:
            if base_url is not None:
                result = pi_config.save_custom_provider(
                    self._root(), provider_id, base_url, api_key)
            elif method == "custom":
                raise ValueError("Custom Provider 必须填写 Base URL")
            else:
                result = pi_config.save_api_key(self._root(), provider_id, api_key)
        elif method == "oauth":
            result = pi_config.import_global_credential(
                self._root(), provider_id, method="oauth")
        else:
            raise ValueError("认证方式只能是 api_key、custom 或 oauth")
        self._invalidate_agent_caches()
        return result

    def clear_agent_auth(self, provider_id: str) -> dict:
        result = pi_config.clear_credential(self._root(), provider_id)
        self._invalidate_agent_caches()
        return result

    def _invalidate_agent_caches(self) -> None:
        with self._probe_lock:
            self._probe_cache = None
        with self._models_lock:
            self._models_cache = None

    def _read_model_selection(self) -> dict | None:
        try:
            data = json.loads(self._model_selection_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        provider = str(data.get("provider_id") or "").strip()
        model_id = str(data.get("model_id") or "").strip()
        if not provider or not model_id:
            return None
        return {
            "provider_id": provider,
            "model_id": model_id,
            "model_name": str(data.get("model_name") or model_id),
            "selection_source": "studio",
        }

    def _write_model_selection(self, selection: dict | None) -> None:
        path = self._model_selection_path()
        if selection is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": 1,
            "provider_id": selection["provider_id"],
            "model_id": selection["model_id"],
            "model_name": selection.get("model_name") or selection["model_id"],
            "updated_at": _now(),
        }
        tmp_name = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=path.parent,
                prefix=f".{path.stem}.", suffix=".tmp", delete=False,
            ) as handle:
                tmp_name = handle.name
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        finally:
            if tmp_name:
                try:
                    Path(tmp_name).unlink(missing_ok=True)
                except OSError:
                    pass

    def _context_available(self, session_id: str, session: dict) -> bool:
        """Whether the Pi sidecar can continue this conversation's context.

        A session gets a snapshot before its first model call, so a user message
        without assistant output is still a live first turn. Once a turn has
        produced output, a missing snapshot means only the Studio transcript is
        left and the page must not pretend the model remembers it.
        """
        messages = session.get("messages") or []
        if session.get("context_lost"):
            return False
        if not any(message.get("role") == "user" for message in messages):
            return True
        if self._runtime_state_path(session_id).is_file():
            return True
        return not any(
            message.get("role") in {"assistant", "tool", "command"}
            for message in messages
        )

    def _path(self, session_id: str) -> Path:
        return self._sessions_dir() / f"{_session_id(session_id)}.json"

    # --------------------------------------------------------------- status
    def _probe_status(self, *, refresh: bool = False) -> dict:
        now = time.monotonic()
        with self._probe_lock:
            if not refresh and self._probe_cache and now - self._probe_cache[0] < PROBE_TTL:
                return copy.deepcopy(self._probe_cache[1])
            try:
                payload = self._probe(
                    self.root,
                    runtime_entry=self._runtime_entry,
                    node=self._node,
                    agent_dir=self._agent_config_dir(),
                )
            except Exception as exc:  # noqa: BLE001 - surfaced in the UI
                payload = {
                    "ok": False,
                    "error": f"Pi Agent 状态探测失败：{redact(exc)}",
                    "shell": {"available": False, "reason": "状态探测失败"},
                    "warnings": [],
                }
            if not isinstance(payload, dict):
                payload = {"ok": False, "error": "Pi Agent 状态响应无效"}
            self._probe_cache = (now, payload)
            return copy.deepcopy(payload)

    def _models_payload(self, *, refresh: bool = False) -> dict:
        now = time.monotonic()
        with self._models_lock:
            if not refresh and self._models_cache and now - self._models_cache[0] < PROBE_TTL:
                return copy.deepcopy(self._models_cache[1])
            try:
                payload = self._models_probe(
                    self.root,
                    runtime_entry=self._runtime_entry,
                    node=self._node,
                    agent_dir=self._agent_config_dir(),
                )
            except Exception as exc:  # noqa: BLE001 - surfaced in the UI
                payload = {
                    "ok": False,
                    "error": f"Pi Agent 模型列表探测失败：{redact(exc)}",
                    "models": [],
                    "warnings": [],
                }
            if not isinstance(payload, dict):
                payload = {"ok": False, "error": "Pi Agent 模型列表响应无效", "models": [], "warnings": []}
            payload.setdefault("models", [])
            payload.setdefault("warnings", [])
            self._models_cache = (now, payload)
            return copy.deepcopy(payload)

    @staticmethod
    def _status_payload(probe: dict, running: int, selected: dict | None = None) -> dict:
        pi_model = probe.get("model") if isinstance(probe.get("model"), dict) else None
        model = selected or pi_model
        shell = probe.get("shell") if isinstance(probe.get("shell"), dict) else {}
        runtime_ready = bool(probe.get("runtime_path") and probe.get("node_version"))
        available = bool(model and (probe.get("ok") or (selected and runtime_ready)))
        return {
            "available": available,
            "error": str(probe.get("error") or ""),
            "running": running,
            "runtime": "pi-agent",
            "runtime_path": str(probe.get("runtime_path") or ""),
            "runtime_version": str(probe.get("runtime_version") or ""),
            "node_version": str(probe.get("node_version") or ""),
            "agent_dir": str(probe.get("agent_dir") or ""),
            "model": model,
            "model_name": str((model or {}).get("model_name") or ""),
            "model_source": "studio" if selected else "pi-default",
            "pi_default_model": pi_model,
            "shell_available": bool(shell.get("available")),
            "warnings": [redact(item) for item in (
                probe.get("warnings") if isinstance(probe.get("warnings"), list) else []
            )],
        }

    def status(self) -> dict:
        self._reap_idle()
        probe = self._probe_status()
        with self._lock:
            self._load_all_locked()
            running = sum(
                1 for session in self._sessions.values()
                if session.get("status") == "running"
            )
        selected = self._read_model_selection()
        payload = self._status_payload(probe, running, selected)
        payload["agent_dir"] = str(self._agent_config_dir())
        payload["global_config_used"] = False
        return payload

    def model_catalog(self, *, refresh: bool = False) -> dict:
        probe = self._probe_status(refresh=refresh)
        listing = self._models_payload(refresh=refresh)
        selected = self._read_model_selection()
        models = listing.get("models") if isinstance(listing.get("models"), list) else []
        pi_default = probe.get("model") if isinstance(probe.get("model"), dict) else None
        valid: bool | None = None
        if selected:
            valid = any(
                model.get("provider_id") == selected["provider_id"]
                and model.get("model_id") == selected["model_id"]
                for model in models
            ) if listing.get("ok") else None
        effective = (selected if valid is not False else pi_default) if selected else pi_default
        warnings = []
        for item in (pi_config.custom_warnings(self._root())
                     + list(listing.get("warnings") or [])
                     + list(probe.get("warnings") or [])):
            clean = redact(item).strip()
            if clean and clean not in warnings:
                warnings.append(clean)
        return {
            "ok": bool(listing.get("ok")),
            "error": str(listing.get("error") or ""),
            "agent_dir": str(self._agent_config_dir()),
            "selected": selected,
            "selection_valid": valid,
            "effective": effective,
            "pi_default": pi_default,
            "models": models,
            "warnings": warnings,
        }

    def save_model_selection(self, provider_id: str, model_id: str) -> dict:
        catalog = self.model_catalog()
        if not catalog.get("ok"):
            raise ValueError(catalog.get("error") or "无法读取 Pi 可用模型")
        match = next((
            model for model in catalog.get("models", [])
            if model.get("provider_id") == provider_id and model.get("model_id") == model_id
        ), None)
        if match is None:
            raise ValueError(f"模型 {provider_id}/{model_id} 不在 Pi 可用列表中")
        self._write_model_selection({
            "provider_id": provider_id,
            "model_id": model_id,
            "model_name": match.get("model_name") or model_id,
        })
        return self.model_catalog()

    def clear_model_selection(self) -> dict:
        self._write_model_selection(None)
        return self.model_catalog()

    # ------------------------------------------------------------- sessions
    def _new_session(self, session_id: str, context, title: str,
                     model: dict | None) -> dict:
        stamp = _now()
        return {
            "schema": 2,
            "id": session_id,
            "title": title,
            "created": stamp,
            "updated": stamp,
            "status": "idle",
            "context": context,
            "messages": [],
            "runtime_model": copy.deepcopy(model) if model else None,
            "context_lost": False,
            "context_available": True,
        }

    def create_session(self, context: dict | None = None, title: str = "") -> dict:
        if context is not None and not isinstance(context, dict):
            raise ValueError("context 必须是 JSON 对象")
        clean_context = _jsonable(context) if context is not None else None
        clean_title = " ".join(str(title or "").split()).strip()[:120]
        if not clean_title:
            project = clean_context.get("project") if clean_context else None
            clean_title = f"{project} · 任务助手" if project else "新任务"
        probe = self._probe_status()
        selected = self._read_model_selection()
        model = selected or (probe.get("model") if isinstance(probe.get("model"), dict) else None)
        with self._lock:
            session_id = uuid.uuid4().hex
            session = self._new_session(session_id, clean_context, clean_title, model)
            self._sessions[session_id] = session
            self._write_locked(session)
            self._broadcast_locked(session)
            return copy.deepcopy(session)

    def _read_locked(self, session_id: str) -> dict:
        session_id = _session_id(session_id)
        cached = self._sessions.get(session_id)
        if cached is not None:
            cached["context_available"] = self._context_available(session_id, cached)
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
        session.setdefault("schema", 1)
        session.setdefault("id", session_id)
        session.setdefault("title", "新任务")
        session.setdefault("created", _now())
        session.setdefault("updated", session["created"])
        session.setdefault("status", "idle")
        session.setdefault("context", None)
        session.setdefault("runtime_model", None)
        session["context_available"] = self._context_available(session_id, session)
        for old in ("thread_id", "thread_provider", "model_selection"):
            session.pop(old, None)
        if session.get("status") == "running":
            session["status"] = "error"
            session["messages"].append({
                "id": f"err_{uuid.uuid4().hex[:16]}",
                "role": "error",
                "text": "服务重启，上一轮 Agent 任务已中断。",
                "ts": _now(),
            })
            self._sessions[session_id] = session
            self._write_locked(session)
            return session
        session["schema"] = 2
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
                session_id = str(session.get("id") or "")
                session["context_available"] = self._context_available(session_id, session)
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
                    "context_available": bool(session.get("context_available", True)),
                    "preview": (assistant.get("text", "")[:120]
                                if assistant else "尚无消息"),
                })
            return summaries

    def get_session(self, session_id: str) -> dict:
        with self._lock:
            session = self._read_locked(session_id)
            session["context_available"] = self._context_available(session_id, session)
            return copy.deepcopy(session)

    def rename_session(self, session_id: str, title: str) -> dict:
        clean = " ".join(str(title or "").split()).strip()
        if not clean:
            raise ValueError("对话标题不能为空")
        clean = clean[:120]
        with self._lock:
            session = self._read_locked(session_id)
            session["title"] = clean
            self._save_locked(session)
            return copy.deepcopy(session)

    def delete_session(self, session_id: str) -> dict:
        session_id = _session_id(session_id)
        with self._lock:
            session = self._read_locked(session_id)
            if self._busy(session_id, session):
                raise AgentSessionBusyError("对话正在执行任务，停止后才能删除")
            runtime = self._runtimes.pop(session_id, None)
            self._tokens.pop(session_id, None)
            self._runs.pop(session_id, None)
            self._turn_seq.pop(session_id, None)
            self._run_failed.discard(session_id)
            self._threads.pop(session_id, None)
            self._delta_broadcast_at.pop(session_id, None)
            self._subscribers.pop(session_id, None)
            self._sessions.pop(session_id, None)
            self._path(session_id).unlink(missing_ok=True)
        if runtime is not None:
            try:
                runtime.shutdown(timeout=1.0)
            except Exception:
                runtime.terminate()
        # The sidecar persists one last snapshot while shutting down; remove it
        # only after the process has actually stopped.
        self._runtime_state_path(session_id).unlink(missing_ok=True)
        return {"ok": True, "id": session_id}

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

    # ---------------------------------------------------------------- sending
    def send_message(self, session_id: str, text: str,
                     context: dict | None = None,
                     studio_url: str = "http://127.0.0.1:8000") -> dict:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("消息不能为空")
        if context is not None and not isinstance(context, dict):
            raise ValueError("context 必须是 JSON 对象")
        probe = self._probe_status()
        selected = self._read_model_selection()
        status = self._status_payload(probe, 0, selected)
        if not status["available"]:
            raise ValueError(status["error"] or "Pi Agent 运行时不可用")
        clean_context = _jsonable(context) if context is not None else None
        with self._lock:
            session = self._read_locked(session_id)
            if self._busy(session_id, session):
                raise ValueError("Agent 正在执行上一条任务")
            if not self._context_available(session_id, session):
                raise ValueError("这条对话没有 Pi 运行时快照，只能查看历史；请新建对话")
            if clean_context is not None:
                session["context"] = clean_context
            has_user = any(message.get("role") == "user"
                           for message in session.get("messages", []))
            session["messages"].append({
                "id": f"u_{uuid.uuid4().hex[:16]}",
                "role": "user",
                "text": text,
                "ts": _now(),
            })
            session["status"] = "running"
            if not has_user and str(session.get("title") or "") in {"新任务", "新对话"}:
                line = next((part.strip() for part in text.splitlines() if part.strip()), "新对话")
                session["title"] = line[:48]
            if not session.get("runtime_model"):
                session["runtime_model"] = copy.deepcopy(status.get("model"))
            token = self._tokens.get(session_id, 0) + 1
            self._tokens[session_id] = token
            run_id = f"r{token}_{uuid.uuid4().hex[:10]}"
            self._runs[session_id] = run_id
            self._turn_seq[session_id] = 0
            self._run_failed.discard(session_id)
            self._save_locked(session)
            snapshot = copy.deepcopy(session)
            prompt = user_prompt(text, session.get("context"))
        worker = threading.Thread(
            target=self._start_turn,
            args=(session_id, token, run_id, prompt, studio_url),
            name=f"lds-pi-{session_id}",
            daemon=True,
        )
        with self._lock:
            self._threads[session_id] = worker
        worker.start()
        return snapshot

    def _busy(self, session_id: str, session: dict) -> bool:
        return bool(
            session.get("status") == "running"
            or session_id in self._threads
            or self._runs.get(session_id)
        )

    def _current(self, session_id: str, token: int) -> bool:
        return self._tokens.get(session_id) == token

    def _start_turn(self, session_id: str, token: int, run_id: str,
                    prompt: str, studio_url: str) -> None:
        try:
            if not self._current(session_id, token):
                return
            runtime = self._runtime_for(session_id, studio_url)
            if not self._current(session_id, token):
                return
            runtime.prompt(run_id, prompt)
        except Exception as exc:  # noqa: BLE001 - shown as an error card
            self._fail_turn(
                session_id, token,
                f"Pi Agent 启动或执行失败：{redact(exc)}",
            )
        finally:
            with self._lock:
                if self._threads.get(session_id) is threading.current_thread():
                    self._threads.pop(session_id, None)

    def _runtime_for(self, session_id: str, studio_url: str) -> PiRuntimeProcess:
        with self._lock:
            runtime = self._runtimes.get(session_id)
            if runtime is not None and runtime.alive():
                return runtime
            if runtime is not None:
                self._runtimes.pop(session_id, None)
            session = self._read_locked(session_id)
            model = copy.deepcopy(session.get("runtime_model")) or None
        if not self._node:
            raise PiRuntimeError("找不到 node；请安装 Node.js 22.19+ 并重跑 ./start.sh setup")
        runtime = PiRuntimeProcess(
            session_id=session_id,
            workspace=self._workspace(session_id),
            project_root=self.root,
            agent_dir=self._agent_config_dir(),
            runtime_entry=self._runtime_entry,
            node=self._node,
            system_prompt=SYSTEM_PROMPT,
            studio_url=studio_url,
            data_dir=self._root(),
            state_file=self._runtime_state_path(session_id),
            model=model,
            on_event=lambda event, sid=session_id: self._on_event(sid, event),
            on_exit=lambda reason, sid=session_id: self._on_runtime_exit(sid, reason),
        )
        runtime.start()
        with self._lock:
            self._runtimes[session_id] = runtime
        return runtime

    # --------------------------------------------------------------- events
    def _on_event(self, session_id: str, event: dict) -> None:
        kind = str(event.get("type") or "")
        if kind == "ready":
            self._on_ready(session_id, event)
            return
        if kind in {"hello", "accepted", "abort_ack", "pong", "bye"}:
            return
        run_id = str(event.get("run_id") or "")
        with self._lock:
            if run_id and self._runs.get(session_id) != run_id:
                return
            try:
                session = self._read_locked(session_id)
            except KeyError:
                return
            changed = False
            if kind == "assistant_delta":
                changed = self._assistant_delta(session, run_id, str(event.get("text") or ""))
            elif kind == "thinking_delta":
                changed = self._thinking_delta(session, run_id, str(event.get("text") or ""))
            elif kind == "assistant_message":
                changed = self._assistant_message(session, run_id, event)
            elif kind == "tool_start":
                changed = self._tool_start(session, run_id, event)
            elif kind == "tool_update":
                changed = self._tool_update(session, run_id, event)
            elif kind == "tool_end":
                changed = self._tool_end(session, run_id, event)
            elif kind == "error":
                changed = self._runtime_error(session, session_id, event)
            elif kind == "settled":
                changed = self._settled(session, session_id, run_id, event)
            if kind in {"assistant_delta", "thinking_delta"} and changed:
                # Token deltas are display-only; persist the authoritative
                # message in message_end instead of rewriting the session for
                # every chunk. Throttle broadcasts so a fast stream cannot flood
                # the WebSocket with full transcript snapshots.
                now = time.monotonic()
                if now - self._delta_broadcast_at.get(session_id, 0.0) >= 0.08:
                    self._delta_broadcast_at[session_id] = now
                    session["updated"] = _now()
                    self._broadcast_locked(session)
                return
            if changed:
                self._save_locked(session)

    def _on_ready(self, session_id: str, event: dict) -> None:
        with self._lock:
            try:
                session = self._read_locked(session_id)
            except KeyError:
                return
            model = event.get("model") if isinstance(event.get("model"), dict) else None
            if model:
                session["runtime_model"] = copy.deepcopy(model)
            mcp = event.get("mcp") if isinstance(event.get("mcp"), dict) else None
            if mcp:
                session["mcp"] = copy.deepcopy(mcp)
                if not mcp.get("connected"):
                    mcp_error = redact(str(mcp.get("error") or "MCP 连接失败")).strip()
                    notice = f"MCP 未连接：{mcp_error}；当前只能使用 bash。"
                    if not any(
                        message.get("role") == "notice" and message.get("text") == notice
                        for message in session["messages"]
                    ):
                        session["messages"].append({
                            "id": f"notice_{uuid.uuid4().hex[:16]}",
                            "role": "notice",
                            "text": notice,
                            "ts": _now(),
                        })
            has_history = any(
                message.get("role") in {"assistant", "thinking", "tool", "command"}
                for message in session.get("messages", [])
            )
            try:
                restored_count = int(event.get("state_message_count") or 0)
            except (TypeError, ValueError):
                restored_count = 0
            if has_history and restored_count <= 0:
                session["context_lost"] = True
            elif restored_count > 0:
                session["context_lost"] = False
            session["context_available"] = self._context_available(session_id, session)
            model_warning = redact(str(event.get("model_warning") or "")).strip()
            if model_warning and not any(
                message.get("role") == "notice" and message.get("text") == model_warning
                for message in session["messages"]
            ):
                session["messages"].append({
                    "id": f"notice_{uuid.uuid4().hex[:16]}",
                    "role": "notice",
                    "text": model_warning,
                    "ts": _now(),
                })
            state_error = redact(str(event.get("state_error") or "")).strip()
            if state_error and not any(
                message.get("role") == "notice" and message.get("text") == state_error
                for message in session["messages"]
            ):
                session["messages"].append({
                    "id": f"notice_{uuid.uuid4().hex[:16]}",
                    "role": "notice",
                    "text": state_error,
                    "ts": _now(),
                })
            if not event.get("available"):
                session["messages"].append({
                    "id": f"err_{uuid.uuid4().hex[:16]}",
                    "role": "error",
                    "text": str(event.get("error") or "Pi Agent 运行时不可用"),
                    "ts": _now(),
                })
                session["status"] = "error"
            self._save_locked(session)

    def _segment(self, session_id: str) -> int:
        return self._turn_seq.get(session_id, 0)

    @staticmethod
    def _assistant_message_id(run_id: str, seq: int) -> str:
        return f"a_{run_id}_{seq}"

    @staticmethod
    def _thinking_message_id(run_id: str, seq: int) -> str:
        return f"th_{run_id}_{seq}"

    def _assistant_delta(self, session: dict, run_id: str, delta: str) -> bool:
        if not delta:
            return False
        message_id = self._assistant_message_id(run_id, self._segment(session["id"]))
        for message in session["messages"]:
            if message.get("id") == message_id:
                message["text"] = str(message.get("text") or "") + delta
                message["ts"] = _now()
                return True
        session["messages"].append({
            "id": message_id,
            "role": "assistant",
            "text": delta,
            "ts": _now(),
        })
        return True

    def _thinking_delta(self, session: dict, run_id: str, delta: str) -> bool:
        if not delta:
            return False
        message_id = self._thinking_message_id(run_id, self._segment(session["id"]))
        for message in session["messages"]:
            if message.get("id") == message_id:
                message["text"] = str(message.get("text") or "") + delta
                message["status"] = "in_progress"
                message["ts"] = _now()
                return True
        session["messages"].append({
            "id": message_id,
            "role": "thinking",
            "text": delta,
            "status": "in_progress",
            "ts": _now(),
        })
        return True

    def _thinking_message(self, session: dict, run_id: str, text: str,
                          status: str = "completed") -> bool:
        message_id = self._thinking_message_id(run_id, self._segment(session["id"]))
        for message in session["messages"]:
            if message.get("id") != message_id:
                continue
            changed = False
            if text and message.get("text") != text:
                message["text"] = text
                changed = True
            if message.get("status") != status:
                message["status"] = status
                changed = True
            if changed:
                message["ts"] = _now()
            return changed
        if not text:
            return False
        session["messages"].append({
            "id": message_id,
            "role": "thinking",
            "text": text,
            "status": status,
            "ts": _now(),
        })
        return True

    def _finish_thinking(self, session: dict, run_id: str, status: str) -> bool:
        prefix = f"th_{run_id}"
        changed = False
        for message in session["messages"]:
            message_id = str(message.get("id") or "")
            if (message_id == prefix or message_id.startswith(f"{prefix}_")) \
                    and message.get("status") == "in_progress":
                message["status"] = status
                message["ts"] = _now()
                changed = True
        return changed

    def _assistant_message(self, session: dict, run_id: str, event: dict) -> bool:
        text = str(event.get("text") or "")
        session_id = session["id"]
        seq = self._segment(session_id)
        message_id = self._assistant_message_id(run_id, seq)
        changed = False
        for message in session["messages"]:
            if message.get("id") == message_id:
                if message.get("text") != text:
                    message["text"] = text
                    message["ts"] = _now()
                    changed = True
                break
        else:
            if text:
                session["messages"].append({
                    "id": message_id,
                    "role": "assistant",
                    "text": text,
                    "ts": _now(),
                })
                changed = True
        error_text = str(event.get("error") or "").strip()
        thinking_changed = self._thinking_message(
            session, run_id, str(event.get("thinking") or "").strip(),
            status="failed" if error_text else "completed",
        )
        changed = changed or thinking_changed
        self._turn_seq[session_id] = seq + 1
        if error_text:
            self._run_failed.add(session["id"])
            if _is_context_error(error_text):
                error_text = "上下文已满，请点 + 开始新对话。"
            session["messages"].append({
                "id": f"err_{uuid.uuid4().hex[:16]}",
                "role": "error",
                "text": redact(error_text),
                "ts": _now(),
            })
            changed = True
        return changed

    def _tool_start(self, session: dict, run_id: str, event: dict) -> bool:
        call_id = str(event.get("call_id") or uuid.uuid4().hex[:12])
        name = str(event.get("tool") or "tool")
        args = _arguments(event.get("arguments"))
        message_id = f"t_{run_id}_{call_id}"
        if name == "bash":
            message = {
                "id": f"cmd_{run_id}_{call_id}",
                "role": "command",
                "item_id": call_id,
                "message_key": message_id,
                "command": _compact_command(args.get("command")),
                "status": "in_progress",
                "ts": _now(),
            }
        else:
            server, tool = _tool_parts(name)
            message = {
                "id": f"tool_{run_id}_{call_id}",
                "role": "tool",
                "item_id": call_id,
                "message_key": message_id,
                "server": server or "latent-forge",
                "tool": tool or name,
                "arguments": args,
                "status": "in_progress",
                "ts": _now(),
            }
        session["messages"].append(message)
        return True

    def _find_tool(self, session: dict, run_id: str, event: dict) -> dict | None:
        key = f"t_{run_id}_{event.get('call_id')}"
        return next((message for message in session["messages"]
                     if message.get("message_key") == key), None)

    def _tool_update(self, session: dict, run_id: str, event: dict) -> bool:
        message = self._find_tool(session, run_id, event)
        if message is None:
            return False
        preview = str(event.get("preview") or "")
        if preview:
            message["result_preview"] = preview
        message["ts"] = _now()
        return True

    def _tool_end(self, session: dict, run_id: str, event: dict) -> bool:
        message = self._find_tool(session, run_id, event)
        if message is None:
            return False
        message["status"] = "failed" if event.get("is_error") else "completed"
        message["ts"] = _now()
        preview = str(event.get("preview") or "")
        if preview:
            message["result_preview"] = preview
        details = event.get("details") if isinstance(event.get("details"), dict) else {}
        if message.get("role") == "command" and details.get("exit_code") is not None:
            message["exit_code"] = details.get("exit_code")
        if event.get("is_error"):
            message["error"] = preview or "工具执行失败"
        return True

    def _runtime_error(self, session: dict, session_id: str, event: dict) -> bool:
        text = str(event.get("message") or "Pi Agent 执行失败")
        if _is_context_error(text):
            text = "上下文已满，请点 + 开始新对话。"
        self._run_failed.add(session_id)
        session["messages"].append({
            "id": f"err_{uuid.uuid4().hex[:16]}",
            "role": "error",
            "text": redact(text),
            "ts": _now(),
        })
        run_id = str(event.get("run_id") or self._runs.get(session_id) or "")
        if run_id:
            self._finish_thinking(session, run_id, "failed")
        return True

    def _settled(self, session: dict, session_id: str, run_id: str, event: dict) -> bool:
        if self._runs.get(session_id) != run_id:
            return False
        self._runs.pop(session_id, None)
        self._turn_seq.pop(session_id, None)
        self._delta_broadcast_at.pop(session_id, None)
        failed = session_id in self._run_failed
        self._run_failed.discard(session_id)
        session["status"] = "error" if failed else "idle"
        self._finish_thinking(
            session, run_id, "failed" if failed or event.get("aborted") else "completed"
        )
        return True

    # ------------------------------------------------------------- failures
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

    def _fail_turn(self, session_id: str, token: int, text: str) -> None:
        """End a turn whose sidecar never accepted or completed the prompt."""
        clean = redact(text).strip() or "Pi Agent 执行失败"

        def add(session: dict) -> bool:
            session["messages"].append({
                "id": f"err_{uuid.uuid4().hex[:16]}",
                "role": "error",
                "text": clean,
                "ts": _now(),
            })
            session["status"] = "error"
            self._runs.pop(session_id, None)
            self._turn_seq.pop(session_id, None)
            self._run_failed.discard(session_id)
            self._delta_broadcast_at.pop(session_id, None)
            return True

        self._mutate(session_id, token, add)

    # ---------------------------------------------------------------- cancel
    def cancel(self, session_id: str) -> dict:
        session_id = _session_id(session_id)
        with self._lock:
            session = self._read_locked(session_id)
            run_id = str(self._runs.get(session_id) or "")
            self._tokens[session_id] = self._tokens.get(session_id, 0) + 1
            self._runs.pop(session_id, None)
            self._turn_seq.pop(session_id, None)
            self._delta_broadcast_at.pop(session_id, None)
            self._run_failed.discard(session_id)
            runtime = self._runtimes.get(session_id)
            was_running = bool(
                session.get("status") == "running"
                or session_id in self._threads
                or self._runs.get(session_id)
            )
            if was_running:
                if run_id:
                    self._finish_thinking(session, run_id, "failed")
                session["messages"].append({
                    "id": f"cancel_{uuid.uuid4().hex[:16]}",
                    "role": "notice",
                    "text": "任务已取消。",
                    "ts": _now(),
                })
                session["status"] = "idle"
                self._save_locked(session)
            snapshot = copy.deepcopy(session)
        if runtime is not None and was_running:
            threading.Thread(
                target=self._abort_runtime,
                args=(session_id, runtime),
                name=f"lds-pi-abort-{session_id}",
                daemon=True,
            ).start()
        return snapshot

    def _abort_runtime(self, session_id: str, runtime: PiRuntimeProcess) -> None:
        deadline = time.monotonic() + 4.0
        try:
            runtime.abort()
            while runtime.alive() and time.monotonic() < deadline:
                time.sleep(0.1)
            if runtime.alive():
                runtime.terminate()
        finally:
            if not runtime.alive():
                with self._lock:
                    if self._runtimes.get(session_id) is runtime:
                        self._runtimes.pop(session_id, None)

    def close_all(self) -> None:
        with self._lock:
            runtimes = list(self._runtimes.values())
            self._runtimes.clear()
            for session_id, run_id in list(self._runs.items()):
                self._tokens[session_id] = self._tokens.get(session_id, 0) + 1
                try:
                    session = self._read_locked(session_id)
                except KeyError:
                    session = None
                if session is not None and self._finish_thinking(session, run_id, "failed"):
                    self._save_locked(session)
            self._runs.clear()
            self._threads.clear()
            for session_id, session in self._sessions.items():
                if session.get("status") != "running":
                    continue
                session["messages"].append({
                    "id": f"err_{uuid.uuid4().hex[:16]}",
                    "role": "error",
                    "text": "服务关闭，任务已中断。",
                    "ts": _now(),
                })
                session["status"] = "error"
                self._save_locked(session)
        for runtime in runtimes:
            try:
                runtime.shutdown(timeout=1.0)
            except Exception:
                runtime.terminate()
        with self._lock:
            self._subscribers.clear()

    def _on_runtime_exit(self, session_id: str, reason: str) -> None:
        with self._lock:
            runtime = self._runtimes.get(session_id)
            if runtime is not None and runtime.alive():
                return
            self._runtimes.pop(session_id, None)
            try:
                session = self._read_locked(session_id)
            except KeyError:
                return
            if self._runs.get(session_id):
                self._runs.pop(session_id, None)
                self._turn_seq.pop(session_id, None)
                self._run_failed.discard(session_id)
                session["messages"].append({
                    "id": f"err_{uuid.uuid4().hex[:16]}",
                    "role": "error",
                    "text": "Pi Agent 运行时已退出；本轮上下文已结束，下次发送会启动新运行时。",
                    "ts": _now(),
                })
                session["status"] = "error"
                self._save_locked(session)
            elif reason == "eof":
                session["messages"].append({
                    "id": f"notice_{uuid.uuid4().hex[:16]}",
                    "role": "notice",
                    "text": "Pi Agent 运行时已退出；下次发送会重启运行时并恢复最近快照。",
                    "ts": _now(),
                })
                self._save_locked(session)

    def _reap_idle(self) -> None:
        now = time.monotonic()
        expired: list[tuple[str, PiRuntimeProcess]] = []
        with self._lock:
            for session_id, runtime in list(self._runtimes.items()):
                if self._runs.get(session_id):
                    continue
                if now - runtime.last_used < self._idle_seconds:
                    continue
                expired.append((session_id, runtime))
                self._runtimes.pop(session_id, None)
        for session_id, runtime in expired:
            threading.Thread(
                target=runtime.shutdown,
                name=f"lds-pi-idle-{session_id}",
                daemon=True,
            ).start()
