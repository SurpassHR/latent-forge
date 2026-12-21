"""Privacy detection job persistence, planning and background execution.

Extracted from ``privacy_detection_service.py`` without behavior changes.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Iterable

from ..config import privacy_auto_download, privacy_device, privacy_jobs_dir
from ..db import get_conn
from ..events import event_bus
from .privacy_common import (
    ACTIVE_STATUSES,
    BBOX_MODEL_SPECS,
    DEFAULT_CONFIDENCE,
    JOB_SCHEMA,
    LoadedModel,
    PrivacyDetectionCanceled,
    PrivacyModelUnavailableError,
    PrivacyModelValidationError,
    UnsupportedPrivacyModelError,
    _atomic_write_json,
    _now_ms,
    sha256_file,
)
from .privacy_inference import _detect_image, create_backend
from .privacy_model_paths import _models_root, _resolve_model_path
from .privacy_model_registry import _preflight_models, resolve_model_plan


_JOB_LOCK = threading.RLock()
_JOBS: dict[str, dict[str, Any]] = {}
_CANCEL_EVENTS: dict[str, threading.Event] = {}
_JOB_THREADS: dict[str, threading.Thread] = {}


def _active_job_for_path_unlocked(
    path: Path, *, model_id: str = "", active_flag: bool = False
) -> str | None:
    try:
        target = str(path.resolve(strict=False))
    except OSError:
        target = str(path)
    with _JOB_LOCK:
        for job_id, job in _JOBS.items():
            if job.get("status") not in ACTIVE_STATUSES:
                continue
            model = job.get("model") or {}
            candidates: list[dict[str, Any]] = []
            seg = model.get("seg")
            if isinstance(seg, dict):
                candidates.append(seg)
            for item in model.get("bbox") or []:
                if isinstance(item, dict):
                    candidates.append(item)
            if model_id:
                for candidate in candidates:
                    if candidate.get("id") == model_id:
                        return str(job_id)
            for candidate in candidates:
                candidate_path = candidate.get("path")
                if not candidate_path:
                    continue
                try:
                    resolved = str(Path(str(candidate_path)).resolve(strict=False))
                except OSError:
                    resolved = str(candidate_path)
                if resolved == target:
                    return str(job_id)
            if active_flag and not candidates:
                return str(job_id)
    return None


def _active_job_for_model_unlocked(entry: dict[str, Any]) -> str | None:
    try:
        path = _resolve_model_path(entry)
    except PrivacyModelValidationError:
        path = _models_root() / str(entry.get("relativePath") or "")
    return _active_job_for_path_unlocked(
        path,
        model_id=str(entry.get("id") or ""),
        active_flag=bool(entry.get("active")),
    )


def _jobs_dir() -> Path:
    directory = privacy_jobs_dir()
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    return directory


def _job_path(job_id: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_.-]", "_", str(job_id))
    return _jobs_dir() / f"{safe}.json"



def _persist_job_unlocked(job: dict[str, Any]) -> None:
    _atomic_write_json(_job_path(str(job["id"])), job)


def _load_job_file(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("id"):
        return None
    return data


def sync_jobs_on_startup() -> None:
    """Load persisted jobs; mark jobs that were active at shutdown as interrupted."""
    directory = _jobs_dir()
    now = _now_ms()
    loaded: dict[str, dict[str, Any]] = {}
    for path in sorted(directory.glob("*.json")):
        job = _load_job_file(path)
        if job is None:
            continue
        if job.get("status") in ACTIVE_STATUSES:
            job["status"] = "interrupted"
            job["stage"] = "interrupted"
            job["error"] = "服务重启，检测任务已中断；请重新创建任务"
            job["current"] = None
            job["updatedAt"] = now
            job["finishedAt"] = now
            _persist_job_unlocked(job)
        loaded[str(job["id"])] = job
    with _JOB_LOCK:
        _JOBS.clear()
        _JOBS.update(loaded)
        _CANCEL_EVENTS.clear()
        _JOB_THREADS.clear()


def _load_job_from_disk(job_id: str) -> dict[str, Any] | None:
    path = _job_path(job_id)
    if not path.is_file():
        return None
    return _load_job_file(path)


def _job_summary(job: dict[str, Any]) -> dict[str, Any]:
    summary = copy.deepcopy(
        {key: value for key, value in job.items() if key not in ("results", "items")}
    )
    results = job.get("results") or []
    summary["resultCount"] = len(results)
    summary["lastResult"] = copy.deepcopy(results[-1]) if results else None
    return summary


def _publish_job(job: dict[str, Any], *, result: dict[str, Any] | None = None) -> None:
    event_bus.publish("privacy_detection.progress", {"job": _job_summary(job)})
    if result is not None:
        event_bus.publish(
            "privacy_detection.result",
            {"jobId": job["id"], "result": copy.deepcopy(result)},
        )


def get_job(job_id: str) -> dict[str, Any] | None:
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            job = _load_job_from_disk(job_id)
            if job is not None:
                _JOBS[job_id] = job
        return copy.deepcopy(job) if job is not None else None


def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    capped = max(1, min(200, int(limit)))
    with _JOB_LOCK:
        try:
            directory = privacy_jobs_dir()
            if directory.is_dir():
                for path in directory.glob("*.json"):
                    if path.stem in _JOBS:
                        continue
                    job = _load_job_file(path)
                    if job is not None:
                        _JOBS[str(job["id"])] = job
        except OSError:
            pass
        jobs = sorted(
            _JOBS.values(),
            key=lambda item: int(item.get("createdAt") or 0),
            reverse=True,
        )[:capped]
        return [_job_summary(job) for job in jobs]


def _dedupe_strings(values: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _collection_tree_ids(conn: Any, root_id: str) -> list[str]:
    ids = [root_id]
    seen = {root_id}
    frontier = [root_id]
    while frontier:
        placeholders = ",".join("?" for _ in frontier)
        rows = conn.execute(
            f"SELECT id FROM collections WHERE parent_id IN ({placeholders}) AND trashed = 0",
            frontier,
        ).fetchall()
        next_frontier: list[str] = []
        for row in rows:
            collection_id = str(row["id"])
            if collection_id not in seen:
                seen.add(collection_id)
                ids.append(collection_id)
                next_frontier.append(collection_id)
        frontier = next_frontier
    return ids


def _resolve_sources(
    asset_ids: Iterable[str],
    collection_ids: Iterable[str],
    files: Iterable[str],
    include_subcollections: bool,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen_asset_ids: set[str] = set()
    seen_paths: set[str] = set()

    def add_asset_item(
        item: dict[str, Any],
        *,
        asset_id: str | None = None,
        path: str | None = None,
    ) -> None:
        if asset_id and asset_id in seen_asset_ids:
            return
        if path and path in seen_paths:
            return
        if asset_id:
            seen_asset_ids.add(asset_id)
        if path:
            seen_paths.add(path)
        items.append(item)

    with get_conn() as conn:
        for asset_id in _dedupe_strings(asset_ids):
            row = conn.execute(
                "SELECT id, title, current_path, kind, trashed FROM assets WHERE id = ?",
                (asset_id,),
            ).fetchone()
            if not row or row["trashed"] or row["kind"] != "image":
                add_asset_item(
                    {
                        "source": {"kind": "asset", "id": asset_id, "title": ""},
                        "path": None,
                        "preflightError": "素材不存在、已回收或不是图片",
                    },
                    asset_id=asset_id,
                )
                continue
            path = str(row["current_path"] or "")
            add_asset_item(
                {
                    "source": {
                        "kind": "asset",
                        "id": asset_id,
                        "title": row["title"],
                        "path": path,
                    },
                    "path": path,
                },
                asset_id=asset_id,
                path=path or None,
            )

        for collection_id in _dedupe_strings(collection_ids):
            collection = conn.execute(
                "SELECT id, name, trashed FROM collections WHERE id = ?",
                (collection_id,),
            ).fetchone()
            if not collection or collection["trashed"]:
                raise ValueError(f"集合不存在或已回收：{collection_id}")
            tree_ids = (
                _collection_tree_ids(conn, collection_id)
                if include_subcollections
                else [collection_id]
            )
            placeholders = ",".join("?" for _ in tree_ids)
            rows = conn.execute(
                f"""
                SELECT id, title, current_path, collection_id
                FROM assets
                WHERE collection_id IN ({placeholders})
                  AND trashed = 0 AND kind = 'image'
                ORDER BY created_at ASC
                """,
                tree_ids,
            ).fetchall()
            for row in rows:
                asset_id = str(row["id"])
                path = str(row["current_path"] or "")
                add_asset_item(
                    {
                        "source": {
                            "kind": "collection",
                            "id": collection_id,
                            "collectionId": row["collection_id"],
                            "assetId": asset_id,
                            "title": row["title"],
                            "path": path,
                        },
                        "path": path,
                    },
                    asset_id=asset_id,
                    path=path or None,
                )

    for raw_path in files or []:
        text = str(raw_path or "").strip()
        if not text:
            continue
        candidate = Path(text).expanduser()
        try:
            resolved = str(candidate.resolve())
        except OSError:
            resolved = str(candidate.absolute())
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        if not candidate.exists():
            items.append(
                {
                    "source": {"kind": "file", "path": resolved},
                    "path": None,
                    "preflightError": f"文件不存在：{resolved}",
                }
            )
        elif not candidate.is_file():
            items.append(
                {
                    "source": {"kind": "file", "path": resolved},
                    "path": None,
                    "preflightError": f"不是文件：{resolved}",
                }
            )
        else:
            items.append(
                {
                    "source": {"kind": "file", "path": resolved},
                    "path": resolved,
                }
            )
    return items


def _resolve_confidence(value: float | None) -> float:
    if value is None:
        env = os.environ.get("LATENT_FORGE_PRIVACY_CONFIDENCE", "").strip()
        try:
            value = float(env) if env else DEFAULT_CONFIDENCE
        except ValueError:
            value = DEFAULT_CONFIDENCE
    try:
        confidence = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("confidence 必须是 0 到 1 之间的数字") from exc
    if not (0.0 <= confidence <= 1.0):
        raise ValueError("confidence 必须在 0 到 1 之间")
    return confidence


def _validate_device_request(value: str | None) -> str:
    requested = (value if value is not None else privacy_device()).strip().lower()
    if not requested:
        requested = "auto"
    if not re.fullmatch(r"(auto|cpu|mps|cuda(:\d+)?)", requested):
        raise ValueError(f"不支持的设备：{value}（可选 auto / cpu / mps / cuda:0）")
    return requested


def _update_prepare_stage(job_id: str, info: dict[str, Any]) -> None:
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return
        job["stage"] = str(info.get("stage") or "preparing")
        job["updatedAt"] = _now_ms()
        _persist_job_unlocked(job)
        snapshot = copy.deepcopy(job)
    _publish_job(snapshot)


def _finish_job(
    job_id: str,
    *,
    status: str | None = None,
    error: str | None = None,
) -> dict[str, Any] | None:
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            return None
        if status is None:
            if int(job.get("completed") or 0) == 0 and int(job.get("failed") or 0) > 0:
                status = "failed"
            elif int(job.get("failed") or 0) > 0:
                status = "partial"
            else:
                status = "completed"
        now = _now_ms()
        job["status"] = status
        job["stage"] = {
            "completed": "completed",
            "partial": "completed",
            "failed": "failed",
            "canceled": "canceled",
            "interrupted": "interrupted",
        }.get(status, status)
        job["current"] = None
        if status in ("completed", "partial"):
            job["progress"] = 1.0
            job["percent"] = 100
        if error is not None:
            job["error"] = str(error)
        job["updatedAt"] = now
        job["finishedAt"] = now
        _persist_job_unlocked(job)
        snapshot = copy.deepcopy(job)
    _publish_job(snapshot)
    try:
        if status == "completed":
            event_bus.publish(
                "toast",
                {
                    "message": f"隐私检测完成：{snapshot['completed']}/{snapshot['total']} 张"
                },
            )
        elif status == "partial":
            event_bus.publish(
                "toast",
                {
                    "message": (
                        f"隐私检测完成：成功 {snapshot['completed']} 张，"
                        f"失败 {snapshot['failed']} 张"
                    )
                },
            )
        elif status == "failed":
            event_bus.publish(
                "toast",
                {"message": f"隐私检测失败：{snapshot.get('error') or '未知错误'}"},
            )
        elif status == "canceled":
            event_bus.publish(
                "toast",
                {
                    "message": (
                        f"已取消隐私检测（已处理 {snapshot.get('processed', 0)}/"
                        f"{snapshot.get('total', 0)} 张）"
                    )
                },
            )
    except Exception:
        pass
    return snapshot


def _run_job(job_id: str) -> None:
    try:
        with _JOB_LOCK:
            cancel_event = _CANCEL_EVENTS.get(job_id) or threading.Event()
            job = _JOBS.get(job_id)
            if job is None:
                return
            if cancel_event.is_set():
                pass
            else:
                now = _now_ms()
                job["status"] = "running"
                job["stage"] = "preparing"
                job["startedAt"] = now
                job["updatedAt"] = now
                _persist_job_unlocked(job)
                snapshot = copy.deepcopy(job)
        if cancel_event.is_set():
            _finish_job(job_id, status="canceled", error="任务已取消")
            return
        _publish_job(snapshot)

        backend = create_backend()
        with _JOB_LOCK:
            job = _JOBS.get(job_id)
            if job is None:
                return
            requested_device = str(job.get("device") or "auto")
        device = backend.resolve_device(requested_device)

        plan = resolve_model_plan(
            download=privacy_auto_download(),
            cancel_event=cancel_event,
            progress=lambda info: _update_prepare_stage(job_id, info),
        )
        if cancel_event.is_set():
            _finish_job(job_id, status="canceled", error="任务已取消")
            return

        warnings = list(plan.get("warnings") or [])
        with _JOB_LOCK:
            job = _JOBS.get(job_id)
            if job is not None:
                job["model"] = {
                    "seg": plan.get("seg")
                    if plan.get("seg") and plan["seg"].get("available")
                    else None,
                    "bbox": copy.deepcopy(plan.get("bbox") or []),
                    "device": device,
                    "fallbackAvailable": bool(plan.get("fallbackAvailable")),
                    "warnings": list(warnings),
                }
                job["updatedAt"] = _now_ms()
                _persist_job_unlocked(job)
        seg_model: LoadedModel | None = None
        seg_info = plan.get("seg")
        if seg_info and seg_info.get("available"):
            _update_prepare_stage(job_id, {"stage": "加载分割模型", "percent": 0})
            try:
                seg_model = backend.load(
                    Path(str(seg_info["path"])),
                    kind="seg",
                    device=device,
                    label=str(seg_info.get("label") or ""),
                )
                seg_info = {
                    **seg_info,
                    "supported": True,
                    "version": seg_model.version,
                    "reason": "",
                }
            except UnsupportedPrivacyModelError as exc:
                warnings.append(str(exc))
                seg_info = {**seg_info, "supported": False, "reason": str(exc)}
            except PrivacyModelUnavailableError as exc:
                warnings.append(str(exc))
                seg_info = {**seg_info, "supported": False, "reason": str(exc)}
        elif seg_info is not None:
            seg_info = {
                **seg_info,
                "supported": False,
                "reason": "分割权重不存在",
            }

        bbox_models: list[tuple[dict[str, Any], LoadedModel]] = []
        bbox_public: list[dict[str, Any]] = []
        for entry in plan.get("bbox") or []:
            _update_prepare_stage(
                job_id,
                {"stage": f"加载模型 {entry.get('name', 'bbox')}", "percent": 0},
            )
            try:
                loaded = backend.load(
                    Path(str(entry["path"])),
                    kind="bbox",
                    device=device,
                    label=str(entry.get("label") or entry.get("name") or ""),
                )
            except PrivacyModelUnavailableError as exc:
                warnings.append(str(exc))
                continue
            if not entry.get("builtin"):
                try:
                    digest = sha256_file(Path(str(entry["path"])))[:12]
                    loaded.version = (
                        f"local:{Path(str(entry['path'])).name}@{digest}"
                    )
                except OSError:
                    pass
            bbox_models.append((entry, loaded))
            bbox_public.append(
                {
                    **entry,
                    "version": loaded.version,
                    "loaded": True,
                }
            )
        if seg_model is None and not bbox_models:
            raise PrivacyModelUnavailableError(
                "没有可用的隐私检测模型："
                + ("；".join(warnings) if warnings else "未找到分割或 bbox 权重")
            )

        model_public = {
            "seg": seg_info if seg_info and seg_info.get("available") else None,
            "bbox": bbox_public,
            "device": device,
            "fallbackAvailable": len(bbox_models)
            >= int(plan.get("bboxExpectedCount") or len(BBOX_MODEL_SPECS)),
            "warnings": warnings,
        }
        seg_fallback_hint = ""
        if seg_model is None and seg_info is not None:
            seg_fallback_hint = str(seg_info.get("reason") or "分割模型不可用")
        with _JOB_LOCK:
            job = _JOBS.get(job_id)
            if job is None:
                return
            job["model"] = model_public
            job["stage"] = "detecting"
            job["updatedAt"] = _now_ms()
            _persist_job_unlocked(job)
            snapshot = copy.deepcopy(job)
        _publish_job(snapshot)

        with _JOB_LOCK:
            job = _JOBS.get(job_id)
            if job is None:
                return
            items = list(job.get("items") or [])
            confidence = float(job.get("confidence") or DEFAULT_CONFIDENCE)
        total = len(items)

        for index, item in enumerate(items):
            if cancel_event.is_set():
                break
            with _JOB_LOCK:
                job = _JOBS.get(job_id)
                if job is None:
                    return
                job["current"] = {
                    "index": index,
                    "total": total,
                    "source": copy.deepcopy(item.get("source") or {}),
                }
                job["stage"] = "detecting"
                job["updatedAt"] = _now_ms()
                _persist_job_unlocked(job)
                snapshot = copy.deepcopy(job)
            _publish_job(snapshot)

            if item.get("preflightError") or not item.get("path"):
                item_result: dict[str, Any] = {
                    "index": index,
                    "source": copy.deepcopy(item.get("source") or {}),
                    "status": "error",
                    "detections": [],
                    "error": str(item.get("preflightError") or "缺少图片路径"),
                    "width": None,
                    "height": None,
                    "durationMs": 0,
                    "engine": None,
                    "fallbackReason": "",
                }
            else:
                try:
                    item_result = _detect_image(
                        backend,
                        seg_model=seg_model,
                        bbox_models=bbox_models,
                        image_path=Path(str(item["path"])),
                        confidence=confidence,
                        cancel_event=cancel_event,
                    )
                except PrivacyDetectionCanceled:
                    break
                except Exception as exc:
                    item_result = {
                        "index": index,
                        "source": copy.deepcopy(item.get("source") or {}),
                        "status": "error",
                        "detections": [],
                        "error": str(exc),
                        "width": None,
                        "height": None,
                        "durationMs": 0,
                        "engine": None,
                        "fallbackReason": "",
                    }
                if (
                    seg_fallback_hint
                    and item_result.get("engine") == "bbox"
                    and not item_result.get("fallbackReason")
                ):
                    item_result["fallbackReason"] = (
                        f"分割模型不可用：{seg_fallback_hint}"
                    )
                item_result["index"] = index
                item_result["source"] = copy.deepcopy(item.get("source") or {})
            if cancel_event.is_set():
                break

            with _JOB_LOCK:
                job = _JOBS.get(job_id)
                if job is None:
                    return
                job["results"].append(item_result)
                job["processed"] = int(job.get("processed") or 0) + 1
                if item_result["status"] == "error":
                    job["failed"] = int(job.get("failed") or 0) + 1
                else:
                    job["completed"] = int(job.get("completed") or 0) + 1
                job["progress"] = round(
                    job["processed"] / max(1, int(job.get("total") or total)), 4
                )
                job["percent"] = int(round(job["progress"] * 100))
                job["updatedAt"] = _now_ms()
                _persist_job_unlocked(job)
                snapshot = copy.deepcopy(job)
            _publish_job(snapshot, result=item_result)

        if cancel_event.is_set():
            _finish_job(job_id, status="canceled", error="任务已取消")
        else:
            _finish_job(job_id)
    except PrivacyDetectionCanceled:
        _finish_job(job_id, status="canceled", error="任务已取消")
    except PrivacyModelUnavailableError as exc:
        _finish_job(job_id, status="failed", error=str(exc))
    except Exception as exc:
        _finish_job(job_id, status="failed", error=f"隐私检测任务失败：{exc}")
    finally:
        with _JOB_LOCK:
            _CANCEL_EVENTS.pop(job_id, None)
            _JOB_THREADS.pop(job_id, None)


def create_job(
    *,
    asset_ids: Iterable[str] = (),
    collection_ids: Iterable[str] = (),
    files: Iterable[str] = (),
    confidence: float | None = None,
    device: str | None = None,
    include_subcollections: bool = True,
) -> dict[str, Any]:
    """Create and start a background privacy-detection batch job."""
    items = _resolve_sources(
        asset_ids, collection_ids, files, include_subcollections
    )
    if not items:
        raise ValueError(
            "请至少提供一张图片：assetIds / collectionIds / files 不能为空"
        )
    resolved_confidence = _resolve_confidence(confidence)
    requested_device = _validate_device_request(device)
    _preflight_models()

    job_id = f"pd_{uuid.uuid4().hex[:10]}"
    now = _now_ms()
    job: dict[str, Any] = {
        "schema": JOB_SCHEMA,
        "id": job_id,
        "status": "queued",
        "stage": "queued",
        "total": len(items),
        "processed": 0,
        "completed": 0,
        "failed": 0,
        "progress": 0.0,
        "percent": 0,
        "confidence": resolved_confidence,
        "device": requested_device,
        "current": None,
        "items": items,
        "results": [],
        "model": {
            "seg": None,
            "bbox": [],
            "device": None,
            "fallbackAvailable": False,
            "warnings": [],
        },
        "error": "",
        "createdAt": now,
        "startedAt": None,
        "updatedAt": now,
        "finishedAt": None,
    }
    cancel_event = threading.Event()
    with _JOB_LOCK:
        _JOBS[job_id] = job
        _CANCEL_EVENTS[job_id] = cancel_event
        _persist_job_unlocked(job)
        snapshot = copy.deepcopy(job)
    _publish_job(snapshot)

    thread = threading.Thread(
        target=_run_job,
        args=(job_id,),
        name=f"privacy-detection-{job_id}",
        daemon=True,
    )
    with _JOB_LOCK:
        _JOB_THREADS[job_id] = thread
    thread.start()
    return snapshot


def cancel_job(job_id: str) -> dict[str, Any] | None:
    """Request cooperative cancellation; idempotent for finished jobs."""
    with _JOB_LOCK:
        job = _JOBS.get(job_id)
        if job is None:
            job = _load_job_from_disk(job_id)
            if job is not None:
                _JOBS[job_id] = job
        if job is None:
            return None
        if job.get("status") in ("queued", "running"):
            event = _CANCEL_EVENTS.get(job_id)
            if event is not None:
                event.set()
            job["status"] = "canceling"
            job["stage"] = "canceling"
            job["updatedAt"] = _now_ms()
            _persist_job_unlocked(job)
        snapshot = copy.deepcopy(job)
    _publish_job(snapshot)
    return snapshot
