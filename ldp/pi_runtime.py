"""Process and protocol adapter for the local Pi Agent sidecar."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

from pathlib import Path
from typing import Any, Callable


class PiRuntimeError(RuntimeError):
    """A runtime probe/start failure that can be shown in the UI."""


def redact(value: Any) -> str:
    text = str(value or "")
    text = re.sub(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", r"\1[redacted]", text,
                  flags=re.I)
    text = re.sub(r"\bsk-[A-Za-z0-9_-]{8,}\b", "[redacted]", text)
    text = re.sub(r"((?:api[_-]?key|token|secret|password)\s*[=:]\s*)[^\s,;]+",
                  r"\1[redacted]", text, flags=re.I)
    return text


def resolve_node() -> str | None:
    wanted = (os.environ.get("LDS_NODE_CLI") or "").strip()
    if wanted:
        path = Path(wanted).expanduser()
        return str(path) if path.is_file() else None
    return shutil.which("node")


def default_runtime_entry(root: Path) -> Path:
    return Path(root) / "pi_runtime" / "src" / "main.mjs"


def _probe_json(root: Path, runtime_entry: Path | None, node: str | None,
                flag: str, label: str, timeout: float,
                agent_dir: Path | None = None) -> dict:
    entry = Path(runtime_entry or default_runtime_entry(root)).resolve()
    executable = node or resolve_node()
    if not executable:
        return {
            "ok": False,
            "error": "找不到 node；请安装 Node.js 22.19+ 并重跑 ./start.sh setup",
            "shell": {"available": False, "reason": "node 不可用"},
            "warnings": [],
        }
    if not entry.is_file():
        return {
            "ok": False,
            "error": f"找不到 Pi Agent 运行时：{entry}；请先运行 ./start.sh setup",
            "shell": {"available": False, "reason": "运行时未安装"},
            "warnings": [],
        }
    try:
        env = os.environ.copy()
        if agent_dir:
            env["PI_CODING_AGENT_DIR"] = str(Path(agent_dir).expanduser().resolve())
        completed = subprocess.run(
            [executable, str(entry), flag, "--json"]
            + (["--agent-dir", str(Path(agent_dir).expanduser().resolve())]
               if agent_dir else []),
            cwd=str(Path(root)),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "ok": False,
            "error": f"Pi Agent {label}失败：{redact(exc)}",
            "warnings": [],
        }
    payload: dict = {}
    for line in reversed((completed.stdout or "").splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            payload = parsed
            break
    if not payload:
        detail = redact((completed.stderr or completed.stdout or "").strip()[-2000:])
        return {
            "ok": False,
            "error": f"Pi Agent {label}没有返回 JSON（退出码 {completed.returncode}）"
                     + (f"：{detail}" if detail else ""),
            "warnings": [],
        }
    payload.setdefault("runtime", "pi-agent")
    payload.setdefault("warnings", [])
    if completed.returncode != 0:
        payload["ok"] = False
        payload.setdefault("error", f"Pi Agent {label}退出码 {completed.returncode}")
    return payload


def probe_runtime(root: Path, runtime_entry: Path | None = None,
                  node: str | None = None, timeout: float = 8.0,
                  agent_dir: Path | None = None) -> dict:
    payload = _probe_json(root, runtime_entry, node, "--status", "状态探测",
                          timeout, agent_dir=agent_dir)
    payload.setdefault("shell", {"available": False, "reason": "状态未知"})
    return payload


def probe_models(root: Path, runtime_entry: Path | None = None,
                 node: str | None = None, timeout: float = 8.0,
                 agent_dir: Path | None = None) -> dict:
    payload = _probe_json(root, runtime_entry, node, "--models", "模型列表探测",
                          timeout, agent_dir=agent_dir)
    payload.setdefault("models", [])
    return payload


class PiRuntimeProcess:
    """One long-lived Pi Agent sidecar process for a Studio chat session."""

    def __init__(
        self,
        *,
        session_id: str,
        workspace: Path,
        project_root: Path,
        agent_dir: Path,
        runtime_entry: Path,
        node: str,
        system_prompt: str,
        studio_url: str,
        data_dir: Path,
        state_file: Path | None = None,
        model: dict | None = None,
        allowed_tools: list[str] | None = None,
        workflow_node: dict | None = None,
        on_event: Callable[[dict], None],
        on_exit: Callable[[str], None],
        on_stderr: Callable[[str], None] | None = None,
    ):
        self.session_id = session_id
        self.workspace = Path(workspace)
        self.project_root = Path(project_root)
        self.agent_dir = Path(agent_dir).expanduser().resolve()
        self.runtime_entry = Path(runtime_entry)
        self.node = node
        self.system_prompt = system_prompt
        self.studio_url = studio_url
        self.data_dir = Path(data_dir)
        self.state_file = Path(state_file) if state_file else None
        self.model = model
        self.allowed_tools = list(allowed_tools) if allowed_tools is not None else None
        self.workflow_node = dict(workflow_node) if workflow_node else None
        self.on_event = on_event
        self.on_exit = on_exit
        self.on_stderr = on_stderr
        self.proc: subprocess.Popen | None = None
        self.last_used = time.monotonic()
        self._stdin_lock = threading.Lock()
        self._closing = False
        self._exit_notified = False
        self._exit_lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._stderr_reader: threading.Thread | None = None
        self.stderr_tail = ""

    def start(self) -> None:
        if not self.runtime_entry.is_file():
            raise PiRuntimeError(f"找不到 Pi Agent 运行时：{self.runtime_entry}")
        command = [
            self.node,
            str(self.runtime_entry),
            "--session-id", self.session_id,
            "--workspace", str(self.workspace),
            "--project-root", str(self.project_root),
            "--agent-dir", str(self.agent_dir),
        ]
        env = os.environ.copy()
        env["PI_CODING_AGENT_DIR"] = str(self.agent_dir)
        try:
            self.proc = subprocess.Popen(
                command,
                cwd=str(self.workspace),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=True,
                env=env,
            )
        except OSError as exc:
            raise PiRuntimeError(f"无法启动 Pi Agent：{redact(exc)}") from exc
        self._reader = threading.Thread(
            target=self._read_stdout, name=f"pi-stdout-{self.session_id}", daemon=True)
        self._stderr_reader = threading.Thread(
            target=self._read_stderr, name=f"pi-stderr-{self.session_id}", daemon=True)
        self._reader.start()
        self._stderr_reader.start()
        try:
            self.send({
                "type": "init",
                "system_prompt": self.system_prompt,
                "studio_url": self.studio_url,
                "data_dir": str(self.data_dir),
                "agent_dir": str(self.agent_dir),
                # Keep the venv launcher path; resolving the symlink points at
                # the base interpreter, which does not have the venv's MCP deps.
                "python": str(Path(sys.executable).absolute()),
                "state_file": str(self.state_file) if self.state_file else "",
                "model": self.model or None,
                "allowed_tools": self.allowed_tools,
                "workflow_node": self.workflow_node,
            })
        except Exception:
            self.terminate()
            raise

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def send(self, record: dict) -> None:
        proc = self.proc
        if proc is None or proc.poll() is not None or proc.stdin is None:
            raise PiRuntimeError("Pi Agent 运行时已经退出")
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
        with self._stdin_lock:
            proc.stdin.write(line + "\n")
            proc.stdin.flush()
        self.last_used = time.monotonic()

    def prompt(self, run_id: str, text: str) -> None:
        self.send({"id": run_id, "type": "prompt", "message": text})

    def abort(self) -> None:
        if not self.alive():
            return
        try:
            self.send({"type": "abort"})
        except PiRuntimeError:
            pass

    def shutdown(self, timeout: float = 2.0) -> None:
        proc = self.proc
        if proc is None:
            return
        self._closing = True
        if proc.poll() is None:
            try:
                self.send({"type": "shutdown"})
            except PiRuntimeError:
                pass
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=timeout)
                return
            except subprocess.TimeoutExpired:
                pass
            self.terminate()
        self._notify_exit("shutdown")

    def terminate(self) -> None:
        proc = self.proc
        if proc is None or proc.poll() is not None:
            self._notify_exit("terminated")
            return

        def signal_group(sig: int) -> None:
            try:
                os.killpg(os.getpgid(proc.pid), sig)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.send_signal(sig)
                except OSError:
                    pass

        signal_group(signal.SIGTERM)
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            signal_group(signal.SIGKILL)
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass
        self._notify_exit("terminated")

    def _read_stdout(self) -> None:
        proc = self.proc
        assert proc is not None and proc.stdout is not None
        try:
            for raw in proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                self.last_used = time.monotonic()
                try:
                    self.on_event(event)
                except Exception:
                    pass
        finally:
            reason = "eof" if not self._closing else "shutdown"
            self._notify_exit(reason)

    def _read_stderr(self) -> None:
        proc = self.proc
        assert proc is not None and proc.stderr is not None
        chunks: list[str] = []
        try:
            for line in proc.stderr:
                text = redact(line.strip())
                if not text:
                    continue
                chunks.append(text)
                if len(chunks) > 80:
                    del chunks[:40]
                if self.on_stderr:
                    try:
                        self.on_stderr(text)
                    except Exception:
                        pass
        finally:
            self.stderr_tail = "\n".join(chunks)[-8000:]

    def _notify_exit(self, reason: str) -> None:
        with self._exit_lock:
            if self._exit_notified:
                return
            self._exit_notified = True
        try:
            self.on_exit(reason)
        except Exception:
            pass

