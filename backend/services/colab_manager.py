"""Thread-safe bridge between Studio SQLite Colab servers and ldp.colab_runtime."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any

from ldp import colab_runtime

from ..config import get_data_dir
from .. import workspaces as ws_registry
from ..db import deep_merge_dicts, default_server_config, get_conn, get_server_conn, serialize_server
from ..events import event_bus

_LOCK = threading.RLock()
_RUNTIMES: dict[tuple[str, str], colab_runtime.ColabRuntime] = {}
_WATCHERS: dict[tuple[str, str], threading.Thread] = {}
_PROBE_CACHE: dict[tuple[str, str], dict[str, Any]] = {}
_USAGE_REFRESH_AT: dict[tuple[str, str], float] = {}
_USAGE_REFRESH_INTERVAL_SEC = 60.0
_CLI_VERSION_CACHE: dict[str, tuple[float, str]] = {}
_STATUS_SYNC_LOCK = threading.Lock()
_STATUS_SYNC_THREAD: threading.Thread | None = None
_STATUS_SYNC_STOP = threading.Event()
_STATUS_SYNC_INTERVAL = 25.0
_STATUS_SYNC_FIRST_DELAY = 20.0

# Test hooks (monkeypatched in unit tests; never set by production callers).
_RUNTIME_KWARGS: dict[str, Any] = {}
_WATCH_INTERVAL: float = 0.5
_VERSION_TTL_SECONDS: float = 300.0


def _data_key() -> str:
    return str(get_data_dir().resolve())


def _safe_id(server_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(server_id or "default")).strip("._") or "default"


def _runtime_dir(server_id: str) -> Path:
    target = get_data_dir() / "colab_runtime" / _safe_id(server_id)
    target.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(target, 0o700)
    except OSError:
        pass
    return target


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
    return deep_merge_dicts(default_server_config("colab", srv), stored)


def _cached_cli_version(cli_resolved: str) -> str:
    if not cli_resolved:
        return ""
    now = time.monotonic()
    with _LOCK:
        cached = _CLI_VERSION_CACHE.get(cli_resolved)
        if cached is not None and (now - cached[0]) < _VERSION_TTL_SECONDS:
            return cached[1]
    ver = colab_runtime.detect_cli_version(cli_resolved)
    with _LOCK:
        _CLI_VERSION_CACHE[cli_resolved] = (now, ver)
    return ver


def _parse_fizgig_colab_section(srv: dict[str, Any]) -> dict[str, Any] | None:
    """Return colab_fizgig dict if a Fizgig server is configured to run on Google Colab."""
    if str(srv.get("kind") or "") != "fizgig":
        return None
    raw_cfg = srv.get("config")
    if isinstance(raw_cfg, dict):
        parsed = raw_cfg
    else:
        try:
            parsed = json.loads(srv.get("config_json") or "{}")
        except (TypeError, ValueError):
            parsed = {}
    if not isinstance(parsed, dict):
        return None
    mode = str(parsed.get("launcher_mode") or "").strip().lower()
    cf = parsed.get("colab_fizgig")
    if mode == "colab" and isinstance(cf, dict):
        return cf
    if isinstance(cf, dict) and str(cf.get("colab_server_id") or "").strip():
        return cf
    return None


def find_linked_fizgig_servers(colab_server_id: str) -> list[dict[str, Any]]:
    """Return all Fizgig servers linked to ``colab_server_id``."""
    cid = str(colab_server_id or "").strip()
    if not cid:
        return []
    with get_server_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM servers WHERE kind = 'fizgig' ORDER BY active DESC, created_at ASC"
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        cf = _parse_fizgig_colab_section(item)
        if cf and str(cf.get("colab_server_id") or "").strip() == cid:
            out.append(item)
    return out


def resolve_colab_config(srv: dict[str, Any], *, include_version: bool = False) -> dict[str, Any]:
    """Resolve Colab config from SQLite row or serialized dict.

    If a standalone Fizgig server links to this Colab instance, its ``colab_fizgig``
    settings take precedence so Colab compute config stays decoupled from Fizgig.
    """
    cfg = _parse_server_config(srv)
    colab_id = str(srv.get("id") or "").strip()
    linked_fizgig_list = find_linked_fizgig_servers(colab_id) if colab_id else []
    linked_cf = _parse_fizgig_colab_section(linked_fizgig_list[0]) if linked_fizgig_list else None
    fizgig_src = linked_cf if linked_cf is not None else cfg
    fizgig_enabled = (
        True if linked_cf is not None else colab_runtime._as_bool(cfg.get("fizgig_enabled"), False)
    )
    raw_accel = cfg.get("accelerator") or srv.get("gpu") or colab_runtime.DEFAULT_ACCELERATOR
    accelerator = colab_runtime.normalize_accelerator_id(raw_accel)
    auto_stop_raw = srv.get("auto_stop_idle")
    if auto_stop_raw is None:
        auto_stop_raw = srv.get("autoStopIdle")
    auto_stop = (
        bool(cfg.get("auto_stop", True)) if auto_stop_raw is None else bool(auto_stop_raw)
    )
    cli_path_val = str(cfg.get("cli_path") or "").strip()
    cli = colab_runtime.resolve_cli({"cli_path": cli_path_val})
    cli_resolved = str(cli) if cli else ""
    session_name = str(cfg.get("session_name") or "").strip()
    session_valid = bool(session_name and colab_runtime.SESSION_NAME_RE.fullmatch(session_name))

    if not cli_resolved:
        config_error = "未找到可执行的 Colab CLI（请安装 google-colab-cli 或填写 cli_path）"
    elif not session_name:
        config_error = "请先填写 Colab 会话名 (session_name)"
    elif not session_valid:
        config_error = "会话名格式无效：仅支持字母、数字、点、下划线、短横线且以字母或数字开头"
    else:
        config_error = ""

    cli_version = _cached_cli_version(cli_resolved) if (include_version and cli_resolved) else ""
    return {
        "cli_path": cli_path_val,
        "cli_resolved": cli_resolved,
        "cli_found": bool(cli_resolved),
        "cli_version": cli_version,
        "session_name": session_name,
        "accelerator": accelerator,
        "high_mem": colab_runtime._as_bool(cfg.get("high_mem"), False),
        "auth_mode": colab_runtime.normalize_auth_mode(cfg.get("auth_mode")),
        "auto_stop": auto_stop,
        "idle_timeout_minutes": colab_runtime._as_int(
            cfg.get("idle_timeout_minutes"), 60, minimum=0, maximum=1440
        ),
        "startup_timeout_seconds": colab_runtime._as_int(
            cfg.get("startup_timeout_seconds"), 300, minimum=30, maximum=1800
        ),
        "fizgig_enabled": fizgig_enabled,
        "local_port": colab_runtime._as_int(
            fizgig_src.get("local_port"), colab_runtime.DEFAULT_LOCAL_PORT, minimum=1024, maximum=65535
        ),
        "remote_port": colab_runtime._as_int(
            fizgig_src.get("remote_port"), colab_runtime.DEFAULT_REMOTE_PORT, minimum=1024, maximum=65535
        ),
        "drive_mount": colab_runtime._as_bool(fizgig_src.get("drive_mount"), False),
        "drive_cache_dir": (
            str(fizgig_src.get("drive_cache_dir") or colab_runtime.DEFAULT_DRIVE_CACHE_DIR).strip()
            or colab_runtime.DEFAULT_DRIVE_CACHE_DIR
        ),
        "model_families": (
            str(fizgig_src.get("model_families") or colab_runtime.DEFAULT_MODEL_FAMILIES).strip()
            or colab_runtime.DEFAULT_MODEL_FAMILIES
        ),
        "prefetch_models": colab_runtime._as_bool(fizgig_src.get("prefetch_models"), False),
        "ssh_identity": str(fizgig_src.get("ssh_identity") or "").strip(),
        "auto_stop_after_train": colab_runtime._as_bool(fizgig_src.get("auto_stop_after_train"), True),
        "modal_project_dir": str(fizgig_src.get("modal_project_dir") or "").strip(),
        "configured": bool(cli_resolved) and session_valid,
        "config_error": config_error,
    }


def _load_colab_server(server_id: str) -> dict[str, Any]:
    with get_server_conn() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        if not row:
            raise KeyError(f"Server not found: {server_id}")
        return dict(row)


def _queue_summary_for_server(server_id: str) -> dict[str, Any]:
    phase_map = {
        "queued": "queued",
        "modal_starting": "starting",
        "uploading": "uploading",
        "training": "running",
    }
    try:
        server_ids = [str(server_id or "").strip()]
        for fz in find_linked_fizgig_servers(server_id):
            fid = str(fz.get("id") or "").strip()
            if fid and fid not in server_ids:
                server_ids.append(fid)
        server_ids = [sid for sid in server_ids if sid]
        if not server_ids:
            return {"jobs": []}
        placeholders = ", ".join("?" for _ in server_ids)
        raw_rows: list[tuple[str, str, str]] = []

        def _collect(conn: sqlite3.Connection) -> None:
            rows = conn.execute(
                f"SELECT id, phase, hf_backup_json FROM training_jobs "
                f"WHERE server_id IN ({placeholders})",
                server_ids,
            ).fetchall()
            for r in rows:
                if isinstance(r, sqlite3.Row):
                    raw_rows.append((str(r["id"] or ""), str(r["phase"] or ""), str(r["hf_backup_json"] or "")))
                else:
                    raw_rows.append((str(r[0] or ""), str(r[1] or ""), str(r[2] or "")))

        try:
            with get_conn() as conn:
                _collect(conn)
        except Exception:
            pass
        for ws in ws_registry.list_workspaces():
            wid = str(ws.get("id") or "").strip()
            if not wid:
                continue
            db_file = ws_registry.workspace_dir(wid) / "workspace.sqlite3"
            if not db_file.is_file():
                continue
            conn = sqlite3.connect(str(db_file))
            try:
                _collect(conn)
            except sqlite3.Error:
                pass
            finally:
                conn.close()
    except Exception:
        return {"jobs": []}
    jobs: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for jid, phase, raw_hf in raw_rows:
        if not jid or jid in seen_ids:
            continue
        seen_ids.add(jid)
        mapped = phase_map.get(phase, "done")
        if raw_hf.strip() and mapped == "done":
            try:
                hf_obj = json.loads(raw_hf)
                if isinstance(hf_obj, dict) and str(hf_obj.get("state") or "").lower() == "running":
                    mapped = "running"
            except (TypeError, ValueError):
                pass
        jobs.append({"id": jid, "status": mapped})
    return {"jobs": jobs}


def _resolve_hf_token_safe() -> str:
    from . import training_service

    return str(training_service.get_hf_download_token() or "").strip()


def _build_runtime(server_id: str) -> colab_runtime.ColabRuntime:
    def _data_dir_cb() -> Path:
        return _runtime_dir(server_id)

    def _cfg_cb() -> dict[str, Any]:
        with get_server_conn() as conn:
            row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
            if not row:
                return {}
            return resolve_colab_config(dict(row))

    kwargs: dict[str, Any] = {
        "config_getter": _cfg_cb,
        "queue_summary": lambda: _queue_summary_for_server(server_id),
        "hf_token_getter": _resolve_hf_token_safe,
    }
    kwargs.update(_RUNTIME_KWARGS)
    return colab_runtime.ColabRuntime(_data_dir_cb, **kwargs)


def get_runtime(server_id: str) -> colab_runtime.ColabRuntime:
    key = (_data_key(), server_id)
    with _LOCK:
        rt = _RUNTIMES.get(key)
        if rt is None:
            rt = _build_runtime(server_id)
            _RUNTIMES[key] = rt
        return rt


def _phase_to_server_status(phase: str) -> str:
    if phase in {
        "provisioning",
        "probing",
        "mounting_drive",
        "bootstrapping_fizgig",
        "starting_fizgig",
        "opening_tunnel",
    }:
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
    return str(rt.status().get("phase") or "") in colab_runtime.ACTIVE_PHASES


def is_running_or_starting(server_id: str) -> bool:
    key = (_data_key(), server_id)
    with _LOCK:
        rt = _RUNTIMES.get(key)
    if rt is None:
        return False
    return str(rt.status().get("phase") or "") in {
        "provisioning",
        "probing",
        "mounting_drive",
        "bootstrapping_fizgig",
        "starting_fizgig",
        "opening_tunnel",
        "ready",
    }


def _serialize_usage_info(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    balance = raw.get("balance")
    rate_hourly = raw.get("rate_hourly")
    active_assignments = raw.get("active_assignments")
    raw_text = str(raw.get("raw") or "")
    if balance is None and rate_hourly is None and active_assignments is None and not raw_text:
        return None
    return {
        "balance": balance,
        "rateHourly": rate_hourly,
        "activeAssignments": active_assignments,
        "raw": raw_text,
    }


def _read_persisted_state(server_id: str) -> dict[str, Any]:
    state_path = get_data_dir() / "colab_runtime" / _safe_id(server_id) / colab_runtime.STATE_FILE
    if not state_path.is_file():
        return {}
    return colab_runtime.read_json(state_path, {}, expected_type=dict)


def attach_colab_runtime(server_dict: dict[str, Any]) -> dict[str, Any]:
    """Attach sanitized runtime metadata to a serialized Colab server dict."""
    if not isinstance(server_dict, dict) or server_dict.get("kind") != "colab":
        return server_dict

    sid = str(server_dict.get("id") or "")
    cfg = resolve_colab_config(server_dict, include_version=True)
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
        logs = [str(line) for line in (st.get("logs") or [])[-240:]]
        auto_stop_wait = st.get("auto_stop_wait")
        last_sync_at = st.get("last_sync_at")
        last_probe_at = st.get("last_probe_at")
        authenticated = st.get("authenticated")
        auth_hint = str(st.get("auth_hint") or "")
        session_url = str(st.get("session_url") or "")
        resources = dict(st.get("resources") or {}) if isinstance(st.get("resources"), dict) else {}
        usage = str(st.get("usage") or "")
        usage_info = st.get("usage_info") if isinstance(st.get("usage_info"), dict) else None
        active_sessions = [str(item) for item in (st.get("active_sessions") or [])]
        fizgig_ready = bool(st.get("fizgig_ready"))
        fizgig_url = str(st.get("fizgig_url") or "")
        tunnel_active = bool(st.get("tunnel_active"))
        drive_mounted = bool(st.get("drive_mounted"))
        drive_auth_waiting = bool(st.get("drive_auth_waiting"))
        keepalive = bool(st.get("keepalive"))
        keepalive_reason = str(st.get("keepalive_reason") or "")
    else:
        persisted = _read_persisted_state(sid)
        raw_phase = str(
            persisted.get("phase")
            or (
                "ready"
                if server_dict.get("status") == "online"
                else ("stopped" if cfg["configured"] else "unconfigured")
            )
        )
        was_interrupted = raw_phase in colab_runtime.ACTIVE_PHASES
        phase = (
            ("stopped" if cfg["configured"] else "unconfigured")
            if was_interrupted
            else raw_phase
        )
        if was_interrupted:
            detail = "后台服务已重启，上次启动任务已中断，请重新点击启动"
            if server_dict.get("status") in {"starting", "stopping"}:
                server_dict["status"] = "offline"
        else:
            detail = str(
                persisted.get("detail")
                or (cfg["config_error"] if not cfg["configured"] else "")
            )
        error = str(persisted.get("error") or "")
        device = str(persisted.get("device") or "")
        logs = [str(line) for line in (persisted.get("logs") or [])[-240:]]
        auto_stop_wait = None
        last_sync_at = persisted.get("last_sync_at")
        last_probe_at = persisted.get("last_probe_at")
        authenticated = persisted.get("authenticated")
        auth_hint = str(persisted.get("auth_hint") or "")
        session_url = str(persisted.get("session_url") or "")
        resources = (
            dict(persisted.get("resources") or {})
            if isinstance(persisted.get("resources"), dict)
            else {}
        )
        usage = str(persisted.get("usage") or "")
        usage_info = (
            dict(persisted["usage_info"])
            if isinstance(persisted.get("usage_info"), dict)
            else None
        )
        active_sessions = [str(item) for item in (persisted.get("active_sessions") or [])]
        fizgig_ready = bool(persisted.get("fizgig_ready"))
        fizgig_url = str(persisted.get("fizgig_url") or "")
        tunnel_active = fizgig_ready
        drive_mounted = bool(persisted.get("drive_mounted"))
        drive_auth_waiting = False
        keepalive = bool(persisted.get("keepalive"))
        keepalive_reason = str(persisted.get("keepalive_reason") or "")

    if probe:
        if server_dict.get("status") == "online" and probe.get("online"):
            if probe.get("device") and not device:
                device = str(probe["device"])
            if probe.get("detail") and not detail:
                detail = str(probe["detail"])
            if probe.get("resources") and not resources:
                resources = dict(probe["resources"])
            if probe.get("session_url") and not session_url:
                session_url = str(probe["session_url"])
        elif server_dict.get("status") == "offline":
            if phase == "ready":
                phase = "stopped" if cfg["configured"] else "unconfigured"
            if not probe.get("online"):
                device = ""
                resources = {}
                session_url = ""
                if probe.get("detail") and not error:
                    detail = str(probe["detail"])
        if "authenticated" in probe and probe.get("authenticated") is not None:
            authenticated = probe.get("authenticated")
        if probe.get("auth_hint"):
            auth_hint = str(probe["auth_hint"])
        if probe.get("usage") is not None and probe.get("usage") != "":
            usage = str(probe["usage"])
        if isinstance(probe.get("usage_info"), dict):
            usage_info = dict(probe["usage_info"])
        if isinstance(probe.get("active_sessions"), list):
            active_sessions = [str(item) for item in probe["active_sessions"]]
        if "fizgig_ready" in probe:
            fizgig_ready = bool(probe.get("fizgig_ready"))
            tunnel_active = fizgig_ready
        if probe.get("fizgig_url"):
            fizgig_url = str(probe["fizgig_url"])
        if "drive_mounted" in probe:
            drive_mounted = bool(probe.get("drive_mounted"))

    if phase in colab_runtime.ACTIVE_PHASES:
        server_dict["status"] = _phase_to_server_status(phase)

    device_matches = (
        colab_runtime.device_matches(cfg["accelerator"], device) if device else True
    )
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
        "lastSyncAt": int(float(last_sync_at) * 1000) if last_sync_at else None,
        "lastProbeAt": int(float(last_probe_at) * 1000) if last_probe_at else None,
        "cliResolved": str(cfg["cli_resolved"] or ""),
        "cliVersion": str(cfg["cli_version"] or ""),
        "authenticated": authenticated,
        "authHint": auth_hint,
        "sessionName": str(cfg["session_name"] or ""),
        "sessionUrl": session_url,
        "resources": resources,
        "usage": usage,
        "usageInfo": _serialize_usage_info(usage_info),
        "activeSessions": active_sessions,
        "fizgigEnabled": bool(cfg["fizgig_enabled"]),
        "fizgigReady": bool(fizgig_ready),
        "fizgigUrl": fizgig_url,
        "tunnelActive": bool(tunnel_active),
        "driveMounted": bool(drive_mounted),
        "driveAuthWaiting": bool(drive_auth_waiting),
        "driveCacheDir": str(cfg["drive_cache_dir"]),
        "keepalive": bool(keepalive),
        "keepaliveReason": keepalive_reason,
        "autoReleaseBlocked": bool(keepalive),
    }
    if server_dict.get("status") == "online" and cfg["cli_resolved"]:
        _maybe_refresh_usage_async(sid)
    return server_dict


def _maybe_refresh_usage_async(server_id: str) -> None:
    key = (_data_key(), server_id)
    now = time.monotonic()
    with _LOCK:
        last = _USAGE_REFRESH_AT.get(key, 0.0)
        if now - last < _USAGE_REFRESH_INTERVAL_SEC:
            return
        _USAGE_REFRESH_AT[key] = now

    def _run() -> None:
        try:
            refresh_colab_sessions(server_id)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=_run, name=f"lf-colab-usage-{server_id}", daemon=True).start()


def _ensure_watcher(server_id: str, rt: colab_runtime.ColabRuntime) -> None:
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
                    session_url = str(st.get("session_url") or "")
                    fizgig_url = str(st.get("fizgig_url") or "")
                    fizgig_ready = bool(st.get("fizgig_ready"))
                    drive_mounted = bool(st.get("drive_mounted"))
                    drive_auth_waiting = bool(st.get("drive_auth_waiting"))
                    st_logs = st.get("logs") or []
                    logs_len = len(st_logs)
                    last_log = str(st_logs[-1]) if st_logs else ""
                    sig = (
                        phase,
                        detail,
                        error,
                        device,
                        session_url,
                        fizgig_url,
                        fizgig_ready,
                        drive_auth_waiting,
                        logs_len,
                        last_log,
                    )
                    next_status = _phase_to_server_status(phase)

                    srv_name = server_id
                    cfg_accel = str(st.get("accelerator") or "")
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
                                target_url = fizgig_url if (fizgig_ready and fizgig_url) else session_url
                                if target_url.startswith(("http://", "https://")):
                                    conn.execute(
                                        "UPDATE servers SET status = ?, url = ? WHERE id = ?",
                                        (next_status, target_url, server_id),
                                    )
                                else:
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
                                serialized = attach_colab_runtime(serialize_server(upd))
                                srv_name = serialized["name"]
                        if serialized is not None:
                            event_bus.publish("server.updated", {"server": serialized})
                        # Mirror status to linked standalone Fizgig servers
                        linked_fz_rows = find_linked_fizgig_servers(server_id)
                        if linked_fz_rows:
                            mirror_updates: list[dict[str, Any]] = []
                            with get_server_conn() as conn:
                                for fz in linked_fz_rows:
                                    fz_id = str(fz["id"])
                                    fz_target_url = (
                                        fizgig_url
                                        if (next_status == "online" and fizgig_ready and fizgig_url.startswith(("http://", "https://")))
                                        else ""
                                    )
                                    if fz_target_url:
                                        conn.execute(
                                            "UPDATE servers SET status = ?, url = ? WHERE id = ?",
                                            (next_status, fz_target_url, fz_id),
                                        )
                                    else:
                                        conn.execute(
                                            "UPDATE servers SET status = ?, latency_ms = NULL WHERE id = ?",
                                            (next_status, fz_id),
                                        )
                                    fupd = conn.execute("SELECT * FROM servers WHERE id = ?", (fz_id,)).fetchone()
                                    if fupd:
                                        mirror_updates.append(attach_linked_colab_runtime(serialize_server(fupd)))
                            for mitem in mirror_updates:
                                event_bus.publish("server.updated", {"server": mitem})

                    if phase not in colab_runtime.ACTIVE_PHASES:
                        if phase == "ready":
                            with _LOCK:
                                _PROBE_CACHE[key] = {
                                    "online": True,
                                    "device": device,
                                    "detail": detail,
                                    "resources": dict(st.get("resources") or {}),
                                    "authenticated": st.get("authenticated"),
                                    "auth_hint": str(st.get("auth_hint") or ""),
                                    "usage": str(st.get("usage") or ""),
                                    "usage_info": st.get("usage_info"),
                                    "active_sessions": list(st.get("active_sessions") or []),
                                    "session_url": session_url,
                                    "fizgig_ready": fizgig_ready,
                                    "fizgig_url": fizgig_url,
                                    "drive_mounted": drive_mounted,
                                }
                            if device and cfg_accel and not colab_runtime.device_matches(cfg_accel, device):
                                event_bus.publish(
                                    "toast",
                                    {
                                        "message": (
                                            f"{srv_name} 已就绪，但实际设备为 {device}（配置为 {cfg_accel}）；"
                                            "请先「停止释放」再按新规格重新申请"
                                        )
                                    },
                                )
                            else:
                                suffix = f"（{device}）" if device else ""
                                event_bus.publish("toast", {"message": f"{srv_name} 已就绪{suffix}"})
                        elif phase == "stopped":
                            with _LOCK:
                                _PROBE_CACHE[key] = {
                                    "online": False,
                                    "device": "",
                                    "detail": detail,
                                    "resources": {},
                                    "authenticated": st.get("authenticated"),
                                    "auth_hint": str(st.get("auth_hint") or ""),
                                    "usage": str(st.get("usage") or ""),
                                    "usage_info": st.get("usage_info"),
                                    "active_sessions": list(st.get("active_sessions") or []),
                                    "session_url": "",
                                }
                            event_bus.publish(
                                "toast", {"message": f"{srv_name} 已停止并释放 Colab 算力"}
                            )
                        elif phase == "error":
                            with _LOCK:
                                _PROBE_CACHE[key] = {
                                    "online": False,
                                    "device": "",
                                    "detail": error or detail,
                                    "resources": {},
                                    "authenticated": st.get("authenticated"),
                                    "auth_hint": str(st.get("auth_hint") or ""),
                                    "usage": str(st.get("usage") or ""),
                                    "usage_info": st.get("usage_info"),
                                    "active_sessions": list(st.get("active_sessions") or []),
                                    "session_url": "",
                                }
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
            target=_watch, name=f"colab-watch-{server_id}", daemon=True
        )
        _WATCHERS[key] = thread
        thread.start()


def probe_colab(server_id: str) -> dict[str, Any]:
    """Run synchronous Colab CLI + auth + session resource probe for /test."""
    srv = _load_colab_server(server_id)
    if is_active(server_id):
        serialized = attach_colab_runtime(serialize_server(srv))
        rt_info = serialized.get("runtime") or {}
        event_bus.publish(
            "toast",
            {"message": f"节点“{serialized['name']}”正在操作中：{rt_info.get('detail') or serialized['status']}"},
        )
        return serialized

    rt = get_runtime(server_id)
    result = rt.probe()
    ok = bool(result.get("online"))
    latency_ms = result.get("latency_ms")
    device = str(result.get("device") or "")
    detail = str(result.get("detail") or "")
    session_url = str(result.get("session_url") or "")
    authenticated = result.get("authenticated")
    next_status = "online" if ok else "offline"

    key = (_data_key(), server_id)
    with _LOCK:
        _PROBE_CACHE[key] = dict(result)

    with get_server_conn() as conn:
        if ok and session_url.startswith("https://"):
            conn.execute(
                "UPDATE servers SET status = ?, latency_ms = ?, url = ? WHERE id = ?",
                (next_status, latency_ms, session_url, server_id),
            )
        else:
            conn.execute(
                "UPDATE servers SET status = ?, latency_ms = ? WHERE id = ?",
                (next_status, latency_ms, server_id),
            )
        upd = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()

    serialized = attach_colab_runtime(serialize_server(upd))
    event_bus.publish("server.updated", {"server": serialized})
    rt_info = serialized.get("runtime") or {}
    cfg_accel = str((serialized.get("config") or {}).get("accelerator") or serialized.get("gpu") or "")
    if ok and device and not rt_info.get("deviceMatches", True):
        event_bus.publish(
            "toast",
            {
                "message": (
                    f"节点“{serialized['name']}”在线（{latency_ms}ms），"
                    f"但实际设备为 {device}（配置为 {cfg_accel}）；"
                    "请先「停止释放」再「唤醒启动」按新规格重新申请"
                )
            },
        )
    elif ok:
        suffix = f" · {device}" if device else ""
        event_bus.publish(
            "toast",
            {"message": f"节点“{serialized['name']}”连接正常（{latency_ms}ms{suffix}）"},
        )
    elif authenticated is False:
        event_bus.publish(
            "toast",
            {"message": f"节点“{serialized['name']}”尚未登录 Colab，请先在终端完成认证"},
        )
    else:
        event_bus.publish(
            "toast",
            {"message": f"节点“{serialized['name']}”当前离线（{detail or '未运行'}）"},
        )
    return serialized


def start_colab(server_id: str) -> dict[str, Any]:
    srv = _load_colab_server(server_id)
    cfg = resolve_colab_config(srv)
    if not cfg["configured"]:
        raise colab_runtime.ColabRuntimeError(
            f"Colab 启动配置不完整：{cfg['config_error']}"
        )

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
    serialized = attach_colab_runtime(serialize_server(upd))
    _ensure_watcher(server_id, rt)
    event_bus.publish("server.updated", {"server": serialized})
    event_bus.publish(
        "toast",
        {"message": f"正在申请 {serialized['name']}（算力: {cfg['accelerator']}）…"},
    )
    return serialized


def stop_colab(server_id: str) -> dict[str, Any]:
    srv = _load_colab_server(server_id)
    cfg = resolve_colab_config(srv)
    if not cfg["cli_resolved"]:
        raise colab_runtime.ColabRuntimeError(
            "未找到可执行的 Colab CLI，无法停止远端会话"
        )

    rt = get_runtime(server_id)
    rt.stop()

    with get_server_conn() as conn:
        conn.execute(
            "UPDATE servers SET status = 'stopping', latency_ms = NULL WHERE id = ?",
            (server_id,),
        )
        upd = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
    serialized = attach_colab_runtime(serialize_server(upd))
    _ensure_watcher(server_id, rt)
    event_bus.publish("server.updated", {"server": serialized})
    event_bus.publish(
        "toast",
        {"message": f"正在停止 {serialized['name']} 并释放 Colab 算力…"},
    )
    return serialized


def set_colab_keepalive(server_id: str, enabled: bool, reason: str = "") -> dict[str, Any]:
    """Persist whether auto-release must leave this Colab VM running."""
    srv = _load_colab_server(server_id)
    rt = get_runtime(server_id)
    rt.set_keepalive(bool(enabled), reason)
    serialized = attach_colab_runtime(serialize_server(srv))
    event_bus.publish("server.updated", {"server": serialized})
    for fz in find_linked_fizgig_servers(server_id):
        fz_id = str(fz.get("id") or "")
        if not fz_id:
            continue
        with get_server_conn() as conn:
            fz_row = conn.execute("SELECT * FROM servers WHERE id = ?", (fz_id,)).fetchone()
        if fz_row is not None:
            fz_ser = attach_linked_colab_runtime(serialize_server(fz_row))
            event_bus.publish("server.updated", {"server": fz_ser})
    return serialized


def _apply_session_snapshot(server_id: str, snap: dict[str, Any]) -> dict[str, Any]:
    key = (_data_key(), server_id)
    with _LOCK:
        cached = _PROBE_CACHE.get(key)
        if isinstance(cached, dict):
            updated_probe = dict(cached)
            updated_probe["active_sessions"] = list(snap.get("active_sessions") or [])
            if snap.get("usage"):
                updated_probe["usage"] = snap["usage"]
            if snap.get("usage_info") is not None:
                updated_probe["usage_info"] = snap["usage_info"]
            _PROBE_CACHE[key] = updated_probe
    srv = _load_colab_server(server_id)
    serialized = attach_colab_runtime(serialize_server(srv))
    event_bus.publish("server.updated", {"server": serialized})
    for fz in find_linked_fizgig_servers(server_id):
        fz_id = str(fz.get("id") or "")
        if not fz_id:
            continue
        with get_server_conn() as conn:
            fz_row = conn.execute("SELECT * FROM servers WHERE id = ?", (fz_id,)).fetchone()
        if fz_row is not None:
            fz_ser = attach_linked_colab_runtime(serialize_server(fz_row))
            event_bus.publish("server.updated", {"server": fz_ser})
    return serialized


def refresh_colab_sessions(server_id: str) -> dict[str, Any]:
    """Query live `colab sessions` + `colab usage` and broadcast updated server state."""
    srv = _load_colab_server(server_id)
    cfg = resolve_colab_config(srv)
    if not cfg["cli_resolved"]:
        raise colab_runtime.ColabRuntimeError("未找到可执行的 Colab CLI")
    rt = get_runtime(server_id)
    snap = rt.refresh_sessions()
    return _apply_session_snapshot(server_id, snap)


def adopt_colab_session(server_id: str, endpoint: str) -> dict[str, Any]:
    """Adopt a Colab assignment requested on the Colab website and start using it."""
    srv = _load_colab_server(server_id)
    cfg = resolve_colab_config(srv)
    if not cfg["cli_resolved"]:
        raise colab_runtime.ColabRuntimeError("未找到可执行的 Colab CLI")
    target = colab_runtime.parse_session_endpoint(endpoint) or str(endpoint or "").strip()
    if not target:
        raise colab_runtime.ColabRuntimeError("未指定要接管的 Colab 会话 ID")
    if is_running_or_starting(server_id):
        raise colab_runtime.ColabRuntimeError(
            "当前 Colab 节点正在运行或启动中，请先停止释放后再接管其他会话"
        )
    rt = get_runtime(server_id)
    adopted = rt.adopt_session(target)
    key = (_data_key(), server_id)
    with _LOCK:
        _PROBE_CACHE.pop(key, None)
    event_bus.publish(
        "toast",
        {"message": f"已接管网页申请的 Colab 会话 {target}，正在连接并部署…"},
    )
    result = start_colab(server_id)
    result = attach_colab_runtime(result)
    result.setdefault("runtime", {})
    if isinstance(result.get("runtime"), dict):
        result["runtime"]["adoptedEndpoint"] = str(adopted.get("endpoint") or target)
    return result


def stop_colab_session(server_id: str, endpoint: str) -> dict[str, Any]:
    """Terminate any Colab session/endpoint via `colab stop -s <endpoint>` and refresh."""
    srv = _load_colab_server(server_id)
    cfg = resolve_colab_config(srv)
    if not cfg["cli_resolved"]:
        raise colab_runtime.ColabRuntimeError("未找到可执行的 Colab CLI")
    rt = get_runtime(server_id)
    target = colab_runtime.parse_session_endpoint(endpoint) or str(endpoint or "").strip()
    snap = rt.stop_remote_session(target)
    serialized = _apply_session_snapshot(server_id, snap)
    event_bus.publish("toast", {"message": f"已终止 Colab 会话：{target}"})
    return serialized


def confirm_drive_auth(server_id: str) -> dict[str, Any]:
    """Continue a waiting interactive `colab drivemount` after browser consent."""
    srv = _load_colab_server(server_id)
    rt = get_runtime(server_id)
    ok = rt.confirm_drive_auth()
    serialized = attach_colab_runtime(serialize_server(srv))
    event_bus.publish("server.updated", {"server": serialized})
    if ok:
        event_bus.publish("toast", {"message": "已确认 Google Drive 授权，继续挂载…"})
    else:
        event_bus.publish("toast", {"message": "当前没有等待中的 Google Drive 授权提示"})
    return serialized


def remove_runtime(server_id: str) -> None:
    key = (_data_key(), server_id)
    with _LOCK:
        _PROBE_CACHE.pop(key, None)
        _WATCHERS.pop(key, None)
        rt = _RUNTIMES.pop(key, None)
    if rt is not None:
        rt.stop_monitor()


def attach_linked_colab_runtime(server_dict: dict[str, Any]) -> dict[str, Any]:
    """Attach linked Colab runtime status to a Colab-backed standalone Fizgig server."""
    if not isinstance(server_dict, dict) or server_dict.get("kind") != "fizgig":
        return server_dict
    cf = _parse_fizgig_colab_section(server_dict)
    if not cf:
        return server_dict
    colab_id = str(cf.get("colab_server_id") or "").strip()
    if not colab_id:
        return server_dict
    try:
        colab_row = _load_colab_server(colab_id)
    except KeyError:
        return {
            **server_dict,
            "runtime": {
                "configured": False,
                "configError": f"绑定的 Colab 实例不存在（{colab_id}）",
                "phase": "unconfigured",
                "detail": "请重新选择绑定的 Google Colab 实例",
                "error": "",
                "device": "",
                "deviceMatches": True,
                "logs": [],
                "colabServerId": colab_id,
                "colabServerName": "",
                "fizgigEnabled": True,
                "fizgigReady": False,
            },
        }
    colab_with_rt = attach_colab_runtime(serialize_server(colab_row))
    rt = dict(colab_with_rt.get("runtime") or {})
    rt["colabServerId"] = colab_id
    rt["colabServerName"] = str(colab_row.get("name") or "")
    rt["fizgigEnabled"] = True
    return {**server_dict, "runtime": rt}


def find_colab_server_for_training(server_id: str | None) -> dict[str, Any] | None:
    """Return the linked Colab server for either a Colab-backed Fizgig server or legacy Colab server."""
    sid = str(server_id or "").strip()
    if not sid:
        return None
    with get_server_conn() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id = ?", (sid,)).fetchone()
    if not row:
        return None
    item = dict(row)
    kind = str(item.get("kind") or "")
    if kind == "fizgig":
        cf = _parse_fizgig_colab_section(item)
        colab_id = str((cf or {}).get("colab_server_id") or "").strip()
        if not colab_id:
            return None
        try:
            return _load_colab_server(colab_id)
        except KeyError:
            return None
    if kind == "colab":
        cfg = resolve_colab_config(item)
        return item if cfg.get("fizgig_enabled") else None
    return None


def sync_hf_token_to_colab(server_id: str, token: str) -> dict[str, Any]:
    """Push HF token to a running Colab VM as a 0600 file via `colab upload`."""
    rt = get_runtime(server_id)
    return rt.sync_hf_token(token)


def ensure_status_sync() -> None:
    """Start the lightweight background session/usage sync loop once."""
    global _STATUS_SYNC_THREAD
    with _STATUS_SYNC_LOCK:
        if _STATUS_SYNC_THREAD is not None and _STATUS_SYNC_THREAD.is_alive():
            return
        _STATUS_SYNC_STOP.clear()
        _STATUS_SYNC_THREAD = threading.Thread(
            target=_status_sync_loop, name="colab-status-sync", daemon=True
        )
        _STATUS_SYNC_THREAD.start()


def _status_sync_loop() -> None:
    if _STATUS_SYNC_STOP.wait(_STATUS_SYNC_FIRST_DELAY):
        return
    while not _STATUS_SYNC_STOP.is_set():
        try:
            _status_sync_tick()
        except Exception:  # noqa: BLE001
            pass
        if _STATUS_SYNC_STOP.wait(_STATUS_SYNC_INTERVAL):
            return


def _status_sync_tick() -> None:
    try:
        with get_server_conn() as conn:
            rows = conn.execute("SELECT * FROM servers WHERE kind = 'colab'").fetchall()
    except Exception:  # noqa: BLE001
        return
    for row in rows:
        item = dict(row)
        sid = str(item.get("id") or "")
        if not sid:
            continue
        try:
            cfg = resolve_colab_config(item)
        except Exception:  # noqa: BLE001
            continue
        if not cfg.get("cli_resolved"):
            continue
        key = (_data_key(), sid)
        with _LOCK:
            rt = _RUNTIMES.get(key)
        if rt is None:
            try:
                rt = get_runtime(sid)
            except Exception:  # noqa: BLE001
                continue
        try:
            phase = str(rt.status().get("phase") or "")
        except Exception:  # noqa: BLE001
            phase = ""
        if phase in colab_runtime.ACTIVE_PHASES:
            continue
        try:
            refresh_colab_sessions(sid)
        except Exception:  # noqa: BLE001
            continue


def reset_all() -> None:
    with _LOCK:
        runtimes = list(_RUNTIMES.values())
        _RUNTIMES.clear()
        _WATCHERS.clear()
        _PROBE_CACHE.clear()
        _CLI_VERSION_CACHE.clear()
    for rt in runtimes:
        rt.stop_monitor()
