from __future__ import annotations

"""Remote-run controls (stop/delete) and remote media fetching/caching.

Extracted from ``training_service.py`` without behavior changes.
"""

import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ldp.fizgig import FizgigClient, FizgigError

from ..db import (
    fetch_collection_names,
    get_conn,
    get_server_conn,
)
from ..events import event_bus
from . import colab_manager
from .dataset_service import _ascii_slug
from .training_adoption import _adopt_remote_run, _start_reattach_worker
from .training_common import (
    _ALLOWED_REMOTE_IMAGE_EXTS,
    _ENABLE_LIVE_DISPATCH,
    _POLL_INTERVAL,
    _active_job_server_targets,
    _epoch_sec_to_ms,
    _fetch_fizgig_samples,
    _infer_fizgig_run_mode,
    _is_modal_like_server,
    _norm_url,
    _parse_fizgig_run_metrics,
    _parse_int,
    _remote_media_cache_path,
    _release_colab_if_idle,
    _release_modal_if_idle,
    _resolve_fizgig_client,
    _write_media_cache,
)
from .training_workers import (
    _list_unique_online_training_servers,
    _update_job,
)

def stop_remote_run(server_id: str, *, release_colab: bool | None = None) -> dict[str, Any]:
    with get_server_conn() as sconn:
        srv = sconn.execute("SELECT * FROM servers WHERE id = ?", (server_id,)).fetchone()
    if not srv:
        raise KeyError(f"Training server not found: {server_id}")
    _resolve_fizgig_client(srv, timeout=8.0, reason="stop_delete").stop()
    colab_srv = colab_manager.find_colab_server_for_training(server_id)
    colab_id = str(colab_srv["id"]) if colab_srv else ""
    if colab_id and release_colab is False:
        colab_manager.set_colab_keepalive(
            colab_id, True, "手动停止远端训练后保留 Colab 资源"
        )
        event_bus.publish(
            "toast",
            {
                "message": (
                    f"已向 {srv['name']} 发送停止训练指令；已保留 Colab 资源，"
                    "空闲自动停止与训练结束自动释放已拦截"
                )
            },
        )
        return {"ok": True, "serverId": server_id}
    if colab_id and release_colab is True:
        colab_manager.set_colab_keepalive(colab_id, False)
        released = _release_colab_if_idle(server_id, force=True)
    else:
        released = _release_colab_if_idle(server_id)
    event_bus.publish(
        "toast",
        {
            "message": (
                f"已向 {srv['name']} 发送停止训练指令并释放 Colab 资源"
                if released
                else f"已向 {srv['name']} 发送停止训练指令"
            )
        },
    )
    _release_modal_if_idle(server_id)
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
                        if str(j.get("phase") or "") in {"uploading", "training", "queued"}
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

            tracked_elsewhere_id: str | None = None
            if matched_row is None and active_history_id:
                from .. import workspaces as ws_registry

                current_ws = ws_registry.resolve_active_workspace_id(allow_fallback=False)
                for entry in ws_registry.list_workspaces():
                    wid = str(entry.get("id") or "").strip()
                    if not wid or wid == current_ws:
                        continue
                    db_file = ws_registry.workspace_dir(wid) / "workspace.sqlite3"
                    if not db_file.is_file():
                        continue
                    other = sqlite3.connect(str(db_file))
                    try:
                        found = other.execute(
                            "SELECT id FROM training_jobs WHERE fizgig_run_id = ? LIMIT 1",
                            (active_history_id,),
                        ).fetchone()
                    except sqlite3.Error:
                        found = None
                    finally:
                        other.close()
                    if found and str(found[0] or "").strip():
                        tracked_elsewhere_id = str(found[0]).strip()
                        break

            matched_job_id = (
                str(matched_row["id"])
                if matched_row
                else tracked_elsewhere_id
            )
            if matched_row is None and tracked_elsewhere_id:
                pass
            elif matched_row is None and adopt and _ENABLE_LIVE_DISPATCH:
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
                    initial_delay=_POLL_INTERVAL,
                )
            elif matched_row and str(matched_row.get("phase") or "") in {
                "uploading",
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
                upd_patch["phase"] = "training"
                _update_job(matched_row["id"], upd_patch)
                _start_reattach_worker(
                    job_id=str(matched_row["id"]),
                    server_id=srv_id,
                    output_dir=str(run.get("output_dir") or ""),
                    remote_dataset_path=image_folder,
                    lora_name=lora or str(matched_row.get("lora_name") or ""),
                    rank=int(matched_row.get("rank") or rank),
                    target_epochs=int(matched_row.get("epochs") or epochs or 12),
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
