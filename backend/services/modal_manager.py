"""Thread-safe bridge between Studio SQLite Modal servers and ldp.modal_runtime."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
from typing import Any

from ldp import modal_runtime

from ..config import db_path, get_data_dir, servers_db_path
from ..db import deep_merge_dicts, default_server_config, get_conn, get_server_conn, serialize_server
from ..events import event_bus

_LOCK = threading.RLock()
_RUNTIMES: dict[tuple[str, str], modal_runtime.ModalRuntime] = {}
_WATCHERS: dict[tuple[str, str], threading.Thread] = {}
_PROBE_CACHE: dict[tuple[str, str], dict[str, Any]] = {}

# Test hooks (monkeypatched in unit tests; never set by production callers).
_RUNTIME_KWARGS: dict[str, Any] = {}
_WATCH_INTERVAL: float = 0.5

_MODAL_CFG_KEYS = (
    "project_dir",
    "app_file",
    "cli_path",
    "app_name",
    "workspace_volume",
    "profile",
    "environment",
    "gpu",
    "allowed_gpus",
    "auto_gpu",
    "min_containers",
    "scaledown_seconds",
    "prefetch_models",
    "auto_proxy_token",
    "auto_stop",
    "stop_grace_seconds",
    "startup_timeout_seconds",
)


def _data_key() -> str:
    return str(get_data_dir().resolve())


def _runtime_dir(server_id: str) -> Path:
    safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(server_id or "default")).strip("._") or "default"
    target = get_data_dir() / "modal_runtime" / safe_id
    target.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(target, 0o700)
    except OSError:
        pass
    return target


def _short_gpu_id(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return "L4"
    head = text.split("(")[0].strip()
    return head.split()[0].strip() if head else "L4"


def _chmod_db_private() -> None:
    try:
        target = servers_db_path()
        if target.exists():
            os.chmod(target, 0o600)
    except OSError:
        pass


def _parse_server_config(srv: dict[str, Any]) -> dict[str, Any]:
    raw_cfg = srv.get("config")
    if isinstance(raw_cfg, dict):
        stored = raw_cfg
    else:
        try:
            stored = json.loads(srv.get("config_json") or "{}")
        except (TypeError, ValueError):
            stored = {}
        if not isinstance(stored, dict):
            stored = {}
    return deep_merge_dicts(default_server_config("modal", srv), stored)


def resolve_modal_config(srv: dict[str, Any]) -> dict[str, Any]:
    """Resolve Modal config from SQLite row/serialized dict without auto-detecting host dirs."""
    cfg = _parse_server_config(srv)
    raw_gpu = srv.get("gpu") or cfg.get("gpu") or "L4"
    gpu = _short_gpu_id(raw_gpu)
    auto_stop_raw = srv.get("auto_stop_idle")
    if auto_stop_raw is None:
        auto_stop_raw = srv.get("autoStopIdle")
    auto_stop = bool(cfg.get("auto_stop", True)) if auto_stop_raw is None else bool(auto_stop_raw)

    raw_project = str(cfg.get("project_dir") or "").strip()
    app_file_name = str(cfg.get("app_file") or "app.py").strip() or "app.py"
    cli_path_val = str(cfg.get("cli_path") or "").strip()

    if not raw_project:
        # Strict isolation: if cli_path is explicit we can still resolve it for stop,
        # but never fall back to modal_runtime._detect_project_dir() when project_dir is blank.
        cli = modal_runtime._resolve_cli({"cli_path": cli_path_val}, Path("")) if cli_path_val else None
        project_str = ""
        app_file_resolved = ""
        cli_resolved = str(cli) if cli else ""
        project_exists = False
        app_file_exists = False
        cli_found = cli is not None
        configured = False
        config_error = "请先配置 modal-fizgig 目录 (project_dir)"
    else:
        project = Path(raw_project).expanduser()
        project_str = str(project)
        app_file = modal_runtime._resolve_app_file({**cfg, "app_file": app_file_name}, project)
        cli = modal_runtime._resolve_cli({"cli_path": cli_path_val}, project)
        project_exists = project.is_dir()
        app_file_exists = project_exists and app_file.is_file()
        cli_found = cli is not None
        app_file_resolved = str(app_file) if project_exists else ""
        cli_resolved = str(cli) if cli else ""
        configured = project_exists and app_file_exists and cli_found
        if not project_exists:
            config_error = f"modal-fizgig 目录不存在：{project_str}"
        elif not app_file_exists:
            config_error = f"未找到 {app_file_name}：{app_file}"
        elif not cli_found:
            config_error = "未找到可执行的 Modal CLI（检查 .venv/bin/modal 或 cli_path）"
        else:
            config_error = ""

    allowed = modal_runtime._allowed_gpus(cfg.get("allowed_gpus"))
    return {
        "project_dir": project_str,
        "app_file": app_file_name,
        "cli_path": cli_path_val,
        "app_name": str(cfg.get("app_name") or "modal-fizgig").strip() or "modal-fizgig",
        "workspace_volume": (
            str(cfg.get("workspace_volume") or modal_runtime.DEFAULT_WORKSPACE_VOLUME).strip()
            or modal_runtime.DEFAULT_WORKSPACE_VOLUME
        ),
        "profile": str(cfg.get("profile") or "").strip(),
        "environment": str(cfg.get("environment") or "").strip(),
        "gpu": gpu,
        "allowed_gpus": allowed,
        "auto_gpu": modal_runtime._as_bool(cfg.get("auto_gpu"), True),
        "min_containers": modal_runtime._as_int(cfg.get("min_containers"), 1, minimum=0, maximum=1),
        "scaledown_seconds": modal_runtime._as_int(
            cfg.get("scaledown_seconds"), 300, minimum=60, maximum=3600
        ),
        "prefetch_models": modal_runtime._as_bool(cfg.get("prefetch_models"), False),
        "auto_proxy_token": modal_runtime._as_bool(cfg.get("auto_proxy_token"), True),
        "auto_stop": auto_stop,
        "stop_grace_seconds": modal_runtime._as_int(
            cfg.get("stop_grace_seconds"), 0, minimum=0, maximum=3600
        ),
        "startup_timeout_seconds": modal_runtime._as_int(
            cfg.get("startup_timeout_seconds"), 1200, minimum=60, maximum=7200
        ),
        "app_file_resolved": app_file_resolved,
        "cli_resolved": cli_resolved,
        "project_exists": project_exists,
        "app_file_exists": app_file_exists,
        "cli_found": cli_found,
        "configured": configured,
        "config_error": config_error,
    }


def resolve_modal_auth(server_id: str) -> tuple[str, str]:
    """Return (url, proxy_token) for a Modal server, falling back to linked Fizgig Modal token."""
    with get_server_conn() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        if not row:
            return "", ""
        url = str(row["url"] or "").strip()
        token = str(row["auth_token"] or "").strip()
        if token:
            return url, token

        norm_url = url.rstrip("/").lower()
        fiz_rows = conn.execute(
            "SELECT url, name, auth_token FROM servers "
            "WHERE kind = 'fizgig' AND auth_token IS NOT NULL AND auth_token != '' "
            "ORDER BY created_at ASC"
        ).fetchall()
        for fz in fiz_rows:
            fz_url = str(fz["url"] or "").strip().rstrip("/").lower()
            if norm_url and fz_url == norm_url:
                return url, str(fz["auth_token"] or "").strip()
        for fz in fiz_rows:
            fz_url = str(fz["url"] or "").strip().lower()
            fz_name = str(fz["name"] or "").strip().lower()
            if ".modal.run" in fz_url or fz_name == "modal":
                return url, str(fz["auth_token"] or "").strip()
    return url, ""


def _matching_fizgig_ids(conn: Any, old_url: str, new_url: str) -> list[str]:
    norm_old = old_url.strip().rstrip("/").lower()
    norm_new = new_url.strip().rstrip("/").lower()
    rows = conn.execute("SELECT id, name, url FROM servers WHERE kind = 'fizgig'").fetchall()
    matched: list[str] = []
    for r in rows:
        r_url = str(r["url"] or "").strip().rstrip("/").lower()
        r_name = str(r["name"] or "").strip().lower()
        if (norm_old and r_url == norm_old) or (norm_new and r_url == norm_new) or (
            ".modal.run" in r_url or r_name == "modal"
        ):
            matched.append(r["id"])
    return matched


def _save_fizgig_from_modal(server_id: str, patch: dict[str, Any]) -> None:
    if not isinstance(patch, dict):
        return
    new_url = str(patch.get("url") or "").strip().rstrip("/")
    new_token = str(patch.get("proxy_token") or "").strip()
    if not new_url and not new_token:
        return

    updated_fizgigs: list[dict[str, Any]] = []
    with get_server_conn() as conn:
        modal_row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        if not modal_row:
            return
        old_url = str(modal_row["url"] or "")
        sets: list[str] = []
        params: list[Any] = []
        if new_url:
            sets.append("url = ?")
            params.append(new_url)
        if new_token:
            sets.extend(["auth_token = ?", "token_set = 1"])
            params.append(new_token)
        if sets:
            conn.execute(f"UPDATE servers SET {', '.join(sets)} WHERE id = ?", [*params, server_id])

        for fid in _matching_fizgig_ids(conn, old_url, new_url):
            conn.execute(f"UPDATE servers SET {', '.join(sets)} WHERE id = ?", [*params, fid])
            frow = conn.execute("SELECT * FROM servers WHERE id = ?", (fid,)).fetchone()
            if frow:
                updated_fizgigs.append(serialize_server(frow))

    _chmod_db_private()
    for srv in updated_fizgigs:
        event_bus.publish("server.updated", {"server": srv})


def _queue_summary() -> dict[str, Any]:
    phase_map = {
        "queued": "queued",
        "modal_starting": "starting",
        "training": "running",
    }
    try:
        with get_conn() as conn:
            rows = conn.execute("SELECT id, phase FROM training_jobs").fetchall()
    except Exception:
        return {"jobs": []}
    jobs = [
        {"id": r["id"], "status": phase_map.get(str(r["phase"] or ""), "done")}
        for r in rows
    ]
    return {"jobs": jobs}


def _sync_runtime_config(server_id: str, cfg: dict[str, Any]) -> Path:
    rt_dir = _runtime_dir(server_id)
    patch = {key: cfg[key] for key in _MODAL_CFG_KEYS if key in cfg}
    modal_runtime.save_config(rt_dir, patch)
    return rt_dir


def _build_runtime(server_id: str) -> modal_runtime.ModalRuntime:
    def _data_dir_cb() -> Path:
        return _runtime_dir(server_id)

    def _fizgig_cb() -> dict[str, Any]:
        url, token = resolve_modal_auth(server_id)
        return {"url": url, "proxy_token": token}

    def _save_fizgig_cb(patch: dict[str, Any]) -> None:
        _save_fizgig_from_modal(server_id, patch)

    def _probe_cb(url: str, token: str) -> tuple[bool, str]:
        from ldp.fizgig import FizgigClient, FizgigError
        from . import modal_bridge

        try:
            client = modal_bridge.build_modal_probe_client(
                url,
                token,
                server_id=server_id,
                reason="user_probe",
                timeout=10.0,
                client_cls=FizgigClient,
            )
            client.schema()
            try:
                stats = client.stats()
                device = str(stats.get("device_name") or "").strip()
            except FizgigError:
                device = ""
            return True, f"Fizgig 已就绪{(' · ' + device) if device else ''}"
        except FizgigError as exc:
            return False, str(exc)

    kwargs: dict[str, Any] = {
        "queue_summary": _queue_summary,
        "fizgig_config": _fizgig_cb,
        "save_fizgig": _save_fizgig_cb,
        "probe": _probe_cb,
    }
    kwargs.update(_RUNTIME_KWARGS)
    return modal_runtime.ModalRuntime(_data_dir_cb, **kwargs)


def get_runtime(server_id: str) -> modal_runtime.ModalRuntime:
    key = (_data_key(), server_id)
    with _LOCK:
        rt = _RUNTIMES.get(key)
        if rt is None:
            rt = _build_runtime(server_id)
            _RUNTIMES[key] = rt
        return rt


def _phase_to_server_status(phase: str) -> str:
    if phase in {"preparing", "deploying", "starting_fizgig"}:
        return "starting"
    if phase == "stopping":
        return "stopping"
    if phase == "ready":
        return "online"
    return "offline"


def is_active(server_id: str) -> bool:
    key = (_data_key(), server_id)
    with _LOCK:
        rt = _RUNTIMES.get(key)
    if rt is None:
        return False
    return str(rt.status().get("phase") or "") in modal_runtime.ACTIVE_PHASES


def is_running_or_starting(server_id: str) -> bool:
    key = (_data_key(), server_id)
    with _LOCK:
        rt = _RUNTIMES.get(key)
    if rt is None:
        return False
    return str(rt.status().get("phase") or "") in {
        "preparing",
        "deploying",
        "starting_fizgig",
        "ready",
    }


def record_probe_result(
    server_id: str,
    *,
    online: bool,
    device: str = "",
    detail: str = "",
    app_state: str = "",
    active_containers: int | None = None,
    skipped_http_probe: bool = False,
) -> None:
    key = (_data_key(), server_id)
    with _LOCK:
        _PROBE_CACHE[key] = {
            "online": bool(online),
            "device": str(device or "").strip(),
            "detail": str(detail or "").strip(),
            "app_state": str(app_state or "").strip(),
            "active_containers": active_containers,
            "skipped_http_probe": bool(skipped_http_probe),
        }
        rt = _RUNTIMES.get(key)
    if rt is not None and not online and str(rt.status().get("phase") or "") == "ready":
        with rt._lock:
            rt._phase = "stopped"
            rt._device = ""
            rt._detail = detail or "Modal 应用当前未就绪"
            rt._save_state_locked()
    elif rt is not None and online and device:
        with rt._lock:
            rt._device = str(device).strip()
            rt._save_state_locked()


def inspect_modal_activity(server_id: str) -> dict[str, Any]:
    """Read-only Modal control-plane check (never sends HTTP to *.modal.run)."""
    srv = _load_modal_server(server_id)
    cfg = resolve_modal_config(srv)
    return modal_runtime.inspect_app_activity(cfg)


def find_modal_server_for_url(url: str) -> dict[str, Any] | None:
    """Find a Modal server matching ``url`` (exact URL or any configured CLI for *.modal.run)."""
    norm = str(url or "").strip().rstrip("/").lower()
    if not norm:
        return None
    with get_server_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM servers WHERE kind = 'modal' ORDER BY active DESC, created_at ASC"
        ).fetchall()
    exact_matches: list[dict[str, Any]] = []
    fallback_matches: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        m_url = str(item.get("url") or "").strip().rstrip("/").lower()
        if m_url and m_url == norm:
            exact_matches.append(item)
        elif ".modal.run" in norm:
            cfg = resolve_modal_config(item)
            if cfg.get("cli_found"):
                fallback_matches.append(item)
    return (exact_matches or fallback_matches or [None])[0]


def _read_persisted_state(server_id: str) -> dict[str, Any]:
    rt_dir = get_data_dir() / "modal_runtime" / (
        re.sub(r"[^A-Za-z0-9_.-]+", "_", str(server_id or "default")).strip("._") or "default"
    )
    state_path = rt_dir / modal_runtime.STATE_FILE
    if not state_path.is_file():
        return {}
    return modal_runtime.read_json(state_path, {}, expected_type=dict)


def attach_modal_runtime(server_dict: dict[str, Any]) -> dict[str, Any]:
    """Attach sanitized runtime metadata to a serialized Modal server dict (read-only)."""
    if not isinstance(server_dict, dict) or server_dict.get("kind") != "modal":
        return server_dict

    sid = str(server_dict.get("id") or "")
    cfg = resolve_modal_config(server_dict)
    key = (_data_key(), sid)
    with _LOCK:
        rt = _RUNTIMES.get(key)
        probe = dict(_PROBE_CACHE.get(key) or {})

    if rt is not None:
        st = rt.status()
        phase = str(st.get("phase") or ("stopped" if cfg["configured"] else "unconfigured"))
        detail = str(st.get("detail") or "")
        error = str(st.get("error") or "")
        device = str(st.get("device") or "")
        logs = [str(line) for line in (st.get("logs") or [])[-40:]]
        auto_stop_wait = st.get("auto_stop_wait")
    else:
        persisted = _read_persisted_state(sid)
        phase = str(
            persisted.get("phase")
            or (
                "ready"
                if server_dict.get("status") == "online"
                else ("stopped" if cfg["configured"] else "unconfigured")
            )
        )
        if phase in modal_runtime.ACTIVE_PHASES:
            phase = "stopped" if cfg["configured"] else "unconfigured"
        detail = str(persisted.get("detail") or (cfg["config_error"] if not cfg["configured"] else ""))
        error = str(persisted.get("error") or "")
        device = str(persisted.get("device") or "")
        logs = [str(line) for line in (persisted.get("logs") or [])[-40:]]
        auto_stop_wait = None

    app_state = str(probe.get("app_state") or "")
    active_containers = probe.get("active_containers")
    skipped_http_probe = bool(probe.get("skipped_http_probe"))
    if server_dict.get("status") == "online" and probe.get("online"):
        if probe.get("device") and not device:
            device = str(probe["device"])
        if probe.get("detail") and not detail:
            detail = str(probe["detail"])
    elif server_dict.get("status") == "offline":
        if phase == "ready":
            phase = "stopped" if cfg["configured"] else "unconfigured"
        if probe and not probe.get("online"):
            device = ""
            if probe.get("detail") and not error:
                detail = str(probe["detail"])

    if phase in modal_runtime.ACTIVE_PHASES:
        server_dict["status"] = _phase_to_server_status(phase)

    device_matches = modal_runtime._device_matches(cfg["gpu"], device) if device else True
    server_dict["runtime"] = {
        "configured": bool(cfg["configured"]),
        "configError": str(cfg["config_error"] or ""),
        "phase": phase,
        "detail": detail,
        "error": error,
        "device": device,
        "deviceMatches": bool(device_matches),
        "logs": logs,
        "autoStopWait": auto_stop_wait,
        "cliResolved": str(cfg["cli_resolved"] or ""),
        "appFileResolved": str(cfg["app_file_resolved"] or ""),
        "appState": app_state,
        "activeContainers": active_containers,
        "skippedHttpProbe": skipped_http_probe,
    }
    return server_dict


def _load_modal_server(server_id: str) -> dict[str, Any]:
    with get_server_conn() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        if not row:
            raise KeyError(f"Server not found: {server_id}")
        return dict(row)


def _update_linked_fizgig_status(
    server_id: str, *, status: str, device: str = "", clear_latency: bool = False
) -> None:
    updated: list[dict[str, Any]] = []
    with get_server_conn() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        if not row:
            return
        url = str(row["url"] or "")
        for fid in _matching_fizgig_ids(conn, url, url):
            if clear_latency:
                conn.execute(
                    "UPDATE servers SET status = ?, latency_ms = NULL WHERE id = ?",
                    (status, fid),
                )
            elif device:
                conn.execute(
                    "UPDATE servers SET status = ?, gpu = COALESCE(?, gpu) WHERE id = ?",
                    (status, device, fid),
                )
            else:
                conn.execute("UPDATE servers SET status = ? WHERE id = ?", (status, fid))
            frow = conn.execute("SELECT * FROM servers WHERE id = ?", (fid,)).fetchone()
            if frow:
                updated.append(serialize_server(frow))
    for srv in updated:
        event_bus.publish("server.updated", {"server": srv})


def _ensure_watcher(server_id: str, rt: modal_runtime.ModalRuntime) -> None:
    key = (_data_key(), server_id)
    with _LOCK:
        existing = _WATCHERS.get(key)
        if existing is not None and existing.is_alive():
            return

        def _watch() -> None:
            last_sig: tuple[Any, ...] | None = None
            try:
                while True:
                    st = rt.status()
                    phase = str(st.get("phase") or "")
                    detail = str(st.get("detail") or "")
                    error = str(st.get("error") or "")
                    device = str(st.get("device") or "")
                    logs_len = len(st.get("logs") or [])
                    sig = (phase, detail, error, device, logs_len)
                    next_status = _phase_to_server_status(phase)

                    srv_name = server_id
                    cfg_gpu = str(st.get("gpu") or "")
                    if sig != last_sig:
                        last_sig = sig
                        serialized: dict[str, Any] | None = None
                        with get_server_conn() as conn:
                            row = conn.execute(
                                "SELECT * FROM servers WHERE id = ?", (server_id,)
                            ).fetchone()
                            if not row:
                                break
                            if next_status == "online":
                                conn.execute(
                                    "UPDATE servers SET status = ? WHERE id = ?",
                                    (next_status, server_id),
                                )
                            else:
                                conn.execute(
                                    "UPDATE servers SET status = ?, latency_ms = NULL WHERE id = ?",
                                    (next_status, server_id),
                                )
                            upd = conn.execute(
                                "SELECT * FROM servers WHERE id = ?", (server_id,)
                            ).fetchone()
                            if upd:
                                serialized = attach_modal_runtime(serialize_server(upd))
                                srv_name = serialized["name"]
                        if serialized is not None:
                            event_bus.publish("server.updated", {"server": serialized})

                    if phase not in modal_runtime.ACTIVE_PHASES:
                        if phase == "ready":
                            record_probe_result(
                                server_id, online=True, device=device, detail=detail
                            )
                            _update_linked_fizgig_status(
                                server_id, status="online", device=device
                            )
                            if device and cfg_gpu and not modal_runtime._device_matches(cfg_gpu, device):
                                event_bus.publish(
                                    "toast",
                                    {
                                        "message": (
                                            f"{srv_name} 已就绪，但实际 GPU 为 {device}（配置为 {cfg_gpu}）；"
                                            "请先「停止释放」再按新规格重新部署"
                                        )
                                    },
                                )
                            else:
                                suffix = f"（{device}）" if device else ""
                                event_bus.publish(
                                    "toast", {"message": f"{srv_name} 已就绪{suffix}"}
                                )
                        elif phase == "stopped":
                            record_probe_result(
                                server_id, online=False, device="", detail=detail
                            )
                            _update_linked_fizgig_status(
                                server_id, status="offline", clear_latency=True
                            )
                            event_bus.publish(
                                "toast", {"message": f"{srv_name} 已停止并释放 GPU"}
                            )
                        elif phase == "error":
                            record_probe_result(
                                server_id, online=False, device="", detail=error or detail
                            )
                            event_bus.publish(
                                "toast",
                                {"message": f"{srv_name} 操作失败：{error or detail or '未知错误'}"},
                            )
                        break

                    time.sleep(max(0.01, float(_WATCH_INTERVAL)))
            finally:
                with _LOCK:
                    if _WATCHERS.get(key) is threading.current_thread():
                        _WATCHERS.pop(key, None)

        thread = threading.Thread(
            target=_watch, name=f"modal-watch-{server_id}", daemon=True
        )
        _WATCHERS[key] = thread
        thread.start()


def start_modal(server_id: str) -> dict[str, Any]:
    srv = _load_modal_server(server_id)
    cfg = resolve_modal_config(srv)
    if not cfg["configured"]:
        raise modal_runtime.ModalRuntimeError(
            f"Modal 启动配置不完整：{cfg['config_error']}"
        )

    _sync_runtime_config(server_id, cfg)
    key = (_data_key(), server_id)
    with _LOCK:
        _PROBE_CACHE.pop(key, None)

    rt = get_runtime(server_id)
    rt.start()

    with get_server_conn() as conn:
        conn.execute(
            "UPDATE servers SET status = 'starting', latency_ms = NULL WHERE id = ?",
            (server_id,),
        )
        upd = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
    serialized = attach_modal_runtime(serialize_server(upd))
    _ensure_watcher(server_id, rt)
    event_bus.publish("server.updated", {"server": serialized})
    event_bus.publish(
        "toast",
        {"message": f"正在部署 {serialized['name']}（GPU: {cfg['gpu']}）…"},
    )
    return serialized


def stop_modal(server_id: str) -> dict[str, Any]:
    srv = _load_modal_server(server_id)
    cfg = resolve_modal_config(srv)
    if not cfg["cli_resolved"]:
        raise modal_runtime.ModalRuntimeError(
            "未找到可执行的 Modal CLI，无法停止 Modal 应用"
        )

    rt_dir = _runtime_dir(server_id)
    minimal_patch = {
        key: cfg[key]
        for key in ("project_dir", "cli_path", "app_name", "profile", "environment")
        if cfg.get(key) is not None
    }
    if cfg["project_dir"]:
        _sync_runtime_config(server_id, cfg)
    else:
        modal_runtime.save_config(rt_dir, minimal_patch)

    rt = get_runtime(server_id)
    rt.stop()

    with get_server_conn() as conn:
        conn.execute(
            "UPDATE servers SET status = 'stopping', latency_ms = NULL WHERE id = ?",
            (server_id,),
        )
        upd = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
    serialized = attach_modal_runtime(serialize_server(upd))
    _ensure_watcher(server_id, rt)
    event_bus.publish("server.updated", {"server": serialized})
    event_bus.publish(
        "toast",
        {"message": f"正在停止 {serialized['name']} 并释放 GPU…"},
    )
    return serialized


def remove_runtime(server_id: str) -> None:
    key = (_data_key(), server_id)
    with _LOCK:
        _PROBE_CACHE.pop(key, None)
        _WATCHERS.pop(key, None)
        rt = _RUNTIMES.pop(key, None)
    if rt is not None:
        rt.stop_monitor()


def find_modal_server_for_training(server_id: str | None) -> dict[str, Any] | None:
    """Resolve a configured Modal server matching ``server_id`` (directly or by shared URL)."""
    with get_server_conn() as conn:
        rows = conn.execute("SELECT * FROM servers ORDER BY active DESC, created_at ASC").fetchall()

    by_id = {str(r["id"]): dict(r) for r in rows}
    target = by_id.get(str(server_id or ""))
    candidates: list[dict[str, Any]] = []
    if target:
        if target.get("kind") == "modal":
            candidates.append(target)
        else:
            norm = str(target.get("url") or "").strip().rstrip("/").lower()
            for r in by_id.values():
                if r.get("kind") == "modal":
                    m_url = str(r.get("url") or "").strip().rstrip("/").lower()
                    if (norm and m_url == norm) or (
                        ".modal.run" in norm and ".modal.run" in m_url
                    ):
                        candidates.append(r)
    for cand in candidates:
        cfg = resolve_modal_config(cand)
        if cfg.get("configured"):
            return cand
    return None


def run_modal_hf_upload(
    modal_srv: dict[str, Any],
    *,
    lora: str,
    repo: str,
    path_template: str,
    dataset: str,
    target: str,
    private: bool,
    include: dict[str, bool],
    delete_after_upload: bool,
    run_id: str = "",
    dataset_dir: str = "",
    edit_dir: str = "",
    sample_ref_dir: str = "",
    hf_token: str = "",
    modal_secret_name: str = "",
    job_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the CPU-only Modal HF uploader against the shared workspace Volume."""
    cfg = resolve_modal_config(modal_srv)
    if not cfg.get("configured"):
        raise modal_runtime.ModalRuntimeError(
            f"Modal 未配置完整：{cfg.get('config_error') or 'missing project_dir'}"
        )

    cli = str(cfg["cli_resolved"])
    app_file = str(cfg["app_file_resolved"])
    cmd = [
        cli,
        "run",
        *modal_runtime._flag_args(cfg),
        f"{app_file}::upload_run_to_hf",
        "--lora",
        lora,
        "--repo",
        repo,
        "--path-template",
        path_template or "{dataset}/{lora}",
        "--dataset",
        dataset,
        "--target",
        target or lora,
        "--private" if private else "--no-private",
        "--include-loras" if include.get("loras", True) else "--no-include-loras",
        "--include-samples" if include.get("samples", True) else "--no-include-samples",
        "--include-states" if include.get("states", False) else "--no-include-states",
        "--include-dataset" if include.get("dataset", True) else "--no-include-dataset",
        "--dataset-dir",
        dataset_dir,
        "--edit-dir",
        edit_dir,
        "--sample-ref-dir",
        sample_ref_dir,
        "--delete-after-upload" if delete_after_upload else "--no-delete-after-upload",
        "--run-id",
        run_id,
        "--job-json",
        json.dumps(job_context, ensure_ascii=False) if job_context else "",
    ]
    env = modal_runtime.build_deploy_env(cfg)
    env["FIZGIG_PREFETCH_MODELS"] = "0"
    env["FIZGIG_MIN_CONTAINERS"] = "0"
    if hf_token.strip():
        env["HF_TOKEN"] = hf_token.strip()
    if modal_secret_name.strip():
        env["HF_SECRET_NAME"] = modal_secret_name.strip()

    proc = subprocess.run(
        cmd,
        cwd=cfg["project_dir"],
        env=env,
        capture_output=True,
        text=True,
        timeout=1800,
    )
    marker = "HF_UPLOAD_RESULT_JSON:"
    parsed: dict[str, Any] | None = None
    for line in reversed((proc.stdout or "").splitlines()):
        if marker in line:
            raw_json = line.split(marker, 1)[1].strip()
            try:
                cand = json.loads(raw_json)
                if isinstance(cand, dict):
                    parsed = cand
                    break
            except ValueError:
                pass
    if parsed is not None:
        return parsed
    tail = "\n".join(((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-10:])
    raise RuntimeError(f"Modal CPU 上传 HF 失败 (exit {proc.returncode})：{tail}")


def run_modal_hf_restore(
    modal_srv: dict[str, Any],
    *,
    lora: str,
    repo: str,
    state_repo_path: str,
    dataset_repo_paths: list[str],
    run_id: str = "",
    family: str = "",
    values: dict[str, Any] | None = None,
    image_folder: str = "",
    epochs: int = 0,
    hf_token: str = "",
    modal_secret_name: str = "",
    force: bool = False,
) -> dict[str, Any]:
    """Download HF state + dataset archives onto Modal Volume using a CPU-only container."""
    cfg = resolve_modal_config(modal_srv)
    if not cfg.get("configured"):
        raise modal_runtime.ModalRuntimeError(
            f"Modal 未配置完整：{cfg.get('config_error') or 'missing project_dir'}"
        )

    cli = str(cfg["cli_resolved"])
    app_file = str(cfg["app_file_resolved"])
    cmd = [
        cli,
        "run",
        *modal_runtime._flag_args(cfg),
        f"{app_file}::restore_run_from_hf",
        "--lora",
        lora,
        "--repo",
        repo,
        "--state-repo-path",
        state_repo_path,
        "--dataset-repo-paths-json",
        json.dumps(dataset_repo_paths, ensure_ascii=False),
        "--run-id",
        run_id,
        "--family",
        family,
        "--values-json",
        json.dumps(values or {}, ensure_ascii=False),
        "--image-folder",
        image_folder,
        "--epochs",
        str(int(epochs or 0)),
        "--force" if force else "--no-force",
    ]
    env = modal_runtime.build_deploy_env(cfg)
    env["FIZGIG_PREFETCH_MODELS"] = "0"
    env["FIZGIG_MIN_CONTAINERS"] = "0"
    if hf_token.strip():
        env["HF_TOKEN"] = hf_token.strip()
    if modal_secret_name.strip():
        env["HF_SECRET_NAME"] = modal_secret_name.strip()

    proc = subprocess.run(
        cmd,
        cwd=cfg["project_dir"],
        env=env,
        capture_output=True,
        text=True,
        timeout=1800,
    )
    marker = "HF_RESTORE_RESULT_JSON:"
    parsed: dict[str, Any] | None = None
    for line in reversed((proc.stdout or "").splitlines()):
        if marker in line:
            raw_json = line.split(marker, 1)[1].strip()
            try:
                cand = json.loads(raw_json)
                if isinstance(cand, dict):
                    parsed = cand
                    break
            except ValueError:
                pass
    if parsed is not None:
        return parsed
    tail = "\n".join(((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-10:])
    raise RuntimeError(f"Modal CPU 恢复 HF 续训包失败 (exit {proc.returncode})：{tail}")


def reset_all() -> None:
    with _LOCK:
        runtimes = list(_RUNTIMES.values())
        _RUNTIMES.clear()
        _WATCHERS.clear()
        _PROBE_CACHE.clear()
    for rt in runtimes:
        rt.stop_monitor()
