"""Start and stop a local or SSH-hosted Fizgig process from Studio.

The training backend itself is configured in ``data/fizgig.json``.  This
module only owns the optional process launcher: the user supplies a start and
stop command (local, or executed over SSH), and Studio polls the configured
Fizgig URL until the web UI answers.

Nothing here is Modal-specific.  A Modal deployment still uses
``ldp.modal_runtime``; this launcher is for the plain Fizgig host / tunnel
case that Studio cannot otherwise start or close.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import threading
import time

from pathlib import Path
from typing import Any, Callable


CONFIG_FILE = "fizgig_process.json"
STATE_FILE = "fizgig_process_state.json"
ACTIVE_PHASES = {"starting", "stopping"}

DEFAULT_CONFIG: dict[str, Any] = {
    "host": "",
    "workdir": "",
    "start_command": "",
    "stop_command": "",
    "health_url": "",
    "startup_timeout_seconds": 600,
    "stop_timeout_seconds": 60,
}


class FizgigProcessError(RuntimeError):
    """A launcher failure that can be shown in the UI."""


def _config_path(data_dir: Path) -> Path:
    return Path(data_dir) / CONFIG_FILE


def _state_path(data_dir: Path) -> Path:
    return Path(data_dir) / STATE_FILE


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _as_int(value: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        number = default if value in (None, "") else int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def load_config(data_dir: Path) -> dict[str, Any]:
    raw = _read_json(_config_path(data_dir))
    config = dict(DEFAULT_CONFIG)
    for key in ("host", "workdir", "start_command", "stop_command", "health_url"):
        config[key] = str(raw.get(key) or "").strip()
    config["startup_timeout_seconds"] = _as_int(
        raw.get("startup_timeout_seconds"), 600, minimum=30, maximum=7200)
    config["stop_timeout_seconds"] = _as_int(
        raw.get("stop_timeout_seconds"), 60, minimum=5, maximum=600)
    return config


def save_config(data_dir: Path, patch: dict[str, Any]) -> dict[str, Any]:
    config = load_config(data_dir)
    for key in ("host", "workdir", "start_command", "stop_command", "health_url"):
        if key in patch and patch[key] is not None:
            config[key] = str(patch[key]).strip()
    for key in ("startup_timeout_seconds", "stop_timeout_seconds"):
        if key in patch and patch[key] is not None:
            config[key] = _as_int(patch[key], config[key], minimum=5, maximum=7200)
    _write_json(_config_path(data_dir), config)
    return config


def _argv(config: dict[str, Any], command: str) -> list[str]:
    host = str(config.get("host") or "").strip()
    workdir = str(config.get("workdir") or "").strip()
    remote = f"cd {shlex.quote(workdir)} && {command}" if workdir else command
    if host:
        return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, remote]
    return ["/bin/sh", "-lc", remote]


class FizgigProcessRuntime:
    """A small persisted state machine for the optional Fizgig launcher."""

    def __init__(
        self,
        data_dir: Callable[[], Path],
        health_check: Callable[[], tuple[bool, str]],
        *,
        clock: Callable[[], float] = time.time,
    ):
        self._data_dir = data_dir
        self._health_check = health_check
        self._clock = clock
        self._lock = threading.Lock()
        self._phase = "stopped"
        self._detail = ""
        self._error = ""
        self._logs: list[str] = []
        self._pid: int | None = None
        self._started_at: float | None = None
        self._ready_at: float | None = None
        self._stopped_at: float | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._load_state()

    # -- persistence ----------------------------------------------------
    def _load_state(self) -> None:
        state = _read_json(_state_path(self._data_dir()))
        phase = str(state.get("phase") or "stopped")
        self._phase = phase if phase in {"stopped", "starting", "ready", "stopping", "error"} else "stopped"
        self._detail = str(state.get("detail") or "")
        self._error = str(state.get("error") or "")
        self._logs = [str(line) for line in (state.get("logs") or [])][-240:]
        self._pid = int(state["pid"]) if state.get("pid") else None
        self._started_at = float(state["started_at"]) if state.get("started_at") else None
        self._ready_at = float(state["ready_at"]) if state.get("ready_at") else None
        self._stopped_at = float(state["stopped_at"]) if state.get("stopped_at") else None

    def _save_state(self) -> None:
        _write_json(_state_path(self._data_dir()), {
            "phase": self._phase,
            "detail": self._detail,
            "error": self._error,
            "logs": self._logs[-240:],
            "pid": self._pid,
            "started_at": self._started_at,
            "ready_at": self._ready_at,
            "stopped_at": self._stopped_at,
        })

    def _log(self, line: str) -> None:
        text = " ".join(str(line).split())
        if not text:
            return
        with self._lock:
            self._logs = [*self._logs[-239:], text]

    # -- public state ---------------------------------------------------
    def status(self) -> dict[str, Any]:
        config = load_config(self._data_dir())
        with self._lock:
            return {
                **config,
                "phase": self._phase,
                "detail": self._detail,
                "error": self._error,
                "logs": list(self._logs),
                "pid": self._pid,
                "started_at": self._started_at,
                "ready_at": self._ready_at,
                "stopped_at": self._stopped_at,
            }

    def save(self, patch: dict[str, Any]) -> dict[str, Any]:
        save_config(self._data_dir(), patch)
        return self.status()

    def reconcile(self) -> dict[str, Any]:
        """Drop a stale ``ready`` state after Studio or the host restarted."""
        with self._lock:
            phase = self._phase
        if phase != "ready":
            return self.status()
        ok, detail = self._health_check()
        if ok:
            return self.status()
        with self._lock:
            self._phase = "stopped"
            self._detail = "Fizgig 进程未响应，已标记为停止"
            self._error = detail
            self._proc = None
            self._pid = None
            self._stopped_at = self._clock()
            self._save_state()
        return self.status()

    # -- start / stop ---------------------------------------------------
    def start(self) -> dict[str, Any]:
        self.reconcile()
        config = load_config(self._data_dir())
        if not config["start_command"]:
            raise FizgigProcessError("先在「Fizgig 训练」设置里填写启动命令")
        with self._lock:
            if self._phase in ACTIVE_PHASES:
                return self.status()
            self._phase = "starting"
            self._detail = "正在启动 Fizgig 进程"
            self._error = ""
            self._started_at = self._clock()
            self._ready_at = None
            self._stopped_at = None
            self._logs = []
            self._save_state()
        threading.Thread(target=self._run_start, args=(config,), daemon=True).start()
        return self.status()

    def _run_start(self, config: dict[str, Any]) -> None:
        try:
            command = config["start_command"]
            self._log(f"启动: {command}")
            proc = subprocess.Popen(
                _argv(config, command),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
            with self._lock:
                self._proc = proc
                self._pid = proc.pid
                self._save_state()
            threading.Thread(target=self._pump_logs, args=(proc,), daemon=True).start()
            deadline = self._clock() + int(config["startup_timeout_seconds"])
            while self._clock() < deadline:
                ok, detail = self._health_check()
                if ok:
                    with self._lock:
                        self._phase = "ready"
                        self._detail = detail or "Fizgig 已就绪"
                        self._error = ""
                        self._ready_at = self._clock()
                        self._save_state()
                    self._log(self._detail)
                    return
                code = proc.poll()
                if code not in (None, 0):
                    raise FizgigProcessError(f"启动命令退出码 {code}: {detail}")
                time.sleep(2.0)
            raise FizgigProcessError(
                f"Fizgig 在 {config['startup_timeout_seconds']} 秒内没有就绪: {detail}")
        except Exception as exc:  # noqa: BLE001 - surfaced in the card
            with self._lock:
                self._phase = "error"
                self._detail = "Fizgig 启动失败"
                self._error = str(exc)
                self._save_state()
            self._log(f"错误: {exc}")

    def _pump_logs(self, proc: subprocess.Popen[str]) -> None:
        stream = proc.stdout
        if stream is None:
            return
        try:
            for line in stream:
                self._log(line.rstrip())
        except Exception:
            pass

    def stop(self) -> dict[str, Any]:
        config = load_config(self._data_dir())
        with self._lock:
            if self._phase == "stopping":
                return self.status()
            if not config["stop_command"] and self._proc is None:
                raise FizgigProcessError("先在「Fizgig 训练」设置里填写停止命令")
            self._phase = "stopping"
            self._detail = "正在停止 Fizgig 进程"
            self._error = ""
            self._save_state()
        threading.Thread(target=self._run_stop, args=(config,), daemon=True).start()
        return self.status()

    def _run_stop(self, config: dict[str, Any]) -> None:
        try:
            stop_command = config["stop_command"]
            if stop_command:
                self._log(f"停止: {stop_command}")
                result = subprocess.run(
                    _argv(config, stop_command),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=int(config["stop_timeout_seconds"]),
                )
                if result.stdout:
                    self._log(result.stdout.rstrip())
                if result.returncode != 0:
                    self._log(f"停止命令退出码 {result.returncode}，继续确认进程状态")
            elif self._proc is not None and self._proc.poll() is None:
                self._log("未配置停止命令，终止本机启动的进程组")
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
            deadline = self._clock() + int(config["stop_timeout_seconds"])
            detail = ""
            still_up = False
            while self._clock() < deadline:
                ok, detail = self._health_check()
                if not ok:
                    still_up = False
                    break
                still_up = True
                time.sleep(1.0)
            if still_up:
                raise FizgigProcessError(
                    f"停止命令已执行，但 Fizgig 仍在响应（{detail}）；检查停止命令或手动结束进程")
            with self._lock:
                self._phase = "stopped"
                self._detail = "Fizgig 进程已停止"
                self._error = ""
                self._stopped_at = self._clock()
                self._proc = None
                self._pid = None
                self._save_state()
            self._log(self._detail)
        except Exception as exc:  # noqa: BLE001 - surfaced in the card
            with self._lock:
                self._phase = "error"
                self._detail = "Fizgig 停止失败"
                self._error = str(exc)
                self._save_state()
            self._log(f"错误: {exc}")

