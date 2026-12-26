from __future__ import annotations

"""Training-queue user actions: enqueue, continue, stop, retry.

Extracted from ``training_service.py`` without behavior changes. Worker thread
helpers live in ``training_workers``; this module only orchestrates them.
"""

import json
import time
import uuid
from typing import Any

from ldp.fizgig import FizgigError
from ldp.sample_prompts import ensure_trigger, normalise_prompts

from ..db import (
    fetch_collection_names,
    get_conn,
    is_merged_collection,
    serialize_training_job,
)
from ..events import event_bus
from . import colab_manager
from .dataset_service import (
    _ascii_slug,
    _compose_caption,
    effective_pair_instruction,
    export_collection_zip,
    get_descendant_collection_ids,
    get_effective_collection_ids,
    resolve_dataset_asset_rows,
    resolve_i2i_pair_rows,
)
from .training_common import (
    _ACTIVE_STOP_EVENTS,    _DISPATCH_LOCK,
    _ENABLE_LIVE_DISPATCH,
    _pick_training_server,
    _release_colab_if_idle,
    _release_modal_if_idle,
    _resolve_fizgig_client,
)
from .training_dataset_zip import _pick_hf_resume_assets
from .training_telemetry import _reset_job_log_state, _reset_job_log_stream_cursor
from .training_workers import (
    _resolve_sample_config,
    _sanitize_training_overrides,
    _schedule_queue_drain,
    _start_continue_worker,
    _start_cross_machine_continue_worker,
    _start_dispatch_worker,
)

def enqueue_job(
    *,
    dataset_id: str,
    train_mode: str,
    server_id: str,
    rank: int,
    epochs: int,
    sample_prompts: list[str],
    megapixels: str = "1.0",
    sample_at_first: bool = False,
    val_collection_id: str | None = None,
    family: str = "",
    lora_name: str = "",
    target_lora: str = "",
    sample_ref_collection_id: str | None = None,
    sample_ref_asset_ids: list[str] | None = None,
    sample_pairing: str = "one_to_one",
    sample_max_outputs: int = 6,
    sample_every_n_epochs: int = 0,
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
                (
                    effective_pair_instruction(p)
                    for p in resolved_pairs
                    if effective_pair_instruction(p)
                ),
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
                        effective_pair_instruction(p)
                        for p in resolved_pairs
                        if effective_pair_instruction(p)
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
                    str(r["description"] or r["caption"] or "").strip()
                    for r in resolved_assets
                    if str(r["description"] or r["caption"] or "").strip()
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
                    SELECT ip.end_asset_id,
                           ea.caption AS end_caption,
                           ei.instruction AS end_instruction
                    FROM i2i_pairs ip
                    JOIN assets sa ON sa.id = ip.start_asset_id
                    JOIN assets ea ON ea.id = ip.end_asset_id
                    LEFT JOIN i2i_end_instructions ei
                      ON ei.collection_id = ip.collection_id AND ei.asset_id = ip.end_asset_id
                    WHERE ip.collection_id = ? AND sa.trashed = 0 AND ea.trashed = 0
                    """,
                    (dataset_id,),
                ).fetchall()
                for pr in pair_rows:
                    existing_end = str(pr["end_instruction"] or "").strip()
                    orig = existing_end or str(pr["end_caption"] or "").strip()
                    patched = _compose_caption(orig, raw_col_trigger, True)
                    if patched != existing_end and patched != orig:
                        conn.execute(
                            """
                            INSERT INTO i2i_end_instructions (
                                collection_id, asset_id, instruction, updated_at
                            ) VALUES (?, ?, ?, ?)
                            ON CONFLICT(collection_id, asset_id) DO UPDATE SET
                                instruction = excluded.instruction,
                                updated_at = excluded.updated_at
                            """,
                            (
                                dataset_id,
                                pr["end_asset_id"],
                                patched,
                                int(time.time() * 1000),
                            ),
                        )
                        trigger_patched_count += 1
            else:
                ds_ids_chk = get_descendant_collection_ids(conn, dataset_id)
                ph_chk = ",".join("?" for _ in ds_ids_chk)
                asset_rows = conn.execute(
                    f"""
                    SELECT id, caption, description FROM assets
                    WHERE trashed = 0 AND kind = 'image' AND collection_id IN ({ph_chk})
                    """,
                    ds_ids_chk,
                ).fetchall()
                for ar in asset_rows:
                    has_description = bool(str(ar["description"] or "").strip())
                    orig = str(
                        (ar["description"] if has_description else ar["caption"])
                        or ""
                    ).strip()
                    patched = _compose_caption(orig, raw_col_trigger, True)
                    if patched != orig:
                        conn.execute(
                            f"UPDATE assets SET {'description' if has_description else 'caption'} = ? WHERE id = ?",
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
            phase = "training"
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
                phase, sample_prompts_json, sample_config_json,
                samples_json, output_dir, error, fizgig_run_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, 0.0, ?, 0.0, 0, ?, ?, ?, '[]', ?, '', '', ?)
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
        _start_dispatch_worker(job_id)
    return serialized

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
        _reset_job_log_stream_cursor(job_id)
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
        _reset_job_log_stream_cursor(job_id)
        if is_online:
            _start_continue_worker(job_id, target_epochs=next_epochs)
    return serialized

def resume_job(job_id: str) -> dict[str, Any]:
    """Continue an interrupted job from its latest saved state to its original target epochs."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        phase = str(row["phase"] or "").strip().lower()
        if phase in {"queued", "uploading", "training", "modal_starting", "completed"}:
            raise ValueError("只有已停止、失败或暂停的任务可以继续完成")
        target_epochs = int(row["epochs"] or 0)
        if target_epochs < 1:
            raise ValueError("任务缺少有效的目标 epoch 数")
        srv = _pick_training_server(conn, str(row["server_id"] or ""))
        is_online = bool(srv and str(srv["status"]) == "online" and _ENABLE_LIVE_DISPATCH)
        now_ms = int(time.time() * 1000)
        conn.execute(
            """
            UPDATE training_jobs
            SET phase = 'training', error = '', ended_at = NULL, eta_sec = 0,
                started_at = COALESCE(started_at, ?)
            WHERE id = ?
            """,
            (now_ms, job_id),
        )
        upd = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        names = fetch_collection_names(conn)
    serialized = serialize_training_job(upd, collection_names=names)
    event_bus.publish("training.updated", {"job": serialized})
    event_bus.publish(
        "toast",
        {"message": f"正在从最新 state 继续完成 {job_id}（原定 {target_epochs} epochs）"},
    )
    _reset_job_log_stream_cursor(job_id)
    if is_online:
        _start_continue_worker(job_id, target_epochs=target_epochs)
    return serialized

def pause_job(job_id: str) -> dict[str, Any]:
    """Ask Fizgig to pause the running job cleanly at the end of the epoch."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        phase = str(row["phase"] or "").strip().lower()
        if phase not in {"training", "uploading"}:
            raise ValueError("只有正在训练的任务可以暂停")
        srv = _pick_training_server(conn, row["server_id"])
        names = fetch_collection_names(conn)
    if not srv or str(srv["status"]) != "online":
        raise ValueError("训练节点当前离线，无法暂停")
    try:
        client = _resolve_fizgig_client(srv, timeout=8.0, reason="pause")
        res = client.pause()
    except FizgigError as exc:
        raise ValueError(f"暂停失败：{exc}") from exc
    if isinstance(res, dict) and res.get("error"):
        raise ValueError(f"暂停失败：{res['error']}")
    serialized = serialize_training_job(row, collection_names=names)
    event_bus.publish(
        "toast",
        {"message": f"已请求暂停 {job_id}：当前 epoch 结束后保存 state 并暂停"},
    )
    return serialized


def stop_job(job_id: str, *, release_colab: bool | None = None) -> dict[str, Any]:
    with _DISPATCH_LOCK:
        stop_ev = _ACTIVE_STOP_EVENTS.get(job_id)
        if stop_ev is not None:
            stop_ev.set()

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        srv = _pick_training_server(conn, row["server_id"])
        if srv and srv["status"] == "online" and row["phase"] in {"training", "uploading"}:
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
    colab_srv = colab_manager.find_colab_server_for_training(row["server_id"])
    colab_id = str(colab_srv["id"]) if colab_srv else ""
    kept_colab = False
    released_colab = False
    if colab_id and release_colab is False:
        colab_manager.set_colab_keepalive(
            colab_id,
            True,
            f"手动停止训练任务 {job_id} 后保留 Colab 资源",
        )
        kept_colab = True
    elif colab_id and release_colab is True:
        colab_manager.set_colab_keepalive(colab_id, False)
    serialized = serialize_training_job(upd, collection_names=names)
    event_bus.publish("training.updated", {"job": serialized})
    _release_modal_if_idle(row["server_id"])
    if kept_colab:
        event_bus.publish(
            "toast",
            {
                "message": (
                    f"已停止训练任务 {job_id}；已保留 Colab 资源，"
                    "空闲自动停止与训练结束自动释放已拦截"
                )
            },
        )
    else:
        if release_colab is True:
            released_colab = _release_colab_if_idle(
                row["server_id"], job_id, force=True
            )
        else:
            released_colab = _release_colab_if_idle(row["server_id"], job_id)
        event_bus.publish(
            "toast",
            {
                "message": (
                    f"已停止训练任务 {job_id} 并释放 Colab 资源"
                    if released_colab
                    else f"已停止训练任务 {job_id}"
                )
            },
        )
    if row["server_id"]:
        _schedule_queue_drain(str(row["server_id"]), delay=3.0)
    return serialized

def retry_job(job_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        srv = _pick_training_server(conn, row["server_id"])
        is_online = bool(srv and srv["status"] == "online" and _ENABLE_LIVE_DISPATCH)
        next_phase = "uploading" if is_online else "training"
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
        _start_dispatch_worker(job_id)
    return serialized
