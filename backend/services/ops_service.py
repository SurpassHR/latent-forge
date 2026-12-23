"""Image upscale (ComfyUI SeedVR2 + Pillow fallback) and AI captioning (CaptionClient)."""

from __future__ import annotations

import copy
import io
import json
from pathlib import Path
import threading
import time
from typing import Any
import uuid

from PIL import Image, ImageOps

from ldp.caption import CaptionClient
from ldp.upscale import ComfyUIClient, ComfyUIError, UpscaleOptions, compose_workflow

from ..config import blobs_dir
from ..db import deep_merge_dicts, default_server_config, get_conn, get_server_conn, serialize_asset
from ..events import event_bus
from .media_service import _aspect_label, atomic_write_bytes, generate_thumbnail

_UPSCALE_LOCK = threading.RLock()
_UPSCALE_JOB: dict[str, Any] | None = None
_UPSCALE_CANCEL: threading.Event | None = None


def _snapshot_job() -> dict[str, Any] | None:
    with _UPSCALE_LOCK:
        return copy.deepcopy(_UPSCALE_JOB) if _UPSCALE_JOB is not None else None


def get_upscale_job() -> dict[str, Any] | None:
    """Return the active or most recent background upscale job snapshot."""
    return _snapshot_job()


def _init_comfy_upscale_client() -> tuple[bool, ComfyUIClient | None, UpscaleOptions]:
    with get_server_conn() as conn:
        srv = conn.execute(
            "SELECT * FROM servers WHERE kind = 'comfyui' ORDER BY active DESC, created_at ASC LIMIT 1"
        ).fetchone()
    comfy_options = UpscaleOptions()
    if not srv:
        return False, None, comfy_options
    try:
        raw_cfg = json.loads(srv["config_json"] or "{}") if "config_json" in srv.keys() else {}
    except ValueError:
        raw_cfg = {}
    comfy_cfg = deep_merge_dicts(
        default_server_config("comfyui", {}),
        raw_cfg if isinstance(raw_cfg, dict) else {},
    )
    if isinstance(comfy_cfg, dict):
        if comfy_cfg.get("max_short_edge"):
            comfy_options.max_short_edge = max(512, int(comfy_cfg["max_short_edge"]))
        if comfy_cfg.get("max_resolution"):
            comfy_options.max_resolution = max(512, int(comfy_cfg["max_resolution"]))
        if comfy_cfg.get("color_correction"):
            comfy_options.color_correction = str(comfy_cfg["color_correction"])
        offload_cfg = str(comfy_cfg.get("offload_device") or "").strip()
        if offload_cfg:
            comfy_options.offload_device = offload_cfg
        if "cache_model" in comfy_cfg:
            comfy_options.cache_model = bool(comfy_cfg["cache_model"])
        if comfy_options.offload_device.lower() == "none":
            comfy_options.cache_model = False
        if "encode_tiled" in comfy_cfg:
            comfy_options.encode_tiled = bool(comfy_cfg["encode_tiled"])
        if "decode_tiled" in comfy_cfg:
            comfy_options.decode_tiled = bool(comfy_cfg["decode_tiled"])
    proxy_tok = str(srv["auth_token"] or "").strip() if "auth_token" in srv.keys() else ""
    probe_client = ComfyUIClient(srv["url"], timeout=10.0, proxy_token=proxy_tok)
    ok, _ = probe_client.reachable()
    if not ok:
        return False, None, comfy_options
    return True, ComfyUIClient(srv["url"], timeout=60.0, proxy_token=proxy_tok), comfy_options


def _upscale_one_asset(
    row: Any,
    *,
    scale: str,
    mult: int,
    comfy_online: bool,
    comfy_client: ComfyUIClient | None,
    comfy_options: UpscaleOptions,
    allow_local_fallback: bool,
    on_progress=None,
    cancel_event: threading.Event | None = None,
) -> tuple[dict[str, Any], str, str]:
    aid = row["id"]
    src_path = Path(row["current_path"])
    if not src_path.exists():
        raise FileNotFoundError(f"源文件不存在：{src_path}")

    def _emit(stage: str, percent: int) -> None:
        if on_progress:
            on_progress({"stage": stage, "percent": percent})

    engine_used = "comfyui-seedvr2" if comfy_online else "local-lanczos-fallback"
    fallback_reason = ""
    out_bytes: bytes | None = None

    if comfy_online and comfy_client is not None:
        try:
            _emit("上传原图至 ComfyUI", 8)
            with Image.open(src_path) as im:
                short_edge = min(im.width, im.height)
            target_short = min(comfy_options.max_short_edge, short_edge * mult)
            img_name = comfy_client.upload_image(src_path, subfolder="lds")
            wf = compose_workflow(img_name, target_short, options=comfy_options)
            if hasattr(comfy_client, "run_workflow"):
                images = comfy_client.run_workflow(
                    wf,
                    timeout=300.0,
                    poll_interval=1.5,
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
            else:
                _emit("ComfyUI 推理中", 55)
                prompt_id = comfy_client.queue(wf)
                images = comfy_client.wait(prompt_id, timeout=300.0, poll_interval=1.5)
            if not images:
                raise ComfyUIError("ComfyUI 未返回放大输出图像")
            _emit("下载放大结果", 96)
            out_bytes = comfy_client.view(images[0])
        except ComfyUIError as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise
            if not allow_local_fallback:
                raise
            engine_used = "local-lanczos-fallback"
            fallback_reason = str(exc)
            out_bytes = None

    if out_bytes is None:
        _emit("本地 Lanczos 高清重采样", 60)
        with Image.open(src_path) as im:
            im = ImageOps.exif_transpose(im)
            max_edge = 2048
            target_w = min(max_edge, im.width * mult)
            target_h = min(max_edge, im.height * mult)
            scale_factor = min(target_w / max(1, im.width), target_h / max(1, im.height))
            rw = max(im.width, int(round(im.width * scale_factor)))
            rh = max(im.height, int(round(im.height * scale_factor)))
            resized = im.resize((rw, rh), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            resized.save(buf, format="PNG")
            out_bytes = buf.getvalue()

    _emit("写入高清图并生成缩略图", 98)
    hr_path = blobs_dir() / aid / f"hr_{scale}.png"
    atomic_write_bytes(hr_path, out_bytes)
    with Image.open(hr_path) as hr_im:
        hw, hh = hr_im.size
    ar_label, num_ratio = _aspect_label(hw, hh)
    thumb_path = generate_thumbnail(hr_path, aid, f"hr_{scale}")

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE assets
            SET hr_path = ?, current_path = ?, thumb_path = ?, dimensions = ?,
                aspect_ratio = ?, numeric_ratio = ?, upscaled = 1,
                upscale_scale = ?, resolution = '2K'
            WHERE id = ?
            """,
            (
                str(hr_path),
                str(hr_path),
                str(thumb_path) if thumb_path else str(hr_path),
                f"{hw}x{hh}",
                ar_label,
                num_ratio,
                scale,
                aid,
            ),
        )
        upd = conn.execute("SELECT * FROM assets WHERE id = ?", (aid,)).fetchone()
    serialized = serialize_asset(upd)
    event_bus.publish("asset.updated", {"asset": serialized})
    _emit("已完成", 100)
    return serialized, engine_used, fallback_reason


def upscale_assets(
    asset_ids: list[str],
    *,
    scale: str = "2x",
    allow_local_fallback: bool = True,
    quiet: bool = False,
) -> dict[str, Any]:
    with get_conn() as conn:
        rows = [
            conn.execute(
                "SELECT * FROM assets WHERE id = ? AND trashed = 0 AND kind = 'image'",
                (aid,),
            ).fetchone()
            for aid in asset_ids
        ]
        rows = [r for r in rows if r is not None]

    if not rows:
        return {"updated": [], "engine": "none", "message": "未找到可放大的图片"}

    comfy_online, comfy_client, comfy_options = _init_comfy_upscale_client()
    if not comfy_online and not allow_local_fallback:
        raise RuntimeError("ComfyUI 放大服务离线且未启用本地回退")

    mult = 4 if scale == "4x" else 2
    updated_assets: list[dict[str, Any]] = []
    engine_used = "comfyui-seedvr2" if comfy_online else "local-lanczos-fallback"
    fallback_reason = ""

    for row in rows:
        if not Path(row["current_path"]).exists():
            continue
        serialized, item_engine, item_reason = _upscale_one_asset(
            row,
            scale=scale,
            mult=mult,
            comfy_online=comfy_online,
            comfy_client=comfy_client,
            comfy_options=comfy_options,
            allow_local_fallback=allow_local_fallback,
        )
        updated_assets.append(serialized)
        engine_used = item_engine
        if item_reason and not fallback_reason:
            fallback_reason = item_reason

    if engine_used == "comfyui-seedvr2":
        msg = f"已完成 {len(updated_assets)} 张图片 {scale} 放大（ComfyUI SeedVR2）"
    elif fallback_reason:
        msg = f"已完成 {len(updated_assets)} 张图片 {scale} 放大（本地 Lanczos 回退：{fallback_reason[:80]}）"
    else:
        msg = f"已完成 {len(updated_assets)} 张图片 {scale} 放大（本地 Lanczos 高清放大）"
    if not quiet:
        event_bus.publish("toast", {"message": msg})
    return {"updated": updated_assets, "engine": engine_used, "message": msg}


def _publish_job_progress() -> dict[str, Any] | None:
    snap = _snapshot_job()
    if snap is not None:
        event_bus.publish("upscale.progress", {"job": snap})
    return snap


def _run_upscale_job_worker(
    job_id: str,
    scale: str,
    allow_local_fallback: bool,
    cancel_event: threading.Event,
) -> None:
    global _UPSCALE_CANCEL
    try:
        comfy_online, comfy_client, comfy_options = _init_comfy_upscale_client()
        if not comfy_online and not allow_local_fallback:
            raise RuntimeError("ComfyUI 放大服务离线且未启用本地回退")

        mult = 4 if scale == "4x" else 2
        with _UPSCALE_LOCK:
            if _UPSCALE_JOB and _UPSCALE_JOB["id"] == job_id:
                _UPSCALE_JOB["engine"] = "comfyui-seedvr2" if comfy_online else "local-lanczos-fallback"
                _UPSCALE_JOB["updatedAt"] = int(time.time() * 1000)
        _publish_job_progress()

        while True:
            if cancel_event.is_set():
                break
            with _UPSCALE_LOCK:
                if not _UPSCALE_JOB or _UPSCALE_JOB["id"] != job_id:
                    return
                pending = _UPSCALE_JOB["pendingIds"]
                if not pending:
                    break
                aid = pending.pop(0)
                title = _UPSCALE_JOB["titlesById"].get(aid, aid)
                _UPSCALE_JOB["currentAssetId"] = aid
                _UPSCALE_JOB["currentAssetTitle"] = title
                _UPSCALE_JOB["currentStage"] = "准备中…"
                _UPSCALE_JOB["currentPercent"] = 3
                _UPSCALE_JOB["updatedAt"] = int(time.time() * 1000)
            _publish_job_progress()

            with get_conn() as conn:
                row = conn.execute(
                    "SELECT * FROM assets WHERE id = ? AND trashed = 0 AND kind = 'image'",
                    (aid,),
                ).fetchone()

            if not row:
                with _UPSCALE_LOCK:
                    if _UPSCALE_JOB and _UPSCALE_JOB["id"] == job_id:
                        _UPSCALE_JOB["failed"] += 1
                        _UPSCALE_JOB["failedIds"].append(aid)
                        _UPSCALE_JOB["updatedAt"] = int(time.time() * 1000)
                continue

            last_emit_ts = 0.0
            last_stage = ""
            last_pct = -1

            def _on_item_progress(info: dict[str, Any]) -> None:
                nonlocal last_emit_ts, last_stage, last_pct
                stage = str(info.get("stage") or "放大中…")
                pct = int(info.get("percent") or 0)
                now_mono = time.monotonic()
                if stage == last_stage and abs(pct - last_pct) < 3 and now_mono - last_emit_ts < 0.15:
                    return
                last_emit_ts = now_mono
                last_stage = stage
                last_pct = pct
                with _UPSCALE_LOCK:
                    if not _UPSCALE_JOB or _UPSCALE_JOB["id"] != job_id:
                        return
                    _UPSCALE_JOB["currentStage"] = stage
                    _UPSCALE_JOB["currentPercent"] = pct
                    _UPSCALE_JOB["updatedAt"] = int(time.time() * 1000)
                _publish_job_progress()

            try:
                _serialized, item_engine, item_reason = _upscale_one_asset(
                    row,
                    scale=scale,
                    mult=mult,
                    comfy_online=comfy_online,
                    comfy_client=comfy_client,
                    comfy_options=comfy_options,
                    allow_local_fallback=allow_local_fallback,
                    on_progress=_on_item_progress,
                    cancel_event=cancel_event,
                )
                with _UPSCALE_LOCK:
                    if _UPSCALE_JOB and _UPSCALE_JOB["id"] == job_id:
                        _UPSCALE_JOB["completed"] += 1
                        _UPSCALE_JOB["completedIds"].append(aid)
                        _UPSCALE_JOB["engine"] = item_engine
                        if item_reason and not _UPSCALE_JOB["error"]:
                            _UPSCALE_JOB["error"] = item_reason
                        _UPSCALE_JOB["updatedAt"] = int(time.time() * 1000)
                _publish_job_progress()
            except ComfyUIError as exc:
                if cancel_event.is_set():
                    with _UPSCALE_LOCK:
                        if _UPSCALE_JOB and _UPSCALE_JOB["id"] == job_id:
                            if aid not in _UPSCALE_JOB["pendingIds"]:
                                _UPSCALE_JOB["pendingIds"].insert(0, aid)
                    break
                with _UPSCALE_LOCK:
                    if _UPSCALE_JOB and _UPSCALE_JOB["id"] == job_id:
                        _UPSCALE_JOB["failed"] += 1
                        _UPSCALE_JOB["failedIds"].append(aid)
                        if not _UPSCALE_JOB["error"]:
                            _UPSCALE_JOB["error"] = str(exc)
                        _UPSCALE_JOB["updatedAt"] = int(time.time() * 1000)
                _publish_job_progress()
            except Exception as exc:
                with _UPSCALE_LOCK:
                    if _UPSCALE_JOB and _UPSCALE_JOB["id"] == job_id:
                        _UPSCALE_JOB["failed"] += 1
                        _UPSCALE_JOB["failedIds"].append(aid)
                        if not _UPSCALE_JOB["error"]:
                            _UPSCALE_JOB["error"] = str(exc)
                        _UPSCALE_JOB["updatedAt"] = int(time.time() * 1000)
                _publish_job_progress()

        with _UPSCALE_LOCK:
            if not _UPSCALE_JOB or _UPSCALE_JOB["id"] != job_id:
                return
            was_canceled = cancel_event.is_set()
            comp = _UPSCALE_JOB["completed"]
            fail = _UPSCALE_JOB["failed"]
            tot = _UPSCALE_JOB["total"]
            eng = _UPSCALE_JOB["engine"]
            err_text = _UPSCALE_JOB["error"]
            _UPSCALE_JOB["currentAssetId"] = None
            _UPSCALE_JOB["currentAssetTitle"] = ""
            if was_canceled:
                _UPSCALE_JOB["status"] = "canceled"
                fail_note = f"，失败 {fail}" if fail else ""
                _UPSCALE_JOB["currentStage"] = f"已停止（成功 {comp}/{tot}{fail_note}）"
            elif comp == 0 and fail > 0:
                _UPSCALE_JOB["status"] = "failed"
                _UPSCALE_JOB["currentStage"] = err_text or "放大失败"
                _UPSCALE_JOB["currentPercent"] = 0
            elif fail > 0:
                _UPSCALE_JOB["status"] = "partial"
                _UPSCALE_JOB["currentStage"] = (
                    f"失败 {fail} 张：{err_text}"
                    if err_text
                    else f"成功 {comp} 张，失败 {fail} 张"
                )
                _UPSCALE_JOB["currentPercent"] = int(round((comp / max(1, tot)) * 100))
            else:
                _UPSCALE_JOB["status"] = "completed"
                _UPSCALE_JOB["currentStage"] = "已完成"
                _UPSCALE_JOB["currentPercent"] = 100
            _UPSCALE_JOB["updatedAt"] = int(time.time() * 1000)
            if _UPSCALE_CANCEL is cancel_event:
                _UPSCALE_CANCEL = None

        _publish_job_progress()
        eng_label = "ComfyUI SeedVR2" if eng == "comfyui-seedvr2" else "本地 Lanczos 回退"
        if was_canceled:
            event_bus.publish("toast", {"message": f"已停止批量放大（已完成 {comp}/{tot} 张）"})
        elif fail > 0:
            event_bus.publish("toast", {"message": f"放大结束：成功 {comp}/{tot} 张，失败 {fail} 张（{err_text[:60]}）"})
        else:
            event_bus.publish("toast", {"message": f"已完成 {comp}/{tot} 张图片 {scale} 放大（{eng_label}）"})
    except Exception as exc:
        with _UPSCALE_LOCK:
            if _UPSCALE_JOB and _UPSCALE_JOB["id"] == job_id:
                _UPSCALE_JOB["status"] = "failed"
                _UPSCALE_JOB["currentAssetId"] = None
                _UPSCALE_JOB["currentStage"] = str(exc)
                _UPSCALE_JOB["error"] = str(exc)
                _UPSCALE_JOB["updatedAt"] = int(time.time() * 1000)
            if _UPSCALE_CANCEL is cancel_event:
                _UPSCALE_CANCEL = None
        _publish_job_progress()
        event_bus.publish("toast", {"message": f"放大任务失败：{exc}"})


def start_upscale_job(
    asset_ids: list[str],
    *,
    scale: str = "2x",
    allow_local_fallback: bool = True,
) -> dict[str, Any]:
    """Start or append to a managed background upscale queue with real SSE progress."""
    global _UPSCALE_JOB, _UPSCALE_CANCEL

    ordered_ids: list[str] = []
    seen: set[str] = set()
    for raw_id in asset_ids:
        aid = str(raw_id or "").strip()
        if aid and aid not in seen:
            seen.add(aid)
            ordered_ids.append(aid)

    with get_conn() as conn:
        rows = []
        for aid in ordered_ids:
            row = conn.execute(
                "SELECT id, title FROM assets WHERE id = ? AND trashed = 0 AND kind = 'image'",
                (aid,),
            ).fetchone()
            if row:
                rows.append(row)

    if not rows:
        raise ValueError("请选择至少一张图片进行放大")

    now_ms = int(time.time() * 1000)
    titles = {r["id"]: r["title"] for r in rows}
    valid_ids = [r["id"] for r in rows]

    with _UPSCALE_LOCK:
        if _UPSCALE_JOB and _UPSCALE_JOB.get("status") == "canceling":
            raise ValueError("当前放大任务正在停止，请稍候片刻再试")
        if _UPSCALE_JOB and _UPSCALE_JOB.get("status") == "running":
            existing = set(_UPSCALE_JOB["pendingIds"]) | set(_UPSCALE_JOB["completedIds"]) | set(_UPSCALE_JOB["failedIds"])
            if _UPSCALE_JOB.get("currentAssetId"):
                existing.add(_UPSCALE_JOB["currentAssetId"])
            added = [aid for aid in valid_ids if aid not in existing]
            _UPSCALE_JOB["pendingIds"].extend(added)
            _UPSCALE_JOB["titlesById"].update(titles)
            _UPSCALE_JOB["total"] += len(added)
            _UPSCALE_JOB["updatedAt"] = now_ms
            snap = copy.deepcopy(_UPSCALE_JOB)
            event_bus.publish("upscale.progress", {"job": snap})
            return snap

        job_id = f"up_{uuid.uuid4().hex[:8]}"
        cancel_ev = threading.Event()
        _UPSCALE_CANCEL = cancel_ev
        _UPSCALE_JOB = {
            "id": job_id,
            "status": "running",
            "scale": scale,
            "engine": "probing",
            "total": len(valid_ids),
            "completed": 0,
            "failed": 0,
            "pendingIds": list(valid_ids),
            "completedIds": [],
            "failedIds": [],
            "titlesById": titles,
            "currentAssetId": None,
            "currentAssetTitle": "",
            "currentStage": "正在连接放大节点…",
            "currentPercent": 0,
            "error": "",
            "startedAt": now_ms,
            "updatedAt": now_ms,
        }
        snap = copy.deepcopy(_UPSCALE_JOB)

    event_bus.publish("upscale.progress", {"job": snap})
    worker = threading.Thread(
        target=_run_upscale_job_worker,
        args=(job_id, scale, allow_local_fallback, cancel_ev),
        daemon=True,
    )
    worker.start()
    return snap


def cancel_upscale_job() -> dict[str, Any] | None:
    """Request cooperative cancellation of the active upscale job."""
    with _UPSCALE_LOCK:
        if not _UPSCALE_JOB:
            return None
        if _UPSCALE_JOB.get("status") == "running":
            if _UPSCALE_CANCEL is not None:
                _UPSCALE_CANCEL.set()
            _UPSCALE_JOB["status"] = "canceling"
            _UPSCALE_JOB["currentStage"] = "正在停止当前任务…"
            _UPSCALE_JOB["updatedAt"] = int(time.time() * 1000)
        snap = copy.deepcopy(_UPSCALE_JOB)
    event_bus.publish("upscale.progress", {"job": snap})
    return snap


def caption_assets(
    asset_ids: list[str],
    *,
    model_name: str | None = None,
    mode: str = "long",
) -> dict[str, Any]:
    with get_server_conn() as conn:
        srv = conn.execute(
            "SELECT * FROM servers WHERE kind = 'caption' ORDER BY active DESC, created_at ASC LIMIT 1"
        ).fetchone()
    with get_conn() as conn:
        rows = [
            conn.execute(
                "SELECT * FROM assets WHERE id = ? AND trashed = 0 AND kind = 'image'",
                (aid,),
            ).fetchone()
            for aid in asset_ids
        ]
        rows = [r for r in rows if r is not None]

    if not rows:
        return {"updated": [], "offline": False, "message": "未找到可打标的图片"}

    base_url = srv["url"] if srv else "http://127.0.0.1:8088/v1"
    chosen_model = model_name or (srv["model_name"] if srv and srv["model_name"] else "")
    api_key = (srv["auth_token"] or "") if srv and "auth_token" in srv.keys() else ""
    max_tokens = 512
    cap_timeout = 60.0
    temperature = 0.6
    top_p = 0.9
    if srv and "config_json" in srv.keys():
        try:
            cap_cfg = json.loads(srv["config_json"] or "{}")
        except ValueError:
            cap_cfg = {}
        if isinstance(cap_cfg, dict) and cap_cfg.get("backend") == "openai":
            oa = cap_cfg.get("openai") or {}
            if oa.get("base_url"):
                base_url = str(oa["base_url"]).strip()
            if not model_name and oa.get("model"):
                chosen_model = str(oa["model"]).strip()
            if oa.get("max_tokens"):
                max_tokens = int(oa["max_tokens"])
            if oa.get("timeout"):
                cap_timeout = float(oa["timeout"])
            if oa.get("temperature") is not None:
                temperature = float(oa["temperature"])
            if oa.get("top_p") is not None:
                top_p = float(oa["top_p"])
    client = CaptionClient(
        base_url,
        model=chosen_model,
        mode=mode,
        max_tokens=max_tokens,
        temperature=temperature,
        top_p=top_p,
        timeout=min(20.0, cap_timeout),
        api_key=api_key,
    )

    try:
        resolved_model = client.check_server()
    except Exception:
        msg = f"打标服务离线（{base_url}），请先在「服务状态」页面检测或启动打标节点"
        event_bus.publish("toast", {"message": msg})
        return {
            "updated": [],
            "offline": True,
            "serverUrl": base_url,
            "message": msg,
        }

    updated_assets: list[dict[str, Any]] = []
    for row in rows:
        aid = row["id"]
        src_path = Path(row["current_path"])
        if not src_path.exists():
            continue
        col_scheme = "style"
        if row["collection_id"]:
            with get_conn() as conn:
                col_row = conn.execute(
                    "SELECT scheme, caption_mode FROM collections WHERE id = ?",
                    (row["collection_id"],),
                ).fetchone()
                if col_row:
                    col_scheme = col_row["scheme"] or "style"
        item_client = CaptionClient(
            base_url,
            model=resolved_model,
            mode=mode,
            max_tokens=max_tokens,
            temperature=temperature,
            top_p=top_p,
            scheme=col_scheme,
            timeout=cap_timeout,
            api_key=api_key,
        )
        caption_text = item_client.caption_image(src_path)
        with get_conn() as conn:
            conn.execute(
                """
                UPDATE assets
                SET description = ?, caption_status = 'done', caption_model = ?
                WHERE id = ?
                """,
                (caption_text, resolved_model, aid),
            )
            upd = conn.execute("SELECT * FROM assets WHERE id = ?", (aid,)).fetchone()
        serialized = serialize_asset(upd)
        updated_assets.append(serialized)
        event_bus.publish("asset.updated", {"asset": serialized})

    msg = f"已完成 {len(updated_assets)} 张图片 AI 打标（{resolved_model}）"
    event_bus.publish("toast", {"message": msg})
    return {"updated": updated_assets, "offline": False, "message": msg}
