"""Training queue orchestration backed by SQLite + Fizgig client integration."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
from typing import Any
from urllib.parse import quote
import uuid
import zipfile

from PIL import Image, ImageOps

from ldp import hf_backup as _hf_backup
from ldp.fizgig import (
    FizgigClient,
    FizgigError,
    build_train_values,
    edit_kind_label,
    form_row,
    normalize_known_override,
)
from ldp.sample_prompts import ensure_trigger, normalise_prompts

from ..config import get_data_dir, train_samples_dir
from ..db import (
    _media_scope_query,
    fetch_collection_names,
    fetch_job_system_stats,
    get_conn,
    get_server_conn,
    is_merged_collection,
    serialize_training_job,
)
from ..events import event_bus
from . import colab_manager, modal_bridge, modal_manager
from .dataset_service import (
    _ascii_slug,
    _compose_caption,
    export_collection_zip,
    get_descendant_collection_ids,
    get_effective_collection_ids,
    resolve_dataset_asset_rows,
    resolve_i2i_pair_rows,
)

_DISPATCH_LOCK = threading.RLock()
_ACTIVE_STOP_EVENTS: dict[str, threading.Event] = {}
_JOB_LOG_CACHE: dict[str, dict[str, Any]] = {}
_SCHEMA_CACHE: dict[str, list[dict[str, Any]]] = {}
_ACTIVE_LOG_PHASES = {"testing", "training"}
_MAX_LOG_LINES = 800
_MAX_LOSS_POINTS = 400
_UPLOAD_CACHE_KV_KEY = "fizgig_dataset_upload_cache_v1"
_LOG_STEP_RE = re.compile(
    r"(?P<step>\d+)/(?P<total>\d+)\s*\[[^\]<]+<(?P<eta>[^\],]+),\s*(?P<speed>[0-9.]+\s*(?:s/it|it/s))[^\]]*?"
    r"(?:avr_loss|loss)=(?P<loss>[0-9.]+)",
    re.IGNORECASE,
)
_LOG_STEP_SIMPLE_RE = re.compile(
    r"steps:[^\n]*?(?P<step>\d+)/(?P<total>\d+)[^\n]*?(?:avr_loss|loss)=(?P<loss>[0-9.]+)",
    re.IGNORECASE,
)
_LOG_EPOCH_RE = re.compile(r"\bepoch\s+(?P<epoch>\d+)(?:/\d+)?\b", re.IGNORECASE)
_ENABLE_LIVE_DISPATCH = True
_POLL_INTERVAL = 4.0

_DEFAULT_MP_CHOICES: list[str] = [
    "0.25", "0.37", "0.5", "0.75", "1.0", "1.05", "1.5", "2.0", "2.4", "3.0", "4.2",
]

_FALLBACK_FAMILIES: list[dict[str, Any]] = [
    {"key": "moss_image", "displayName": "MOSS-Image", "supportsEdit": True, "defaultMode": "i2i", "megapixelChoices": list(_DEFAULT_MP_CHOICES), "defaultSampleAtFirst": True},
    {"key": "krea2", "displayName": "Krea 2", "supportsEdit": False, "defaultMode": "t2i", "megapixelChoices": list(_DEFAULT_MP_CHOICES), "defaultSampleAtFirst": True},
    {"key": "qwen_image21", "displayName": "Qwen Image 2.1", "supportsEdit": True, "defaultMode": "t2i", "megapixelChoices": list(_DEFAULT_MP_CHOICES), "defaultSampleAtFirst": True},
    {"key": "minimax_image", "displayName": "MiniMax H3 Image", "supportsEdit": True, "defaultMode": "t2i", "megapixelChoices": list(_DEFAULT_MP_CHOICES), "defaultSampleAtFirst": True},
    {"key": "klein", "displayName": "Klein 9B", "supportsEdit": True, "defaultMode": "t2i", "megapixelChoices": list(_DEFAULT_MP_CHOICES), "defaultSampleAtFirst": True},
    {"key": "flux3", "displayName": "Flux 3 Image Klein", "supportsEdit": True, "defaultMode": "t2i", "megapixelChoices": list(_DEFAULT_MP_CHOICES), "defaultSampleAtFirst": True},
]


def list_jobs(*, all_workspaces: bool = False) -> list[dict[str, Any]]:
    """List training jobs.

    The queue sits ABOVE the workspace layer (the sidebar entry lives outside any
    workspace), so by default it aggregates every workspace's ``training_jobs``
    table and tags each job with its origin. ``all_workspaces=False`` keeps the
    per-workspace view for callers that are scoped to one domain.
    """
    if all_workspaces:
        return _list_all_workspace_jobs()
    with get_conn() as conn:
        names = fetch_collection_names(conn)
        stats_map = fetch_job_system_stats(conn)
        rows = conn.execute(
            "SELECT * FROM training_jobs ORDER BY created_at DESC"
        ).fetchall()
        jobs = [
            serialize_training_job(
                r, collection_names=names, system_stats_map=stats_map
            )
            for r in rows
        ]
    active_ws = _active_workspace_id()
    for job in jobs:
        job["workspaceId"] = active_ws or ""
        job["workspaceName"] = _workspace_name(active_ws)
    return jobs


def _active_workspace_id() -> str:
    from .. import workspaces as ws_registry

    try:
        return str(ws_registry.resolve_active_workspace_id() or "")
    except Exception:
        return ""


def _workspace_name(workspace_id: str) -> str:
    if not workspace_id:
        return ""
    from .. import workspaces as ws_registry

    try:
        entry = ws_registry.get_workspace(workspace_id)
        return str((entry or {}).get("name") or "")
    except Exception:
        return ""


def _list_all_workspace_jobs() -> list[dict[str, Any]]:
    """Read every workspace's training_jobs table and merge them.

    Each workspace DB is opened read-only so this never contends with the
    request-scoped write connection, and a corrupted/locked workspace DB is
    skipped instead of failing the whole queue.
    """
    from .. import workspaces as ws_registry
    from ..config import get_data_dir

    jobs: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    try:
        entries = ws_registry.list_workspaces()
    except Exception:
        entries = []
    for entry in entries:
        ws_id = str(entry.get("id") or "")
        ws_name = str(entry.get("name") or "")
        db_file = ws_registry.workspace_dir(ws_id) / "workspace.sqlite3"
        if not db_file.exists():
            continue
        try:
            conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            try:
                names = fetch_collection_names(conn)
                stats_map = fetch_job_system_stats(conn)
                rows = conn.execute(
                    "SELECT * FROM training_jobs ORDER BY created_at DESC"
                ).fetchall()
            finally:
                conn.close()
        except sqlite3.Error:
            continue
        for r in rows:
            job = serialize_training_job(
                r, collection_names=names, system_stats_map=stats_map
            )
            # A workspace can legitimately reuse an id, so key on both.
            dedupe_key = f"{ws_id}:{job['id']}"
            if dedupe_key in seen_ids:
                continue
            seen_ids.add(dedupe_key)
            job["workspaceId"] = ws_id
            job["workspaceName"] = ws_name
            jobs.append(job)
    jobs.sort(key=lambda item: -(item.get("createdAt") or 0))
    return jobs


def _release_modal_if_idle(server_id: str | None) -> bool:
    """Stop the associated Modal app immediately when no active Modal jobs remain."""
    if not _ENABLE_LIVE_DISPATCH or not server_id:
        return False
    modal_srv = modal_manager.find_modal_server_for_training(server_id)
    if not modal_srv:
        return False
    modal_id = str(modal_srv["id"])
    cfg = modal_manager.resolve_modal_config(modal_srv)
    if not cfg.get("auto_stop", True) or not cfg.get("cli_resolved"):
        return False

    is_up = (
        modal_manager.is_running_or_starting(modal_id)
        or str(modal_srv.get("status") or "").lower() in {"online", "starting"}
    )
    if not is_up:
        return False

    with get_conn() as conn:
        active_rows = conn.execute(
            "SELECT id, server_id, phase, hf_backup_json FROM training_jobs"
        ).fetchall()
    for r in active_rows:
        phase = str(r["phase"] or "")
        hf_running = False
        raw_hf = str(r["hf_backup_json"] or "").strip()
        if raw_hf:
            try:
                hf_obj = json.loads(raw_hf)
                hf_running = isinstance(hf_obj, dict) and str(hf_obj.get("state") or "").lower() == "running"
            except (TypeError, ValueError):
                pass
        if phase not in {"uploading", "testing", "training", "waiting_approval"} and not hf_running:
            continue
        other_modal = modal_manager.find_modal_server_for_training(r["server_id"])
        if other_modal and str(other_modal["id"]) == modal_id:
            return False

    try:
        modal_manager.stop_modal(modal_id)
        return True
    except Exception:  # noqa: BLE001
        return False


def _release_colab_if_idle(server_id: str | None) -> bool:
    """Stop the associated Colab VM immediately when no active Colab jobs or HF uploads remain."""
    if not _ENABLE_LIVE_DISPATCH or not server_id:
        return False
    colab_srv = colab_manager.find_colab_server_for_training(server_id)
    if not colab_srv:
        return False
    colab_id = str(colab_srv["id"])
    cfg = colab_manager.resolve_colab_config(colab_srv)
    if not cfg.get("auto_stop_after_train", True) or not cfg.get("auto_stop", True) or not cfg.get("cli_resolved"):
        return False

    is_up = (
        colab_manager.is_running_or_starting(colab_id)
        or str(colab_srv.get("status") or "").lower() in {"online", "starting"}
    )
    if not is_up:
        return False

    with get_conn() as conn:
        active_rows = conn.execute(
            "SELECT id, server_id, phase, hf_backup_json FROM training_jobs WHERE server_id = ?",
            (colab_id,),
        ).fetchall()
    for r in active_rows:
        phase = str(r["phase"] or "")
        hf_running = False
        raw_hf = str(r["hf_backup_json"] or "").strip()
        if raw_hf:
            try:
                hf_obj = json.loads(raw_hf)
                hf_running = isinstance(hf_obj, dict) and str(hf_obj.get("state") or "").lower() == "running"
            except (TypeError, ValueError):
                pass
        if phase in {"uploading", "testing", "training", "waiting_approval"} or hf_running:
            return False

    try:
        colab_manager.stop_colab(colab_id)
        return True
    except Exception:  # noqa: BLE001
        return False


def _maybe_shutdown_linux_host_after_train(job_id: str, server_id: str | None) -> bool:
    """Power off a self-hosted Linux training machine via SSH after job (and HF upload) completes."""
    import subprocess

    if not _ENABLE_LIVE_DISPATCH or not server_id:
        return False
    with get_conn() as conn:
        job_row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not job_row:
            return False
        try:
            sc = json.loads(job_row["sample_config_json"] or "{}")
        except (TypeError, ValueError):
            sc = {}
        if not isinstance(sc, dict) or not bool(sc.get("shutdownAfterTrain")):
            return False
    with get_server_conn() as sconn:
        srv_row = sconn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
    if not srv_row:
        return False
    with get_conn() as conn:
        srv_kind = str(srv_row["kind"] or "").lower()
        srv_url = str(srv_row["url"] or "").lower()
        if srv_kind == "modal" or ".modal.run" in srv_url:
            return False

        # Ensure no other active or uploading jobs remain on this server
        other_rows = conn.execute(
            "SELECT id, phase, hf_backup_json FROM training_jobs WHERE server_id = ? AND id != ?",
            (server_id, job_id),
        ).fetchall()
        for r in other_rows:
            ph = str(r["phase"] or "")
            if ph in {"uploading", "testing", "training", "waiting_approval"}:
                return False
            raw_hf = str(r["hf_backup_json"] or "").strip()
            if raw_hf:
                try:
                    hf_obj = json.loads(raw_hf)
                    if isinstance(hf_obj, dict) and str(hf_obj.get("state") or "").lower() == "running":
                        return False
                except (TypeError, ValueError):
                    pass

    try:
        cfg = json.loads(srv_row["config_json"] or "{}")
    except (TypeError, ValueError):
        cfg = {}
    if isinstance(cfg, dict) and str(cfg.get("launcher_mode") or "").lower() == "colab":
        return False
    launcher = cfg.get("launcher") if isinstance(cfg, dict) and isinstance(cfg.get("launcher"), dict) else {}
    host = str(launcher.get("host") or "").strip() or str(srv_row["name"] or "").strip()
    if not host or host.startswith("-") or not _SAFE_SSH_HOST_RE.match(host):
        event_bus.publish("toast", {"message": f"未能关闭训练机：无效的 SSH 主机名 ({host or '未配置'})"})
        return False

    shutdown_cmd = str(launcher.get("shutdown_command") or "").strip() or "sudo -n shutdown -h now || systemctl poweroff -i"
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", host, shutdown_cmd],
            capture_output=True,
            text=True,
            timeout=12,
        )
        if proc.returncode == 0 or "closed by remote host" in (proc.stderr or "").lower():
            event_bus.publish("toast", {"message": f"训练已完成，已发送关机指令到 {srv_row['name']} ({host})"})
            return True
        detail = ((proc.stderr or proc.stdout or "").strip().splitlines() or [f"exit {proc.returncode}"])[-1]
        event_bus.publish("toast", {"message": f"训练机 {srv_row['name']} 自动关机失败：{detail}"})
        return False
    except Exception as exc:  # noqa: BLE001
        event_bus.publish("toast", {"message": f"训练机 {srv_row['name']} 自动关机异常：{exc}"})
        return False


def set_job_shutdown_after_train(job_id: str, enabled: bool) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        try:
            sc = json.loads(row["sample_config_json"] or "{}")
        except (TypeError, ValueError):
            sc = {}
        if not isinstance(sc, dict):
            sc = {}
        sc["shutdownAfterTrain"] = bool(enabled)
        conn.execute(
            "UPDATE training_jobs SET sample_config_json = ? WHERE id = ?",
            (json.dumps(sc, ensure_ascii=False), job_id),
        )
        upd = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        names = fetch_collection_names(conn)
    serialized = serialize_training_job(upd, collection_names=names)
    event_bus.publish("training.updated", {"job": serialized})
    event_bus.publish(
        "toast",
        {"message": "已开启训练结束后自动关机" if enabled else "已取消训练结束后自动关机"},
    )
    return serialized


def _pick_training_server(conn: sqlite3.Connection, server_id: str | None) -> Any:
    # Servers live in the global registry, not the per-workspace DB, so this
    # ignores the caller's workspace conn and reads the global one instead.
    # ``conn`` is kept for call-site compatibility.
    del conn
    with get_server_conn() as sconn:
        if server_id:
            srv = sconn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
            if srv:
                return srv
        return sconn.execute(
            "SELECT * FROM servers WHERE kind IN ('fizgig', 'modal', 'colab') ORDER BY active DESC, created_at ASC LIMIT 1"
        ).fetchone()


def _resolve_fizgig_client(
    srv: Any, *, timeout: float = 15.0, reason: str = "active_job"
) -> FizgigClient:
    return modal_bridge.build_fizgig_client(
        srv,
        reason=reason,
        timeout=timeout,
        client_cls=FizgigClient,
    )


_CURATED_ADVANCED_ORDER: list[tuple[str, str]] = [
    ("LEARNING_RATE", "optimizer"),
    ("ADAPTIVE_LR", "optimizer"),
    ("OPTIMIZER", "optimizer"),
    ("OPTIMIZER_TYPE", "optimizer"),
    ("LR_SCHEDULER", "optimizer"),
    ("SCHEDULER", "optimizer"),
    ("MAX_GRAD_NORM", "optimizer"),
    ("SEED", "optimizer"),
    ("NETWORK_ALPHA", "lora"),
    ("TRAIN_ATTENTION_ONLY", "lora"),
    ("ATTENTION_ONLY", "lora"),
    ("LOKR_FACTOR", "lora"),
    ("LORA_LR_RATIO", "lora"),
    ("BATCH_SIZE", "memory"),
    ("GRADIENT_ACCUMULATION", "memory"),
    ("FAMILY_PRECISION", "memory"),
    ("BLOCKS_SWAP", "memory"),
    ("COMPILE_BLOCKS", "memory"),
    ("ENABLE_CACHE", "memory"),
    ("STAGE_MP", "memory"),
    ("SAVE_EVERY_N_EPOCHS", "save"),
    ("KEEP_LAST_N_STATES", "save"),
    ("SAVE_STATE", "save"),
    ("SAVE_STATE_ON_TRAIN_END", "save"),
    ("SAMPLE_STEPS", "sample"),
    ("SAMPLE_CFG_SCALE", "sample"),
    ("SAMPLE_SEED", "sample"),
]
_CURATED_ADVANCED_GROUP = {key: grp for key, grp in _CURATED_ADVANCED_ORDER}
_CURATED_ADVANCED_RANK = {key: idx for idx, (key, _grp) in enumerate(_CURATED_ADVANCED_ORDER)}
_OPT_SCHED_HINT_RE = re.compile(r"(OPTIM|SCHED|LR_DECAY|WARMUP)", re.IGNORECASE)


def _extract_family_presets_and_fields(
    fam: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    presets: list[dict[str, Any]] = []
    for item in fam.get("presets") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        raw_vals = item.get("values") if isinstance(item.get("values"), dict) else {}
        clean_vals: dict[str, Any] = {}
        for vk, vv in raw_vals.items():
            if isinstance(vv, (str, int, float, bool)):
                clean_vals[str(vk)] = vv
        presets.append({
            "name": name,
            "values": clean_vals,
        })

    fields: list[dict[str, Any]] = []
    seen: set[str] = set()
    for section in (fam.get("form") or {}).get("sections") or []:
        if not isinstance(section, dict):
            continue
        for row in section.get("rows") or []:
            if not isinstance(row, dict):
                continue
            rk = str(row.get("key") or "").strip()
            if not rk or rk in seen:
                continue
            rlabel = str(row.get("label") or rk).strip()
            is_curated = rk in _CURATED_ADVANCED_GROUP
            is_opt_sched = bool(_OPT_SCHED_HINT_RE.search(rk))
            is_attn_only = (
                "attention_only" in rk.lower()
                or "attn_only" in rk.lower()
                or "attention only" in rlabel.lower()
            )
            if not is_curated and not is_opt_sched and not is_attn_only:
                continue
            seen.add(rk)
            choices = [
                str(c).strip() for c in (row.get("choices") or []) if str(c).strip()
            ]
            default_val = row.get("default")
            if not isinstance(default_val, (str, int, float, bool)):
                default_val = None
            group = _CURATED_ADVANCED_GROUP.get(rk, "lora" if is_attn_only else "optimizer")
            fields.append({
                "key": rk,
                "label": str(row.get("label") or rk).strip(),
                "kind": str(row.get("kind") or "text").strip(),
                "choices": choices,
                "default": default_val,
                "group": group,
            })
    fields.sort(key=lambda item: (_CURATED_ADVANCED_RANK.get(item["key"], 999), item["key"]))
    return presets, fields


def _sanitize_training_overrides(raw: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for raw_key, value in raw.items():
        key = str(raw_key or "").strip()
        if not key or value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        try:
            normalized = normalize_known_override(key, value)
        except ValueError as exc:
            raise ValueError(f"高级参数 {key} 无效：{exc}") from exc
        if isinstance(normalized, str):
            normalized = normalized.strip()
            if not normalized:
                continue
        if isinstance(normalized, (str, int, float, bool)):
            cleaned[key] = normalized
    return cleaned


def get_training_schema(server_id: str | None = None) -> dict[str, Any]:
    """Return available Fizgig model families without waking idle Modal containers."""
    with get_conn() as conn:
        srv = _pick_training_server(conn, server_id)
        local_jobs = [dict(r) for r in conn.execute("SELECT server_id, phase FROM training_jobs").fetchall()]
    with get_server_conn() as sconn:
        srv_rows = sconn.execute("SELECT id, kind, url FROM servers").fetchall()

    if not srv:
        return {
            "online": False,
            "serverId": "",
            "serverName": "",
            "families": list(_FALLBACK_FAMILIES),
        }

    srv_id = str(srv["id"])
    srv_name = str(srv["name"])
    srv_dict = dict(srv)
    srv_url_norm = _norm_url(srv_dict.get("url"))
    all_urls = {str(r["id"]): _norm_url(r["url"]) for r in srv_rows}
    modal_urls = {
        _norm_url(r["url"])
        for r in srv_rows
        if str(r["kind"] or "").lower() == "modal" and _norm_url(r["url"])
    }
    cached_families = _SCHEMA_CACHE.get(srv_url_norm) if srv_url_norm else None

    if str(srv["status"]) != "online":
        return {
            "online": False,
            "serverId": srv_id,
            "serverName": srv_name,
            "families": list(cached_families or _FALLBACK_FAMILIES),
        }

    # Never hit an idle Modal endpoint just because the Push Training modal opened
    if _is_modal_like_server(srv_dict, modal_urls):
        active_ids, active_urls = _active_job_server_targets(local_jobs, all_urls)
        if srv_id not in active_ids and srv_url_norm not in active_urls:
            return {
                "online": bool(cached_families),
                "serverId": srv_id,
                "serverName": srv_name,
                "families": list(cached_families or _FALLBACK_FAMILIES),
                "skippedIdle": True,
            }

    try:
        client = _resolve_fizgig_client(srv, timeout=6.0, reason="schema")
        schema = client.schema()
        raw_families = schema.get("families") or []
        parsed: list[dict[str, Any]] = []
        for fam in raw_families:
            if not isinstance(fam, dict):
                continue
            key = str(fam.get("key") or "").strip()
            if not key:
                continue
            supports_edit = bool(edit_kind_label(fam))
            mp_row = form_row(fam, "DATASET_MEGAPIXELS")
            mp_choices = [
                str(c).strip() for c in (mp_row.get("choices") or []) if str(c).strip()
            ] or list(_DEFAULT_MP_CHOICES)
            first_row = form_row(fam, "SAMPLE_AT_FIRST")
            default_sample_first = bool(first_row.get("default", True))
            presets, advanced_fields = _extract_family_presets_and_fields(fam)
            parsed.append({
                "key": key,
                "displayName": str(fam.get("display_name") or key),
                "supportsEdit": supports_edit,
                "defaultMode": "i2i" if (supports_edit and "moss" in key.lower()) else "t2i",
                "megapixelChoices": mp_choices,
                "defaultSampleAtFirst": default_sample_first,
                "presets": presets,
                "advancedFields": advanced_fields,
            })
        if parsed:
            if srv_url_norm:
                _SCHEMA_CACHE[srv_url_norm] = list(parsed)
            return {
                "online": True,
                "serverId": srv_id,
                "serverName": srv_name,
                "families": parsed,
            }
    except FizgigError:
        pass

    return {
        "online": False,
        "serverId": srv_id,
        "serverName": srv_name,
        "families": list(cached_families or _FALLBACK_FAMILIES),
    }


def _resolve_sample_config(
    conn: sqlite3.Connection,
    *,
    collection_id: str,
    sample_ref_collection_id: str | None,
    sample_ref_asset_ids: list[str],
    sample_pairing: str,
    sample_max_outputs: int,
    sample_every_n_epochs: int,
    sample_prompts: list[str],
    val_collection_id: str | None = None,
    val_collection_name: str = "",
    val_collection_type: str = "",
    megapixels: str = "1.0",
    sample_at_first: bool = True,
    extra_warnings: list[str] | None = None,
) -> dict[str, Any]:
    pairing = (sample_pairing or "one_to_one").strip().lower()
    if pairing not in {"one_to_one", "matrix", "first_only"}:
        pairing = "one_to_one"
    max_outputs = max(1, min(24, int(sample_max_outputs or 6)))
    every_n = max(0, min(50, int(sample_every_n_epochs or 0)))

    ordered_ids: list[str] = []
    seen: set[str] = set()
    for raw_id in sample_ref_asset_ids or []:
        aid = str(raw_id or "").strip()
        if aid and aid not in seen:
            seen.add(aid)
            ordered_ids.append(aid)

    refs: list[dict[str, Any]] = []
    warnings: list[str] = list(extra_warnings or [])
    for aid in ordered_ids:
        row = conn.execute(
            "SELECT id, title, current_path, dimensions, kind FROM assets WHERE id = ? AND trashed = 0",
            (aid,),
        ).fetchone()
        if not row or row["kind"] != "image":
            warnings.append(f"参考图不存在或非图片：{aid}")
            continue
        if not Path(row["current_path"]).is_file():
            warnings.append(f"参考图源文件缺失：{row['title']}")
            continue
        refs.append({
            "id": row["id"],
            "title": row["title"],
            "dimensions": row["dimensions"] or "",
            "thumbnailUrl": f"/media/{row['id']}/thumb{_media_scope_query()}",
        })

    pairs: list[dict[str, Any]] = []
    if refs:
        if pairing == "first_only":
            pairs = [
                {"refId": refs[0]["id"], "refTitle": refs[0]["title"], "prompt": p}
                for p in sample_prompts
            ]
        elif pairing == "matrix":
            pairs = [
                {"refId": ref["id"], "refTitle": ref["title"], "prompt": p}
                for ref in refs
                for p in sample_prompts
            ]
        else:
            count = min(len(refs), len(sample_prompts))
            if len(refs) != len(sample_prompts):
                warnings.append(
                    f"一一对应模式下参考图({len(refs)}张)与Prompt({len(sample_prompts)}条)数量不一致，将取前 {count} 对"
                )
            pairs = [
                {"refId": refs[i]["id"], "refTitle": refs[i]["title"], "prompt": sample_prompts[i]}
                for i in range(count)
            ]
    else:
        pairs = [{"refId": "", "refTitle": "", "prompt": p} for p in sample_prompts]

    if len(pairs) > max_outputs:
        warnings.append(f"采样组合共 {len(pairs)} 组，将按上限截断为 {max_outputs} 张")
        pairs = pairs[:max_outputs]

    return {
        "valCollectionId": val_collection_id or None,
        "valCollectionName": val_collection_name,
        "valCollectionType": val_collection_type,
        "megapixels": str(megapixels or "1.0").strip() or "1.0",
        "sampleAtFirst": bool(sample_at_first),
        "refCollectionId": val_collection_id or sample_ref_collection_id or "",
        "refAssetIds": [r["id"] for r in refs],
        "refs": refs,
        "pairing": pairing,
        "maxOutputs": max_outputs,
        "everyNEpochs": every_n,
        "previewPairs": pairs,
        "outputsPerEpoch": len(pairs),
        "warnings": warnings,
    }


def _write_image_as_hq_jpg(zf: zipfile.ZipFile, src: Path, arc_stem: str) -> str:
    """Write ``src`` into ``zf`` as ``<arc_stem>.jpg`` (4:4:4 visually lossless JPEG).

    Already-upright RGB JPEGs are copied verbatim to avoid double-generation loss.
    Other formats (PNG, WebP, RGBA/P, grayscale, CMYK, EXIF-rotated JPEG) are
    normalized to upright RGB and encoded with ``quality=100, subsampling=0``.
    """
    arc_name = f"{arc_stem}.jpg"
    try:
        with Image.open(src) as im:
            exif = im.getexif()
            orientation = exif.get(274, 1) if exif else 1
            if (
                src.suffix.lower() in {".jpg", ".jpeg"}
                and im.format == "JPEG"
                and im.mode == "RGB"
                and orientation in (None, 1)
            ):
                zf.write(src, arcname=arc_name)
                return arc_name

            icc_profile = im.info.get("icc_profile")
            im = ImageOps.exif_transpose(im)
            has_alpha = im.mode in {"RGBA", "LA", "PA"} or (
                im.mode == "P" and "transparency" in im.info
            )
            if has_alpha:
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.getchannel("A"))
                rgb = bg
            elif im.mode != "RGB":
                rgb = im.convert("RGB")
            else:
                rgb = im

            save_kwargs: dict[str, Any] = {
                "format": "JPEG",
                "quality": 100,
                "subsampling": 0,
                "optimize": True,
            }
            if icc_profile:
                save_kwargs["icc_profile"] = icc_profile
            buf = io.BytesIO()
            rgb.save(buf, **save_kwargs)
    except OSError as exc:
        raise FizgigError(f"无法将图片转换为 JPEG：{src.name}: {exc}") from exc

    zf.writestr(arc_name, buf.getvalue())
    return arc_name


def _build_fizgig_dataset_zips(
    collection_id: str,
    train_mode: str,
    prepend_trigger: bool,
    tmp_dir: Path,
) -> tuple[Path, Path | None, str, str, str]:
    """Build flat Fizgig upload ZIPs for target images (+ control start images when i2i)."""
    with get_conn() as conn:
        col = conn.execute(
            "SELECT * FROM collections WHERE id = ? AND trashed = 0",
            (collection_id,),
        ).fetchone()
        if not col:
            raise KeyError(f"Collection not found: {collection_id}")
        slug = _ascii_slug(col["name"])
        trigger = (col["trigger_word"] or "").strip()
        is_i2i = train_mode == "i2i" or (col["dataset_type"] or "t2i") == "i2i"

        if is_i2i:
            rows = resolve_i2i_pair_rows(conn, collection_id)
        else:
            rows = resolve_dataset_asset_rows(conn, collection_id, kind="image")

    target_zip = tmp_dir / f"{slug}.zip"
    if is_i2i:
        control_slug = f"{slug}_start"
        control_zip = tmp_dir / f"{control_slug}.zip"
        sample_instruction = ""
        count = 0
        with (
            zipfile.ZipFile(target_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf_end,
            zipfile.ZipFile(control_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf_start,
        ):
            for r in rows:
                s_path = Path(r["start_path"])
                e_path = Path(r["end_path"])
                if not s_path.is_file() or not e_path.is_file():
                    continue
                stem = f"{count:04d}"
                _write_image_as_hq_jpg(zf_start, s_path, stem)
                _write_image_as_hq_jpg(zf_end, e_path, stem)
                raw_txt = r["instruction"] or r["end_caption"] or r["end_title"] or ""
                txt = _compose_caption(raw_txt, trigger, prepend_trigger)
                if not sample_instruction and txt:
                    sample_instruction = txt
                zf_end.writestr(f"{stem}.txt", txt.encode("utf-8"))
                count += 1
        if count == 0:
            raise FizgigError("I2I 配对源文件缺失，无法打包上传")
        return target_zip, control_zip, slug, control_slug, sample_instruction

    count = 0
    with zipfile.ZipFile(target_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for r in rows:
            src = Path(r["current_path"])
            if not src.is_file():
                continue
            stem = f"{count:04d}"
            _write_image_as_hq_jpg(zf, src, stem)
            txt = _compose_caption(r["caption"] or r["title"] or "", trigger, prepend_trigger)
            zf.writestr(f"{stem}.txt", txt.encode("utf-8"))
            count += 1
    if count == 0:
        raise FizgigError("数据集中没有可训练的图像文件")
    return target_zip, None, slug, "", ""


def _build_sample_refs_zip(ref_ids: list[str], tmp_dir: Path) -> tuple[Path | None, list[str]]:
    if not ref_ids:
        return None, []
    with get_conn() as conn:
        items: list[tuple[Path, str]] = []
        for aid in ref_ids:
            row = conn.execute(
                "SELECT title, current_path FROM assets WHERE id = ? AND trashed = 0 AND kind = 'image'",
                (aid,),
            ).fetchone()
            if row and Path(row["current_path"]).is_file():
                items.append((Path(row["current_path"]), str(row["title"] or "")))
    if not items:
        return None, []
    zip_path = tmp_dir / "sample_refs.zip"
    arc_names: list[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (p, title) in enumerate(items):
            raw_stem = Path(title).stem if title else p.stem
            safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", raw_stem).strip("._-") or f"ref_{idx}"
            arc = _write_image_as_hq_jpg(zf, p, f"{idx:02d}_{safe_stem}")
            arc_names.append(arc)
    return zip_path, arc_names


def _update_job(job_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
    if not fields:
        return None
    sets = [f"{k} = ?" for k in fields]
    params = [*fields.values(), job_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE training_jobs SET {', '.join(sets)} WHERE id = ?", params)
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        names = fetch_collection_names(conn) if row else {}
        cached_stats: dict[str, dict[str, Any]] = {}
        if row:
            with _DISPATCH_LOCK:
                st = _JOB_LOG_CACHE.get(job_id)
                if st and isinstance(st.get("systemStats"), dict):
                    cached_stats[job_id] = st["systemStats"]
            if job_id not in cached_stats:
                kv_row = conn.execute(
                    "SELECT value_json FROM kv_store WHERE key = ?",
                    (_log_kv_key(job_id),),
                ).fetchone()
                if kv_row and kv_row["value_json"]:
                    try:
                        cand = json.loads(kv_row["value_json"]).get("systemStats")
                        if isinstance(cand, dict) and cand:
                            cached_stats[job_id] = cand
                    except (TypeError, ValueError):
                        pass
    if not row:
        return None
    serialized = serialize_training_job(
        row, collection_names=names, system_stats_map=cached_stats or None
    )
    event_bus.publish("training.updated", {"job": serialized})
    return serialized


def _zip_content_sha256(zip_path: Path) -> tuple[str, int]:
    """Deterministic SHA-256 over sorted ZIP member names and uncompressed bytes."""
    h = hashlib.sha256()
    count = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in sorted(zf.infolist(), key=lambda item: item.filename):
            if info.is_dir():
                continue
            count += 1
            h.update(info.filename.encode("utf-8"))
            h.update(b"\0")
            h.update(str(info.file_size).encode("ascii"))
            h.update(b"\0")
            with zf.open(info, "r") as member:
                for chunk in iter(lambda: member.read(1024 * 1024), b""):
                    h.update(chunk)
            h.update(b"\n")
    return h.hexdigest(), count


def _load_upload_cache() -> dict[str, dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value_json FROM kv_store WHERE key = ?",
            (_UPLOAD_CACHE_KV_KEY,),
        ).fetchone()
    if not row:
        return {}
    try:
        parsed = json.loads(row["value_json"] or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _save_upload_cache_entry(cache_key: str, entry: dict[str, Any]) -> None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value_json FROM kv_store WHERE key = ?",
            (_UPLOAD_CACHE_KV_KEY,),
        ).fetchone()
        try:
            cur = json.loads(row["value_json"] or "{}") if row else {}
            if not isinstance(cur, dict):
                cur = {}
        except (TypeError, ValueError):
            cur = {}
        cur[cache_key] = entry
        conn.execute(
            """
            INSERT INTO kv_store (key, value_json)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
            """,
            (_UPLOAD_CACHE_KV_KEY, json.dumps(cur, ensure_ascii=False)),
        )


def _remote_folder_exists(
    client: FizgigClient,
    remote_path: str,
    folder: str,
    *,
    nested: bool = False,
) -> bool:
    norm_remote = str(remote_path or "").strip().rstrip("/")
    if not norm_remote:
        return False
    if not nested:
        try:
            for item in client.datasets().get("datasets") or []:
                if not isinstance(item, dict):
                    continue
                if str(item.get("name") or "") == folder:
                    return True
                if str(item.get("path") or "").strip().rstrip("/") == norm_remote:
                    return True
        except FizgigError:
            pass
    try:
        payload = client.samples(norm_remote)
        items = payload.get("items") or payload.get("samples") or []
        if isinstance(items, list) and len(items) > 0:
            return True
    except FizgigError:
        pass
    return False


def _upload_zip_if_changed(
    client: FizgigClient,
    server_url: str,
    zip_path: Path,
    folder: str,
    *,
    nested: bool = False,
    fallback_remote_path: str = "",
) -> tuple[str, bool]:
    """Upload a dataset ZIP only if content changed; isolate changed content in a versioned folder.

    - Matching content SHA-256 on the same server (even after a collection rename) reuses the
      existing remote folder without re-uploading.
    - When the same logical folder name receives *different* content, upload into
      ``<folder>_<sha8>`` so Fizgig's additive unzip never collides with stale ``.jpg``/``.png`` files.
    """
    digest, member_count = _zip_content_sha256(zip_path)
    norm_srv = _norm_url(server_url)
    cache_key = f"{norm_srv}|{folder}"
    cache = _load_upload_cache()
    cached = cache.get(cache_key)

    # 1. Exact folder + content hit
    if (
        isinstance(cached, dict)
        and str(cached.get("sha256") or "") == digest
        and str(cached.get("remotePath") or "").strip()
        and _remote_folder_exists(client, str(cached["remotePath"]), folder, nested=nested)
    ):
        return str(cached["remotePath"]).strip(), True

    # 2. Same content on same server under a previous name (e.g. after dataset rename)
    srv_prefix = f"{norm_srv}|"
    for key, entry in cache.items():
        if not key.startswith(srv_prefix) or key == cache_key or not isinstance(entry, dict):
            continue
        prev_folder = key.split("|", 1)[1]
        if bool(prev_folder.startswith("sample_refs/")) != bool(nested):
            continue
        if (
            str(entry.get("sha256") or "") == digest
            and str(entry.get("remotePath") or "").strip()
            and _remote_folder_exists(client, str(entry["remotePath"]), prev_folder, nested=nested)
        ):
            _save_upload_cache_entry(cache_key, {**entry, "updatedAt": int(time.time() * 1000)})
            return str(entry["remotePath"]).strip(), True

    # 3. Same folder previously held different bytes -> use fresh content-addressed folder
    #    to avoid Fizgig merging stale files (e.g. 0010.jpg + 0010.png collision).
    upload_folder = folder
    if (
        isinstance(cached, dict)
        and str(cached.get("sha256") or "")
        and str(cached.get("sha256") or "") != digest
    ):
        upload_folder = f"{folder}_{digest[:8]}"

    uploaded = client.upload_dataset(zip_path, upload_folder, nested=nested)
    remote_path = _extract_uploaded_path(
        uploaded,
        upload_folder,
        client,
        fallback_path=(
            f"{fallback_remote_path}_{digest[:8]}"
            if fallback_remote_path and upload_folder != folder
            else (fallback_remote_path or f"/mnt/fizgig/datasets/{upload_folder}")
        ),
        nested=nested,
    )
    entry_payload = {
        "sha256": digest,
        "remotePath": remote_path,
        "fileCount": member_count,
        "updatedAt": int(time.time() * 1000),
    }
    _save_upload_cache_entry(cache_key, entry_payload)
    if upload_folder != folder:
        _save_upload_cache_entry(f"{norm_srv}|{upload_folder}", entry_payload)
    return remote_path, False


def _extract_uploaded_path(
    uploaded: dict[str, Any],
    folder: str,
    client: FizgigClient,
    *,
    fallback_path: str = "",
    nested: bool = False,
) -> str:
    if isinstance(uploaded, dict):
        if uploaded.get("path"):
            return str(uploaded["path"])
        ds = uploaded.get("dataset")
        if isinstance(ds, dict) and ds.get("path"):
            return str(ds["path"])
    try:
        ds_resp = client.datasets()
        datasets = ds_resp.get("datasets") or []
        norm_folder = folder.strip("/")
        if not nested:
            for item in datasets:
                if item.get("name") == norm_folder and item.get("path"):
                    return str(item["path"])
        else:
            top_name, _, sub_rel = norm_folder.partition("/")
            for item in datasets:
                if item.get("name") == top_name and item.get("path"):
                    base_path = str(item["path"]).rstrip("/")
                    return f"{base_path}/{sub_rel}" if sub_rel else base_path
        root = str(ds_resp.get("root") or "").strip().rstrip("/")
        if not root:
            for item in datasets:
                p = str(item.get("path") or "").strip().rstrip("/")
                n = str(item.get("name") or "").strip("/")
                if p and n and not item.get("elsewhere") and p.endswith(f"/{n}"):
                    root = p[: -len(n) - 1].rstrip("/")
                    if root:
                        break
        if root:
            return f"{root}/{norm_folder}"
    except FizgigError:
        pass
    return fallback_path or f"/mnt/fizgig/datasets/{folder}"


def _pick_family_key(schema: dict[str, Any], requested: str, train_mode: str) -> str:
    families = [f for f in (schema.get("families") or []) if isinstance(f, dict) and f.get("key")]
    if not families:
        return "moss_image" if requested == "moss_image_edit" else (requested or ("moss_image" if train_mode == "i2i" else "krea2"))
    if requested:
        exact = next((f["key"] for f in families if f["key"] == requested), None)
        if exact:
            return exact
        if requested == "moss_image_edit":
            alias = next((f["key"] for f in families if f["key"] == "moss_image"), None)
            if alias:
                return alias
    if train_mode == "i2i":
        moss_edit = next(
            (f["key"] for f in families if f["key"] == "moss_image" and edit_kind_label(f)),
            None,
        )
        if moss_edit:
            return moss_edit
        edit_fam = next((f["key"] for f in families if edit_kind_label(f)), None)
        if edit_fam:
            return edit_fam
    return str(families[0]["key"])


_SPEED_RE = re.compile(r"^([0-9]+(?:\.[0-9]+)?)\s*(s/it|it/s)$", re.IGNORECASE)
_ALLOWED_REMOTE_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
_SAMPLE_REF_RE = re.compile(r"_r(\d+)_")
_REMOTE_REF_DIR_CACHE: dict[tuple[str, str], tuple[float, list[tuple[str, str]]]] = {}
_REMOTE_REF_CACHE_TTL = 60.0


def _parse_int(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return int(raw)
    text = str(raw).strip()
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _parse_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_eta_seconds(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return max(0, int(raw))
    text = str(raw).strip()
    if not text:
        return None
    if ":" in text:
        parts = text.split(":")
        if len(parts) in {2, 3}:
            try:
                nums = [int(p.strip()) for p in parts]
                if len(nums) == 2:
                    return max(0, nums[0] * 60 + nums[1])
                return max(0, nums[0] * 3600 + nums[1] * 60 + nums[2])
            except ValueError:
                return None
    num = _parse_float(text)
    return max(0, int(num)) if num is not None else None


def _parse_speed_it_per_sec(raw: Any) -> tuple[float | None, str]:
    if raw is None or isinstance(raw, bool):
        return None, ""
    if isinstance(raw, (int, float)):
        val = round(max(0.0, float(raw)), 6)
        return val, (f"{round(val, 2)} it/s" if val > 0 else "")
    text = str(raw).strip()
    if not text:
        return None, ""
    m = _SPEED_RE.match(text)
    if m:
        num = float(m.group(1))
        unit = m.group(2).lower()
        if unit == "s/it":
            return (round(1.0 / num, 6) if num > 0 else 0.0), text
        return round(num, 6), text
    num = _parse_float(text)
    if num is not None:
        val = round(max(0.0, num), 6)
        return val, f"{round(val, 2)} it/s"
    return None, text


def _parse_fizgig_run_metrics(run: dict[str, Any]) -> dict[str, Any]:
    prog = run.get("progress") if isinstance(run.get("progress"), dict) else {}
    epoch = _parse_int(prog["epoch"] if "epoch" in prog else run.get("epoch"))
    total_epochs = _parse_int(
        prog["total_epochs"] if "total_epochs" in prog else run.get("total_epochs")
    )
    step = _parse_int(prog["step"] if "step" in prog else run.get("step"))
    total_steps = _parse_int(
        prog["total_steps"] if "total_steps" in prog else run.get("total_steps")
    )
    loss = _parse_float(prog["loss"] if "loss" in prog else run.get("loss"))
    lr = str(prog.get("lr") if prog.get("lr") is not None else (run.get("lr") or "")).strip()
    speed_raw = prog.get("speed") if prog.get("speed") is not None else run.get("speed")
    speed_it, speed_text = _parse_speed_it_per_sec(speed_raw)
    if prog.get("eta") is not None:
        eta_raw = prog.get("eta")
    elif run.get("eta_seconds") is not None:
        eta_raw = run.get("eta_seconds")
    else:
        eta_raw = run.get("eta")
    eta_sec = _parse_eta_seconds(eta_raw)
    eta_text = str(prog.get("eta") or "").strip()
    percent = _parse_float(prog["percent"] if "percent" in prog else run.get("percent"))
    if percent is None and step is not None and total_steps and total_steps > 0:
        percent = round(min(100.0, max(0.0, (step * 100.0) / total_steps)), 1)
    return {
        "epoch": epoch,
        "total_epochs": total_epochs,
        "step": step,
        "total_steps": total_steps,
        "loss": round(loss, 4) if loss is not None else None,
        "lr": lr,
        "speed_it_per_sec": speed_it,
        "speed_text": speed_text,
        "eta_sec": eta_sec,
        "eta_text": eta_text,
        "percent": percent,
    }


def _resolve_remote_ref_list(
    client: FizgigClient,
    server_id: str,
    sample_ref_dir: str,
    sample_ref_file: str,
) -> list[tuple[str, str]]:
    clean_dir = sample_ref_dir.strip()
    clean_file = sample_ref_file.strip()
    if clean_dir:
        cache_key = (server_id, clean_dir)
        now = time.monotonic()
        with _DISPATCH_LOCK:
            cached = _REMOTE_REF_DIR_CACHE.get(cache_key)
            if cached and (now - cached[0]) < _REMOTE_REF_CACHE_TTL:
                return list(cached[1])
        try:
            res = client.samples(clean_dir, "")
            items = res.get("items")
            if not isinstance(items, list):
                items = res.get("samples")
            refs: list[tuple[str, str]] = []
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    r_path = str(item.get("path") or "").strip()
                    if not r_path:
                        continue
                    r_name = str(item.get("name") or Path(r_path).name).strip()
                    refs.append((r_name, r_path))
            refs.sort(key=lambda pair: pair[0])
            with _DISPATCH_LOCK:
                _REMOTE_REF_DIR_CACHE[cache_key] = (now, refs)
            return list(refs)
        except FizgigError:
            if clean_file:
                return [(Path(clean_file).name, clean_file)]
            return []
    if clean_file:
        return [(Path(clean_file).name, clean_file)]
    return []


def _remote_media_cache_path(server_id: str, remote_path: str) -> Path:
    clean_path = str(remote_path or "").strip()
    ext = Path(clean_path).suffix.lower()
    if ext not in _ALLOWED_REMOTE_IMAGE_EXTS:
        ext = ".png"
    digest = hashlib.sha256(f"{server_id}|{clean_path}".encode("utf-8")).hexdigest()
    return train_samples_dir() / "_remote_cache" / f"{digest}{ext}"


def _write_media_cache(cache_path: Path, data: bytes) -> None:
    if not data:
        return
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_name(cache_path.name + ".part")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, cache_path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _ensure_remote_media_cached(client: FizgigClient, server_id: str, remote_path: str) -> None:
    """Download a sample/ref image once to local disk while the training worker is already active."""
    if not server_id or not remote_path or not remote_path.startswith("/"):
        return
    cache_path = _remote_media_cache_path(server_id, remote_path)
    if cache_path.is_file() and cache_path.stat().st_size > 0:
        return
    try:
        resp = client.media(remote_path)
        try:
            data = resp.content
        finally:
            resp.close()
        _write_media_cache(cache_path, data)
    except FizgigError:
        pass


def _fetch_fizgig_samples(
    client: FizgigClient,
    *,
    server_id: str,
    output_dir: str,
    lora_name: str,
    fallback_folder: str = "",
    run_id: str = "",
    current_epoch: int = 0,
    sample_ref_dir: str = "",
    sample_ref_file: str = "",
    sample_pairing: str = "one_to_one",
) -> list[dict[str, Any]]:
    folder = f"{output_dir.rstrip('/')}/sample" if output_dir.strip() else fallback_folder.strip()
    if not folder:
        return []
    run_arg = lora_name.strip() if output_dir.strip() else (run_id.strip() or lora_name.strip())
    try:
        smp_res = client.samples(folder, run_arg)
    except FizgigError:
        return []
    raw_items = smp_res.get("items")
    if not isinstance(raw_items, list):
        raw_items = smp_res.get("samples")
    if not isinstance(raw_items, list) or not raw_items:
        return []

    ref_list: list[tuple[str, str]] = []
    if server_id and (sample_ref_dir.strip() or sample_ref_file.strip()):
        ref_list = _resolve_remote_ref_list(
            client, server_id, sample_ref_dir, sample_ref_file
        )
    pairing_mode = (sample_pairing or "one_to_one").strip().lower()

    formatted: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items[:24]):
        if not isinstance(item, dict):
            continue
        remote_path = str(item.get("path") or "").strip()
        if remote_path and server_id:
            _ensure_remote_media_cached(client, server_id, remote_path)
            thumb = (
                f"/api/training/remote-media?server_id={quote(server_id, safe='')}"
                f"&path={quote(remote_path, safe='')}"
            )
        else:
            thumb = str(item.get("url") or item.get("thumbnailUrl") or "").strip()
        if not thumb:
            continue

        sample_name = str(item.get("name") or f"smp_{idx}")
        epoch_val = _parse_int(item.get("epoch"))
        idx_val = _parse_int(item.get("idx"))

        ref_idx: int | None = None
        ref_match = _SAMPLE_REF_RE.search(sample_name)
        if ref_match:
            ref_idx = max(0, int(ref_match.group(1)) - 1)
        elif pairing_mode == "first_only" and ref_list:
            ref_idx = 0
        elif idx_val is not None:
            ref_idx = idx_val

        entry: dict[str, Any] = {
            "id": sample_name,
            "epoch": epoch_val if epoch_val is not None else current_epoch,
            "prompt": str(item.get("prompt") or ""),
            "thumbnailUrl": thumb,
        }
        if idx_val is not None:
            entry["idx"] = idx_val
        if ref_list and ref_idx is not None and 0 <= ref_idx < len(ref_list):
            ref_name, ref_path = ref_list[ref_idx]
            _ensure_remote_media_cached(client, server_id, ref_path)
            entry["refTitle"] = ref_name
            entry["refUrl"] = (
                f"/api/training/remote-media?server_id={quote(server_id, safe='')}"
                f"&path={quote(ref_path, safe='')}"
            )
        formatted.append(entry)
    return formatted


def _epoch_sec_to_ms(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value > 0:
        num = float(value)
        return int(num if num > 1e12 else num * 1000)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            num = float(raw)
        except ValueError:
            return None
        if num > 0:
            return int(num if num > 1e12 else num * 1000)
    return None


def _log_kv_key(job_id: str) -> str:
    return f"train_telemetry_v1:{job_id}"


def _persist_job_log_state(job_id: str, st: dict[str, Any]) -> None:
    payload = {
        "lines": list(st.get("lines") or [])[-_MAX_LOG_LINES:],
        "next": int(st.get("next") or 0),
        "stage": str(st.get("stage") or ""),
        "speedText": str(st.get("speedText") or ""),
        "etaText": str(st.get("etaText") or ""),
        "percent": float(st.get("percent") or 0.0),
        "lossHistory": list(st.get("lossHistory") or [])[-_MAX_LOSS_POINTS:],
        "lastEpoch": int(st.get("lastEpoch") or 0),
        "systemStats": st.get("systemStats"),
        "updatedAt": int(st.get("updatedAt") or 0),
    }
    try:
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO kv_store (key, value_json)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                """,
                (_log_kv_key(job_id), json.dumps(payload, ensure_ascii=False)),
            )
    except Exception:  # noqa: BLE001
        pass


def _ensure_job_log_state(job_id: str) -> dict[str, Any]:
    with _DISPATCH_LOCK:
        st = _JOB_LOG_CACHE.get(job_id)
        if st is not None:
            return st
        persisted: dict[str, Any] = {}
        try:
            with get_conn() as conn:
                row = conn.execute(
                    "SELECT value_json FROM kv_store WHERE key = ?",
                    (_log_kv_key(job_id),),
                ).fetchone()
            if row and row["value_json"]:
                cand = json.loads(row["value_json"])
                if isinstance(cand, dict):
                    persisted = cand
        except Exception:  # noqa: BLE001
            persisted = {}
        st = {
            "lines": list(persisted.get("lines") or [])[-_MAX_LOG_LINES:],
            "next": int(persisted.get("next") or 0),
            "stage": str(persisted.get("stage") or ""),
            "speedText": str(persisted.get("speedText") or ""),
            "etaText": str(persisted.get("etaText") or ""),
            "percent": float(persisted.get("percent") or 0.0),
            "lossHistory": list(persisted.get("lossHistory") or [])[-_MAX_LOSS_POINTS:],
            "lastEpoch": int(persisted.get("lastEpoch") or 0),
            "systemStats": (
                persisted.get("systemStats")
                if isinstance(persisted.get("systemStats"), dict)
                else None
            ),
            "updatedAt": int(persisted.get("updatedAt") or 0),
        }
        _JOB_LOG_CACHE[job_id] = st
        return st


_LOG_SAVE_RE = re.compile(r"\[save\]\s+(/[^\s]+\.safetensors)\s*$")
_COLAB_CKPT_UPLOAD_INFLIGHT: set[tuple[str, str]] = set()
_COLAB_CKPT_UPLOAD_DONE: set[tuple[str, str]] = set()


def _reset_job_log_state(job_id: str) -> None:
    empty: dict[str, Any] = {
        "cursor": 0,
        "next": 0,
        "lines": [],
        "lossHistory": [],
        "stage": "",
        "speedText": "",
        "etaText": "",
        "percent": 0.0,
        "lastEpoch": 0,
        "systemStats": None,
        "updatedAt": int(time.time() * 1000),
    }
    with _DISPATCH_LOCK:
        _JOB_LOG_CACHE[job_id] = empty
    _persist_job_log_state(job_id, empty)


def _upsert_loss_point(st: dict[str, Any], step: int, epoch: int, loss: float) -> bool:
    if step <= 0 or loss <= 0:
        return False
    rounded = round(float(loss), 5)
    hist: list[dict[str, Any]] = st["lossHistory"]
    for idx in range(len(hist) - 1, -1, -1):
        cur_step = int(hist[idx].get("step") or 0)
        if cur_step == step:
            changed = hist[idx].get("loss") != rounded or (epoch > 0 and hist[idx].get("epoch") != epoch)
            if changed:
                hist[idx] = {
                    "step": step,
                    "epoch": epoch or int(hist[idx].get("epoch") or 0),
                    "loss": rounded,
                }
            return changed
        if cur_step < step:
            hist.insert(idx + 1, {"step": step, "epoch": epoch, "loss": rounded})
            if len(hist) > _MAX_LOSS_POINTS:
                del hist[:-_MAX_LOSS_POINTS]
            return True
    hist.insert(0, {"step": step, "epoch": epoch, "loss": rounded})
    if len(hist) > _MAX_LOSS_POINTS:
        del hist[:-_MAX_LOSS_POINTS]
    return True


def _parse_loss_from_log_line(st: dict[str, Any], text: str) -> bool:
    if text.strip().startswith("=== Fizgig run,"):
        st["lossHistory"] = []
        st["lastEpoch"] = 0
        st["savedCheckpoints"] = []
        return True
    save_match = _LOG_SAVE_RE.search(text)
    if save_match:
        ckpt_path = save_match.group(1).strip()
        saved = st.setdefault("savedCheckpoints", [])
        if ckpt_path and ckpt_path not in saved:
            saved.append(ckpt_path)
    ep_match = _LOG_EPOCH_RE.search(text)
    if ep_match:
        try:
            st["lastEpoch"] = max(int(st.get("lastEpoch") or 0), int(ep_match.group("epoch")))
        except ValueError:
            pass
    m = _LOG_STEP_RE.search(text)
    if m:
        step = int(m.group("step"))
        total = int(m.group("total"))
        loss = float(m.group("loss"))
        speed = str(m.group("speed") or "").strip()
        eta = str(m.group("eta") or "").strip()
        if speed:
            st["speedText"] = speed
        if eta:
            st["etaText"] = eta
        if total > 0:
            st["percent"] = round((step / total) * 100.0, 2)
        return _upsert_loss_point(st, step, int(st.get("lastEpoch") or 0), loss)
    m2 = _LOG_STEP_SIMPLE_RE.search(text)
    if m2:
        step = int(m2.group("step"))
        loss = float(m2.group("loss"))
        return _upsert_loss_point(st, step, int(st.get("lastEpoch") or 0), loss)
    return False


def _record_job_telemetry(job_id: str, run: dict[str, Any], metrics: dict[str, Any]) -> None:
    st = _ensure_job_log_state(job_id)
    should_persist = False
    with _DISPATCH_LOCK:
        stage = str(run.get("stage") or "").strip()
        if stage:
            st["stage"] = stage
        if metrics.get("speed_text"):
            st["speedText"] = str(metrics["speed_text"])
        if metrics.get("eta_text"):
            st["etaText"] = str(metrics["eta_text"])
        if metrics.get("percent") is not None:
            st["percent"] = float(metrics["percent"])
        step_val = metrics.get("step")
        loss_val = metrics.get("loss")
        epoch_val = int(metrics.get("epoch") or 0)
        if (
            isinstance(step_val, (int, float))
            and isinstance(loss_val, (int, float))
        ):
            should_persist = _upsert_loss_point(st, int(step_val), epoch_val, float(loss_val))
        st["updatedAt"] = int(time.time() * 1000)
    if should_persist:
        _persist_job_log_state(job_id, st)


def _normalize_system_stats(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    vram = raw.get("vram") if isinstance(raw.get("vram"), (list, tuple)) else []
    ram = raw.get("ram") if isinstance(raw.get("ram"), (list, tuple)) else []
    disk = raw.get("disk") if isinstance(raw.get("disk"), dict) else {}

    def _safe_int(val: Any) -> int:
        try:
            return max(0, int(val or 0))
        except (TypeError, ValueError):
            return 0

    vram_used = _safe_int(vram[0] if len(vram) >= 1 else 0)
    vram_total = _safe_int(vram[1] if len(vram) >= 2 else 0)
    ram_used = _safe_int(ram[0] if len(ram) >= 1 else 0)
    ram_total = _safe_int(ram[1] if len(ram) >= 2 else 0)
    disk_used = _safe_int(disk.get("used"))
    disk_total = _safe_int(disk.get("total"))
    disk_free = _safe_int(disk.get("free"))
    device_name = str(raw.get("device_name") or "").strip()
    if not (vram_total or ram_total or disk_total or disk_free or device_name):
        return None
    return {
        "deviceName": device_name,
        "vramUsed": vram_used,
        "vramTotal": vram_total,
        "vramPeak": _safe_int(raw.get("vram_peak")),
        "ramUsed": ram_used,
        "ramTotal": ram_total,
        "ramPeak": _safe_int(raw.get("ram_peak")),
        "diskUsed": disk_used,
        "diskTotal": disk_total,
        "diskFree": disk_free,
        "updatedAt": int(time.time() * 1000),
    }


def _pull_job_logs_incremental(job_id: str, client: FizgigClient, *, wait: float = 1.0) -> str:
    """Pull new Fizgig log lines incrementally from cursor and persist locally.

    Returns an error string on failure, or empty string on success.
    """
    log_fn = getattr(client, "log_lines", None)
    if not callable(log_fn):
        return ""
    st = _ensure_job_log_state(job_id)
    with _DISPATCH_LOCK:
        fetch_since = int(st.get("next") or 0)
    try:
        res = log_fn(since=fetch_since, wait=min(2.0, max(0.3, wait)))
    except FizgigError as exc:
        return str(exc)

    raw_lines = res.get("lines") or []
    next_cursor = int(res.get("next") or fetch_since)
    changed = False
    with _DISPATCH_LOCK:
        buf: list[dict[str, Any]] = st["lines"]
        seen = {int(item.get("line") or 0) for item in buf}
        for item in raw_lines:
            if not isinstance(item, dict):
                continue
            ln = int(item.get("line") or 0)
            if ln > 0 and ln in seen:
                continue
            raw_text = item.get("text")
            text = raw_text if isinstance(raw_text, str) else str(raw_text)
            if "\x00clear" in text:
                if ln > 0:
                    seen.add(ln)
                continue
            text = text.rstrip("\r\n")
            if text.startswith("\n"):
                text = text.lstrip("\r\n")
            _parse_loss_from_log_line(st, text)
            buf.append({"line": ln, "text": text})
            if ln > 0:
                seen.add(ln)
            changed = True
        if len(buf) > _MAX_LOG_LINES:
            del buf[:-_MAX_LOG_LINES]
        if next_cursor > int(st.get("next") or 0):
            st["next"] = next_cursor
            changed = True
        st["updatedAt"] = int(time.time() * 1000)
    if changed:
        _persist_job_log_state(job_id, st)
    return ""


def _sync_job_loss_from_fizgig(
    job_id: str,
    client: FizgigClient,
    *,
    run_id: str = "",
    is_running: bool = False,
) -> bool:
    """Fetch per-run loss curve from Fizgig /api/runs/loss (isolated from other runs)."""
    if not run_id and not is_running:
        return False
    run_loss_fn = getattr(client, "run_loss", None)
    if not callable(run_loss_fn):
        return False
    try:
        data = run_loss_fn(run_id=run_id, live=is_running and not run_id)
    except FizgigError:
        return False
    if not isinstance(data, dict):
        return False

    raw_points = data.get("points") or []
    raw_avg = data.get("running_avg") or []
    epoch_by_step: dict[int, int] = {}
    fallback_pts: list[dict[str, Any]] = []
    for item in raw_points:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            continue
        try:
            s = int(item[0])
            ep = int(item[1])
            lv = float(item[2])
        except (TypeError, ValueError):
            continue
        if s > 0 and lv > 0:
            epoch_by_step[s] = ep
            fallback_pts.append({"step": s, "epoch": ep, "loss": round(lv, 5)})

    parsed: list[dict[str, Any]] = []
    for item in raw_avg:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        try:
            s = int(item[0])
            lv = float(item[1])
        except (TypeError, ValueError):
            continue
        if s > 0 and lv > 0:
            parsed.append({"step": s, "epoch": epoch_by_step.get(s, 0), "loss": round(lv, 5)})

    if not parsed:
        parsed = fallback_pts
    if not parsed:
        return False

    if len(parsed) > _MAX_LOSS_POINTS:
        stride = (len(parsed) - 1) / (_MAX_LOSS_POINTS - 1)
        sampled = [parsed[int(round(i * stride))] for i in range(_MAX_LOSS_POINTS - 1)]
        sampled.append(parsed[-1])
        parsed = sampled

    st = _ensure_job_log_state(job_id)
    with _DISPATCH_LOCK:
        run_id_changed = False
        if run_id:
            prev_run_id = str(st.get("runId") or "")
            if prev_run_id != run_id:
                st["runId"] = run_id
                if prev_run_id:
                    run_id_changed = True
                    st["lines"] = []
                    st["next"] = 0
                    st["cursor"] = 0
                    st["lossHistory"] = []
        existing_hist: list[dict[str, Any]] = [] if run_id_changed else list(st.get("lossHistory") or [])
        last_parsed_step = int(parsed[-1]["step"])
        trailing = [pt for pt in existing_hist if int(pt.get("step") or 0) > last_parsed_step]
        merged = (parsed + trailing)[-_MAX_LOSS_POINTS:]
        if not run_id_changed and existing_hist == merged:
            return False
        st["lossHistory"] = merged
        st["updatedAt"] = int(time.time() * 1000)
    _persist_job_log_state(job_id, st)
    return True


def find_job_workspace(job_id: str) -> str | None:
    """Return the id of the workspace whose database owns ``job_id``.

    The training queue is a global page, so an action on one job must run
    against THAT job's workspace even while the request is scoped to another.
    """
    from .. import workspaces as ws_registry

    try:
        entries = ws_registry.list_workspaces()
    except Exception:
        return None
    for entry in entries:
        ws_id = str(entry.get("id") or "")
        db_file = ws_registry.workspace_dir(ws_id) / "workspace.sqlite3"
        if not db_file.exists():
            continue
        try:
            conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
            try:
                row = conn.execute(
                    "SELECT 1 FROM training_jobs WHERE id = ?", (job_id,)
                ).fetchone()
            finally:
                conn.close()
        except sqlite3.Error:
            continue
        if row:
            return ws_id
    return None


@contextmanager
def scoped_to_job_workspace(job_id: str):
    """Run a block against the workspace that owns ``job_id``.

    Every path helper (db_path/blobs_dir/train_samples_dir) resolves through the
    active-workspace context var, so temporarily switching it makes all the
    existing job code operate on the right domain without threading an id
    through dozens of functions.
    """
    from .. import workspaces as ws_registry

    owner = find_job_workspace(job_id)
    if not owner:
        yield
        return
    token = ws_registry.set_active_workspace(owner)
    try:
        yield owner
    finally:
        ws_registry._active_workspace_id.reset(token)


def get_job_logs(
    job_id: str,
    *,
    since: int = 0,
    wait: float = 1.2,
    refresh: bool = False,
) -> dict[str, Any]:
    """Return locally cached incremental Fizgig logs & telemetry instantaneously.

    By default this is a pure local read (0 remote HTTP calls) because the
    background training worker (_poll_fizgig_run) pulls logs incrementally.
    Only when refresh=True AND the job is actively running does it trigger an
    immediate backend pull.
    """
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        srv = _pick_training_server(conn, row["server_id"])

    phase = str(row["phase"] or "")
    is_running = phase in _ACTIVE_LOG_PHASES
    st = _ensure_job_log_state(job_id)
    req_since = max(0, int(since or 0))
    fetch_error = ""
    fizgig_run_id = str(row["fizgig_run_id"] or "").strip()

    if refresh and srv and str(srv["status"]) == "online":
        client = _resolve_fizgig_client(srv, timeout=8.0, reason="logs")
        if is_running:
            fetch_error = _pull_job_logs_incremental(job_id, client, wait=wait)
        _sync_job_loss_from_fizgig(
            job_id,
            client,
            run_id=fizgig_run_id,
            is_running=is_running,
        )
    elif refresh and is_running:
        fetch_error = "训练节点当前离线，暂无法拉取实时日志"
    elif not st.get("lossHistory") and srv and str(srv["status"]) == "online" and (fizgig_run_id or is_running):
        _sync_job_loss_from_fizgig(
            job_id,
            _resolve_fizgig_client(srv, timeout=8.0, reason="logs"),
            run_id=fizgig_run_id,
            is_running=is_running,
        )

    with _DISPATCH_LOCK:
        all_lines = list(st["lines"])
        cur_next = int(st.get("next") or 0)
        telemetry = {
            "stage": str(st.get("stage") or ""),
            "speedText": str(st.get("speedText") or ""),
            "etaText": str(st.get("etaText") or ""),
            "percent": float(st.get("percent") or 0.0),
            "lossHistory": list(st.get("lossHistory") or []),
            "systemStats": st.get("systemStats"),
            "updatedAt": int(st.get("updatedAt") or 0),
        }

    out_lines = [item for item in all_lines if int(item.get("line") or 0) > req_since] if req_since > 0 else all_lines
    return {
        "jobId": job_id,
        "phase": phase,
        "running": is_running,
        "blocked": not is_running,
        "reason": "" if is_running else "任务未在运行中，仅显示已缓存日志",
        "error": fetch_error,
        "lines": out_lines,
        "next": cur_next,
        "totalBuffered": len(all_lines),
        "telemetry": telemetry,
    }


def _maybe_upload_colab_checkpoints_to_hf(
    job_id: str,
    server_id: str,
    client: FizgigClient,
    *,
    lora_name: str,
    cur_epoch: int,
    run: dict[str, Any],
) -> None:
    """Auto-upload newly saved `.safetensors` checkpoints to HF on Colab runs."""
    import tempfile

    with get_server_conn() as sconn:
        srv_row = sconn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
    with get_conn() as conn:
        job_row = conn.execute(
            "SELECT dataset_name, target_lora FROM training_jobs WHERE id = ?", (job_id,)
        ).fetchone()
    if not srv_row or not job_row:
        return
    try:
        srv_cfg = json.loads(srv_row["config_json"] or "{}")
    except (TypeError, ValueError):
        srv_cfg = {}
    is_colab = str(srv_row["kind"] or "").lower() == "colab" or (
        isinstance(srv_cfg, dict) and str(srv_cfg.get("launcher_mode") or "").lower() == "colab"
    )
    if not is_colab:
        return

    data_dir = get_data_dir()
    hf_cfg = _hf_backup.load(data_dir)
    hf_tok = _hf_backup.token(data_dir)
    if not hf_cfg.get("enabled") or not str(hf_cfg.get("repo") or "").strip() or not hf_tok:
        return

    st = _ensure_job_log_state(job_id)
    with _DISPATCH_LOCK:
        candidates = list(st.get("savedCheckpoints") or [])
    output_dir = str(run.get("output_dir") or "/content/fizgig/output_loras").strip().rstrip("/")
    if output_dir and lora_name and cur_epoch > 1:
        for ep in range(1, cur_epoch):
            ep_path = f"{output_dir}/{lora_name}-{ep:06d}.safetensors"
            if ep_path not in candidates:
                candidates.append(ep_path)

    pending: list[str] = []
    with _DISPATCH_LOCK:
        for p in candidates:
            key = (job_id, p)
            if key not in _COLAB_CKPT_UPLOAD_DONE and key not in _COLAB_CKPT_UPLOAD_INFLIGHT:
                _COLAB_CKPT_UPLOAD_INFLIGHT.add(key)
                pending.append(p)
    if not pending:
        return

    dataset = _ascii_slug(str(job_row["dataset_name"] or lora_name))
    stored_target = str(job_row["target_lora"] or "").strip()
    target, version = _hf_backup.split_target_and_version(lora_name, stored_target)
    resolved_repo, resolved_prefix = _hf_backup.repo_and_prefix(
        hf_cfg, dataset=dataset, lora=lora_name, target=target, version=version
    )
    private = bool(hf_cfg.get("private", True))

    def _worker() -> None:
        try:
            from huggingface_hub import HfApi

            api = HfApi(token=hf_tok)
            api.create_repo(resolved_repo, repo_type="model", private=private, exist_ok=True)
            for remote_path in pending:
                key = (job_id, remote_path)
                filename = Path(remote_path).name
                repo_path = f"{resolved_prefix}/loras/{filename}"
                try:
                    with client.open_download(remote_path) as resp:
                        if resp.status_code == 404:
                            with _DISPATCH_LOCK:
                                _COLAB_CKPT_UPLOAD_DONE.add(key)
                            continue
                        resp.raise_for_status()
                        with tempfile.TemporaryDirectory(prefix="lf-ckpt-") as tmpdir:
                            part_path = Path(tmpdir) / f"{filename}.part"
                            final_path = Path(tmpdir) / filename
                            size = 0
                            with part_path.open("wb") as fh:
                                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                                    if chunk:
                                        fh.write(chunk)
                                        size += len(chunk)
                            if size <= 0:
                                continue
                            part_path.rename(final_path)
                            try:
                                existing = api.get_paths_info(
                                    resolved_repo, [repo_path], repo_type="model"
                                )
                                if existing and int(getattr(existing[0], "size", -1) or -1) == size:
                                    with _DISPATCH_LOCK:
                                        _COLAB_CKPT_UPLOAD_DONE.add(key)
                                    continue
                            except Exception:  # noqa: BLE001
                                pass
                            api.upload_file(
                                path_or_fileobj=str(final_path),
                                path_in_repo=repo_path,
                                repo_id=resolved_repo,
                                repo_type="model",
                            )
                    with _DISPATCH_LOCK:
                        _COLAB_CKPT_UPLOAD_DONE.add(key)
                    event_bus.publish(
                        "toast",
                        {"message": f"已自动备份检查点至 HF：{filename} → {resolved_repo}/{repo_path}"},
                    )
                except Exception as exc:  # noqa: BLE001
                    event_bus.publish(
                        "toast",
                        {"message": f"检查点 {filename} 自动备份 HF 失败：{exc}"},
                    )
                finally:
                    with _DISPATCH_LOCK:
                        _COLAB_CKPT_UPLOAD_INFLIGHT.discard(key)
        except Exception:  # noqa: BLE001
            with _DISPATCH_LOCK:
                for remote_path in pending:
                    _COLAB_CKPT_UPLOAD_INFLIGHT.discard((job_id, remote_path))

    threading.Thread(
        target=_worker,
        name=f"lf-colab-ckpt-hf-{job_id}",
        daemon=True,
    ).start()


def _poll_fizgig_run(
    *,
    job_id: str,
    client: FizgigClient,
    server_id: str = "",
    output_dir: str = "",
    remote_dataset_path: str,
    lora_name: str,
    rank: int,
    target_epochs: int,
    is_test_stage: bool,
    stop_ev: threading.Event,
) -> None:
    last_output_dir = output_dir.strip()
    last_values: dict[str, Any] = {}
    while not stop_ev.is_set():
        try:
            run = client.run()
        except FizgigError:
            stop_ev.wait(_POLL_INTERVAL)
            continue

        state = str(run.get("state") or "").lower()
        cur_out = str(run.get("output_dir") or "").strip()
        if cur_out:
            last_output_dir = cur_out
        if isinstance(run.get("values"), dict) and run.get("values"):
            last_values = dict(run["values"])
        effective_values = (
            run["values"] if isinstance(run.get("values"), dict) and run.get("values") else last_values
        )

        metrics = _parse_fizgig_run_metrics(run)
        _record_job_telemetry(job_id, run, metrics)
        patch: dict[str, Any] = {}
        if state not in {"idle"}:
            _pull_job_logs_incremental(job_id, client, wait=0.8)
            _sync_job_loss_from_fizgig(
                job_id,
                client,
                run_id=str(run.get("history_id") or ""),
                is_running=True,
            )
            stats_fn = getattr(client, "stats", None)
            if callable(stats_fn):
                try:
                    norm_stats = _normalize_system_stats(stats_fn())
                    if norm_stats:
                        st = _ensure_job_log_state(job_id)
                        with _DISPATCH_LOCK:
                            st["systemStats"] = norm_stats
                        _persist_job_log_state(job_id, st)
                        dev_name = str(norm_stats.get("deviceName") or "").strip()
                        if dev_name:
                            patch["gpu"] = dev_name
                            try:
                                with get_server_conn() as sconn:
                                    sconn.execute(
                                        "UPDATE servers SET gpu = ? WHERE id = ? AND kind = 'fizgig' AND (gpu IS NULL OR gpu = '' OR gpu != ?)",
                                        (dev_name, server_id, dev_name),
                                    )
                            except Exception:  # noqa: BLE001
                                pass
                except FizgigError:
                    pass
        if run.get("history_id"):
            patch["fizgig_run_id"] = str(run["history_id"])
        run_started_ms = _epoch_sec_to_ms(run.get("started_at"))
        if run_started_ms:
            patch["started_at"] = run_started_ms
        if metrics.get("epoch") is not None:
            patch["current_epoch"] = int(metrics["epoch"])
        if metrics.get("step") is not None:
            patch["step"] = int(metrics["step"])
        if metrics.get("total_steps") and metrics["total_steps"] > 0:
            patch["total_steps"] = int(metrics["total_steps"])
        if metrics.get("loss") is not None:
            patch["loss"] = float(metrics["loss"])
        if metrics.get("lr"):
            patch["lr"] = str(metrics["lr"])
        if metrics.get("speed_it_per_sec") is not None:
            patch["speed_it_per_sec"] = float(metrics["speed_it_per_sec"])
        if metrics.get("eta_sec") is not None:
            patch["eta_sec"] = max(0, int(metrics["eta_sec"]))

        _maybe_upload_colab_checkpoints_to_hf(
            job_id,
            server_id,
            client,
            lora_name=lora_name,
            cur_epoch=int(patch.get("current_epoch") or 0),
            run=run,
        )

        formatted_samples = _fetch_fizgig_samples(
            client,
            server_id=server_id,
            output_dir=cur_out or last_output_dir,
            lora_name=str(run.get("lora") or lora_name),
            fallback_folder=remote_dataset_path,
            run_id=str(run.get("history_id") or ""),
            current_epoch=int(patch.get("current_epoch") or 0),
            sample_ref_dir=str(effective_values.get("SAMPLE_REFERENCE_DIR") or ""),
            sample_ref_file=str(effective_values.get("SAMPLE_REFERENCE") or ""),
            sample_pairing=str(effective_values.get("SAMPLE_PAIRING") or "one_to_one"),
        )
        if formatted_samples:
            patch["samples_json"] = json.dumps(formatted_samples, ensure_ascii=False)

        if state in {"completed", "done", "finished", "idle"}:
            ended_ms = _epoch_sec_to_ms(run.get("ended_at")) or int(time.time() * 1000)
            hist_result = ""
            if state == "idle":
                hist_result = str(run.get("result") or "").strip().lower()
                rid_chk = str(patch.get("fizgig_run_id") or run.get("history_id") or "").strip()
                if not hist_result and rid_chk and callable(getattr(client, "runs", None)):
                    try:
                        rec_list = (client.runs() or {}).get("runs") or []
                        matched_rec = next(
                            (item for item in rec_list if isinstance(item, dict) and str(item.get("id") or "") == rid_chk),
                            None,
                        )
                        if matched_rec is not None:
                            hist_result = str(matched_rec.get("result") or "").strip().lower()
                    except FizgigError:
                        pass

                cur_ep = int(patch.get("current_epoch") or 0)
                cur_step = int(patch.get("step") or 0)
                cur_total = int(patch.get("total_steps") or 0)
                reached_goal = (
                    (target_epochs > 0 and cur_ep >= target_epochs)
                    or (cur_total > 0 and cur_step >= cur_total)
                )
                truly_finished = (
                    hist_result in {"finished", "completed", "done", "ok"}
                    or (hist_result == "" and reached_goal)
                )
                if not truly_finished:
                    if hist_result in {"stopped", "paused", "cancelled", "canceled", "aborted"}:
                        patch["phase"] = "stopped"
                        patch["error"] = f"训练已停止（Fizgig result={hist_result}，进度 {cur_step}/{cur_total}）"
                    else:
                        patch["phase"] = "failed"
                        patch["error"] = (
                            f"训练进程意外中断（Fizgig 返回 idle"
                            f"{f'，result={hist_result}' if hist_result else ''}，"
                            f"进度 {cur_step}/{cur_total}），未标记完成且已跳过自动归档 HF"
                        )
                    patch["eta_sec"] = 0
                    patch["ended_at"] = ended_ms
                    _update_job(job_id, patch)
                    event_bus.publish("toast", {"message": f"训练任务中断 ({job_id})：{patch['error']}"})
                    break

            if is_test_stage:
                patch["phase"] = "awaiting_approval"
                patch["eta_sec"] = 0
                patch["ended_at"] = ended_ms
                _update_job(job_id, patch)
                event_bus.publish(
                    "toast",
                    {"message": f"0.25 MP 测试采样完成，请确认后启动正式训练 ({job_id})"},
                )
            else:
                patch["phase"] = "completed"
                patch["eta_sec"] = 0
                patch["ended_at"] = ended_ms
                if patch.get("total_steps"):
                    patch["step"] = patch["total_steps"]
                patch["current_epoch"] = target_epochs
                patch["lora_filename"] = f"{lora_name}_r{rank}_e{target_epochs}.safetensors"
                _update_job(job_id, patch)
                event_bus.publish("toast", {"message": f"训练任务已完成 ({job_id})"})
                hf_started = False
                try:
                    hf_cfg = get_hf_backup_config()
                    if hf_cfg.get("enabled") and str(hf_cfg.get("repo") or "").strip():
                        upload_job_to_hf(job_id)
                        hf_started = True
                except Exception:  # noqa: BLE001
                    pass
                if not hf_started:
                    _release_modal_if_idle(server_id)
                    _release_colab_if_idle(server_id)
                    _maybe_shutdown_linux_host_after_train(job_id, server_id)
            break
        if state in {"stopped", "canceled"}:
            patch["phase"] = "stopped"
            patch["eta_sec"] = 0
            patch["ended_at"] = _epoch_sec_to_ms(run.get("ended_at")) or int(time.time() * 1000)
            _update_job(job_id, patch)
            _release_modal_if_idle(server_id)
            _release_colab_if_idle(server_id)
            break
        if state in {"error", "failed"}:
            patch["phase"] = "failed"
            patch["error"] = str(run.get("error") or "Fizgig 训练异常终止")
            patch["eta_sec"] = 0
            patch["ended_at"] = _epoch_sec_to_ms(run.get("ended_at")) or int(time.time() * 1000)
            _update_job(job_id, patch)
            _release_modal_if_idle(server_id)
            _release_colab_if_idle(server_id)
            break
        if patch:
            _update_job(job_id, patch)

        stop_ev.wait(_POLL_INTERVAL)


def _resolve_fizgig_run_id(
    job_row: Any,
    client: FizgigClient,
    current_run: dict[str, Any] | None = None,
    *,
    allow_any_result: bool = False,
) -> str:
    recorded = str(job_row["fizgig_run_id"] or "").strip()
    if recorded:
        return recorded
    lora = str(job_row["lora_name"] or _ascii_slug(job_row["dataset_name"]) or "").strip()
    if current_run and current_run.get("history_id") and str(current_run.get("state") or "").lower() != "idle":
        cur_lora = str(current_run.get("lora") or "").strip()
        if not allow_any_result or (lora and cur_lora == lora):
            return str(current_run["history_id"])
    try:
        runs = client.runs().get("runs") or []
    except FizgigError:
        runs = []
    if allow_any_result and not lora:
        return ""
    candidates = [
        item for item in runs
        if isinstance(item, dict) and item.get("id")
        and (not lora or str(item.get("lora") or "").strip() == lora)
    ]
    for item in candidates:
        if item.get("continue") or str(item.get("result") or "").lower() in {"finished", "stopped", "paused"}:
            return str(item["id"])
    if allow_any_result and candidates:
        return str(candidates[0]["id"])
    return ""


def _start_continue_worker(job_id: str, *, target_epochs: int) -> None:
    if not _ENABLE_LIVE_DISPATCH:
        return
    with _DISPATCH_LOCK:
        prev = _ACTIVE_STOP_EVENTS.get(job_id)
        if prev is not None:
            prev.set()
        stop_ev = threading.Event()
        _ACTIVE_STOP_EVENTS[job_id] = stop_ev

    def _worker() -> None:
        try:
            with get_conn() as conn:
                job_row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
                if not job_row:
                    return
                srv = _pick_training_server(conn, job_row["server_id"])
            if not srv:
                raise FizgigError("未找到目标训练服务器")

            client = _resolve_fizgig_client(srv, timeout=30.0, reason="dispatch")
            client._bootstrap()

            try:
                current = client.run()
            except FizgigError:
                current = {}
            if str(current.get("state") or "").lower() in {"starting", "running"}:
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "Fizgig 当前有任务占用 GPU，请等待其完成后再续训",
                    "eta_sec": 0,
                })
                return

            run_id = _resolve_fizgig_run_id(job_row, client, current)
            if not run_id:
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "找不到原训练的 Fizgig run ID，无法从 checkpoint 续训",
                    "eta_sec": 0,
                })
                return

            try:
                records = client.runs().get("runs") or []
            except FizgigError:
                records = []
            matched_rec = next(
                (item for item in records if isinstance(item, dict) and str(item.get("id") or "") == run_id),
                None,
            )
            if matched_rec is not None and not matched_rec.get("continue"):
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "Fizgig 未找到可续训的 checkpoint（可能原训练未保存 -state）",
                    "eta_sec": 0,
                })
                return

            result = client.continue_run(run_id, more_epochs=target_epochs)
            if result.get("error") or result.get("problems"):
                err_items = result.get("problems") or [result.get("error")]
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "; ".join(str(x) for x in err_items),
                    "eta_sec": 0,
                })
                return

            active_run_id = run_id
            try:
                post_run = client.run()
                if post_run.get("history_id"):
                    active_run_id = str(post_run["history_id"])
            except FizgigError:
                pass

            _update_job(job_id, {
                "phase": "training",
                "fizgig_run_id": active_run_id,
                "error": "",
                "started_at": int(time.time() * 1000),
                "ended_at": None,
            })

            slug = _ascii_slug(str(job_row["dataset_name"] or "dataset"))
            remote_dataset_path = _extract_uploaded_path({}, slug, client)
            sample_prompts = json.loads(job_row["sample_prompts_json"] or "[]")
            if isinstance(sample_prompts, list) and sample_prompts:
                try:
                    client.set_sample_override([str(p) for p in sample_prompts if str(p).strip()])
                except FizgigError:
                    pass

            lora_name = str(job_row["lora_name"] or job_row["dataset_name"] or "lora")
            _poll_fizgig_run(
                job_id=job_id,
                client=client,
                server_id=str(srv["id"]),
                remote_dataset_path=remote_dataset_path,
                lora_name=lora_name,
                rank=int(job_row["rank"] or 16),
                target_epochs=target_epochs,
                is_test_stage=False,
                stop_ev=stop_ev,
            )
        except Exception as exc:  # noqa: BLE001
            _update_job(job_id, {
                "phase": "failed",
                "error": str(exc),
                "eta_sec": 0,
                "ended_at": int(time.time() * 1000),
            })
            event_bus.publish("toast", {"message": f"续训调度失败：{exc}"})
        finally:
            with _DISPATCH_LOCK:
                if _ACTIVE_STOP_EVENTS.get(job_id) is stop_ev:
                    _ACTIVE_STOP_EVENTS.pop(job_id, None)

    thread = threading.Thread(target=_worker, name=f"train-continue-{job_id}", daemon=True)
    thread.start()


def _start_dispatch_worker(job_id: str, *, is_test_stage: bool) -> None:
    if not _ENABLE_LIVE_DISPATCH:
        return
    with _DISPATCH_LOCK:
        prev = _ACTIVE_STOP_EVENTS.get(job_id)
        if prev is not None:
            prev.set()
        stop_ev = threading.Event()
        _ACTIVE_STOP_EVENTS[job_id] = stop_ev

    def _worker() -> None:
        try:
            with get_conn() as conn:
                job_row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
                if not job_row:
                    return
                srv = _pick_training_server(conn, job_row["server_id"])
            if not srv:
                raise FizgigError("未找到目标训练服务器")

            client = _resolve_fizgig_client(srv, timeout=30.0, reason="dispatch")
            client._bootstrap()

            sample_cfg = json.loads(job_row["sample_config_json"] or "{}")
            sample_prompts = json.loads(job_row["sample_prompts_json"] or "[]")
            train_mode = str(job_row["train_mode"] or "t2i")
            lora_name = str(job_row["lora_name"] or job_row["dataset_name"] or "lora")

            _update_job(job_id, {"phase": "uploading", "error": ""})
            srv_url = str(srv["url"] or "")
            uploaded_count = 0
            reused_count = 0
            with tempfile.TemporaryDirectory(prefix="lf-train-") as td:
                tmp_dir = Path(td)
                target_zip, control_zip, slug, control_slug, sample_inst = _build_fizgig_dataset_zips(
                    job_row["dataset_id"], train_mode, True, tmp_dir
                )
                remote_dataset_path, reused_target = _upload_zip_if_changed(
                    client, srv_url, target_zip, slug
                )
                if reused_target:
                    reused_count += 1
                else:
                    uploaded_count += 1

                remote_control_path = ""
                if control_zip is not None and control_slug:
                    remote_control_path, reused_ctrl = _upload_zip_if_changed(
                        client, srv_url, control_zip, control_slug
                    )
                    if reused_ctrl:
                        reused_count += 1
                    else:
                        uploaded_count += 1

                ref_ids = list(sample_cfg.get("refAssetIds") or [])
                refs_zip, ref_names = _build_sample_refs_zip(ref_ids, tmp_dir)
                remote_refs_dir = ""
                if refs_zip is not None and ref_names:
                    remote_refs_dir, reused_refs = _upload_zip_if_changed(
                        client,
                        srv_url,
                        refs_zip,
                        f"sample_refs/{slug}",
                        nested=True,
                        fallback_remote_path=f"/mnt/fizgig/datasets/sample_refs/{slug}",
                    )
                    if reused_refs:
                        reused_count += 1
                    else:
                        uploaded_count += 1
            if reused_count > 0:
                msg = (
                    f"复用远端已有数据集（{reused_count} 包未变化，跳过重传）"
                    if uploaded_count == 0
                    else f"数据集已上传 {uploaded_count} 包，复用未变化 {reused_count} 包"
                )
                event_bus.publish("toast", {"message": msg})

            schema = client.schema()
            family_key = _pick_family_key(schema, str(job_row["family"] or ""), train_mode)
            target_epochs = 2 if is_test_stage else max(1, int(job_row["epochs"] or 20))
            formal_mp = str(sample_cfg.get("megapixels") or "1.0").strip() or "1.0"
            megapixels = "0.25" if is_test_stage else formal_mp
            sample_at_first = bool(sample_cfg.get("sampleAtFirst", True))

            saved_preset = str(sample_cfg.get("preset") or "").strip()
            saved_overrides = (
                sample_cfg.get("overrides")
                if isinstance(sample_cfg.get("overrides"), dict)
                else {}
            )
            effective_overrides: dict[str, Any] = dict(saved_overrides)
            effective_overrides["NETWORK_DIM"] = int(job_row["rank"] or 16)
            effective_overrides["SAMPLE_AT_FIRST"] = sample_at_first
            if is_test_stage:
                effective_overrides["SAVE_STATE_ON_TRAIN_END"] = False
                effective_overrides["SAVE_STATE"] = False
            else:
                save_end_default = bool(saved_overrides.get("SAVE_STATE_ON_TRAIN_END", True))
                effective_overrides["SAVE_STATE_ON_TRAIN_END"] = save_end_default
                effective_overrides["SAVE_STATE"] = bool(
                    saved_overrides.get("SAVE_STATE", save_end_default)
                )

            _fam, values = build_train_values(
                schema,
                family_key,
                lora_name=lora_name,
                epochs=target_epochs,
                megapixels=megapixels,
                preset=saved_preset,
                sample_prompt=sample_prompts,
                train_mode=train_mode,
                edit_instruction=sample_inst,
                edit_dir=remote_control_path,
                overrides=effective_overrides,
            )
            if remote_refs_dir:
                values["SAMPLE_REFERENCE_DIR"] = remote_refs_dir
                values["SAMPLE_PAIRING"] = str(sample_cfg.get("pairing") or "one_to_one")
                values["SAMPLE_MAX_OUTPUTS"] = str(int(sample_cfg.get("maxOutputs") or 6))
                values["SAMPLE_REFERENCE"] = f"{remote_refs_dir}/{ref_names[0]}"
                if train_mode == "i2i":
                    values["FAMILY_EDIT_REF"] = f"{remote_refs_dir}/{ref_names[0]}"
            every_n = int(sample_cfg.get("everyNEpochs") or 0)
            if every_n > 0:
                values["SAMPLE_EVERY_N_EPOCHS"] = every_n

            plan = client.plan(family_key, values, remote_dataset_path)
            problems = plan.get("problems") or []
            if problems:
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "; ".join(str(p) for p in problems),
                })
                return

            started = client.start(family_key, values, remote_dataset_path, anyway=True)
            if started.get("error") or started.get("problems"):
                err_items = started.get("problems") or [started.get("error")]
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "; ".join(str(x) for x in err_items),
                })
                return

            if remote_dataset_path or remote_control_path or remote_refs_dir:
                sample_cfg["remoteDatasetPath"] = remote_dataset_path
                if remote_control_path:
                    sample_cfg["remoteControlPath"] = remote_control_path
                if remote_refs_dir:
                    sample_cfg["remoteRefsDir"] = remote_refs_dir
            _update_job(job_id, {
                "phase": "testing" if is_test_stage else "training",
                "family": family_key,
                "sample_config_json": json.dumps(sample_cfg, ensure_ascii=False),
                "error": "",
                "started_at": int(time.time() * 1000),
                "ended_at": None,
            })

            _poll_fizgig_run(
                job_id=job_id,
                client=client,
                server_id=str(srv["id"]),
                remote_dataset_path=remote_dataset_path,
                lora_name=lora_name,
                rank=int(job_row["rank"] or 16),
                target_epochs=int(job_row["epochs"] or target_epochs),
                is_test_stage=is_test_stage,
                stop_ev=stop_ev,
            )
        except Exception as exc:  # noqa: BLE001
            _update_job(job_id, {
                "phase": "failed",
                "error": str(exc),
                "eta_sec": 0,
                "ended_at": int(time.time() * 1000),
            })
            event_bus.publish("toast", {"message": f"训练调度失败：{exc}"})
        finally:
            with _DISPATCH_LOCK:
                if _ACTIVE_STOP_EVENTS.get(job_id) is stop_ev:
                    _ACTIVE_STOP_EVENTS.pop(job_id, None)

    thread = threading.Thread(target=_worker, name=f"train-dispatch-{job_id}", daemon=True)
    thread.start()


def enqueue_job(
    *,
    dataset_id: str,
    train_mode: str,
    server_id: str,
    rank: int,
    epochs: int,
    low_res_test_first: bool,
    sample_prompts: list[str],
    megapixels: str = "1.0",
    sample_at_first: bool = True,
    val_collection_id: str | None = None,
    family: str = "",
    lora_name: str = "",
    target_lora: str = "",
    sample_ref_collection_id: str | None = None,
    sample_ref_asset_ids: list[str] | None = None,
    sample_pairing: str = "one_to_one",
    sample_max_outputs: int = 6,
    sample_every_n_epochs: int = 2,
    preset: str = "",
    overrides: dict[str, Any] | None = None,
    shutdown_after_train: bool = False,
) -> dict[str, Any]:
    clean_preset = str(preset or "").strip()
    clean_overrides = _sanitize_training_overrides(overrides)
    raw_lr = clean_overrides.get("LEARNING_RATE")
    if isinstance(raw_lr, (int, float)) and not isinstance(raw_lr, bool) and raw_lr > 0:
        init_lr = f"{float(raw_lr):.2e}" if raw_lr < 0.01 else f"{float(raw_lr):g}"
    else:
        init_lr = str(raw_lr or "1.0e-4").strip() or "1.0e-4"
    with get_conn() as conn:
        col = conn.execute(
            "SELECT * FROM collections WHERE id = ? AND trashed = 0",
            (dataset_id,),
        ).fetchone()
        if not col:
            raise KeyError(f"Dataset collection not found: {dataset_id}")
        col_type = (col["dataset_type"] or "t2i").strip()
        if col_type == "i2i_val":
            raise ValueError("I2I 验证集不能作为训练集推送，请选择 I2I 训练集")
        if col_type == "t2i_val":
            raise ValueError(
                "t2i_val 是只读遗留类型，不能作为训练集推送；T2I 采样提示词请在训练配置中直接填写"
            )
        srv = _pick_training_server(conn, server_id)

        trigger = str(col["trigger_word"] or "").strip()
        effective_train_mode = (
            ("i2i" if col_type == "i2i" else "t2i")
            if train_mode == "auto"
            else train_mode
        )
        effective_family = (family or "").strip() or (
            "moss_image" if effective_train_mode == "i2i" else "krea2"
        )
        effective_lora = (lora_name or "").strip() or _ascii_slug(col["name"])
        effective_target_lora = (target_lora or "").strip()

        resolved_val_id: str | None = None
        val_name = ""
        val_type = ""
        extra_warnings: list[str] = []
        resolved_ref_ids: list[str] = []
        resolved_pairing = sample_pairing
        resolved_ref_col_id: str | None = None

        fallback_prompt = (
            f"{trigger}, transform this image in {trigger} style"
            if effective_train_mode == "i2i"
            else f"{trigger}, clean studio framing"
        )
        if effective_train_mode == "i2i":
            resolved_pairs = resolve_i2i_pair_rows(conn, dataset_id)
            first_inst = next(
                (str(p["instruction"] or "").strip() for p in resolved_pairs if str(p["instruction"] or "").strip()),
                "",
            )
            if first_inst:
                fallback_prompt = first_inst

        clean_prompts: list[str] = []
        if effective_train_mode == "i2i":
            resolved_val_id = (val_collection_id or "").strip() or None
            explicit_ref_ids = [
                str(x).strip()
                for x in (sample_ref_asset_ids or [])
                if str(x).strip()
            ]
            resolved_ref_ids = list(explicit_ref_ids)
            resolved_ref_col_id = (sample_ref_collection_id or "").strip() or None
            if not resolved_val_id and resolved_ref_col_id and not explicit_ref_ids:
                cand_val = conn.execute(
                    "SELECT id, dataset_type FROM collections WHERE id = ? AND trashed = 0",
                    (resolved_ref_col_id,),
                ).fetchone()
                if cand_val and (cand_val["dataset_type"] or "") == "i2i_val":
                    resolved_val_id = str(cand_val["id"])
                elif cand_val:
                    resolved_ref_col_id = None

            if resolved_val_id:
                val_col = conn.execute(
                    "SELECT * FROM collections WHERE id = ? AND trashed = 0",
                    (resolved_val_id,),
                ).fetchone()
                if not val_col:
                    raise KeyError(f"Validation collection not found: {resolved_val_id}")
                candidate_type = str(val_col["dataset_type"] or "").strip()
                if candidate_type == "annotation":
                    raise ValueError("标注数据集不能作为训练验证集")
                if candidate_type == "i2i_val":
                    val_name = str(val_col["name"] or "")
                    val_type = "i2i_val"
                    resolved_ref_col_id = resolved_val_id
                    val_col_ids = get_effective_collection_ids(
                        conn, resolved_val_id, include_sources=True
                    )
                    placeholders = ",".join("?" for _ in val_col_ids)
                    val_assets = conn.execute(
                        f"""
                        SELECT id, title, caption, current_path
                        FROM assets
                        WHERE trashed = 0 AND kind = 'image' AND collection_id IN ({placeholders})
                        ORDER BY created_at ASC, id ASC
                        """,
                        val_col_ids,
                    ).fetchall()
                    if not resolved_ref_ids:
                        resolved_ref_ids = [str(r["id"]) for r in val_assets]
                    resolved_pairing = "one_to_one"
                    if val_assets:
                        for r in val_assets:
                            raw_cap = str(r["caption"] or "").strip()
                            if raw_cap:
                                clean_prompts.append(ensure_trigger(raw_cap, trigger))
                            else:
                                extra_warnings.append(
                                    f"验证图“{r['title']}”未配置提示词，已回退默认提示词"
                                )
                                clean_prompts.append(
                                    ensure_trigger(fallback_prompt, trigger)
                                )
                    else:
                        extra_warnings.append(
                            f"I2I 验证集“{val_name}”暂无图片，将使用默认采样"
                        )
                        clean_prompts = [ensure_trigger(fallback_prompt, trigger)]
                else:
                    extra_warnings.append(
                        f"已忽略非 I2I 验证集“{val_col['name']}”（{candidate_type or '未知类型'}）"
                    )
                    resolved_val_id = None

            if not clean_prompts:
                raw_prompts = normalise_prompts(sample_prompts)
                if not raw_prompts:
                    resolved_pairs = resolve_i2i_pair_rows(conn, dataset_id)
                    raw_prompts = [
                        str(p["instruction"]).strip()
                        for p in resolved_pairs
                        if str(p["instruction"] or "").strip()
                    ][:4]
                clean_prompts = [
                    ensure_trigger(p, trigger) for p in raw_prompts if p.strip()
                ]
                if not clean_prompts:
                    clean_prompts = [ensure_trigger(fallback_prompt, trigger)]
        else:
            for candidate_id in {
                (val_collection_id or "").strip(),
                (sample_ref_collection_id or "").strip(),
            }:
                if not candidate_id:
                    continue
                candidate = conn.execute(
                    "SELECT dataset_type FROM collections WHERE id = ? AND trashed = 0",
                    (candidate_id,),
                ).fetchone()
                if candidate and (candidate["dataset_type"] or "") == "annotation":
                    raise ValueError("标注数据集不能作为训练验证集或采样参考集")
            if (
                (val_collection_id or "").strip()
                or (sample_ref_collection_id or "").strip()
                or (sample_ref_asset_ids or [])
            ):
                extra_warnings.append(
                    "T2I 采样只使用纯文本提示词，已忽略图像验证集/参考图配置"
                )
            raw_prompts = normalise_prompts(sample_prompts)
            if not raw_prompts:
                resolved_assets = resolve_dataset_asset_rows(
                    conn, dataset_id, kind="image"
                )
                raw_prompts = [
                    str(r["caption"]).strip()
                    for r in resolved_assets
                    if str(r["caption"] or "").strip()
                ][:4]
            clean_prompts = [ensure_trigger(p, trigger) for p in raw_prompts if p.strip()]
            if not clean_prompts:
                clean_prompts = [ensure_trigger(fallback_prompt, trigger)]

        # Ensure dataset instructions/captions contain the collection trigger word
        # (leave untouched if already present; prepend at start if missing).
        raw_col_trigger = str(col["trigger_word"] or "").strip()
        trigger_patched_count = 0
        if raw_col_trigger and not is_merged_collection(conn, dataset_id):
            if effective_train_mode == "i2i":
                pair_rows = conn.execute(
                    """
                    SELECT ip.id, ip.instruction, ea.caption AS end_caption
                    FROM i2i_pairs ip
                    JOIN assets sa ON sa.id = ip.start_asset_id
                    JOIN assets ea ON ea.id = ip.end_asset_id
                    WHERE ip.collection_id = ? AND sa.trashed = 0 AND ea.trashed = 0
                    """,
                    (dataset_id,),
                ).fetchall()
                for pr in pair_rows:
                    orig = str(pr["instruction"] or pr["end_caption"] or "").strip()
                    patched = _compose_caption(orig, raw_col_trigger, True)
                    if patched != str(pr["instruction"] or "").strip() and patched != orig:
                        conn.execute(
                            "UPDATE i2i_pairs SET instruction = ? WHERE id = ?",
                            (patched, pr["id"]),
                        )
                        trigger_patched_count += 1
            else:
                ds_ids_chk = get_descendant_collection_ids(conn, dataset_id)
                ph_chk = ",".join("?" for _ in ds_ids_chk)
                asset_rows = conn.execute(
                    f"""
                    SELECT id, caption FROM assets
                    WHERE trashed = 0 AND kind = 'image' AND collection_id IN ({ph_chk})
                    """,
                    ds_ids_chk,
                ).fetchall()
                for ar in asset_rows:
                    orig = str(ar["caption"] or "").strip()
                    patched = _compose_caption(orig, raw_col_trigger, True)
                    if patched != orig:
                        conn.execute(
                            "UPDATE assets SET caption = ? WHERE id = ?",
                            (patched, ar["id"]),
                        )
                        trigger_patched_count += 1

        clean_mp = str(megapixels or "1.0").strip() or "1.0"
        sample_config = _resolve_sample_config(
            conn,
            collection_id=dataset_id,
            sample_ref_collection_id=resolved_ref_col_id,
            sample_ref_asset_ids=resolved_ref_ids,
            sample_pairing=resolved_pairing,
            sample_max_outputs=sample_max_outputs,
            sample_every_n_epochs=sample_every_n_epochs,
            sample_prompts=clean_prompts,
            val_collection_id=resolved_val_id,
            val_collection_name=val_name,
            val_collection_type=val_type,
            megapixels=clean_mp,
            sample_at_first=bool(sample_at_first),
            extra_warnings=extra_warnings,
        )
        if clean_preset:
            sample_config["preset"] = clean_preset
        if clean_overrides:
            sample_config["overrides"] = clean_overrides
        if shutdown_after_train:
            sample_config["shutdownAfterTrain"] = True

    # Always assemble verifiable dataset snapshot before queuing
    export_info = export_collection_zip(dataset_id, prepend_trigger=True)

    job_id = f"tq_{uuid.uuid4().hex[:10]}"
    safe_epochs = max(1, int(epochs))
    safe_rank = max(1, int(rank))
    total_steps = max(24, safe_epochs * 24)
    server_name = srv["name"] if srv else "Fizgig Local / SSH"
    gpu = (str(srv["gpu"]).strip() if srv and srv["gpu"] else "未知 GPU")
    phase = "queued"
    should_dispatch = False

    if srv and srv["status"] == "online":
        if _ENABLE_LIVE_DISPATCH:
            phase = "uploading"
            should_dispatch = True
        else:
            phase = "testing" if low_res_test_first else "training"
    elif srv and srv["kind"] == "modal":
        phase = "modal_starting"

    now_ms = int(time.time() * 1000)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO training_jobs (
                id, dataset_id, dataset_name, trigger_word, train_mode,
                family, lora_name, target_lora, server_id, server_name, gpu, rank, epochs, current_epoch,
                step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                low_res_test_first, phase, sample_prompts_json, sample_config_json,
                samples_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, 0.0, ?, 0.0, 0, ?, ?, ?, ?, '[]', ?, '', '', ?)
            """,
            (
                job_id,
                dataset_id,
                col["name"],
                trigger,
                effective_train_mode,
                effective_family,
                effective_lora,
                effective_target_lora,
                srv["id"] if srv else None,
                server_name,
                gpu,
                safe_rank,
                safe_epochs,
                total_steps,
                init_lr,
                int(bool(low_res_test_first)),
                phase,
                json.dumps(clean_prompts, ensure_ascii=False),
                json.dumps(sample_config, ensure_ascii=False),
                export_info["manifestPath"],
                now_ms,
            ),
        )
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        names = fetch_collection_names(conn)

    serialized = serialize_training_job(row, collection_names=names)
    event_bus.publish("training.updated", {"job": serialized})
    val_note = (
        f" · 验证集 {sample_config['valCollectionName']}"
        if sample_config.get("valCollectionName")
        else ""
    )
    ref_note = (
        f" · 测试图 {len(sample_config['refs'])} 张"
        if sample_config.get("refs")
        else ""
    )
    trigger_note = (
        f" · 补齐触发词 {trigger_patched_count} 条"
        if trigger_patched_count > 0
        else (" · 触发词已全部包含" if raw_col_trigger else "")
    )
    event_bus.publish(
        "toast",
        {"message": f"已打包并推送“{col['name']}”（{export_info['itemCount']} 项{val_note}{ref_note}{trigger_note}）至训练队列 ({job_id})"},
    )
    if should_dispatch:
        _start_dispatch_worker(job_id, is_test_stage=bool(low_res_test_first))
    return serialized


def approve_test(job_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        srv = _pick_training_server(conn, row["server_id"])
        next_phase = "uploading" if (srv and srv["status"] == "online" and _ENABLE_LIVE_DISPATCH) else "training"
        conn.execute(
            "UPDATE training_jobs SET phase = ? WHERE id = ?",
            (next_phase, job_id),
        )
        upd = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        names = fetch_collection_names(conn)
    serialized = serialize_training_job(upd, collection_names=names)
    event_bus.publish("training.updated", {"job": serialized})
    event_bus.publish("toast", {"message": f"已确认 0.25 MP 测试样例，推进正式训练 ({job_id})"})
    if next_phase == "uploading":
        _start_dispatch_worker(job_id, is_test_stage=False)
    return serialized


_STATE_EPOCH_RE = re.compile(r"-(\d+)-state(?:\.tar\.gz)?$", re.IGNORECASE)


def _pick_hf_resume_assets(hf_backup: dict[str, Any]) -> tuple[str, str, list[str]]:
    """Return (repo, newest_state_repo_path, dataset_repo_paths) from hf_backup manifest."""
    repo = str(hf_backup.get("repo") or "").strip()
    raw_files = hf_backup.get("files") if isinstance(hf_backup.get("files"), list) else []
    state_items: list[tuple[int, str, str]] = []
    ds_paths: list[str] = []
    for entry in raw_files:
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("kind") or "").strip().lower()
        repo_path = str(entry.get("repoPath") or "").strip().lstrip("/")
        name = str(entry.get("name") or Path(repo_path).name).strip()
        if not repo_path:
            continue
        if kind == "state":
            m = _STATE_EPOCH_RE.search(name)
            ep = int(m.group(1)) if m else 0
            state_items.append((ep, name, repo_path))
        elif kind == "dataset":
            ds_paths.append(repo_path)
    state_items.sort(key=lambda item: (item[0], item[1]))
    newest_state = state_items[-1][2] if state_items else ""
    return repo, newest_state, ds_paths


def _start_cross_machine_continue_worker(
    job_id: str,
    *,
    target_server_id: str,
    target_epochs: int,
    prev_epochs: int,
    hf_repo: str,
    state_repo_path: str,
    dataset_repo_paths: list[str],
) -> None:
    if not _ENABLE_LIVE_DISPATCH:
        return
    with _DISPATCH_LOCK:
        prev = _ACTIVE_STOP_EVENTS.get(job_id)
        if prev is not None:
            prev.set()
        stop_ev = threading.Event()
        _ACTIVE_STOP_EVENTS[job_id] = stop_ev

    def _worker() -> None:
        try:
            with get_conn() as conn:
                job_row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
                if not job_row:
                    return
                srv = _pick_training_server(conn, target_server_id)
            if not srv:
                raise FizgigError("未找到目标训练服务器")

            lora_name = str(job_row["lora_name"] or job_row["dataset_name"] or "lora").strip()
            family_key = str(job_row["family"] or "").strip()
            rank = int(job_row["rank"] or 16)
            run_id = str(job_row["fizgig_run_id"] or "").strip() or f"hf_{_ascii_slug(lora_name)}_{uuid.uuid4().hex[:6]}"
            try:
                sample_cfg = json.loads(job_row["sample_config_json"] or "{}")
            except (TypeError, ValueError):
                sample_cfg = {}
            if not isinstance(sample_cfg, dict):
                sample_cfg = {}

            restore_values: dict[str, Any] = dict(sample_cfg.get("overrides") or {}) if isinstance(sample_cfg.get("overrides"), dict) else {}
            restore_values["NETWORK_DIM"] = rank
            restore_values["MAX_TRAIN_EPOCHS"] = str(target_epochs)
            if sample_cfg.get("megapixels"):
                restore_values["DATASET_MEGAPIXELS"] = str(sample_cfg["megapixels"])

            client = _resolve_fizgig_client(srv, timeout=30.0, reason="dispatch")
            client._bootstrap()
            try:
                current = client.run()
            except FizgigError:
                current = {}
            if str(current.get("state") or "").lower() in {"starting", "running"}:
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "目标训练机当前有任务占用 GPU，请等待其完成后再跨机续训",
                    "eta_sec": 0,
                })
                return

            # Step 1: When target is Modal, download state & dataset on cheap CPU container first
            modal_srv = modal_manager.find_modal_server_for_training(target_server_id)
            did_modal_cpu_restore = False
            if modal_srv is not None:
                data_dir = get_data_dir()
                hf_cfg = _hf_backup.load(data_dir)
                hf_tok = _hf_backup.token(data_dir)
                modal_secret_name = str(hf_cfg.get("modal_secret_name") or "").strip()
                event_bus.publish(
                    "toast",
                    {"message": f"正在通过 Modal CPU 从 HF 恢复续训 State 与数据集 ({lora_name})…"},
                )
                cpu_res = modal_manager.run_modal_hf_restore(
                    modal_srv,
                    lora=lora_name,
                    repo=hf_repo,
                    state_repo_path=state_repo_path,
                    dataset_repo_paths=dataset_repo_paths,
                    run_id=run_id,
                    family=family_key,
                    values=restore_values,
                    image_folder=str(sample_cfg.get("remoteDatasetPath") or ""),
                    epochs=prev_epochs,
                    hf_token=hf_tok,
                    modal_secret_name=modal_secret_name,
                )
                if not cpu_res.get("ok"):
                    raise FizgigError(f"Modal CPU 恢复 HF 失败：{cpu_res.get('error') or '未知错误'}")
                did_modal_cpu_restore = True

            # Step 2: Register (or download directly on self-hosted host) via /api/runs/restore_hf
            try:
                start_res = client.restore_hf({
                    "lora": lora_name,
                    "run_id": run_id,
                    "repo": hf_repo,
                    "state_repo_path": state_repo_path,
                    "dataset_repo_paths": dataset_repo_paths,
                    "family": family_key,
                    "values": restore_values,
                    "image_folder": str(sample_cfg.get("remoteDatasetPath") or ""),
                    "epochs": prev_epochs,
                    "register_only": did_modal_cpu_restore,
                    "executor": "modal-cpu" if did_modal_cpu_restore else "fizgig-host",
                })
            except FizgigError as exc:
                msg = str(exc)
                if "404" in msg or "Not Found" in msg:
                    raise FizgigError(
                        "目标训练机 Fizgig 尚未安装跨机续训接口（缺少 /api/runs/restore_hf），请应用 patches/fizgig-hf-restore.patch 并重启"
                    ) from exc
                raise

            if start_res.get("error"):
                raise FizgigError(str(start_res["error"]))

            restored_state = str(start_res.get("state") or "").lower()
            restored_run_id = str(start_res.get("runId") or run_id).strip()
            if restored_state not in {"done", "error"}:
                deadline = time.time() + 1800
                while time.time() < deadline and not stop_ev.is_set():
                    time.sleep(3.0)
                    st_res = client.hf_restore_status(lora=lora_name, run_id=run_id)
                    restored_state = str(st_res.get("state") or "").lower()
                    if st_res.get("runId"):
                        restored_run_id = str(st_res["runId"]).strip()
                    if restored_state == "done":
                        start_res = st_res
                        break
                    if restored_state == "error":
                        raise FizgigError(str(st_res.get("error") or "目标训练机恢复 HF 失败"))
                else:
                    if stop_ev.is_set():
                        return
                    raise FizgigError("等待目标训练机从 HF 恢复续训包超时")
            elif restored_state == "error":
                raise FizgigError(str(start_res.get("error") or "目标训练机恢复 HF 失败"))

            if start_res.get("datasetDir"):
                sample_cfg["remoteDatasetPath"] = str(start_res["datasetDir"])
            if start_res.get("editDir"):
                sample_cfg["remoteControlPath"] = str(start_res["editDir"])
            if start_res.get("sampleRefDir"):
                sample_cfg["remoteRefsDir"] = str(start_res["sampleRefDir"])

            result = client.continue_run(restored_run_id, more_epochs=target_epochs)
            if result.get("error") or result.get("problems"):
                err_items = result.get("problems") or [result.get("error")]
                _update_job(job_id, {
                    "phase": "blocked",
                    "error": "; ".join(str(x) for x in err_items),
                    "eta_sec": 0,
                })
                return

            _update_job(job_id, {
                "phase": "training",
                "fizgig_run_id": restored_run_id,
                "sample_config_json": json.dumps(sample_cfg, ensure_ascii=False),
                "error": "",
                "started_at": int(time.time() * 1000),
                "ended_at": None,
            })
            _poll_fizgig_run(
                job_id=job_id,
                client=client,
                server_id=target_server_id,
                lora_name=lora_name,
                rank=rank,
                target_epochs=target_epochs,
                is_test_stage=False,
                remote_dataset_path=str(sample_cfg.get("remoteDatasetPath") or ""),
                stop_ev=stop_ev,
            )
        except Exception as exc:  # noqa: BLE001
            _update_job(job_id, {
                "phase": "blocked",
                "error": f"跨机续训失败：{exc}",
                "eta_sec": 0,
            })
        finally:
            with _DISPATCH_LOCK:
                if _ACTIVE_STOP_EVENTS.get(job_id) is stop_ev:
                    _ACTIVE_STOP_EVENTS.pop(job_id, None)

    t = threading.Thread(target=_worker, name=f"fizgig-xcontinue-{job_id}", daemon=True)
    t.start()


def continue_job(
    job_id: str,
    extra_epochs: int = 10,
    *,
    server_id: str | None = None,
) -> dict[str, Any]:
    inc = int(extra_epochs)
    if inc < 1:
        raise ValueError("extra_epochs 必须 >= 1")
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        orig_server_id = str(row["server_id"] or "")
        requested_server_id = str(server_id or "").strip()
        target_server_id = requested_server_id or orig_server_id
        is_cross_machine = bool(
            requested_server_id and orig_server_id and requested_server_id != orig_server_id
        )
        srv = _pick_training_server(conn, target_server_id)
        if is_cross_machine:
            if not srv or str(srv["id"]) != target_server_id:
                raise ValueError("未找到目标训练服务器")
            if str(srv["status"]) != "online":
                raise ValueError("目标训练机当前离线，请先唤醒或启动后再跨机续训")
            try:
                hf_backup = json.loads(row["hf_backup_json"] or "{}")
            except (TypeError, ValueError):
                hf_backup = {}
            if not isinstance(hf_backup, dict):
                hf_backup = {}
            hf_repo, state_repo_path, ds_repo_paths = _pick_hf_resume_assets(hf_backup)
            if not hf_repo or not state_repo_path:
                raise ValueError(
                    "跨机续训需要原任务已将续训 State 归档到 Hugging Face；请先勾选「续训 State」并点击「上传到 HF」"
                )
        else:
            hf_repo, state_repo_path, ds_repo_paths = "", "", []

        prev_epochs = int(row["epochs"])
        next_epochs = prev_epochs + inc
        next_total = next_epochs * 24
        is_online = bool(srv and srv["status"] == "online" and _ENABLE_LIVE_DISPATCH)
        now_ms = int(time.time() * 1000)
        next_phase = "uploading" if (is_cross_machine and is_online) else "training"
        next_server_name = str(srv["name"]) if srv else str(row["server_name"])
        next_gpu = (
            str(srv["gpu"]).strip()
            if (srv and srv["gpu"])
            else ("" if is_cross_machine else str(row["gpu"]))
        ) or "待检测 GPU"
        conn.execute(
            """
            UPDATE training_jobs
            SET server_id = ?, server_name = ?, gpu = ?, epochs = ?, total_steps = ?,
                phase = ?, error = '', started_at = ?, ended_at = NULL
            WHERE id = ?
            """,
            (
                str(srv["id"]) if srv else orig_server_id,
                next_server_name,
                next_gpu,
                next_epochs,
                next_total,
                next_phase,
                now_ms,
                job_id,
            ),
        )
        upd = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        names = fetch_collection_names(conn)
    serialized = serialize_training_job(upd, collection_names=names)
    event_bus.publish("training.updated", {"job": serialized})
    if is_cross_machine:
        event_bus.publish(
            "toast",
            {"message": f"正在跨机续训 {job_id} → {next_server_name}（目标 {next_epochs} epochs）"},
        )
        if is_online:
            _start_cross_machine_continue_worker(
                job_id,
                target_server_id=target_server_id,
                target_epochs=next_epochs,
                prev_epochs=prev_epochs,
                hf_repo=hf_repo,
                state_repo_path=state_repo_path,
                dataset_repo_paths=ds_repo_paths,
            )
    else:
        event_bus.publish("toast", {"message": f"已续训任务 {job_id} 至 {next_epochs} epochs"})
        if is_online:
            _start_continue_worker(job_id, target_epochs=next_epochs)
    return serialized


def stop_job(job_id: str) -> dict[str, Any]:
    with _DISPATCH_LOCK:
        stop_ev = _ACTIVE_STOP_EVENTS.get(job_id)
        if stop_ev is not None:
            stop_ev.set()

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        srv = _pick_training_server(conn, row["server_id"])
        if srv and srv["status"] == "online" and row["phase"] in {"testing", "training", "uploading"}:
            try:
                _resolve_fizgig_client(srv, timeout=5.0, reason="stop_delete").stop()
            except FizgigError:
                pass
        conn.execute(
            "UPDATE training_jobs SET phase = 'stopped', eta_sec = 0, ended_at = ? WHERE id = ?",
            (int(time.time() * 1000), job_id),
        )
        upd = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        names = fetch_collection_names(conn)
    serialized = serialize_training_job(upd, collection_names=names)
    event_bus.publish("training.updated", {"job": serialized})
    event_bus.publish("toast", {"message": f"已停止训练任务 {job_id}"})
    _release_modal_if_idle(row["server_id"])
    _release_colab_if_idle(row["server_id"])
    return serialized


def retry_job(job_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        srv = _pick_training_server(conn, row["server_id"])
        is_online = bool(srv and srv["status"] == "online" and _ENABLE_LIVE_DISPATCH)
        next_phase = (
            "uploading"
            if is_online
            else ("testing" if row["low_res_test_first"] else "training")
        )
        conn.execute(
            """
            UPDATE training_jobs
            SET phase = ?, step = 0, current_epoch = 0, error = '',
                lora_filename = NULL, hf_backup_json = '',
                started_at = NULL, ended_at = NULL
            WHERE id = ?
            """,
            (next_phase, job_id),
        )
        upd = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        names = fetch_collection_names(conn)
    _reset_job_log_state(job_id)
    serialized = serialize_training_job(upd, collection_names=names)
    event_bus.publish("training.updated", {"job": serialized})
    event_bus.publish("toast", {"message": f"已重新入队任务 {job_id}"})
    if is_online:
        _start_dispatch_worker(job_id, is_test_stage=bool(row["low_res_test_first"]))
    return serialized


def _list_unique_online_training_servers(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    # Servers live in the global registry; ``conn`` is kept for call-site compat.
    del conn
    with get_server_conn() as sconn:
        rows = sconn.execute(
            """
            SELECT * FROM servers
            WHERE kind IN ('fizgig', 'modal', 'colab') AND status = 'online'
            ORDER BY CASE WHEN kind = 'fizgig' THEN 0 WHEN kind = 'colab' THEN 1 ELSE 2 END, active DESC, created_at ASC
            """
        ).fetchall()
    seen_urls: set[str] = set()
    unique: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if str(item.get("kind") or "") == "colab":
            if not colab_manager.resolve_colab_config(item).get("fizgig_enabled"):
                continue
        norm_url = str(item.get("url") or "").strip().rstrip("/").lower()
        if not norm_url or norm_url in seen_urls:
            continue
        seen_urls.add(norm_url)
        unique.append(item)
    return unique


def _norm_url(raw: Any) -> str:
    return str(raw or "").strip().rstrip("/").lower()


def _is_modal_like_server(srv: dict[str, Any], modal_urls: set[str]) -> bool:
    if str(srv.get("kind") or "").lower() == "modal":
        return True
    norm = _norm_url(srv.get("url"))
    if not norm:
        return False
    return ".modal.run" in norm or norm in modal_urls


def _active_job_server_targets(
    local_jobs: list[dict[str, Any]],
    all_server_urls: dict[str, str],
) -> tuple[set[str], set[str]]:
    active_ids: set[str] = set()
    active_urls: set[str] = set()
    active_phases = {"modal_starting", "uploading", "testing", "training"}
    for job in local_jobs:
        if str(job.get("phase") or "") not in active_phases:
            continue
        sid = str(job.get("server_id") or "").strip()
        if sid:
            active_ids.add(sid)
            u = all_server_urls.get(sid, "")
            if u:
                active_urls.add(u)
    return active_ids, active_urls


def _start_reattach_worker(
    *,
    job_id: str,
    server_id: str,
    output_dir: str = "",
    remote_dataset_path: str,
    lora_name: str,
    rank: int,
    target_epochs: int,
    is_test_stage: bool,
    initial_delay: float = 0.0,
) -> None:
    if not _ENABLE_LIVE_DISPATCH:
        return
    with _DISPATCH_LOCK:
        if job_id in _ACTIVE_STOP_EVENTS:
            return
        stop_ev = threading.Event()
        _ACTIVE_STOP_EVENTS[job_id] = stop_ev

    def _worker() -> None:
        try:
            if initial_delay > 0 and stop_ev.wait(initial_delay):
                return
            with get_server_conn() as sconn:
                srv = sconn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
            if not srv:
                return
            client = _resolve_fizgig_client(srv, timeout=15.0, reason="active_job")
            _poll_fizgig_run(
                job_id=job_id,
                client=client,
                server_id=server_id,
                output_dir=output_dir,
                remote_dataset_path=remote_dataset_path,
                lora_name=lora_name,
                rank=rank,
                target_epochs=target_epochs,
                is_test_stage=is_test_stage,
                stop_ev=stop_ev,
            )
        except Exception:  # noqa: BLE001
            pass
        finally:
            with _DISPATCH_LOCK:
                if _ACTIVE_STOP_EVENTS.get(job_id) is stop_ev:
                    _ACTIVE_STOP_EVENTS.pop(job_id, None)

    thread = threading.Thread(target=_worker, name=f"train-reattach-{job_id}", daemon=True)
    thread.start()


def _adopt_remote_run(
    *,
    srv: dict[str, Any],
    run: dict[str, Any],
    values: dict[str, Any],
    metrics: dict[str, Any],
    history_id: str,
    lora: str,
    dataset_name: str,
    family: str,
    train_mode: str,
    rank: int,
    epochs: int,
    megapixels: str,
    samples: list[dict[str, Any]],
) -> dict[str, Any]:
    """Persist an active external Fizgig run as a first-class local Studio job."""
    with _DISPATCH_LOCK:
        with get_conn() as conn:
            if history_id:
                existing = conn.execute(
                    "SELECT * FROM training_jobs WHERE fizgig_run_id = ? LIMIT 1",
                    (history_id,),
                ).fetchone()
                if existing:
                    return dict(existing)

            dataset_id = f"col_remote_{_ascii_slug(dataset_name or lora or 'run')}"
            trigger_word = ""
            cols = conn.execute(
                "SELECT id, name, trigger_word FROM collections WHERE trashed = 0"
            ).fetchall()
            target_slug = _ascii_slug(dataset_name)
            for col in cols:
                c_name = str(col["name"] or "")
                if c_name == dataset_name or (target_slug and _ascii_slug(c_name) == target_slug):
                    dataset_id = str(col["id"])
                    trigger_word = str(col["trigger_word"] or "")
                    break

            clean_hist = re.sub(r"[^a-zA-Z0-9]", "", history_id)[:10] if history_id else ""
            cand_id = f"tq_{clean_hist}" if clean_hist else f"tq_{uuid.uuid4().hex[:10]}"
            if conn.execute("SELECT 1 FROM training_jobs WHERE id = ?", (cand_id,)).fetchone():
                cand_id = f"tq_{uuid.uuid4().hex[:10]}"

            prompts_raw = str(values.get("SAMPLE_PROMPT") or "").splitlines()
            sample_prompts = [p.strip() for p in prompts_raw if p.strip()]
            every_n = _parse_int(values.get("SAMPLE_EVERY_N_EPOCHS")) or 0
            sample_config = {
                "megapixels": megapixels,
                "sampleAtFirst": bool(values.get("SAMPLE_AT_FIRST", True)),
                "everyNEpochs": every_n,
                "pairing": str(values.get("SAMPLE_PAIRING") or "one_to_one"),
                "maxOutputs": _parse_int(values.get("SAMPLE_MAX_OUTPUTS")) or 6,
            }

            safe_epochs = max(1, int(epochs or 12))
            is_test = megapixels == "0.25" and safe_epochs <= 2
            phase = "testing" if is_test else "training"
            current_epoch = int(metrics.get("epoch") or 0)
            step = int(metrics.get("step") or 0)
            total_steps = int(metrics.get("total_steps") or 0) or max(24, safe_epochs * 24)
            loss_val = float(metrics["loss"]) if metrics.get("loss") is not None else 0.0
            lr_val = str(metrics.get("lr") or "1.0e-4")
            speed_val = (
                float(metrics["speed_it_per_sec"])
                if metrics.get("speed_it_per_sec") is not None
                else 0.0
            )
            eta_val = int(metrics["eta_sec"]) if metrics.get("eta_sec") is not None else 0
            started_raw = run.get("started_at")
            created_at = (
                int(float(started_raw) * 1000)
                if isinstance(started_raw, (int, float)) and started_raw > 0
                else int(time.time() * 1000)
            )
            effective_lora = lora or dataset_name or "unnamed_lora"
            gpu = str(srv.get("gpu") or "NVIDIA GPU")
            server_name = str(srv.get("name") or srv.get("id") or "Fizgig")

            conn.execute(
                """
                INSERT INTO training_jobs (
                    id, dataset_id, dataset_name, trigger_word, train_mode,
                    family, lora_name, server_id, server_name, gpu, rank, epochs, current_epoch,
                    step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                    low_res_test_first, phase, sample_prompts_json, sample_config_json,
                    samples_json, output_dir, error, fizgig_run_id, started_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?)
                """,
                (
                    cand_id,
                    dataset_id,
                    dataset_name or effective_lora,
                    trigger_word,
                    train_mode,
                    family,
                    effective_lora,
                    str(srv["id"]),
                    server_name,
                    gpu,
                    max(1, int(rank or 16)),
                    safe_epochs,
                    current_epoch,
                    step,
                    total_steps,
                    loss_val,
                    lr_val,
                    speed_val,
                    eta_val,
                    int(is_test),
                    phase,
                    json.dumps(sample_prompts, ensure_ascii=False),
                    json.dumps(sample_config, ensure_ascii=False),
                    json.dumps(samples, ensure_ascii=False),
                    str(run.get("output_dir") or ""),
                    history_id,
                    created_at,
                    created_at,
                ),
            )
            inserted = conn.execute(
                "SELECT * FROM training_jobs WHERE id = ?", (cand_id,)
            ).fetchone()
            names = fetch_collection_names(conn) if inserted else {}
    if inserted:
        serialized = serialize_training_job(inserted, collection_names=names)
        event_bus.publish("training.updated", {"job": serialized})
    return dict(inserted) if inserted else {"id": cand_id, "phase": phase}


def _infer_fizgig_run_mode(run_obj: dict[str, Any], values: dict[str, Any]) -> str:
    family_kind = str(values.get("FAMILY_KIND") or "").lower()
    if (
        values.get("FAMILY_EDIT")
        or "edit" in family_kind
        or str(values.get("FAMILY_EDIT_DIR") or "").strip()
        or "edit" in str(run_obj.get("family") or "").lower()
    ):
        return "i2i"
    return "t2i"


def get_remote_runs(
    *, include_history: bool = True, adopt: bool = True, manual: bool = False
) -> dict[str, Any]:
    """Query unique online Fizgig/Modal servers for active runs and recent history.

    When manual=False, idle Modal servers (including Fizgig entries pointing at
    *.modal.run or sharing a URL with a Modal server) are skipped so Studio never
    keeps Modal containers awake or blocks scaledown_window.
    """
    with get_conn() as conn:
        local_jobs = [dict(r) for r in conn.execute("SELECT * FROM training_jobs").fetchall()]
    servers = _list_unique_online_training_servers(None)
    with get_server_conn() as sconn:
        srv_rows = sconn.execute("SELECT id, kind, url FROM servers").fetchall()
        all_server_urls = {
            str(r["id"]): _norm_url(r["url"])
            for r in srv_rows
        }
        modal_urls = {
            _norm_url(r["url"])
            for r in srv_rows
            if str(r["kind"] or "").lower() == "modal" and _norm_url(r["url"])
        }

    if not servers:
        return {"activeRuns": [], "historyRuns": [], "servers": []}

    active_ids, active_urls = _active_job_server_targets(local_jobs, all_server_urls)
    servers_to_probe: list[dict[str, Any]] = []
    skipped_statuses: list[dict[str, Any]] = []
    for srv in servers:
        srv_id = str(srv["id"])
        srv_name = str(srv["name"] or srv_id)
        srv_url_norm = _norm_url(srv.get("url"))
        if (
            not manual
            and _is_modal_like_server(srv, modal_urls)
            and srv_id not in active_ids
            and srv_url_norm not in active_urls
        ):
            skipped_statuses.append({
                "id": srv_id,
                "name": srv_name,
                "online": True,
                "skippedIdle": True,
            })
            continue
        servers_to_probe.append(srv)

    if not servers_to_probe:
        return {"activeRuns": [], "historyRuns": [], "servers": skipped_statuses}

    def _probe(srv: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
        srv_id = str(srv["id"])
        srv_name = str(srv["name"] or srv_id)
        srv_url = str(srv.get("url") or "").strip().rstrip("/")
        srv_url_norm = srv_url.lower()
        active_out: list[dict[str, Any]] = []
        history_out: list[dict[str, Any]] = []

        try:
            client = _resolve_fizgig_client(
                srv, timeout=6.0, reason="user_manual" if manual else "auto_sync"
            )
            run = client.run()
        except FizgigError as exc:
            return [], [], {"id": srv_id, "name": srv_name, "online": False, "error": str(exc)}

        state = str(run.get("state") or "idle").lower()
        is_active = state in {"starting", "running", "paused"} or bool(run.get("running"))
        active_history_id = str(run.get("history_id") or "").strip()

        if is_active:
            values = run.get("values") if isinstance(run.get("values"), dict) else {}
            metrics = _parse_fizgig_run_metrics(run)
            lora = str(run.get("lora") or values.get("LORA_NAME") or "").strip()
            image_folder = str(run.get("image_folder") or "").strip()
            dataset_name = Path(image_folder).name if image_folder else lora
            family = str(run.get("family") or "").strip()
            train_mode = _infer_fizgig_run_mode(run, values)
            rank = _parse_int(values.get("NETWORK_DIM")) or 16
            epochs = metrics.get("total_epochs") or _parse_int(values.get("MAX_TRAIN_EPOCHS")) or 0
            megapixels = str(values.get("DATASET_MEGAPIXELS") or "1.0").strip() or "1.0"
            current_epoch = int(metrics.get("epoch") or 0)

            samples = _fetch_fizgig_samples(
                client,
                server_id=srv_id,
                output_dir=str(run.get("output_dir") or ""),
                lora_name=lora,
                fallback_folder=image_folder,
                run_id=active_history_id,
                current_epoch=current_epoch,
                sample_ref_dir=str(values.get("SAMPLE_REFERENCE_DIR") or ""),
                sample_ref_file=str(values.get("SAMPLE_REFERENCE") or ""),
                sample_pairing=str(values.get("SAMPLE_PAIRING") or "one_to_one"),
            )

            matched_row: dict[str, Any] | None = None
            if active_history_id:
                matched_row = next(
                    (
                        j
                        for j in local_jobs
                        if str(j.get("fizgig_run_id") or "").strip() == active_history_id
                    ),
                    None,
                )
            if matched_row is None and lora:
                matched_row = next(
                    (
                        j
                        for j in local_jobs
                        if str(j.get("phase") or "") in {"uploading", "testing", "training", "queued"}
                        and str(j.get("lora_name") or "").strip() == lora
                        and (
                            str(j.get("server_id") or "") == srv_id
                            or (
                                srv_url_norm
                                and all_server_urls.get(str(j.get("server_id") or ""), "") == srv_url_norm
                            )
                        )
                    ),
                    None,
                )

            matched_job_id = str(matched_row["id"]) if matched_row else None
            if matched_row is None and adopt and _ENABLE_LIVE_DISPATCH:
                adopted = _adopt_remote_run(
                    srv=srv,
                    run=run,
                    values=values,
                    metrics=metrics,
                    history_id=active_history_id,
                    lora=lora,
                    dataset_name=dataset_name,
                    family=family,
                    train_mode=train_mode,
                    rank=rank,
                    epochs=epochs,
                    megapixels=megapixels,
                    samples=samples,
                )
                matched_row = adopted
                matched_job_id = str(adopted["id"])
                _start_reattach_worker(
                    job_id=matched_job_id,
                    server_id=srv_id,
                    output_dir=str(run.get("output_dir") or ""),
                    remote_dataset_path=image_folder,
                    lora_name=lora or str(adopted.get("lora_name") or ""),
                    rank=int(adopted.get("rank") or rank),
                    target_epochs=int(adopted.get("epochs") or epochs or 12),
                    is_test_stage=str(adopted.get("phase") or "") == "testing",
                    initial_delay=_POLL_INTERVAL,
                )
            elif matched_row and str(matched_row.get("phase") or "") in {
                "uploading",
                "testing",
                "training",
                "queued",
            }:
                upd_patch: dict[str, Any] = {
                    "current_epoch": current_epoch,
                    "step": int(metrics.get("step") or 0),
                    "loss": float(metrics["loss"]) if metrics.get("loss") is not None else 0.0,
                    "eta_sec": int(metrics["eta_sec"]) if metrics.get("eta_sec") is not None else 0,
                    "error": "",
                }
                if active_history_id:
                    upd_patch["fizgig_run_id"] = active_history_id
                active_started_ms = _epoch_sec_to_ms(run.get("started_at"))
                if active_started_ms and not matched_row.get("started_at"):
                    upd_patch["started_at"] = active_started_ms
                if metrics.get("total_steps") and metrics["total_steps"] > 0:
                    upd_patch["total_steps"] = int(metrics["total_steps"])
                if metrics.get("lr"):
                    upd_patch["lr"] = str(metrics["lr"])
                if metrics.get("speed_it_per_sec") is not None:
                    upd_patch["speed_it_per_sec"] = float(metrics["speed_it_per_sec"])
                if samples:
                    upd_patch["samples_json"] = json.dumps(samples, ensure_ascii=False)
                is_test_stage = bool(matched_row.get("low_res_test_first")) and int(
                    epochs or 0
                ) <= 2 and str(matched_row.get("phase") or "") == "testing"
                upd_patch["phase"] = "testing" if is_test_stage else "training"
                _update_job(matched_row["id"], upd_patch)
                _start_reattach_worker(
                    job_id=str(matched_row["id"]),
                    server_id=srv_id,
                    output_dir=str(run.get("output_dir") or ""),
                    remote_dataset_path=image_folder,
                    lora_name=lora or str(matched_row.get("lora_name") or ""),
                    rank=int(matched_row.get("rank") or rank),
                    target_epochs=int(matched_row.get("epochs") or epochs or 12),
                    is_test_stage=is_test_stage,
                    initial_delay=_POLL_INTERVAL,
                )

            started_raw = run.get("started_at")
            active_out.append({
                "id": active_history_id or f"live_{srv_id}",
                "serverId": srv_id,
                "serverName": srv_name,
                "serverUrl": srv_url,
                "gpu": str(srv.get("gpu") or ""),
                "state": state,
                "stage": str(run.get("stage") or ""),
                "loraName": lora or dataset_name or "unnamed_lora",
                "datasetName": dataset_name,
                "family": family,
                "trainMode": train_mode,
                "rank": rank,
                "epochs": epochs,
                "currentEpoch": current_epoch,
                "step": int(metrics.get("step") or 0),
                "totalSteps": int(metrics.get("total_steps") or 0),
                "percent": float(metrics.get("percent") or 0.0),
                "loss": float(metrics["loss"]) if metrics.get("loss") is not None else 0.0,
                "lr": str(metrics.get("lr") or ""),
                "speedItPerSec": float(metrics.get("speed_it_per_sec") or 0.0),
                "speedText": str(metrics.get("speed_text") or ""),
                "etaSec": int(metrics.get("eta_sec") or 0),
                "etaText": str(metrics.get("eta_text") or ""),
                "megapixels": megapixels,
                "matchedJobId": matched_job_id,
                "samples": samples,
                "startedAt": int(float(started_raw) * 1000)
                if isinstance(started_raw, (int, float))
                else 0,
            })

        if include_history:
            try:
                raw_runs = client.runs().get("runs") or []
            except FizgigError:
                raw_runs = []
            for item in raw_runs:
                if not isinstance(item, dict):
                    continue
                rid = str(item.get("id") or "").strip()
                res_state = str(item.get("result") or "").lower()
                if not rid:
                    continue
                h_started_ms = _epoch_sec_to_ms(item.get("started_at"))
                h_ended_ms = _epoch_sec_to_ms(item.get("ended_at"))
                matched_hist = next(
                    (j for j in local_jobs if str(j.get("fizgig_run_id") or "").strip() == rid),
                    None,
                )
                if matched_hist is not None:
                    bf_patch: dict[str, Any] = {}
                    if h_started_ms and not matched_hist.get("started_at"):
                        bf_patch["started_at"] = h_started_ms
                    if h_ended_ms and not matched_hist.get("ended_at") and res_state != "running":
                        bf_patch["ended_at"] = h_ended_ms
                    if bf_patch:
                        _update_job(str(matched_hist["id"]), bf_patch)
                        matched_hist.update(bf_patch)
                if (active_history_id and rid == active_history_id) or res_state == "running":
                    continue
                if len(history_out) >= 12:
                    continue
                h_vals = item.get("values") if isinstance(item.get("values"), dict) else {}
                h_metrics = _parse_fizgig_run_metrics(item)
                h_lora = str(item.get("lora") or h_vals.get("LORA_NAME") or "").strip()
                h_img_dir = str(item.get("image_folder") or "").strip()
                h_ds = Path(h_img_dir).name if h_img_dir else h_lora
                h_epochs = (
                    h_metrics.get("total_epochs")
                    or _parse_int(h_vals.get("MAX_TRAIN_EPOCHS"))
                    or 0
                )
                history_out.append({
                    "id": rid,
                    "serverId": srv_id,
                    "serverName": srv_name,
                    "serverUrl": srv_url,
                    "loraName": h_lora or h_ds or rid,
                    "datasetName": h_ds,
                    "family": str(item.get("family") or ""),
                    "trainMode": _infer_fizgig_run_mode(item, h_vals),
                    "rank": _parse_int(h_vals.get("NETWORK_DIM")) or 16,
                    "epochs": h_epochs,
                    "currentEpoch": int(h_metrics.get("epoch") or 0),
                    "megapixels": str(h_vals.get("DATASET_MEGAPIXELS") or "1.0").strip() or "1.0",
                    "loss": float(h_metrics["loss"]) if h_metrics.get("loss") is not None else None,
                    "result": str(item.get("result") or "unknown"),
                    "canContinue": bool(item.get("continue")),
                    "startedAt": h_started_ms or 0,
                    "endedAt": h_ended_ms or 0,
                })

        return active_out, history_out, {"id": srv_id, "name": srv_name, "online": True}

    active_runs: list[dict[str, Any]] = []
    history_runs: list[dict[str, Any]] = []
    server_statuses: list[dict[str, Any]] = list(skipped_statuses)

    if len(servers_to_probe) == 1:
        a, h, st = _probe(servers_to_probe[0])
        active_runs.extend(a)
        history_runs.extend(h)
        server_statuses.append(st)
    else:
        with ThreadPoolExecutor(max_workers=min(4, len(servers_to_probe))) as pool:
            for a, h, st in pool.map(_probe, servers_to_probe):
                active_runs.extend(a)
                history_runs.extend(h)
                server_statuses.append(st)

    history_runs.sort(key=lambda r: int(r.get("startedAt") or 0), reverse=True)
    return {
        "activeRuns": active_runs,
        "historyRuns": history_runs,
        "servers": server_statuses,
    }


def _poll_fizgig_hf_upload(
    job_id: str,
    client: Any,
    *,
    lora: str,
    run_id: str,
    resolved_repo: str,
    initial_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Poll Fizgig host HF upload status until completion or timeout."""
    deadline = time.monotonic() + 1800.0
    final_status = initial_status or {"state": "running"}
    while str(final_status.get("state") or "") in {"running", "idle"} and time.monotonic() < deadline:
        time.sleep(min(2.5, max(0.02, _POLL_INTERVAL)))
        try:
            polled = client.hf_status(lora=lora, run_id=run_id)
        except FizgigError:
            continue
        if isinstance(polled, dict) and polled.get("state") and polled.get("state") != "idle":
            final_status = polled
            _update_job(job_id, {"hf_backup_json": json.dumps(final_status, ensure_ascii=False)})
            if final_status.get("state") in {"done", "partial", "error"}:
                break
    if final_status.get("state") == "done":
        event_bus.publish(
            "toast",
            {"message": f"训练机已直传 {lora} 至 HF：{final_status.get('repo', resolved_repo)}"},
        )
    elif final_status.get("state") in {"partial", "error"}:
        event_bus.publish(
            "toast",
            {"message": f"训练机 HF 上传异常：{final_status.get('error') or '未知错误'}"},
        )
    return final_status


def reconcile_stale_hf_uploads_on_startup() -> int:
    """Reconcile hf_backup_json left in 'running' by a server restart/hot-reload.

    For Fizgig-host direct uploads, query the remote training server first and
    resume polling if the upload is still running on the remote host.
    """
    reconciled = 0
    now_ms = int(time.time() * 1000)
    stale_updates: list[tuple[str, str]] = []
    resume_pollers: list[tuple[str, Any, str, str, str, dict[str, Any]]] = []

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM training_jobs WHERE hf_backup_json IS NOT NULL AND hf_backup_json != ''"
        ).fetchall()
        for row in rows:
            try:
                data = json.loads(row["hf_backup_json"] or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            cur_state = str(data.get("state") or "").lower()
            executor = str(data.get("executor") or "")
            cur_err = str(data.get("error") or "")
            is_prev_restart_err = (
                cur_state == "error"
                and executor == "fizgig-host"
                and "中断了上传进程" in cur_err
            )
            if cur_state != "running" and not is_prev_restart_err:
                continue

            jid = str(row["id"])
            if executor == "fizgig-host" and _ENABLE_LIVE_DISPATCH:
                srv = _pick_training_server(conn, row["server_id"])
                lora = str(row["lora_name"] or _ascii_slug(row["dataset_name"]) or "lora").strip()
                run_id = str(row["fizgig_run_id"] or "").strip()
                resolved_repo = str(data.get("repo") or "")
                if srv and str(srv["status"]) == "online":
                    try:
                        client = _resolve_fizgig_client(srv, timeout=8.0, reason="reconcile_hf")
                        polled = client.hf_status(lora=lora, run_id=run_id)
                        remote_state = str(polled.get("state") or "").lower() if isinstance(polled, dict) else ""
                        if remote_state in {"done", "partial", "error"}:
                            stale_updates.append((jid, json.dumps(polled, ensure_ascii=False)))
                            continue
                        if remote_state == "running":
                            stale_updates.append((jid, json.dumps(polled, ensure_ascii=False)))
                            resume_pollers.append((jid, client, lora, run_id, resolved_repo, polled))
                            continue
                    except FizgigError:
                        pass

            if is_prev_restart_err:
                continue

            data.update({
                "ok": False,
                "state": "error",
                "error": "后端重启或热重载中断了上传进程，请点击「重新上传 HF」续传（已上传文件会自动跳过）",
                "updatedAt": now_ms,
            })
            stale_updates.append((jid, json.dumps(data, ensure_ascii=False)))

        for jid, payload in stale_updates:
            conn.execute(
                "UPDATE training_jobs SET hf_backup_json = ? WHERE id = ?",
                (payload, jid),
            )
            reconciled += 1

    for jid, _ in stale_updates:
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (jid,)).fetchone()
            names = fetch_collection_names(conn) if row else {}
        if row:
            event_bus.publish("training.updated", {"job": serialize_training_job(row, collection_names=names)})

    for jid, client, lora, run_id, resolved_repo, polled in resume_pollers:
        threading.Thread(
            target=_poll_fizgig_hf_upload,
            kwargs={
                "job_id": jid,
                "client": client,
                "lora": lora,
                "run_id": run_id,
                "resolved_repo": resolved_repo,
                "initial_status": polled,
            },
            name=f"hf-upload-resume-{jid}",
            daemon=True,
        ).start()

    return reconciled


def sync_active_runs_on_startup() -> None:
    """Reconcile stale HF upload flags, then adopt live Fizgig runs once at startup."""
    try:
        reconcile_stale_hf_uploads_on_startup()
    except Exception:  # noqa: BLE001
        pass
    if not _ENABLE_LIVE_DISPATCH:
        return
    servers = _list_unique_online_training_servers(None)
    if not servers:
        return

    def _runner() -> None:
        try:
            get_remote_runs(include_history=False, adopt=True, manual=False)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=_runner, name="train-startup-sync", daemon=True).start()


def stop_remote_run(server_id: str) -> dict[str, Any]:
    with get_server_conn() as sconn:
        srv = sconn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
    if not srv:
        raise KeyError(f"Training server not found: {server_id}")
    _resolve_fizgig_client(srv, timeout=8.0, reason="stop_delete").stop()
    event_bus.publish("toast", {"message": f"已向 {srv['name']} 发送停止训练指令"})
    _release_modal_if_idle(server_id)
    _release_colab_if_idle(server_id)
    return {"ok": True, "serverId": server_id}


def delete_remote_run(server_id: str, run_id: str) -> dict[str, Any]:
    with get_server_conn() as sconn:
        srv = sconn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
    if not srv:
        raise KeyError(f"Training server not found: {server_id}")
    client = _resolve_fizgig_client(srv, timeout=8.0, reason="stop_delete")
    try:
        current = client.run()
    except FizgigError:
        current = {}
    cur_state = str(current.get("state") or "").lower()
    if cur_state in {"starting", "running", "paused"} and str(current.get("history_id") or "").strip() == run_id:
        client.stop()
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            try:
                probe = client.run()
                if str(probe.get("state") or "").lower() not in {"starting", "running"}:
                    break
            except FizgigError:
                break
            time.sleep(0.15)
    res = client.delete_run(run_id)
    if isinstance(res, dict) and res.get("error"):
        raise ValueError(str(res["error"]))
    event_bus.publish("toast", {"message": f"已从 {srv['name']} 删除远端训练记录 ({run_id})"})
    return {"deleted": run_id, "serverId": server_id}


def fetch_remote_media(server_id: str, remote_path: str) -> tuple[bytes, str]:
    clean_path = str(remote_path or "").strip()
    if not clean_path.startswith("/"):
        raise ValueError("Invalid remote media path")
    parts = [p for p in clean_path.split("/") if p]
    if ".." in parts:
        raise ValueError("Invalid remote media path")
    ext = Path(clean_path).suffix.lower()
    if ext not in _ALLOWED_REMOTE_IMAGE_EXTS:
        raise ValueError("Unsupported remote media type")

    # 1. Serve immediately from local disk cache (0ms, zero Modal HTTP calls).
    cache_path = _remote_media_cache_path(server_id, clean_path)
    if cache_path.is_file() and cache_path.stat().st_size > 0:
        ctype_map = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".avif": "image/avif",
        }
        return cache_path.read_bytes(), ctype_map.get(ext, "image/png")

    with get_server_conn() as sconn:
        srv = sconn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
        if not srv:
            raise KeyError(f"Training server not found: {server_id}")
        srv_rows = sconn.execute("SELECT id, kind, url FROM servers").fetchall()
    with get_conn() as conn:
        local_jobs = [dict(r) for r in conn.execute("SELECT server_id, phase FROM training_jobs").fetchall()]

    # 2. Never wake an idle Modal container just to load a missing thumbnail.
    srv_dict = dict(srv)
    all_urls = {str(r["id"]): _norm_url(r["url"]) for r in srv_rows}
    modal_urls = {
        _norm_url(r["url"])
        for r in srv_rows
        if str(r["kind"] or "").lower() == "modal" and _norm_url(r["url"])
    }
    if _is_modal_like_server(srv_dict, modal_urls):
        active_ids, active_urls = _active_job_server_targets(local_jobs, all_urls)
        if str(srv["id"]) not in active_ids and _norm_url(srv_dict.get("url")) not in active_urls:
            raise FileNotFoundError("远端节点当前空闲，已禁止拉取未缓存采样图以避免唤醒 Modal 容器")

    client = _resolve_fizgig_client(srv, timeout=12.0, reason="media")
    resp = client.media(clean_path)
    try:
        content_type = str(resp.headers.get("Content-Type") or "image/png").split(";")[0].strip()
        if not content_type.startswith("image/"):
            content_type = "image/png"
        data = resp.content
        _write_media_cache(cache_path, data)
        return data, content_type
    finally:
        resp.close()


_HF_TOKEN_SYNC_KV_KEY = "hf_token_sync_status_v1"
_SAFE_SSH_HOST_RE = re.compile(r"^[A-Za-z0-9._@-]+$")


def _read_hf_token_sync_status() -> dict[str, Any] | None:
    try:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT value_json FROM kv_store WHERE key = ?",
                (_HF_TOKEN_SYNC_KV_KEY,),
            ).fetchone()
        if row and row["value_json"]:
            data = json.loads(row["value_json"])
            return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001
        pass
    return None


def _write_hf_token_sync_status(payload: dict[str, Any]) -> None:
    try:
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO kv_store (key, value_json)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
                """,
                (_HF_TOKEN_SYNC_KV_KEY, json.dumps(payload, ensure_ascii=False)),
            )
    except Exception:  # noqa: BLE001
        pass


def get_hf_backup_config() -> dict[str, Any]:
    data_dir = get_data_dir()
    cfg = _hf_backup.load(data_dir)
    src = _hf_backup.token_source(data_dir)
    return {
        "enabled": bool(cfg.get("enabled")),
        "repo": str(cfg.get("repo") or ""),
        "path": str(cfg.get("path") or "{dataset}/{lora}"),
        "private": bool(cfg.get("private", True)),
        "modal_secret_name": str(cfg.get("modal_secret_name") or ""),
        "include": dict(
            cfg.get("include")
            or {"loras": True, "samples": True, "states": False, "dataset": True}
        ),
        "delete_after_upload": bool(cfg.get("delete_after_upload")),
        "tokenSet": bool(src),
        "tokenSource": src,
        "localTokenDetected": bool(src),
        "tokenSync": _read_hf_token_sync_status(),
    }


def get_hf_download_token() -> str:
    """Return the configured HF token for clipboard download commands."""
    return (_hf_backup.token(get_data_dir()) or "").strip()


def update_hf_backup_config(patch: dict[str, Any]) -> dict[str, Any]:
    data_dir = get_data_dir()
    clean_patch = dict(patch or {})
    raw_token = clean_patch.pop("token", None)
    clear_tok = bool(clean_patch.pop("clearToken", False))
    if clear_tok:
        _hf_backup.clear_token(data_dir)
    elif isinstance(raw_token, str) and raw_token.strip():
        _hf_backup.save_token(data_dir, raw_token.strip())
    _hf_backup.save(data_dir, clean_patch)
    return get_hf_backup_config()


def sync_hf_token_to_host(
    *,
    server_id: str | None = None,
    ssh_host: str | None = None,
) -> dict[str, Any]:
    """Push Studio's HF token to a self-hosted Fizgig machine over SSH stdin (0600)."""
    import subprocess

    data_dir = get_data_dir()
    tok = _hf_backup.token(data_dir)
    if not tok:
        raise ValueError("Studio 尚未配置 HF Token，请先填写并保存")

    resolved_server_id = str(server_id or "").strip()
    resolved_server_name = ""
    host = str(ssh_host or "").strip()
    with get_server_conn() as sconn:
        srv_row = None
        if resolved_server_id:
            srv_row = sconn.execute("SELECT * FROM servers WHERE id = ?", (resolved_server_id,)).fetchone()
        elif not host:
            srv_row = next(
                (
                    r
                    for r in sconn.execute("SELECT * FROM servers WHERE kind = 'fizgig' ORDER BY active DESC, created_at ASC").fetchall()
                    if ".modal.run" not in str(r["url"] or "").lower()
                ),
                None,
            )
        if srv_row is not None:
            resolved_server_id = str(srv_row["id"])
            resolved_server_name = str(srv_row["name"] or "")
            if ".modal.run" in str(srv_row["url"] or "").lower() or str(srv_row["kind"] or "").lower() == "modal":
                raise ValueError("Modal 节点自动使用环境变量/Secret，无需 SSH 同步 Token")
            linked_colab = colab_manager.find_colab_server_for_training(resolved_server_id)
            if linked_colab is not None:
                colab_id = str(linked_colab["id"])
                res = colab_manager.sync_hf_token_to_colab(colab_id, tok)
                now_ms = int(time.time() * 1000)
                record = {
                    "serverId": resolved_server_id,
                    "serverName": resolved_server_name or str(linked_colab.get("name") or "Colab"),
                    "host": f"colab:{res.get('sessionName', '')}",
                    "mode": "600",
                    "size": len(tok),
                    "syncedAt": now_ms,
                    "ok": True,
                    "error": "",
                }
                _write_hf_token_sync_status(record)
                return record
            if not host:
                try:
                    cfg = json.loads(srv_row["config_json"] or "{}")
                except (TypeError, ValueError):
                    cfg = {}
                launcher = cfg.get("launcher") if isinstance(cfg, dict) and isinstance(cfg.get("launcher"), dict) else {}
                host = str(launcher.get("host") or "").strip() or resolved_server_name

    if not host or host.startswith("-") or not _SAFE_SSH_HOST_RE.match(host):
        raise ValueError(f"无效的 SSH 主机名：{host or '未配置'}")

    remote_cmd = (
        "mkdir -p ~/.huggingface && chmod 700 ~/.huggingface && "
        "umask 077 && cat > ~/.huggingface/token && "
        "chmod 600 ~/.huggingface/token && stat -c '%a %s' ~/.huggingface/token"
    )
    now_ms = int(time.time() * 1000)
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", host, remote_cmd],
            input=tok + "\n",
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception as exc:  # noqa: BLE001
        err_msg = f"SSH 同步至 {host} 失败：{exc}"
        _write_hf_token_sync_status({
            "serverId": resolved_server_id,
            "serverName": resolved_server_name or host,
            "host": host,
            "syncedAt": now_ms,
            "ok": False,
            "error": err_msg,
        })
        raise RuntimeError(err_msg) from exc

    if proc.returncode != 0:
        detail = ((proc.stderr or proc.stdout or "").strip().splitlines() or [f"exit {proc.returncode}"])[-1]
        err_msg = f"SSH 同步至 {host} 失败：{detail}"
        _write_hf_token_sync_status({
            "serverId": resolved_server_id,
            "serverName": resolved_server_name or host,
            "host": host,
            "syncedAt": now_ms,
            "ok": False,
            "error": err_msg,
        })
        raise RuntimeError(err_msg)

    parts = (proc.stdout or "").strip().split()
    mode = parts[0] if len(parts) >= 1 else "600"
    size = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else len(tok)
    record = {
        "serverId": resolved_server_id,
        "serverName": resolved_server_name or host,
        "host": host,
        "mode": mode,
        "size": size,
        "syncedAt": now_ms,
        "ok": True,
        "error": "",
    }
    _write_hf_token_sync_status(record)
    return record


def upload_job_to_hf(
    job_id: str,
    *,
    executor: str = "auto",
    delete_after_upload: bool | None = None,
    target_lora: str | None = None,
) -> dict[str, Any]:
    """Trigger training-side upload to Hugging Face (Modal CPU container or Fizgig host)."""
    with get_conn() as conn:
        job_row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not job_row:
            raise KeyError(f"Training job not found: {job_id}")
        srv = _pick_training_server(conn, job_row["server_id"])

    data_dir = get_data_dir()
    cfg = _hf_backup.load(data_dir)
    hf_tok = _hf_backup.token(data_dir)
    modal_secret_name = str(cfg.get("modal_secret_name") or "").strip()
    repo_tmpl = str(cfg.get("repo") or "").strip()
    if not repo_tmpl:
        raise ValueError("请先在「HF 归档配置」填写 Hugging Face 仓库模板（如 owner/{target}）")

    lora = str(job_row["lora_name"] or _ascii_slug(job_row["dataset_name"]) or "lora").strip()
    dataset = _ascii_slug(str(job_row["dataset_name"] or lora))
    explicit_target = (target_lora or "").strip() if target_lora is not None else ""
    stored_target = str(job_row["target_lora"] or "").strip() if "target_lora" in job_row.keys() else ""
    target, version = _hf_backup.split_target_and_version(lora, explicit_target or stored_target)
    run_id = str(job_row["fizgig_run_id"] or "").strip()
    try:
        sample_cfg = json.loads(job_row["sample_config_json"] or "{}")
    except (TypeError, ValueError):
        sample_cfg = {}
    if not isinstance(sample_cfg, dict):
        sample_cfg = {}
    remote_dataset_dir = str(sample_cfg.get("remoteDatasetPath") or "").strip()
    remote_edit_dir = str(sample_cfg.get("remoteControlPath") or "").strip()
    remote_ref_dir = str(sample_cfg.get("remoteRefsDir") or "").strip()
    path_tmpl = str(cfg.get("path") or "{version}").strip()
    private = bool(cfg.get("private", True))
    include = dict(
        cfg.get("include")
        or {"loras": True, "samples": True, "states": False, "dataset": True}
    )
    do_delete = bool(cfg.get("delete_after_upload")) if delete_after_upload is None else bool(delete_after_upload)

    modal_srv = modal_manager.find_modal_server_for_training(job_row["server_id"])
    if executor == "modal-cpu":
        if not modal_srv:
            raise ValueError("未找到可用的 Modal 训练项目配置（需配置 modal-fizgig 路径）")
        chosen_executor = "modal-cpu"
    elif executor == "fizgig-host":
        chosen_executor = "fizgig-host"
    else:
        chosen_executor = "modal-cpu" if modal_srv else "fizgig-host"

    if chosen_executor == "fizgig-host" and (not srv or str(srv["status"]) != "online"):
        raise ValueError("目标训练机当前离线，无法从训练机直接上传 HF")

    resolved_repo, resolved_prefix = _hf_backup.repo_and_prefix(
        {**cfg, "path": path_tmpl}, dataset=dataset, lora=lora, target=target, version=version
    )
    running_state = {
        "state": "running",
        "executor": chosen_executor,
        "repo": resolved_repo,
        "prefix": resolved_prefix,
        "done": 0,
        "total": 0,
        "files": [],
        "error": "",
        "updatedAt": int(time.time() * 1000),
    }
    upd_fields: dict[str, Any] = {"hf_backup_json": json.dumps(running_state, ensure_ascii=False)}
    if explicit_target:
        upd_fields["target_lora"] = explicit_target
    updated = _update_job(job_id, upd_fields)

    def _worker() -> None:
        try:
            if chosen_executor == "modal-cpu" and modal_srv is not None:
                result = modal_manager.run_modal_hf_upload(
                    modal_srv,
                    lora=lora,
                    repo=resolved_repo,
                    path_template=resolved_prefix,
                    dataset=dataset,
                    target=target,
                    private=private,
                    include=include,
                    delete_after_upload=do_delete,
                    run_id=run_id,
                    dataset_dir=remote_dataset_dir,
                    edit_dir=remote_edit_dir,
                    sample_ref_dir=remote_ref_dir,
                    hf_token=hf_tok,
                    modal_secret_name=modal_secret_name,
                )
                _update_job(job_id, {"hf_backup_json": json.dumps(result, ensure_ascii=False)})
                if result.get("ok"):
                    event_bus.publish("toast", {"message": f"Modal CPU 已归档 {lora} 至 HF：{result.get('repo', resolved_repo)}"})
                else:
                    event_bus.publish("toast", {"message": f"Modal HF 上传异常：{result.get('error') or '未知错误'}"})
                _release_modal_if_idle(job_row["server_id"])
                _maybe_shutdown_linux_host_after_train(job_id, job_row["server_id"])
                return

            if not srv:
                raise ValueError("未找到目标 Fizgig 训练服务器")
            client = _resolve_fizgig_client(srv, timeout=15.0, reason="upload_hf")
            try:
                start_res = client.upload_hf({
                    "lora": lora,
                    "run_id": run_id,
                    "repo": resolved_repo,
                    "path": resolved_prefix,
                    "dataset": dataset,
                    "target": target,
                    "private": private,
                    "include": include,
                    "dataset_dir": remote_dataset_dir,
                    "edit_dir": remote_edit_dir,
                    "sample_ref_dir": remote_ref_dir,
                    "delete_after_upload": do_delete,
                    "executor": "fizgig-host",
                })
            except FizgigError as exc:
                err_txt = str(exc)
                if "404" in err_txt:
                    raise RuntimeError(
                        "训练机 Fizgig 尚未更新到包含 HF 直传接口的版本（>= b60745b），无法从训练机直传 HF"
                    ) from exc
                raise

            _update_job(job_id, {"hf_backup_json": json.dumps(start_res, ensure_ascii=False)})
            _poll_fizgig_hf_upload(
                job_id,
                client,
                lora=lora,
                run_id=run_id,
                resolved_repo=resolved_repo,
                initial_status=start_res,
            )
            _release_colab_if_idle(job_row["server_id"])
            _maybe_shutdown_linux_host_after_train(job_id, job_row["server_id"])
        except Exception as exc:  # noqa: BLE001
            err_state = {
                **running_state,
                "state": "error",
                "error": str(exc),
                "updatedAt": int(time.time() * 1000),
            }
            _update_job(job_id, {"hf_backup_json": json.dumps(err_state, ensure_ascii=False)})
            event_bus.publish("toast", {"message": f"HF 上传失败：{exc}"})

    threading.Thread(target=_worker, name=f"hf-upload-{job_id}", daemon=True).start()
    return updated or {}


def resolve_job_download(job_id: str) -> tuple[str | None, tuple[Any, str, str, int | None] | None]:
    """Return either a direct Hugging Face download URL or a streaming Fizgig file response."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        srv = _pick_training_server(conn, row["server_id"])

    try:
        hf_backup = json.loads(row["hf_backup_json"] or "{}")
    except (TypeError, ValueError):
        hf_backup = {}
    if isinstance(hf_backup, dict) and str(hf_backup.get("finalDownloadUrl") or "").strip():
        return str(hf_backup["finalDownloadUrl"]).strip(), None

    if not srv or str(srv["status"]) != "online":
        raise ValueError("尚未上传到 Hugging Face，且目标训练节点当前离线，无法下载 LoRA")

    lora = str(row["lora_name"] or _ascii_slug(row["dataset_name"]) or "").strip()
    client = _resolve_fizgig_client(srv, timeout=15.0, reason="download")
    runs = client.outputs().get("runs") or []
    matched_run = next((r for r in runs if str(r.get("name") or "") == lora), None)
    if not matched_run:
        raise ValueError(f"Fizgig 上未找到 {lora or job_id} 的输出文件")
    lora_files = [f for f in (matched_run.get("files") or []) if f.get("kind") == "lora" and f.get("path")]
    if not lora_files:
        raise ValueError(f"{lora or job_id} 暂无可下载的 .safetensors 权重")
    chosen = next((f for f in lora_files if str(f.get("name") or "") == f"{lora}.safetensors"), lora_files[0])
    resp = client.open_download(str(chosen["path"]))
    filename = str(chosen.get("name") or f"{lora or job_id}.safetensors")
    raw_size = chosen.get("size") or resp.headers.get("Content-Length")
    try:
        content_length = int(raw_size) if raw_size is not None else None
    except (TypeError, ValueError):
        content_length = None

    def _iter_chunks():
        try:
            for chunk in resp.iter_content(chunk_size=1024 * 256):
                if chunk:
                    yield chunk
        finally:
            resp.close()

    return None, (_iter_chunks(), filename, "application/octet-stream", content_length)


def delete_job(job_id: str, *, delete_remote: bool = True) -> None:
    with _DISPATCH_LOCK:
        stop_ev = _ACTIVE_STOP_EVENTS.get(job_id)
        if stop_ev is not None:
            stop_ev.set()

    row: Any = None
    srv: Any = None
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if row:
            srv = _pick_training_server(conn, row["server_id"])
        conn.execute("DELETE FROM training_jobs WHERE id = ?", (job_id,))

    stopped_remote = False
    deleted_remote = False
    remote_err = ""
    recorded_run_id = str(row["fizgig_run_id"] or "").strip() if row else ""
    never_started = bool(row and str(row["phase"] or "") in {"blocked", "queued"} and not recorded_run_id)
    if (
        delete_remote
        and row
        and not never_started
        and srv
        and srv["status"] == "online"
        and _ENABLE_LIVE_DISPATCH
    ):
        try:
            client = _resolve_fizgig_client(srv, timeout=8.0, reason="stop_delete")
            try:
                current = client.run()
            except FizgigError:
                current = {}

            lora = str(row["lora_name"] or _ascii_slug(row["dataset_name"]) or "").strip()
            recorded_run_id = str(row["fizgig_run_id"] or "").strip()
            cur_state = str(current.get("state") or "").lower()
            cur_run_id = str(current.get("history_id") or "").strip()
            cur_lora = str(current.get("lora") or "").strip()
            matches_current = cur_state in {"starting", "running", "paused"} and (
                (recorded_run_id and cur_run_id == recorded_run_id)
                or (lora and cur_lora == lora)
            )
            if row["phase"] in {"testing", "training", "uploading"} or matches_current:
                try:
                    client.stop()
                    stopped_remote = True
                    deadline = time.monotonic() + 1.5
                    while time.monotonic() < deadline:
                        try:
                            probe = client.run()
                            if str(probe.get("state") or "").lower() not in {"starting", "running"}:
                                current = probe
                                break
                        except FizgigError:
                            break
                        time.sleep(0.15)
                except FizgigError:
                    pass

            run_id = _resolve_fizgig_run_id(row, client, current, allow_any_result=True)
            if run_id:
                res = client.delete_run(run_id)
                if isinstance(res, dict) and res.get("error"):
                    remote_err = str(res["error"])
                else:
                    deleted_remote = True
        except FizgigError as exc:
            remote_err = str(exc)

    event_bus.publish("training.deleted", {"id": job_id})
    if remote_err:
        msg = f"已删除本地记录 {job_id}（Fizgig 远端清理失败：{remote_err}）"
    elif deleted_remote and stopped_remote:
        msg = f"已停止并同步删除任务 {job_id}（含 Fizgig 远端）"
    elif deleted_remote:
        msg = f"已删除任务 {job_id}（已同步清理 Fizgig 远端记录）"
    elif stopped_remote:
        msg = f"已停止远端训练并删除任务 {job_id}"
    else:
        msg = f"已删除训练任务 {job_id}"
    event_bus.publish("toast", {"message": msg})
