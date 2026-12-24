"""Server instance registry, real HTTP probes, and GPU lifecycle hooks."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Any
import uuid

import requests

from ldp import colab_runtime, gpu_catalog, modal_runtime
from ldp.fizgig import FizgigClient, FizgigError

from ..config import servers_db_path
from ..db import (
    deep_merge_dicts,
    default_server_config,
    get_server_conn,
    serialize_server,
)
from ..events import event_bus
from . import colab_manager, modal_bridge, modal_manager

# Probe hysteresis. A single failed HTTP probe must not flip a healthy node to
# offline: Colab tunnels blip while the VM bootstraps, while a large dataset
# upload saturates the tunnel, and while Colab's own tunnel handshake jitters.
# Each blip used to persist "offline" and publish a server.updated, which made
# the UI flicker between 在线/离线 and made training actions treat the node as
# unreachable. Going offline now needs this many consecutive failures; going
# online still happens on the first success.
_PROBE_FAIL_THRESHOLD = 3
_PROBE_TIMEOUT_SECONDS = 4.0
# server_id -> consecutive failed probes. Process-local on purpose: a backend
# restart clears it, which only costs one extra probe before a node may go
# offline again.
_PROBE_FAILURES: dict[str, int] = {}


def _record_probe_result(server_id: str, online: bool) -> str:
    """Track consecutive probe failures; return the status to persist.

    ``online=True`` clears the counter, so recovery stays immediate. A failure
    below the threshold returns ``"flapping"`` so the caller keeps the node's
    last known status instead of declaring it offline.
    """
    if online:
        _PROBE_FAILURES.pop(server_id, None)
        return "online"
    failures = _PROBE_FAILURES.get(server_id, 0) + 1
    _PROBE_FAILURES[server_id] = failures
    if failures < _PROBE_FAIL_THRESHOLD:
        return "flapping"
    return "offline"


def _attach_runtime(server_dict: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(server_dict, dict):
        return server_dict
    kind = server_dict.get("kind")
    if kind == "modal":
        return modal_manager.attach_modal_runtime(server_dict)
    if kind == "colab":
        return colab_manager.attach_colab_runtime(server_dict)
    if kind == "fizgig":
        return colab_manager.attach_linked_colab_runtime(server_dict)
    return server_dict


def _bearer_header(token: str | None) -> dict[str, str] | None:
    raw = str(token or "").strip()
    if not raw:
        return None
    val = raw if raw.lower().startswith("bearer ") else f"Bearer {raw}"
    return {"Authorization": val}


def _chmod_db_private() -> None:
    try:
        target = servers_db_path()
        if target.exists():
            os.chmod(target, 0o600)
    except OSError:
        pass


def _format_gpu_display(gpu_value: str | None) -> str | None:
    text = str(gpu_value or "").strip()
    if not text:
        return None
    if "(" in text:
        return text
    entry = gpu_catalog.gpu(text)
    if entry:
        vram = int(entry.vram_gb) if float(entry.vram_gb).is_integer() else entry.vram_gb
        return f"{entry.id} ({vram}GB)"
    return text


def _short_gpu_from_display(gpu_value: str | None) -> str:
    text = str(gpu_value or "").strip()
    if not text:
        return "L40S"
    head = text.split("(")[0].strip()
    return head.split()[0].strip() if head else "L40S"


def list_servers() -> list[dict[str, Any]]:
    colab_manager.ensure_status_sync()
    with get_server_conn() as conn:
        rows = conn.execute("SELECT * FROM servers ORDER BY created_at ASC").fetchall()
        return [_attach_runtime(serialize_server(r)) for r in rows]


def _probe_url(kind: str, base_url: str) -> list[str]:
    clean = (base_url or "").strip().rstrip("/")
    if not clean:
        return []
    if kind == "comfyui":
        return [f"{clean}/system_stats", clean]
    if kind == "caption":
        if clean.endswith("/v1"):
            return [f"{clean}/models", clean]
        return [f"{clean}/v1/models", f"{clean}/models", clean]
    if kind == "fizgig":
        return [f"{clean}/api/version", clean]
    return [clean]


def _probe_modal_endpoint(
    url: str, token: str, timeout: float = 8.0, *, server_id: str = ""
) -> tuple[bool, int | None, str, str]:
    clean = (url or "").strip().rstrip("/")
    if not clean:
        return False, None, "", "未配置 Modal Web URL"
    t0 = time.perf_counter()
    try:
        client = modal_bridge.build_modal_probe_client(
            clean,
            token,
            server_id=server_id,
            reason="user_probe",
            timeout=timeout,
            client_cls=FizgigClient,
        )
        client.schema()
        elapsed = max(1, int(round((time.perf_counter() - t0) * 1000)))
        device = ""
        try:
            stats = client.stats()
            device = str(stats.get("device_name") or "").strip()
        except FizgigError:
            device = ""
        detail = f"Fizgig 已就绪{(' · ' + device) if device else ''}"
        return True, elapsed, device, detail
    except FizgigError as exc:
        return False, None, "", str(exc)


def test_server(server_id: str) -> dict[str, Any]:
    with get_server_conn() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        if not row:
            raise KeyError(f"Server not found: {server_id}")
        srv = dict(row)

    if srv["kind"] == "fizgig":
        linked_colab = colab_manager.find_colab_server_for_training(server_id)
        if linked_colab is not None:
            colab_id = str(linked_colab["id"])
            colab_ser = colab_manager.probe_colab(colab_id)
            rt = colab_ser.get("runtime") or {}
            next_status = (
                "online"
                if (colab_ser.get("status") == "online" and rt.get("fizgigReady"))
                else str(colab_ser.get("status") or "offline")
            )
            with get_server_conn() as conn:
                conn.execute(
                    "UPDATE servers SET status = ?, latency_ms = ? WHERE id = ?",
                    (next_status, colab_ser.get("latencyMs"), server_id),
                )
                upd = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
            serialized = _attach_runtime(serialize_server(upd))
            event_bus.publish("server.updated", {"server": serialized})
            return serialized

    if srv["kind"] == "colab":
        return colab_manager.probe_colab(server_id)

    if srv["kind"] == "modal":
        if modal_manager.is_active(server_id):
            serialized = modal_manager.attach_modal_runtime(serialize_server(srv))
            rt = serialized.get("runtime") or {}
            event_bus.publish(
                "toast",
                {"message": f"节点“{serialized['name']}”正在操作中：{rt.get('detail') or serialized['status']}"},
            )
            return serialized

        activity = modal_manager.inspect_modal_activity(server_id)
        app_state = str(activity.get("app_state") or "")
        checked = bool(activity.get("checked"))
        active_count = max(
            int(activity.get("tasks") or 0),
            int(activity.get("active_containers") or 0),
        )
        if activity.get("has_active_containers"):
            url, token = modal_manager.resolve_modal_auth(server_id)
            ok, latency_ms, device, detail = _probe_modal_endpoint(
                url, token, server_id=server_id
            )
            skipped_http = False
            recorded_containers: int | None = active_count
        else:
            ok = False
            latency_ms = None
            device = ""
            detail = str(
                activity.get("detail")
                or "Modal App 当前无活跃容器；已跳过 HTTP 探测以免唤醒 GPU"
            )
            skipped_http = True
            recorded_containers = 0 if checked else None

        next_status = "online" if ok else "offline"
        with get_server_conn() as conn:
            conn.execute(
                "UPDATE servers SET status = ?, latency_ms = ? WHERE id = ?",
                (next_status, latency_ms, server_id),
            )
            upd = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        modal_manager.record_probe_result(
            server_id,
            online=ok,
            device=device,
            detail=detail,
            app_state=app_state,
            active_containers=recorded_containers,
            skipped_http_probe=skipped_http,
        )
        serialized = modal_manager.attach_modal_runtime(serialize_server(upd))
        event_bus.publish("server.updated", {"server": serialized})
        rt = serialized.get("runtime") or {}
        cfg_gpu = str((serialized.get("config") or {}).get("gpu") or serialized.get("gpu") or "")
        if ok and device and not rt.get("deviceMatches", True):
            event_bus.publish(
                "toast",
                {
                    "message": (
                        f"节点“{serialized['name']}”在线（{latency_ms}ms），"
                        f"但容器实际 GPU 为 {device}（配置为 {cfg_gpu}）；"
                        "请先「停止释放」再「唤醒启动」按新规格重新部署"
                    )
                },
            )
        elif ok:
            suffix = f" · {device}" if device else ""
            event_bus.publish(
                "toast",
                {"message": f"节点“{serialized['name']}”连接正常（{latency_ms}ms{suffix}）"},
            )
        elif skipped_http:
            event_bus.publish(
                "toast",
                {"message": f"节点“{serialized['name']}”当前休眠/离线：{detail}"},
            )
        else:
            event_bus.publish(
                "toast",
                {"message": f"节点“{serialized['name']}”当前离线（{detail or '不可达'}）"},
            )
        return serialized

    try:
        cfg_raw = json.loads(srv.get("config_json") or "{}")
    except ValueError:
        cfg_raw = {}
    probe_target = srv["url"]
    if srv["kind"] == "fizgig" and isinstance(cfg_raw, dict):
        health_url = str((cfg_raw.get("launcher") or {}).get("health_url") or "").strip()
        if health_url:
            probe_target = health_url
    if modal_bridge.is_modal_url(probe_target):
        linked_modal = modal_manager.find_modal_server_for_url(probe_target)
        skip_reason = ""
        if linked_modal is not None:
            activity = modal_manager.inspect_modal_activity(str(linked_modal["id"]))
            if not activity.get("has_active_containers"):
                skip_reason = str(
                    activity.get("detail")
                    or "无活跃 Modal 容器，已跳过 HTTP 探测以免唤醒 GPU"
                )
        elif not modal_bridge.has_active_job(server_id, probe_target):
            skip_reason = "指向 Modal 地址但未关联可用的 Modal CLI，已跳过 HTTP 探测以免唤醒 GPU"
        if skip_reason:
            with get_server_conn() as conn:
                conn.execute(
                    "UPDATE servers SET status = 'offline', latency_ms = NULL WHERE id = ?",
                    (server_id,),
                )
                upd = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
            serialized = _attach_runtime(serialize_server(upd))
            event_bus.publish("server.updated", {"server": serialized})
            event_bus.publish(
                "toast",
                {"message": f"节点“{serialized['name']}”当前无活跃 Modal 容器（{skip_reason}）"},
            )
            return serialized
    urls = _probe_url(srv["kind"], probe_target)
    headers = _bearer_header(srv.get("auth_token"))
    is_online = False
    latency_ms: int | None = None
    last_http_status: int | None = None

    for probe in urls:
        t0 = time.perf_counter()
        try:
            resp = modal_bridge.http_get(
                probe,
                reason="user_probe",
                server_id=server_id,
                timeout=_PROBE_TIMEOUT_SECONDS,
                headers=headers,
            )
            elapsed = max(1, int(round((time.perf_counter() - t0) * 1000)))
            if 200 <= resp.status_code < 300:
                is_online = True
                latency_ms = elapsed
                break
            last_http_status = resp.status_code
        except (requests.RequestException, FizgigError):
            continue

    next_status = _record_probe_result(server_id, is_online)
    flapping = next_status == "flapping"
    if flapping:
        # Keep the previously persisted status; only record that the probe failed.
        next_status = str(srv.get("status") or "offline")
    with get_server_conn() as conn:
        conn.execute(
            "UPDATE servers SET status = ?, latency_ms = ? WHERE id = ?",
            (next_status, latency_ms, server_id),
        )
        upd = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()

    serialized = _attach_runtime(serialize_server(upd))
    event_bus.publish("server.updated", {"server": serialized})
    if is_online:
        event_bus.publish(
            "toast",
            {"message": f"节点“{serialized['name']}”连接正常（{latency_ms}ms）"},
        )
    else:
        if flapping:
            event_bus.publish(
                "toast",
                {
                    "message": (
                        f"节点“{serialized['name']}”探测抖动"
                        f"（{_PROBE_FAILURES.get(server_id, 0)}/{_PROBE_FAIL_THRESHOLD} 次失败），"
                        "暂保持在线状态"
                    )
                },
            )
        else:
            if last_http_status in (401, 403):
                reason = f"HTTP {last_http_status} 鉴权失败"
            elif last_http_status is not None:
                reason = f"HTTP {last_http_status}"
            else:
                reason = "已标记离线"
            event_bus.publish(
                "toast",
                {"message": f"节点“{serialized['name']}”当前不可达（{reason}）"},
            )
    return serialized


def toggle_power(server_id: str) -> dict[str, Any]:
    with get_server_conn() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        if not row:
            raise KeyError(f"Server not found: {server_id}")
        srv = dict(row)

    if srv["kind"] == "fizgig":
        linked_colab = colab_manager.find_colab_server_for_training(server_id)
        if linked_colab is not None:
            colab_id = str(linked_colab["id"])
            if srv["status"] in ("online", "starting") or colab_manager.is_running_or_starting(colab_id):
                try:
                    colab_ser = colab_manager.stop_colab(colab_id)
                except colab_runtime.ColabRuntimeError as exc:
                    event_bus.publish("toast", {"message": f"停止失败：{exc}"})
                    raise
            else:
                try:
                    colab_ser = colab_manager.start_colab(colab_id)
                except colab_runtime.ColabRuntimeError as exc:
                    event_bus.publish("toast", {"message": f"启动失败：{exc}"})
                    raise
            with get_server_conn() as conn:
                conn.execute(
                    "UPDATE servers SET status = ?, latency_ms = NULL WHERE id = ?",
                    (colab_ser.get("status") or "offline", server_id),
                )
                upd = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
            serialized = _attach_runtime(serialize_server(upd))
            event_bus.publish("server.updated", {"server": serialized})
            return serialized

    if srv["kind"] == "colab":
        if srv["status"] in ("online", "starting") or colab_manager.is_running_or_starting(server_id):
            try:
                return colab_manager.stop_colab(server_id)
            except colab_runtime.ColabRuntimeError as exc:
                event_bus.publish("toast", {"message": f"停止失败：{exc}"})
                raise
        try:
            return colab_manager.start_colab(server_id)
        except colab_runtime.ColabRuntimeError as exc:
            event_bus.publish("toast", {"message": f"启动失败：{exc}"})
            raise

    if srv["kind"] == "modal":
        if srv["status"] in ("online", "starting") or modal_manager.is_running_or_starting(server_id):
            try:
                return modal_manager.stop_modal(server_id)
            except modal_runtime.ModalRuntimeError as exc:
                event_bus.publish("toast", {"message": f"停止失败：{exc}"})
                raise
        try:
            return modal_manager.start_modal(server_id)
        except modal_runtime.ModalRuntimeError as exc:
            event_bus.publish("toast", {"message": f"启动失败：{exc}"})
            raise

    turning_on = srv["status"] == "offline"
    next_status = "online" if turning_on else "offline"
    latency = 42 if turning_on else None
    with get_server_conn() as conn:
        conn.execute(
            "UPDATE servers SET status = ?, latency_ms = ? WHERE id = ?",
            (next_status, latency, server_id),
        )
        upd = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()

    serialized = _attach_runtime(serialize_server(upd))
    event_bus.publish("server.updated", {"server": serialized})
    event_bus.publish(
        "toast",
        {
            "message": f"{serialized['name']} 已{'唤醒上线' if turning_on else '停止并释放'}"
        },
    )
    return serialized


def release_server(server_id: str) -> dict[str, Any]:
    """Force-stop and release remote compute session even when local status is offline."""
    with get_server_conn() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        if not row:
            raise KeyError(f"Server not found: {server_id}")
        srv = dict(row)

    if srv["kind"] == "colab":
        try:
            return colab_manager.stop_colab(server_id)
        except colab_runtime.ColabRuntimeError as exc:
            event_bus.publish("toast", {"message": f"释放失败：{exc}"})
            raise

    if srv["kind"] == "fizgig":
        linked_colab = colab_manager.find_colab_server_for_training(server_id)
        if linked_colab is not None:
            colab_ser = colab_manager.stop_colab(str(linked_colab["id"]))
            with get_server_conn() as conn:
                conn.execute(
                    "UPDATE servers SET status = ?, latency_ms = NULL WHERE id = ?",
                    (colab_ser.get("status") or "stopping", server_id),
                )
                upd = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
            serialized = _attach_runtime(serialize_server(upd))
            event_bus.publish("server.updated", {"server": serialized})
            return serialized

    if srv["kind"] == "modal":
        return modal_manager.stop_modal(server_id)

    return toggle_power(server_id)


def select_server(server_id: str) -> list[dict[str, Any]]:
    with get_server_conn() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        if not row:
            raise KeyError(f"Server not found: {server_id}")
        kind = row["kind"]
        conn.execute("UPDATE servers SET active = 0 WHERE kind = ?", (kind,))
        conn.execute("UPDATE servers SET active = 1 WHERE id = ?", (server_id,))
        rows = conn.execute("SELECT * FROM servers ORDER BY created_at ASC").fetchall()
    result = [_attach_runtime(serialize_server(r)) for r in rows]
    for s in result:
        if s["kind"] == kind:
            event_bus.publish("server.updated", {"server": s})
    return result


def add_server(
    *,
    kind: str,
    name: str,
    url: str,
    gpu: str | None = None,
    model_name: str | None = None,
    auto_stop_idle: bool | None = None,
    token: str | None = None,
    password: str | None = None,
    activate: bool = True,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    srv_id = f"srv-{uuid.uuid4().hex[:10]}"
    now_ms = int(time.time() * 1000)
    clean_token = (token or "").strip() or None
    token_set = 1 if clean_token else 0
    clean_password = (password or "").strip() or None
    password_set = 1 if clean_password else 0

    cfg_in = config if isinstance(config, dict) else {}
    resolved_gpu = (gpu or "").strip() or None
    if not resolved_gpu and kind == "modal" and cfg_in.get("gpu"):
        resolved_gpu = _format_gpu_display(str(cfg_in.get("gpu")))
    if kind == "colab":
        accel_source = cfg_in.get("accelerator") or resolved_gpu or colab_runtime.DEFAULT_ACCELERATOR
        resolved_gpu = colab_runtime.format_accelerator_display(accel_source)

    if auto_stop_idle is not None:
        stop_idle_val = int(bool(auto_stop_idle))
    elif kind in ("modal", "colab") and "auto_stop" in cfg_in:
        stop_idle_val = int(bool(cfg_in["auto_stop"]))
    else:
        stop_idle_val = 1

    resolved_model = (model_name or "").strip() or None
    if not resolved_model and kind == "caption":
        backend_mode = str(cfg_in.get("backend") or "local").strip().lower()
        sub = cfg_in.get(backend_mode)
        if isinstance(sub, dict):
            resolved_model = str(sub.get("model") or sub.get("model_file") or "").strip() or None

    seed_row = {
        "gpu": resolved_gpu,
        "auto_stop_idle": stop_idle_val,
        "model_name": resolved_model,
    }
    merged_cfg = deep_merge_dicts(default_server_config(kind, seed_row), cfg_in)
    final_url = url.strip() or (colab_runtime.DEFAULT_COLAB_URL if kind == "colab" else "http://127.0.0.1:8000")
    if kind == "colab" and merged_cfg.get("fizgig_enabled"):
        if not url.strip() or "colab.research.google.com" in final_url:
            lp = colab_runtime._as_int(merged_cfg.get("local_port"), colab_runtime.DEFAULT_LOCAL_PORT, minimum=1024, maximum=65535)
            final_url = f"http://127.0.0.1:{lp}"

    with get_server_conn() as conn:
        existing_count = conn.execute(
            "SELECT COUNT(*) FROM servers WHERE kind = ?",
            (kind,),
        ).fetchone()[0]
        should_activate = bool(activate or existing_count == 0)
        if should_activate:
            conn.execute("UPDATE servers SET active = 0 WHERE kind = ?", (kind,))
        conn.execute(
            """
            INSERT INTO servers (
                id, kind, name, url, status, active, gpu, auto_stop_idle,
                token_set, auth_token, auth_password, password_set, config_json,
                model_name, created_at
            ) VALUES (?, ?, ?, ?, 'offline', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                srv_id,
                kind,
                name.strip() or "自定义实例",
                final_url,
                1 if should_activate else 0,
                resolved_gpu,
                stop_idle_val,
                token_set,
                clean_token,
                clean_password,
                password_set,
                json.dumps(merged_cfg, ensure_ascii=False),
                resolved_model,
                now_ms,
            ),
        )
        created_row = (
            conn.execute("SELECT * FROM servers WHERE id = ?", (srv_id,)).fetchone()
            if kind in ("modal", "colab")
            else None
        )
    if kind in ("modal", "colab"):
        _chmod_db_private()
        serialized = _attach_runtime(serialize_server(created_row))
        event_bus.publish("server.updated", {"server": serialized})
        return serialized
    return test_server(srv_id)


def update_server(server_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    with get_server_conn() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        if not row:
            raise KeyError(f"Server not found: {server_id}")
        current = dict(row)

    kind = current["kind"]
    try:
        stored_cfg = json.loads(current.get("config_json") or "{}")
    except ValueError:
        stored_cfg = {}
    if not isinstance(stored_cfg, dict):
        stored_cfg = {}
    cfg = deep_merge_dicts(default_server_config(kind, current), stored_cfg)

    next_patch = dict(patch)
    cfg_patch = next_patch.get("config")
    if isinstance(cfg_patch, dict):
        cfg = deep_merge_dicts(cfg, cfg_patch)

    # Keep top-level summary fields and nested config synchronized
    if kind == "modal":
        if "gpu" in next_patch and next_patch["gpu"] is not None:
            cfg["gpu"] = _short_gpu_from_display(str(next_patch["gpu"]))
        elif isinstance(cfg_patch, dict) and cfg_patch.get("gpu"):
            next_patch["gpu"] = _format_gpu_display(str(cfg_patch["gpu"]))

        if "autoStopIdle" in next_patch and next_patch["autoStopIdle"] is not None:
            cfg["auto_stop"] = bool(next_patch["autoStopIdle"])
        elif isinstance(cfg_patch, dict) and "auto_stop" in cfg_patch:
            next_patch["autoStopIdle"] = bool(cfg_patch["auto_stop"])
    elif kind == "colab":
        if "gpu" in next_patch and next_patch["gpu"] is not None:
            accel_id = colab_runtime.normalize_accelerator_id(next_patch["gpu"])
            cfg["accelerator"] = accel_id
            next_patch["gpu"] = colab_runtime.format_accelerator_display(accel_id)
        elif isinstance(cfg_patch, dict) and cfg_patch.get("accelerator"):
            accel_id = colab_runtime.normalize_accelerator_id(cfg_patch["accelerator"])
            cfg["accelerator"] = accel_id
            next_patch["gpu"] = colab_runtime.format_accelerator_display(accel_id)
        if "auth_mode" in cfg:
            cfg["auth_mode"] = colab_runtime.normalize_auth_mode(cfg.get("auth_mode"))
        if "autoStopIdle" in next_patch and next_patch["autoStopIdle"] is not None:
            cfg["auto_stop"] = bool(next_patch["autoStopIdle"])
        elif isinstance(cfg_patch, dict) and "auto_stop" in cfg_patch:
            next_patch["autoStopIdle"] = bool(cfg_patch["auto_stop"])
        if cfg.get("fizgig_enabled"):
            cur_url = str(next_patch.get("url") or current.get("url") or "").strip()
            if not cur_url or "colab.research.google.com" in cur_url:
                lp = colab_runtime._as_int(cfg.get("local_port"), colab_runtime.DEFAULT_LOCAL_PORT, minimum=1024, maximum=65535)
                next_patch["url"] = f"http://127.0.0.1:{lp}"
    elif kind == "caption" and isinstance(cfg_patch, dict):
        mode = str(cfg.get("backend") or "local").strip().lower()
        if mode == "openai":
            openai_cfg = cfg.get("openai") or {}
            if "modelName" not in next_patch and openai_cfg.get("model"):
                next_patch["modelName"] = str(openai_cfg["model"])
            if "url" not in next_patch and openai_cfg.get("base_url"):
                next_patch["url"] = str(openai_cfg["base_url"])
        else:
            local_cfg = cfg.get("local") or {}
            if "modelName" not in next_patch and local_cfg.get("model_file"):
                next_patch["modelName"] = str(local_cfg["model_file"])

    allowed = {
        "name": "name",
        "url": "url",
        "gpu": "gpu",
        "autoStopIdle": "auto_stop_idle",
        "modelName": "model_name",
    }
    sets: list[str] = []
    params: list[Any] = []
    for k, col in allowed.items():
        if k in next_patch and next_patch[k] is not None:
            if col == "auto_stop_idle":
                val: Any = int(bool(next_patch[k]))
            elif col in {"gpu", "model_name"}:
                val = str(next_patch[k]).strip() or None
            else:
                val = str(next_patch[k]).strip()
            sets.append(f"{col} = ?")
            params.append(val)

    if next_patch.get("clearToken"):
        sets.extend(["auth_token = NULL", "token_set = 0"])
    elif next_patch.get("token") is not None and str(next_patch["token"]).strip():
        sets.extend(["auth_token = ?", "token_set = 1"])
        params.append(str(next_patch["token"]).strip())

    if next_patch.get("clearPassword"):
        sets.extend(["auth_password = NULL", "password_set = 0"])
    elif next_patch.get("password") is not None and str(next_patch["password"]).strip():
        sets.extend(["auth_password = ?", "password_set = 1"])
        params.append(str(next_patch["password"]).strip())

    if isinstance(cfg_patch, dict) or (kind in ("modal", "colab") and ("gpu" in next_patch or "autoStopIdle" in next_patch)):
        sets.append("config_json = ?")
        params.append(json.dumps(cfg, ensure_ascii=False))

    with get_server_conn() as conn:
        if sets:
            params.append(server_id)
            conn.execute(f"UPDATE servers SET {', '.join(sets)} WHERE id = ?", params)
        upd = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
    _chmod_db_private()
    serialized = _attach_runtime(serialize_server(upd))
    event_bus.publish("server.updated", {"server": serialized})
    if kind in ("modal", "colab") and current["status"] == "online" and "gpu" in next_patch and serialized.get("gpu") != current.get("gpu"):
        event_bus.publish(
            "toast",
            {
                "message": f"已保存 {'算力规格' if kind == 'colab' else 'GPU'} 为 {serialized['gpu']}；当前运行中的实例需「停止释放」后再「唤醒启动」以按新规格重新{'申请' if kind == 'colab' else '部署'}"
            },
        )
    else:
        event_bus.publish("toast", {"message": f"已保存节点“{serialized['name']}”配置"})
    return serialized


def delete_server(server_id: str) -> list[dict[str, Any]]:
    promoted: dict[str, Any] | None = None
    deleted_kind = ""
    with get_server_conn() as conn:
        row = conn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        if not row:
            raise KeyError(f"Server not found: {server_id}")
        kind = row["kind"]
        deleted_kind = kind
        name = row["name"]
        was_active = bool(row["active"])
        conn.execute("DELETE FROM servers WHERE id = ?", (server_id,))
        if was_active:
            next_row = conn.execute(
                "SELECT id FROM servers WHERE kind = ? ORDER BY created_at ASC LIMIT 1",
                (kind,),
            ).fetchone()
            if next_row:
                conn.execute("UPDATE servers SET active = 1 WHERE id = ?", (next_row["id"],))
                promoted = _attach_runtime(
                    serialize_server(
                        conn.execute("SELECT * FROM servers WHERE id = ?", (next_row["id"],)).fetchone()
                    )
                )
        rows = conn.execute("SELECT * FROM servers ORDER BY created_at ASC").fetchall()
    if deleted_kind == "modal":
        modal_manager.remove_runtime(server_id)
    elif deleted_kind == "colab":
        colab_manager.remove_runtime(server_id)
    result = [_attach_runtime(serialize_server(r)) for r in rows]
    if promoted:
        event_bus.publish("server.updated", {"server": promoted})
    event_bus.publish("toast", {"message": f"已删除节点“{name}”"})
    return result


def _read_json_file(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def sync_legacy_servers(
    source_root: Path | None = None,
    *,
    kinds: tuple[str, ...] = ("fizgig", "modal", "comfyui"),
    replace_placeholders: bool = True,
) -> dict[str, Any]:
    """Import Fizgig/Modal/ComfyUI configs from legacy data/*.json into SQLite."""
    from .import_service import get_legacy_data_root

    root = (source_root or get_legacy_data_root()).resolve()
    wanted = set(kinds)
    incoming: list[dict[str, Any]] = []

    fizgig_raw = _read_json_file(root / "fizgig.json")
    fizgig_modal_url = ""
    if fizgig_raw:
        insts = fizgig_raw.get("instances")
        if isinstance(insts, list):
            for inst in insts:
                if isinstance(inst, dict) and str(inst.get("name") or "").strip().lower() == "modal":
                    fizgig_modal_url = str(inst.get("url") or "").strip()
                    break

    if "fizgig" in wanted and fizgig_raw:
        active_id = str(fizgig_raw.get("active_id") or "").strip()
        insts = fizgig_raw.get("instances")
        rows = [i for i in insts if isinstance(i, dict)] if isinstance(insts, list) else (
            [fizgig_raw] if fizgig_raw.get("url") else []
        )
        fz_entries: list[dict[str, Any]] = []
        for idx, inst in enumerate(rows):
            url = str(inst.get("url") or "").strip()
            if not url:
                continue
            iid = str(inst.get("id") or f"inst_{idx}").strip()
            launcher = inst.get("launcher") if isinstance(inst.get("launcher"), dict) else {}
            cfg = deep_merge_dicts(default_server_config("fizgig", {}), {"launcher": launcher})
            fz_entries.append({
                "id": f"srv-fz-{iid}",
                "kind": "fizgig",
                "name": str(inst.get("name") or "Fizgig").strip() or "Fizgig",
                "url": url,
                "active": 1 if (active_id and iid == active_id) else 0,
                "gpu": str(inst.get("gpu") or "").strip() or None,
                "auto_stop_idle": 0,
                "auth_token": str(inst.get("proxy_token") or "").strip() or None,
                "auth_password": str(inst.get("password") or "").strip() or None,
                "config": cfg,
            })
        if fz_entries and not any(e["active"] for e in fz_entries):
            fz_entries[0]["active"] = 1
        incoming.extend(fz_entries)

    if "modal" in wanted:
        modal_raw = _read_json_file(root / "modal.json")
        if modal_raw:
            active_id = str(modal_raw.get("active_id") or "").strip()
            insts = modal_raw.get("instances")
            rows = [i for i in insts if isinstance(i, dict)] if isinstance(insts, list) else [modal_raw]
            md_entries: list[dict[str, Any]] = []
            for idx, inst in enumerate(rows):
                iid = str(inst.get("id") or f"inst_{idx}").strip()
                raw_name = str(inst.get("name") or "").strip()
                app_name = str(inst.get("app_name") or "").strip() or "modal-fizgig"
                display_name = (
                    f"Modal · {app_name}"
                    if not raw_name or raw_name == "默认"
                    else raw_name
                )
                url = str(
                    inst.get("url") or inst.get("web_url") or fizgig_modal_url or "https://modal.com"
                ).strip()
                gpu_display = _format_gpu_display(str(inst.get("gpu") or inst.get("default_gpu") or "L4"))
                auto_stop = bool(inst.get("auto_stop", True))
                cfg_keys = (
                    "project_dir", "app_file", "cli_path", "app_name", "workspace_volume",
                    "profile", "environment", "gpu", "allowed_gpus", "auto_gpu",
                    "min_containers", "scaledown_seconds", "prefetch_models",
                    "auto_proxy_token", "auto_stop", "stop_grace_seconds",
                    "startup_timeout_seconds",
                )
                cfg_patch = {k: inst[k] for k in cfg_keys if k in inst}
                cfg = deep_merge_dicts(
                    default_server_config("modal", {"gpu": gpu_display, "auto_stop_idle": int(auto_stop)}),
                    cfg_patch,
                )
                md_entries.append({
                    "id": f"srv-md-{iid}",
                    "kind": "modal",
                    "name": display_name,
                    "url": url,
                    "active": 1 if (active_id and iid == active_id) else 0,
                    "gpu": gpu_display,
                    "auto_stop_idle": int(auto_stop),
                    "auth_token": str(inst.get("proxy_token") or inst.get("token") or "").strip() or None,
                    "auth_password": None,
                    "config": cfg,
                })
            if md_entries and not any(e["active"] for e in md_entries):
                md_entries[0]["active"] = 1
            incoming.extend(md_entries)

    if "comfyui" in wanted:
        comfy_raw = _read_json_file(root / "comfyui.json")
        if comfy_raw:
            active_url = str(comfy_raw.get("url") or "").strip().rstrip("/")
            max_short_edge = int(comfy_raw.get("max_short_edge") or 1280)
            shared_cfg: dict[str, Any] = {
                "max_short_edge": max_short_edge,
                "workflow": str(comfy_raw.get("workflow") or ""),
                "color_correction": str(comfy_raw.get("color_correction") or "lab"),
            }
            if comfy_raw.get("max_resolution"):
                shared_cfg["max_resolution"] = int(comfy_raw["max_resolution"])
            cfg = deep_merge_dicts(default_server_config("comfyui", {}), shared_cfg)
            gpu_label = f"max {max_short_edge}px"

            endpoints = comfy_raw.get("endpoints")
            ep_rows = [e for e in endpoints if isinstance(e, dict)] if isinstance(endpoints, list) else []
            if not ep_rows and active_url:
                ep_rows = [{
                    "id": "default",
                    "name": "ComfyUI SeedVR2",
                    "url": active_url,
                    "proxy_token": comfy_raw.get("proxy_token") or "",
                }]
            cf_entries: list[dict[str, Any]] = []
            for idx, ep in enumerate(ep_rows):
                url = str(ep.get("url") or "").strip()
                if not url:
                    continue
                eid = str(ep.get("id") or f"ep_{idx}").strip()
                ep_name = str(ep.get("name") or url).strip()
                is_active = 1 if (active_url and url.rstrip("/") == active_url) else 0
                cf_entries.append({
                    "id": f"srv-cf-{eid}",
                    "kind": "comfyui",
                    "name": ep_name,
                    "url": url,
                    "active": is_active,
                    "gpu": gpu_label,
                    "auto_stop_idle": 1,
                    "auth_token": str(ep.get("proxy_token") or "").strip() or None,
                    "auth_password": None,
                    "config": cfg,
                })
            if cf_entries and not any(e["active"] for e in cf_entries):
                cf_entries[0]["active"] = 1
            incoming.extend(cf_entries)

    if not incoming:
        return {"synced": 0, "kinds": [], "servers": list_servers()}

    placeholders = {
        "fizgig": "srv-fizgig-local",
        "modal": "srv-modal-l40s",
        "comfyui": "srv-comfy-seedvr2",
    }
    synced_kinds = sorted({entry["kind"] for entry in incoming})
    now_ms = int(time.time() * 1000)

    with get_server_conn() as conn:
        if replace_placeholders:
            for kind in synced_kinds:
                pid = placeholders.get(kind)
                if pid:
                    conn.execute("DELETE FROM servers WHERE id = ?", (pid,))
        for kind in synced_kinds:
            if any(e["kind"] == kind and e["active"] == 1 for e in incoming):
                conn.execute("UPDATE servers SET active = 0 WHERE kind = ?", (kind,))

        for entry in incoming:
            existing = conn.execute(
                "SELECT id FROM servers WHERE id = ? OR (kind = ? AND url = ?) LIMIT 1",
                (entry["id"], entry["kind"], entry["url"]),
            ).fetchone()
            token_set = 1 if entry["auth_token"] else 0
            pw_set = 1 if entry["auth_password"] else 0
            cfg_json = json.dumps(entry["config"], ensure_ascii=False)
            if existing:
                conn.execute(
                    """
                    UPDATE servers
                    SET name = ?, url = ?, active = ?, gpu = ?, auto_stop_idle = ?,
                        token_set = ?, auth_token = ?, password_set = ?, auth_password = ?,
                        config_json = ?
                    WHERE id = ?
                    """,
                    (
                        entry["name"],
                        entry["url"],
                        entry["active"],
                        entry["gpu"],
                        entry["auto_stop_idle"],
                        token_set,
                        entry["auth_token"],
                        pw_set,
                        entry["auth_password"],
                        cfg_json,
                        existing["id"],
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO servers (
                        id, kind, name, url, status, active, gpu, auto_stop_idle,
                        token_set, auth_token, password_set, auth_password, config_json,
                        model_name, created_at
                    ) VALUES (?, ?, ?, ?, 'offline', ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                    """,
                    (
                        entry["id"],
                        entry["kind"],
                        entry["name"],
                        entry["url"],
                        entry["active"],
                        entry["gpu"],
                        entry["auto_stop_idle"],
                        token_set,
                        entry["auth_token"],
                        pw_set,
                        entry["auth_password"],
                        cfg_json,
                        now_ms,
                    ),
                )

    _chmod_db_private()
    servers = list_servers()
    for srv in servers:
        if srv["kind"] in synced_kinds:
            event_bus.publish("server.updated", {"server": srv})
    event_bus.publish(
        "toast",
        {"message": f"已从 main 配置同步 {len(incoming)} 个服务实例 ({', '.join(synced_kinds)})"},
    )
    return {"synced": len(incoming), "kinds": synced_kinds, "servers": servers}
