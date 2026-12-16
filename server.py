"""Latent Forge web backend.

Run:  .venv/bin/python -m uvicorn server:app --port 8000
Then open http://127.0.0.1:8000
"""

from __future__ import annotations

import asyncio
import base64
import copy
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
import hashlib
import io
import json
import mimetypes
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile

from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import quote, urlparse

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from PIL import Image, ImageOps

from ldp import fetch
from ldp.atomicio import (atomic_write_text as _write_text_atomic,
                         read_json,
                         stage_text as _stage_text,
                         write_private_json)
from ldp import dataset_cache
from ldp import i2i as i2i_store
from ldp import i2i_instruction
from ldp import pi_config
from ldp import schemes as scheme_mod
from ldp import sample_refs as sample_refs_mod
from ldp import train_mode as train_mode_mod
from ldp import gpu_catalog
from ldp import vram_estimate
from ldp.agent import AgentManager, AgentSessionBusyError
from ldp.model_providers import (ModelProviderError, ModelProviderRegistry,
                                 ModelUnavailableError)
from ldp.build import append_to_dataset, build_dataset, compose_txt
from ldp.caption import caption_dir
from ldp.caption_backend import (create_instance as create_caption_instance,
                                 delete_instance as delete_caption_instance,
                                 load_config as load_caption_config,
                                 load_instance as load_caption_instance,
                                 resolve_openai as resolve_caption_openai,
                                 public_config as public_caption_config,
                                 public_instances as caption_public_instances,
                                 save_config as save_caption_config,
                                 select_instance as select_caption_instance,
                                 update_instance as update_caption_instance)
from ldp.caption_service import CaptionService, CaptionServiceError
from ldp.caption_service import service_up as caption_service_up
from ldp.crop import (crop_fractions, crop_status as upscaled_crop_status,
                      crop_upscaled_fractions, ensure_crop_layout,
                      mark_upscaled_crop_done, read_crop_state,
                      read_journal as read_crops, reset_crop_done,
                      restore_image,
                      restore_upscaled_crop, skip_upscaled_crop,
                      write_crop_state)
from ldp.restore import discard_derivatives, reject_files, restore_files
from ldp.filters import Deduper
from ldp import backend_instances as instance_store
from ldp.fizgig import (FizgigClient, FizgigError, build_train_values,
                        create_instance as create_fizgig_instance,
                        delete_instance as delete_fizgig_instance,
                        family_by_key, instance_connection as fizgig_instance_connection,
                        load_config, make_upload_zip,
                        normalize_known_override,
                        plan_train_cmd,
                        public_config, public_instances as fizgig_public_instances,
                        resolve_train_overrides,
                        save_config,
                        select_instance as select_fizgig_instance,
                        update_instance as update_fizgig_instance)
from ldp.fizgig_process import (FizgigProcessError, FizgigProcessRuntime,
                                load_config as load_fizgig_process_config)
from ldp.modal_runtime import (ModalRuntime, ModalRuntimeError,
                               create_instance as create_modal_instance,
                               delete_instance as delete_modal_instance,
                               diagnostics as modal_instance_diagnostics,
                               public_instances as modal_public_instances,
                               select_instance as select_modal_instance,
                               update_instance as update_modal_instance)
from ldp.ingest import import_dataset as import_dataset_dir, import_dir as import_raw_dir
from ldp.ingest import TRIGGER_SEPARATORS, strip_trigger
from ldp.media import (FORMAT_EXTENSIONS, IMAGE_EXTS, IMAGE_FORMAT_LABEL,
                       ImageValidationError, probe_image)
from ldp.normalize import normalize_dir, variant_counts, variant_for
from ldp.presets import DEFAULT_PRESET, is_known as preset_is_known
from ldp.presets import preset_list, resolve as resolve_preset
from ldp.sample_prompts import (SamplePromptError, dataset_prompt_context,
                                ensure_trigger, generate_sample_prompts,
                                normalise_prompts, prompt_for_sample,
                                prompts_for_trigger,
                                retarget_trigger)
from ldp.trainpack import bucket_fit, write_pack
from ldp.trainqueue import (TrainingConflictError, TrainingQueue,
                             inherited_sample_fields)
from ldp.workflows import WorkflowManager
from ldp.node_workflows import NodeWorkflowError, NodeWorkflowManager
from ldp.upscale import (ComfyUIClient, ComfyUIError, UpscaleOptions,
                         WorkflowTemplate)
from ldp.upscale import DEFAULT_COMFYUI_URL, plan_upscale, upscale_dir

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
model_provider_registry = ModelProviderRegistry(lambda: DATA_DIR)
agent_manager = AgentManager(
    ROOT, lambda: DATA_DIR,
    config_dir=lambda: pi_config.ensure_runtime_config(DATA_DIR),
)
_mcp_catalog_cache: tuple[float, dict] | None = None


async def _agent_mcp_catalog(studio_url: str, refresh: bool = False) -> dict:
    """List the tools the in-process MCP server would expose right now."""
    global _mcp_catalog_cache
    now = time.monotonic()
    if not refresh and _mcp_catalog_cache and now - _mcp_catalog_cache[0] < 30.0:
        return _mcp_catalog_cache[1]
    from ldp.mcp_server import build_server

    # build_server probes Studio synchronously; keep the web event loop free
    # to answer that probe when this endpoint is used from the same server.
    mcp = await asyncio.to_thread(build_server, data=DATA_DIR, studio=studio_url)
    raw_tools = await mcp.list_tools()
    tools = []
    for tool in raw_tools:
        name = str(getattr(tool, "name", "") or "")
        group = "ldp" if name.startswith("ldp_") else "studio" if name.startswith("studio_") else "other"
        tools.append({
            "name": name,
            "description": str(getattr(tool, "description", "") or ""),
            "group": group,
        })
    order = {"ldp": 0, "studio": 1, "other": 2}
    tools.sort(key=lambda item: (order.get(item["group"], 9), item["name"]))
    studio_available = any(
        item["group"] == "studio" and item["name"] != "studio_status" for item in tools
    )
    result = {
        "ok": True,
        "server": "latent-forge",
        "studio_available": studio_available,
        "count": len(tools),
        "tools": tools,
        "warnings": [] if studio_available else [
            "Studio 未运行：当前只暴露 ldp_* 工具；启动 Studio 后重新查看可加载 studio_* 工具。"
        ],
    }
    _mcp_catalog_cache = (now, result)
    return result
def _training_preflight(job: dict) -> tuple[bool, str]:
    """Pick the cheapest allowed Modal GPU that fits this job.

    Runs before the dataset upload: the GPU is part of the deployment spec, so
    a mismatch means stop + deploy on the new card, and the job must not have
    been half-started on the old one.
    """
    plan = vram_estimate.plan_for_job(job)
    config = modal_runtime.launch_config()
    current = str(config.get("gpu") or "").strip()
    if not config.get("configured") or ".modal.run" not in modal_runtime.fizgig_url():
        job["resource_plan"] = {**plan, "gpu": current,
                                "reason": "Fizgig 不是 Modal 部署，跳过换卡"}
        return True, ""
    if not config.get("auto_gpu", True):
        job["resource_plan"] = {**plan, "gpu": current,
                                "reason": "自动选择已关闭，沿用固定 GPU"}
        return True, ""
    if not plan.get("known"):
        job["resource_plan"] = {**plan, "gpu": current}
        return True, ""
    allowed = config.get("allowed_gpus") or list(gpu_catalog.DEFAULT_ALLOWED)
    target = gpu_catalog.pick(float(plan["need_gb"]), allowed)
    if not target:
        biggest = max(gpu_catalog.usable_gb(item) for item in allowed) if allowed else 0.0
        job["resource_plan"] = {**plan, "gpu": ""}
        return False, (f"允许的 GPU 都装不下：预计需要 {plan['need_gb']:.1f} GB，"
                       f"其中最大可用 {biggest:.1f} GB；把更大的卡加入允许列表")
    entry = gpu_catalog.gpu(target)
    plan.update({"gpu": target, "usd_per_hour": entry.usd_per_hour if entry else 0.0})
    # ensure_gpu also checks the card the container actually got: Modal never
    # waits for a better GPU, so a spec match can still be the wrong silicon.
    ok, detail = modal_runtime.ensure_gpu(target)
    if detail.startswith("已开始切换"):
        plan["switched_from"] = current
    job["resource_plan"] = plan
    if not ok:
        return False, f"切换到 {target} 失败：{detail}"
    phase = str((modal_runtime.status() or {}).get("phase") or "")
    if phase not in {"ready"}:
        return False, f"Modal 正在按 {target} 启动，任务继续排队"
    return True, ""


training_queue = TrainingQueue(
    lambda: DATA_DIR / "train_queue.sqlite3",
    client_factory=lambda: _fizgig_client(),
    dataset_check=lambda name: _dataset_dir(name) is not None,
    upload_dataset=lambda name, control_dataset="": _fizgig_upload(
        name, control_dataset=control_dataset),
    ensure_dataset=lambda name, control_dataset="": _ensure_fizgig_dataset(
        name, control_dataset=control_dataset),
    check_dataset=lambda name, control_dataset="": _ensure_fizgig_dataset(
        name, control_dataset=control_dataset, upload=False),
    ready_check=lambda: modal_runtime.ready_state(),
    preflight=_training_preflight,
    samples_dir=lambda: DATA_DIR / "train_samples",
    sample_fallback=lambda path, target: modal_runtime.fetch_volume_file(path, target),
    on_completed=lambda job: _hf_backup_after(job),
)
DEFAULT_SERVER_URL = "http://127.0.0.1:8765/v1"

caption_service = CaptionService(
    config_loader=lambda: load_caption_config(DATA_DIR),
    openai_resolver=lambda config: resolve_caption_openai(DATA_DIR, config),
)


class SourceSpec(BaseModel):
    name: str
    tags: str = Field(min_length=1)  # per-source keywords/tags


class JobConfig(BaseModel):
    name: str = Field(min_length=1, max_length=64, pattern=r"[\w\-\u4e00-\u9fff]+")
    sources: list[SourceSpec] = Field(min_length=1)
    limit: int = Field(default=10, ge=1, le=500)
    ratings: str = "g,s"
    min_size: int = 512
    mode: str = "long"
    trigger: str = ""
    scheme: str = ""
    # Optional display-only grouping for the library (never a disk path).
    series: str = ""
    safe: str = "strict"
    # training base preset ("" = keep the old behaviour: no geometry stage).
    # When set, the pipeline normalizes the reviewed set before captioning and
    # the dataset ships with a kohya config for that preset.
    preset: str = ""
    # run the pipeline's automatic upscale step (SeedVR2 via ComfyUI) between
    # captioning and assembling. Needs a preset (that is what the step targets)
    # and a reachable ComfyUI; when either is missing the flow logs why it
    # skipped and carries on — a reviewed set must not die on an external GPU.
    upscale: bool = False


ACTIVE_STATUSES = {"queued", "running", "review"}

# overall progress range each stage maps into, per job kind
STAGE_RANGES = {
    "pipeline": {"fetch": (0.0, 0.3), "caption": (0.3, 0.9), "build": (0.9, 1.0)},
    "topup": {"fetch": (0.0, 0.6), "caption": (0.6, 0.95), "build": (0.95, 1.0)},
    "recover": {"fetch": (0.0, 0.3), "caption": (0.3, 0.9), "build": (0.9, 1.0)},
    "caption": {"caption": (0.0, 1.0)},
    "i2i_caption": {"caption": (0.0, 1.0)},
}

# jobs that also run the pipeline's upscale step squeeze the caption/build
# ranges to make room for it (caption → upscale → build keeps the bar monotone)
STAGE_RANGES_UPSCALE = {
    "pipeline": {"fetch": (0.0, 0.3), "caption": (0.3, 0.7),
                 "upscale": (0.7, 0.9), "build": (0.9, 1.0)},
    "topup": {"fetch": (0.0, 0.6), "caption": (0.6, 0.8),
              "upscale": (0.8, 0.95), "build": (0.95, 1.0)},
    "recover": {"fetch": (0.0, 0.3), "caption": (0.3, 0.7),
                "upscale": (0.7, 0.9), "build": (0.9, 1.0)},
}


def _raw_image_names(raw_dir: Path) -> set[str]:
    if not raw_dir.is_dir():
        return set()
    return {p.name for p in raw_dir.iterdir()
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS}


def _media_names(raw_dir: Path) -> set[str]:
    """Image + video files: everything the review gate can present."""
    if not raw_dir.is_dir():
        return set()
    return {p.name for p in raw_dir.iterdir()
            if p.is_file() and p.suffix.lower() in fetch.MEDIA_EXTS}


def _meta_rows(raw_dir: Path) -> list[dict]:
    path = raw_dir / "meta.jsonl"
    rows = []
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def _park_unextracted_videos(raw_dir: Path, job: Job):
    """Videos left un-extracted cannot be captioned/built — park them."""
    vids = sorted(p.name for p in raw_dir.iterdir()
                  if p.is_file() and p.suffix.lower() in fetch.VIDEO_EXTS)
    if not vids:
        return
    reject_dir = raw_dir / "_rejected"
    reject_dir.mkdir(exist_ok=True)
    parked: list[str] = []
    for fname in vids:
        try:
            _park_media(raw_dir, fname)
            parked.append(fname)
        except FileExistsError:
            continue
    if parked:
        _invalidate_raw_derivatives(raw_dir, parked)
    job.emit({"type": "log",
              "message": f"{len(parked)} 个视频未截帧，已移入 _rejected/"})


def _source_breakdown(raw_dir: Path, files) -> str:
    """"danbooru 3 · bing 12" style yield summary for a set of raw files."""
    rows = {row["file"]: row for row in _meta_rows(raw_dir) if "file" in row}
    counts: dict[str, int] = {}
    for fname in files:
        src = rows.get(fname, {}).get("source") or "未知"
        counts[src] = counts.get(src, 0) + 1
    return " · ".join(f"{k} {v}" for k, v in sorted(counts.items())) if counts else "无"


class Job:
    """One resumable unit of work over a named dataset.

    kind="pipeline": full fetch -> review -> caption -> build flow.
    kind="topup":    re-run the fetch stage on an existing dataset — fetch new
                     images, review them, caption only the newcomers and append
                     them to the assembled dataset (manual edits survive).
    kind="caption":  re-run the caption stage on an existing dataset.

    Every kind that fetches pauses at the human review gate; the review's
    refetch action moves rejected images aside and re-runs the fetch stage for
    replacements, looping back into review. The dataset stays visible in the
    gallery in whatever stage it currently is.
    """

    def __init__(self, job_id: str, cfg: JobConfig | None, kind: str = "pipeline",
                 params: dict | None = None):
        self.id = job_id
        self.cfg = cfg
        self.kind = kind
        self.params = params or {}
        self.status = "queued"  # queued|running|review|done|error|canceled
        self.stage = "fetch"  # fetch|caption|build (review pauses within fetch)
        self.progress = 0.0
        self.error = ""
        self.created = time.time()
        self.events: list[dict] = []  # progress events + log lines, in order
        self._lock = threading.Lock()
        self.review_event = threading.Event()
        self.review_decisions: dict | None = None
        self.canceled = False
        # Set when its raw collection is discarded: a wake-up racing with the
        # rmtree must not write job.json back into a resurrected raw directory.
        self.discarded = False
        self.round = 0
        # files offered to the review gate; None = everything in the raw dir
        self.review_files: list[str] | None = None
        # media the user threw out one by one (✕ button): already parked in
        # _rejected/, but still counted so a refetch replaces their number
        self.deleted: list[str] = []
        self.baseline: set[str] = set()  # raw files that predate this job
        self.baseline_taken = False
        # dormant = restored from disk after a restart: the thread is not
        # running and the job waits (review gate) until the user opens it
        self.dormant = False
        # parked = the user chose "暂存，稍后处理" at the review gate: same
        # wait as dormant, but on purpose. The fetched files, the round and the
        # deleted/cropped state all stay; the review page resumes it in place
        # and the collect form is free for the next collection meanwhile.
        self.parked = False
        # crop_done = the round went through the 「裁剪」页 and the user marked
        # it finished. 确认开始打标 is gated on it (frontend *and* server: the
        # approve endpoint refuses without it), so a batch cannot reach
        # captioning with the crop step skipped. A fresh batch (refetch / topup)
        # clears it again — new pixels need a new look.
        self.crop_done = False
        self.target = int(self.params.get("count") or (cfg.limit if cfg else 0))

    @property
    def name(self) -> str:
        return self.cfg.name if self.cfg else str(self.params.get("name", ""))

    def save(self):
        """Persist lifecycle state so a restart can resume the job."""
        if self.discarded:
            return
        try:
            d = DATA_DIR / "raw" / self.name
            d.mkdir(parents=True, exist_ok=True)
            (d / "job.json").write_text(json.dumps({
                "name": self.name,
                "kind": self.kind,
                "params": self.params,
                "cfg": self.cfg.model_dump() if self.cfg else None,
                "series": str((self.cfg.series if self.cfg else "")
                              or self.params.get("series") or ""),
                "target": self.target,
                "created": self.created,
                "status": self.status,
                "stage": self.stage,
                "round": self.round,
                "baseline": sorted(self.baseline),
                "baseline_taken": self.baseline_taken,
                "review_files": self.review_files,
                "deleted": self.deleted,
                "parked": self.parked,
                "crop_done": self.crop_done,
            }, ensure_ascii=False, indent=1))
        except OSError:
            pass

    def emit(self, event: dict):
        event = {"ts": time.time(), **event}
        with self._lock:
            self.events.append(event)

    def snapshot(self, since: int = 0) -> dict:
        with self._lock:
            return {
                "id": self.id,
                "status": self.status,
                "stage": self.stage,
                "progress": self.progress,
                "kind": self.kind,
                "error": self.error,
                "crop_done": self.crop_done,
                "cfg": self.cfg.model_dump() if self.cfg else None,
                "events": self.events[since:],
                "next": len(self.events),
            }


class JobManager:
    def __init__(self):
        self.jobs: dict[str, Job] = {}
        # Kept for test isolation / older callers; the real service lives in
        # the shared caption_service below.
        self.server = None
        self._lock = threading.Lock()

    @property
    def server_refcount(self) -> int:
        return caption_service._refcount

    @server_refcount.setter
    def server_refcount(self, value: int) -> None:
        caption_service._refcount = max(0, int(value))

    def create(self, cfg: JobConfig | None, kind: str = "pipeline",
               params: dict | None = None) -> Job:
        job = Job(uuid.uuid4().hex[:12], cfg, kind=kind, params=params)
        self.jobs[job.id] = job
        job.save()
        self._start(job)
        return job

    def _start(self, job: Job, skip_fetch: bool = False):
        t = threading.Thread(target=self._run, args=(job, skip_fetch), daemon=True)
        t.start()

    def load_orphans(self):
        """Recreate jobs that were interrupted by a restart as dormant jobs.

        Only non-terminal states come back, parked at the review gate with
        their recorded config; opening the review page resumes them.
        """
        raw_root = DATA_DIR / "raw"
        if not raw_root.is_dir():
            return
        for d in raw_root.iterdir():
            if not d.is_dir():
                continue
            jp = d / "job.json"
            if not jp.exists():
                continue
            try:
                data = json.loads(jp.read_text())
            except ValueError:
                continue
            if data.get("status") not in ACTIVE_STATUSES:
                continue
            if data.get("kind") == "i2i_caption":
                continue  # i2i caption runs are not resumable pipeline jobs
            if data.get("kind", "pipeline") not in {"pipeline", "recover"}:
                # Stage jobs (caption / upscale / build) have no review gate: the
                # restart only interrupted them. Reviving one as a parked review
                # job would block this collection behind a fake 人工审核 forever.
                data["status"] = "interrupted"
                try:
                    jp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
                except OSError:
                    pass
                continue
            name = data.get("name") or d.name
            if any(_job_name(j) == name for j in self.jobs.values()):
                continue
            cfg = None
            if data.get("cfg"):
                try:
                    cfg = JobConfig.model_validate(data["cfg"])
                except ValidationError:
                    pass
            job = Job(uuid.uuid4().hex[:12], cfg, kind=data.get("kind", "pipeline"),
                      params=data.get("params") or {})
            job.target = int(data.get("target") or job.target)
            job.created = data.get("created", job.created)
            job.round = int(data.get("round") or 0)
            job.baseline = set(data.get("baseline") or [])
            job.baseline_taken = bool(data.get("baseline_taken"))
            job.review_files = data.get("review_files")
            job.deleted = list(data.get("deleted") or [])
            job.status = "review"
            job.stage = "fetch"
            job.dormant = True
            job.parked = bool(data.get("parked"))
            job.crop_done = bool(data.get("crop_done"))
            self.jobs[job.id] = job

    # ---- llama-server lifecycle (shared across jobs and gallery recaption) ----
    def ensure_server(self, emit=None) -> str:
        try:
            # ``DEFAULT_SERVER_URL`` is patched by tests and can also point at
            # a deliberately shared local service; use it as an explicit
            # endpoint when it differs from the stock port.
            explicit = "" if DEFAULT_SERVER_URL == "http://127.0.0.1:8765/v1" else DEFAULT_SERVER_URL
            target = caption_service.acquire(explicit)
        except CaptionServiceError as exc:
            raise RuntimeError(str(exc)) from exc
        if emit:
            emit({"type": "server", "message": f"打标服务 {target['url']}"})
        return str(target["url"])

    def release_server(self):
        caption_service.release()

    def caption_options(self) -> dict:
        config = load_caption_config(DATA_DIR)
        if config["backend"] == "openai":
            endpoint = resolve_caption_openai(DATA_DIR, config)
            return {"model": str(endpoint.get("model") or ""),
                    "api_key": str(endpoint.get("api_key") or ""),
                    "wire_api": str(endpoint.get("wire_api") or "chat-completions"),
                    "request_headers": dict(endpoint.get("request_headers") or {}),
                    "reasoning_effort": str(endpoint.get("reasoning_effort") or "")}
        return {}

    # ---- the stages ----
    @staticmethod
    def _wants_upscale(job: Job) -> bool:
        """Did this job opt into the pipeline's automatic upscale step?"""
        if job.cfg is not None:
            return bool(job.cfg.upscale)
        return bool(job.params.get("upscale"))

    def _ranges(self, job: Job) -> dict:
        """Progress slices for this job (with the upscale slice when opted in)."""
        if self._wants_upscale(job) and job.kind in STAGE_RANGES_UPSCALE:
            return STAGE_RANGES_UPSCALE[job.kind]
        return STAGE_RANGES.get(job.kind, {})

    def _comfy_base_url(self) -> str:
        """Where the pipeline's automatic upscale step looks for ComfyUI.

        The address is a control setting (data/ui_settings.json), shared with
        the 「放大」页; env COMFYUI_BASE_URL / the built-in default fallback.
        """
        return _load_comfyui_config()["url"] or DEFAULT_COMFYUI_URL

    def _comfy_workflow(self) -> str:
        """Optional custom API-format workflow for the automatic upscale step.

        Same control setting the 「放大」页 writes (data/ui_settings.json,
        ``upscaleWorkflow``); empty means the built-in SeedVR2 graph.
        """
        return _load_comfyui_config()["workflow"]

    def _upscale_options(self) -> UpscaleOptions:
        config = _load_comfyui_config()
        return UpscaleOptions(
            color_correction=config["color_correction"],
            max_short_edge=config["max_short_edge"],
            max_resolution=config["max_resolution"],
        )

    def _progress_fn(self, job: Job, raw_dir: Path):
        """Map per-stage events into the job's overall 0..1 progress."""
        def progress(ev: dict):
            with job._lock:
                ev_type = ev.get("type", "")
                if ev_type.startswith("caption"):
                    stage = "caption"
                    if ev_type == "caption_start":
                        frac = 0.0
                    elif ev_type == "caption_begin":
                        frac = min(1.0, max(0.0, (int(ev.get("index", 1)) - 1)
                                             / max(1, int(ev.get("total", 1)))))
                    elif ev_type == "caption_image":
                        frac = min(1.0, ev["done"] / max(1, ev["total"]))
                    else:
                        frac = 1.0
                elif ev_type.startswith("upscale"):
                    stage = "upscale"
                    if ev_type == "upscale_start":
                        frac = 0.0
                    elif ev_type == "upscale_image":
                        frac = min(1.0, ev["done"] / max(1, ev["total"]))
                    else:
                        frac = 1.0
                elif ev_type.startswith("build"):
                    stage = "build"
                    frac = 0.5 if ev_type == "build_start" else 1.0
                else:  # fetch events: progress = new files on disk / target
                    stage = "fetch"
                    kept = len(_media_names(raw_dir) - job.baseline)
                    frac = min(1.0, kept / max(1, job.target))
                lo, hi = self._ranges(job).get(stage) or (0.0, 1.0)
                job.stage = stage
                job.progress = round(lo + (hi - lo) * frac, 3)
                ev["stage"] = stage
                ev["progress"] = job.progress
            job.emit(ev)
        return progress

    def _run(self, job: Job, skip_fetch: bool = False):
        try:
            if job.kind == "caption":
                self._run_caption_stage(job)
                return
            if job.kind == "i2i_caption":
                self._run_i2i_caption(job)
                return
            if job.kind == "upscale":
                self._run_upscale_stage(job)
                return
            # recover jobs continue from already-fetched images: straight to
            # the review gate (they have no recorded source config to fetch with)
            if not self._run_fetch_review(job, skip_fetch=skip_fetch or job.kind == "recover"):
                return  # canceled at the review gate
            if job.kind == "topup":
                self._finish_topup(job)
            elif job.kind == "recover":
                # Manual pipeline: review is the only automatic part. The user
                # must start upscale / crop / caption from their own buttons.
                job.stage = "review"
                job.status = "done"
                job.progress = 1.0
                job.emit({"type": "done", "dataset": job.name,
                          "message": "审核完成。请按流水线手动开始放大、裁剪和打标"})
                job.save()
            else:
                self._caption_and_build(job)
        except Exception as exc:  # noqa: BLE001 - job failures surface in the UI
            job.status = "error"
            job.error = str(exc)
            job.emit({"type": "error", "message": str(exc)})
            job.save()

    def _run_fetch_review(self, job: Job, skip_fetch: bool = False) -> bool:
        """The fetch stage, ending at the human review gate.

        Review can loop: the refetch action moves rejected images into
        _rejected/ and re-runs the fetch stage for replacements (also covering
        any shortfall), then presents the new batch for review again.
        Returns False if the job was canceled at the gate. `skip_fetch` is
        used when resuming an interrupted job: go straight to the gate with
        whatever has already been fetched.
        """
        cfg = job.cfg
        raw_dir = DATA_DIR / "raw" / job.name
        if not job.baseline_taken:
            job.baseline = _raw_image_names(raw_dir)
            job.baseline_taken = True
            job.save()
        tags_map = None
        if cfg:
            tags_map = {
                s.name: [t for t in s.tags.replace(",", " ").split() if t]
                for s in cfg.sources
            }
        job.status = "running" if not skip_fetch else "review"
        if skip_fetch:
            all_raw = _raw_image_names(raw_dir)
            # recover: every image in the dir IS the collection (baseline was
            # just taken); resumed jobs show what's new since their baseline
            kept = len(all_raw) if job.kind == "recover" else len(all_raw - job.baseline)
            job.emit({"type": "log",
                      "message": f"任务恢复：使用已抓取的 {kept} 张图片，等待人工审核"})
        else:
            if job.kind == "topup":
                opening = "补抓任务: " + " + ".join(f"{s.name}({s.tags})" for s in cfg.sources) \
                    + f" / 目标新增 {job.target} 张"
            else:
                opening = "任务开始: " + " + ".join(f"{s.name}({s.tags})" for s in cfg.sources) \
                    + f" / 目标 {cfg.limit} 张"
            job.emit({"type": "log", "message": opening})

        fetch_plan = 0 if skip_fetch else job.target
        while True:
            if fetch_plan:
                # seed dedupe state with everything already kept so later
                # rounds don't re-download near-duplicates of surviving images
                deduper = Deduper()
                for row in _meta_rows(raw_dir):
                    deduper.register(row.get("md5", ""), row.get("dhash", ""))
                fetch.fetch_multi([s.name for s in cfg.sources],
                                  tags_map[cfg.sources[0].name], fetch_plan, raw_dir,
                                  ratings=cfg.ratings, min_size=cfg.min_size,
                                  tags_map=tags_map, deduper=deduper,
                                  progress=self._progress_fn(job, raw_dir))
                # a fresh batch means fresh pixels: the crop step must be done
                # again for this round (a resume with skip_fetch keeps the flag)
                job.crop_done = False
                reset_crop_done(raw_dir)

            new_files = sorted(_media_names(raw_dir) - job.baseline)
            job.review_files = new_files if job.kind == "topup" else None
            shown = len(new_files) if job.kind == "topup" else len(_media_names(raw_dir))
            shown_files = new_files if job.kind == "topup" else _media_names(raw_dir)
            job.stage = "fetch"
            job.progress = self._ranges(job).get("fetch", (0.0, 0.3))[1]
            job.status = "review"
            prefix = "任务已恢复，" if skip_fetch and job.round == 0 else ""
            job.emit({"type": "review_needed", "count": shown, "round": job.round,
                      "upscale": self._wants_upscale(job),
                      "message": f"{prefix}抓取完成，{shown} 张图片待人工审核"
                                 f"（{_source_breakdown(raw_dir, shown_files)}）"
                                 + (f"（第 {job.round + 1} 轮）" if job.round else "")})
            job.save()

            job.review_event.wait()
            job.review_event.clear()
            if job.canceled:
                if job.status != "canceled":  # cancel_job() normally got there first
                    job.status = "canceled"
                    job.emit({"type": "canceled", "message": "任务已在审核阶段取消"})
                    job.save()
                return False
            if job.parked:
                # the user shelved this round to start another collection: keep
                # the batch, the round and the review state exactly as they are
                # and let the thread end — opening the review page later starts
                # a fresh one through the same skip_fetch path a restart uses.
                # Emitted as a log line, not as an event type: the socket
                # replays history on reconnect, and a replayed "parked" must not
                # detach the UI from a job the review page just resumed.
                job.status = "review"
                job.dormant = True
                job.save()
                job.emit({"type": "log",
                          "message": f"已暂存：{shown} 张图片与审核进度都保留，"
                                     "可在「数据集画廊」点「继续审核」回来"})
                return False

            decisions = job.review_decisions or {}
            # media the user deleted one by one (✕) is already parked; it still
            # counts as excluded so a refetch replaces exactly that many
            moved_names: list[str] = list(job.deleted)
            job.deleted = []
            if decisions.get("rejected"):
                reject_dir = raw_dir / "_rejected"
                reject_dir.mkdir(exist_ok=True)
                for fname in decisions["rejected"]:
                    src = raw_dir / fname
                    if src.exists():
                        try:
                            _park_media(raw_dir, fname)
                            moved_names.append(fname)
                        except FileExistsError:
                            job.emit({"type": "log",
                                      "message": f"{fname} 已在 _rejected/，未覆盖"})
                if moved_names:
                    _invalidate_raw_derivatives(raw_dir, moved_names)
                job.emit({"type": "log",
                          "message": f"已排除 {len(moved_names)} 张（移入 _rejected/）"})
            last_rejected = len(moved_names)

            if decisions.get("action") != "refetch":
                # videos never enter the dataset directly: whatever the user
                # did not extract frames from is parked with the rejections
                _park_unextracted_videos(raw_dir, job)
                job.save()
                break
            kept = len(_media_names(raw_dir) - job.baseline)
            # honor the refetch request: always replace the excluded images,
            # plus top up to the target on top — never silently treat it as
            # an approve (e.g. when the raw dir already holds >= target images)
            if not cfg:
                job.emit({"type": "log",
                          "message": "该任务未记录采集配置，无法补抓；可直接确认进入打标"})
                job.save()
                continue
            fetch_plan = max(job.target - kept, len(moved_names))
            if fetch_plan:
                job.round += 1
                job.status = "running"
                job.emit({"type": "log", "message":
                          f"重新执行抓取阶段：将抓取 {fetch_plan} 张"
                          f"（替换 {len(moved_names)} 张排除图，"
                          f"补齐 {max(job.target - kept, 0)} 张缺口）"})
                job.save()
                continue
            job.emit({"type": "review_needed", "count": shown, "round": job.round,
                      "message": "已达到目标数量且没有排除项，无需补抓，"
                                 "可直接确认进入打标或继续排除"})
            job.save()
            continue

        job.status = "running"
        if job.kind == "topup":
            kept = len(_raw_image_names(raw_dir) - job.baseline)
            job.emit({"type": "review_done", "approved": kept, "rejected": last_rejected,
                      "message": f"审核完成：本轮新增 {kept} 张"})
        else:
            n_images = len(_raw_image_names(raw_dir))
            if n_images == 0:
                raise RuntimeError("所有图片都被排除，没有可打标的内容")
            job.emit({"type": "review_done", "approved": n_images, "rejected": last_rejected,
                      "message": f"审核完成：通过 {n_images} 张，排除 {last_rejected} 张"})
        return True

    def _normalize_before_caption(self, job: Job, raw_dir: Path, preset,
                                  files: list[str] | None = None):
        """Geometry pass on the reviewed set; captions then see final pixels."""
        job.emit({"type": "log", "message":
                  f"几何整理：按预设 {preset.label} 去边框/限制长边"
                  f"（≤{preset.bucket_max}px，只缩不放）"})
        summary = normalize_dir(raw_dir, preset, files=files)
        job.emit({"type": "log", "message":
                  f"几何整理完成：归一化 {summary['normalized']} 张 · "
                  f"无需处理 {summary['unchanged']} 张 · 失败 {summary['failed']} 张"})

    def _upscale_before_build(self, job: Job, raw_dir: Path, preset,
                              files: list[str] | None = None):
        """The pipeline's automatic upscale step (between caption and build).

        Best-effort by design: a missing preset, an unreachable or half-broken
        ComfyUI must not throw away a reviewed set, so the step logs why it
        skipped and the flow carries on to assembling — 「放大」页 can redo it
        later and 重建 picks the results up.
        """
        if preset is None:
            job.emit({"type": "log", "message":
                      "等比放大跳过：未选训练底座（不知道目标分辨率）；"
                      "可在「放大」页选训练底座重跑后「重建」数据集"})
            return
        plan = plan_upscale(raw_dir, preset, files=files)
        if not plan["needed"]:
            job.emit({"type": "log", "message":
                      f"等比放大：{plan['total']} 张都达到训练分辨率"
                      f"（短边 ≥ {preset.resolution}px），跳过"})
            return
        base_url = self._comfy_base_url()
        client = _comfy_client(base_url)
        ok, why = client.reachable()
        if not ok:
            job.emit({"type": "log", "message":
                      f"等比放大跳过：{plan['needed']}/{plan['total']} 张低于训练分辨率，"
                      f"但 ComfyUI 不可达（{why}）；可在「放大」页重跑后「重建」数据集"})
            return
        workflow_path = self._comfy_workflow()
        try:
            template = WorkflowTemplate.load(workflow_path) if workflow_path else None
        except ValueError as exc:
            job.emit({"type": "log", "message": f"等比放大跳过：自定义工作流不可用——{exc}"})
            return
        job.emit({"type": "log", "message":
                  f"等比放大：{plan['needed']}/{plan['total']} 张低于训练分辨率，"
                  f"目标短边 {preset.upscale_short_edge}px（ComfyUI {base_url}）"
                  + (f"，自定义工作流 {template.describe()}" if template else "")})
        try:
            summary = upscale_dir(raw_dir, preset, client=client, files=files,
                                  options=self._upscale_options(), workflow=template,
                                  progress=self._progress_fn(job, raw_dir))
        except ComfyUIError as exc:
            job.emit({"type": "log", "message":
                      f"等比放大中断：{exc}（已完成的放大图会保留）；"
                      f"可在「放大」页重跑后「重建」数据集"})
            return
        job.emit({"type": "log", "message":
                  f"等比放大完成：新生成 {summary['upscaled']} 张 · 复用 {summary['skipped']} 张 · "
                  f"失败 {summary['failed']} 张 -> data/raw/{job.name}/_hr_src/"})

    @staticmethod
    def _missing_captions(folder: Path) -> list[str]:
        try:
            captions = json.loads((folder / "captions.json").read_text())
        except (OSError, ValueError):
            captions = {}
        if not isinstance(captions, dict):
            captions = {}
        return [p.name for p in sorted(folder.iterdir())
                if p.is_file() and p.suffix.lower() in IMAGE_EXTS
                and not str((captions.get(p.name) or {}).get("caption") or "").strip()]

    @staticmethod
    def _drop_blank_captions(folder: Path) -> None:
        """Forget blank rows so a retry pass rewrites them.

        A degraded server can answer 200 with an empty completion: the name is
        in captions.json but build marks the item uncaptioned. Left alone,
        every retry would skip it forever.
        """
        path = folder / "captions.json"
        try:
            captions = json.loads(path.read_text())
        except (OSError, ValueError):
            return
        if not isinstance(captions, dict):
            return
        blank = [name for name, row in captions.items()
                 if not str((row or {}).get("caption") or "").strip()]
        if not blank:
            return
        for name in blank:
            captions.pop(name, None)
        path.write_text(json.dumps(captions, ensure_ascii=False, indent=1))

    def _caption_with_fresh_retry(self, job: Job, folder: Path, url: str, *,
                                  mode: str, scheme: str, progress,
                                  overwrite: bool = False) -> str:
        """Retry the tail of a caption batch on a fresh model process.

        The local 8B server occasionally degrades after a long batch and fails
        the last request. caption_dir already retries the request three times;
        a fresh server is the reliable next step, and it avoids leaving the
        final image blank in the assembled dataset.
        """
        options = {"mode": mode, "overwrite": overwrite, "progress": progress,
                   **self.caption_options()}
        if scheme:
            options["scheme"] = scheme
        caption_dir(folder, url, **options)
        missing = self._missing_captions(folder)
        if not missing:
            return url
        job.emit({"type": "log", "message":
                  f"打标结束仍有 {len(missing)} 张失败：{', '.join(missing[:3])}"
                  f"{' 等' if len(missing) > 3 else ''}；重启本地打标服务后重试"})
        if self.server_refcount > 1:
            # another job is mid-batch on this process: restarting would break
            # it, so retry in place instead
            job.emit({"type": "log", "message":
                      "（另有任务在用打标服务，先在原进程上重试）"})
        else:
            self.release_server()
            url = self.ensure_server(job.emit)
        self._drop_blank_captions(folder)
        caption_dir(folder, url, mode=mode, overwrite=False, progress=progress,
                    **self.caption_options(),
                    **({"scheme": scheme} if scheme else {}))
        still = self._missing_captions(folder)
        if still:
            job.emit({"type": "log", "message":
                      f"⚠ 仍有 {len(still)} 张打标失败：{', '.join(still[:3])}"
                      f"{' 等' if len(still) > 3 else ''}；可稍后点「补打」继续"})
        return url

    def _caption_and_build(self, job: Job):
        cfg = job.cfg
        raw_dir = DATA_DIR / "raw" / cfg.name
        out_dir = DATA_DIR / "dataset" / cfg.name
        preset = resolve_preset(cfg.preset) if cfg.preset else None
        derivatives_ready = bool(job.params.get("derivatives_ready"))
        if not derivatives_ready:
            if preset:
                self._normalize_before_caption(job, raw_dir, preset)
            if self._wants_upscale(job):
                self._upscale_before_build(job, raw_dir, preset)
            job.params["derivatives_ready"] = True
            job.save()
        if not job.crop_done:
            job.stage = "crop"
            job.status = "review"
            job.parked = False
            job.emit({"type": "review", "dataset": cfg.name,
                      "message": "SeedVR2 放大完成；请先完成裁剪，再继续打标"})
            job.save()
            return
        url = self.ensure_server(job.emit)
        try:
            url = self._caption_with_fresh_retry(
                job, raw_dir, url, mode=cfg.mode, scheme=cfg.scheme or "",
                progress=self._progress_fn(job, raw_dir))
        finally:
            self.release_server()
        series = _dataset_series(cfg.name) or _clean_series(cfg.series)
        if series:
            cfg.series = series
        build_dataset(raw_dir, out_dir, trigger=cfg.trigger, scheme=cfg.scheme,
                      progress=self._progress_fn(job, raw_dir))
        info_path = out_dir / "dataset_info.json"
        info = json.loads(info_path.read_text())
        info["cfg"] = cfg.model_dump()  # recorded so the fetch stage can be re-run later
        if series:
            info["series"] = series
        info["variants"] = variant_counts(raw_dir)
        info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2))
        if preset:
            report = write_pack(out_dir, preset, raw_dir=raw_dir, trigger=cfg.trigger,
                                scheme=cfg.scheme)
            job.emit({"type": "log", "message":
                      f"训练包已生成：train_network.toml + preflight（{report['status']}，"
                      f"{len(report['warnings'])} 条提示）"})
        n = len(_raw_image_names(raw_dir))
        job.emit({"type": "done", "dataset": cfg.name,
                  "message": f"数据集就绪: data/dataset/{cfg.name}（{n} 张）"})
        job.status = "done"
        job.save()

    def resume_crop(self, job: Job) -> None:
        """Resume a pipeline paused at the crop gate after human confirmation."""
        if job.status != "review" or job.stage != "crop":
            return
        job.status = "running"
        job.stage = "caption"
        job.parked = False
        job.save()
        if job.kind == "recover":
            job.params["derivatives_ready"] = True
            target = self._finish_recover
        elif job.kind == "topup":
            target = self._finish_topup
        else:
            target = self._caption_and_build
        thread = threading.Thread(target=target, args=(job,),
                                  name=f"lds-resume-crop-{job.id}", daemon=True)
        thread.start()

    def _finish_recover(self, job: Job):
        """Resume an unregistered/aborted fetch: caption what's there and build."""
        name = job.name
        raw_dir = DATA_DIR / "raw" / name
        out_dir = DATA_DIR / "dataset" / name
        mode = job.params.get("mode") or "long"
        # the review gate can set a preset on a recover job (there is no fetch
        # config to carry one)
        preset_id = str(job.params.get("preset") or _raw_preset(name) or "")
        preset = resolve_preset(preset_id) if preset_id else None
        scheme = scheme_mod.normalize(
            str(job.params.get("scheme") or _dataset_scheme(name) or ""))
        if not job.params.get("derivatives_ready"):
            if preset:
                self._normalize_before_caption(job, raw_dir, preset)
            self._upscale_before_build(job, raw_dir, preset)
            job.params["derivatives_ready"] = True
            job.save()
        if not job.crop_done:
            job.stage = "crop"
            job.status = "review"
            job.parked = False
            job.emit({"type": "review", "dataset": name,
                      "message": "审核完成：放大已处理；请先在「裁剪」页完成裁剪，再继续打标"})
            job.save()
            return
        url = self.ensure_server(job.emit)
        try:
            url = self._caption_with_fresh_retry(
                job, raw_dir, url, mode=mode, scheme=scheme,
                progress=self._progress_fn(job, raw_dir))
        finally:
            self.release_server()
        series = _dataset_series(name) or _clean_series((job.params or {}).get("series"))
        build_dataset(raw_dir, out_dir, trigger=job.params.get("trigger", ""),
                      scheme=scheme,
                      progress=self._progress_fn(job, raw_dir))
        info_path = out_dir / "dataset_info.json"
        info = json.loads(info_path.read_text()) if info_path.exists() else {}
        if series:
            info["series"] = series
        if preset:
            # no fetch config exists here: record the preset at the top level
            # (same convention as the upscale stage — never fake a partial cfg)
            info["preset"] = preset.id
            if scheme:
                info["scheme"] = scheme
        if series or preset:
            info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2))
        if preset:
            report = write_pack(out_dir, preset, raw_dir=raw_dir,
                                trigger=job.params.get("trigger", ""), scheme=scheme)
            job.emit({"type": "log", "message":
                      f"训练包已生成：train_network.toml + preflight（{report['status']}，"
                      f"{len(report['warnings'])} 条提示）"})
        n = len(_raw_image_names(raw_dir))
        job.emit({"type": "done", "dataset": name,
                  "message": f"数据集就绪: data/dataset/{name}（{n} 张）"})
        job.status = "done"
        job.save()

    def _finish_topup(self, job: Job):
        cfg = job.cfg
        raw_dir = DATA_DIR / "raw" / cfg.name
        out_dir = DATA_DIR / "dataset" / cfg.name
        series = _dataset_series(cfg.name) or _clean_series(cfg.series)
        if series:
            cfg.series = series
        new_files = sorted(_raw_image_names(raw_dir) - job.baseline)
        if not new_files:
            job.status = "done"
            job.emit({"type": "done", "dataset": cfg.name,
                      "message": "本轮没有新增图片，数据集保持不变"})
            job.save()
            return
        # only the newcomers get the geometry pass: their captions must match
        # the final pixels (the review gate may have just picked a preset; the
        # full set is one 「几何整理」 away on the dataset page)
        preset = resolve_preset(cfg.preset) if cfg.preset else None
        derivatives_ready = bool(job.params.get("derivatives_ready"))
        if not derivatives_ready:
            if preset:
                self._normalize_before_caption(job, raw_dir, preset, files=new_files)
            if self._wants_upscale(job):
                self._upscale_before_build(job, raw_dir, preset, files=new_files)
            job.params["derivatives_ready"] = True
            job.save()
        if not job.crop_done:
            job.stage = "crop"
            job.status = "review"
            job.parked = False
            job.emit({"type": "review", "dataset": cfg.name,
                      "message": "SeedVR2 放大完成；请先完成新批次的裁剪，再继续打标"})
            job.save()
            return
        url = self.ensure_server(job.emit)
        try:
            url = self._caption_with_fresh_retry(
                job, raw_dir, url, mode=cfg.mode, scheme=cfg.scheme or "",
                progress=self._progress_fn(job, raw_dir))
        finally:
            self.release_server()
        if out_dir.is_dir():
            # append only the newcomers: manual edits in items.json survive
            with _DATASET_WRITE_LOCK:
                info = json.loads((out_dir / "dataset_info.json").read_text()) \
                    if (out_dir / "dataset_info.json").exists() else {}
                progress = self._progress_fn(job, raw_dir)
                progress({"type": "build_start", "out": str(out_dir)})
                append_to_dataset(raw_dir, out_dir, new_files,
                                  trigger=info.get("trigger", "") or cfg.trigger,
                                  scheme=cfg.scheme)
                progress({"type": "build_done", "images": len(new_files),
                          "out": str(out_dir)})
                if info.get("cfg") is not None:
                    # the review gate can change the preset: keep the recorded
                    # fetch config in sync for the normalize/pack stages
                    info = json.loads((out_dir / "dataset_info.json").read_text())
                    info["cfg"]["preset"] = cfg.preset
                    (out_dir / "dataset_info.json").write_text(
                        json.dumps(info, ensure_ascii=False, indent=2))
                _apply_series_to_dataset_info(out_dir, series)
            message = f"补抓完成：新增 {len(new_files)} 张已并入数据集 data/dataset/{cfg.name}"
        else:
            build_dataset(raw_dir, out_dir, trigger=cfg.trigger, scheme=cfg.scheme,
                          progress=self._progress_fn(job, raw_dir))
            info_path = out_dir / "dataset_info.json"
            info = json.loads(info_path.read_text())
            info["cfg"] = cfg.model_dump()
            if series:
                info["series"] = series
            info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2))
            message = f"补抓完成：数据集已重建: data/dataset/{cfg.name}"
        job.status = "done"
        job.emit({"type": "done", "dataset": cfg.name, "message": message})
        job.save()

    def _run_caption_stage(self, job: Job):
        name = job.params["name"]
        d = DATA_DIR / "dataset" / name
        raw_only = not d.is_dir()
        if raw_only:
            raw_dir = DATA_DIR / "raw" / name
            if not raw_dir.is_dir():
                raise RuntimeError("数据集不存在")
            mode = job.params.get("mode") or "long"
            force = bool(job.params.get("force"))
            scheme = scheme_mod.normalize(
                str(job.params.get("scheme") or _dataset_scheme(name) or ""))
            trigger = str(job.params.get("trigger") or "")
            if not trigger:
                try:
                    raw_job = json.loads((raw_dir / "job.json").read_text())
                    trigger = str((raw_job.get("params") or {}).get("trigger")
                                  or (raw_job.get("cfg") or {}).get("trigger") or "")
                except (OSError, ValueError):
                    pass
            job.status = "running"
            job.emit({"type": "log", "message": f"开始打标并组装: {name}"
                                                f"（模式 {mode}，{'覆盖全部' if force else '仅补未打标'}）"})
            progress = self._progress_fn(job, raw_dir)
            url = self.ensure_server(job.emit)
            try:
                url = self._caption_with_fresh_retry(
                    job, raw_dir, url, mode=mode, scheme=scheme,
                    progress=progress, overwrite=force)
            finally:
                self.release_server()
            series = _dataset_series(name) or _clean_series((job.params or {}).get("series"))
            build_dataset(raw_dir, d, trigger=trigger, scheme=scheme, progress=progress)
            info_path = d / "dataset_info.json"
            info = json.loads(info_path.read_text()) if info_path.exists() else {}
            if series:
                info["series"] = series
            preset_id = job.params.get("preset") or _raw_preset(name)
            if preset_id:
                info["preset"] = preset_id
            if scheme:
                info["scheme"] = scheme
            info["caption_mode"] = mode
            info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2))
            items = _load_items(d)
            used = sum(1 for i in items if i.get("captioned"))
            job.status = "done"
            job.emit({"type": "done", "dataset": name,
                      "message": f"打标并组装完成: {used}/{len(items)} 张"})
            job.save()
            return
        info_path = d / "dataset_info.json"
        info = json.loads(info_path.read_text()) if info_path.exists() else {}
        mode = job.params.get("mode") or (info.get("cfg") or {}).get("mode") or "long"
        scheme = scheme_mod.normalize(
            str(job.params.get("scheme") or info.get("scheme")
                or (info.get("cfg") or {}).get("scheme") or ""))
        force = bool(job.params.get("force"))
        job.status = "running"
        job.emit({"type": "log", "message": f"重跑打标阶段: {name}"
                                            f"（模式 {mode}，{'覆盖全部' if force else '仅补未打标'}）"})
        items = _load_items(d)
        raw_dir = Path(info["from"]) if info.get("from") else None
        if raw_dir is not None and not raw_dir.is_dir():
            raw_dir = None
        progress = self._progress_fn(job, raw_dir or d)
        failed = 0
        url = self.ensure_server(job.emit)
        try:
            if raw_dir is not None and any(i.get("src") for i in items):
                # dataset built from a fetch run: caption the raw dir
                # (resume-safe), then sync captions into items by src name
                url = self._caption_with_fresh_retry(
                    job, raw_dir, url, mode=mode, scheme=scheme,
                    progress=progress, overwrite=force)
                caps_path = raw_dir / "captions.json"
                caps = json.loads(caps_path.read_text()) if caps_path.exists() else {}
                for item in items:
                    row = caps.get(item.get("src") or "")
                    if not row or (item.get("captioned") and not force):
                        continue
                    item["caption"] = row.get("caption", "")
                    item["captioned"] = bool(item["caption"])
                    _store_item(d, item, items, info.get("trigger", ""))
            else:
                targets = [i for i in items if force or not i.get("captioned")]
                total = len(targets)
                progress({"type": "caption_start", "total": total, "already_done": 0,
                          "model": "local", "mode": mode})
                client = CaptionClient(
                    url, mode=mode, **self.caption_options(),
                    **({"scheme": scheme} if scheme else {}))
                client.check_server()
                for idx, item in enumerate(targets, 1):
                    try:
                        text = client.caption_image(d / item["file"])
                    except RuntimeError as exc:
                        print(exc, file=sys.stderr)
                        failed += 1
                        continue
                    item["caption"] = text
                    item["captioned"] = True
                    _store_item(d, item, items, info.get("trigger", ""))
                    progress({"type": "caption_image", "done": idx, "total": total,
                              "file": item["file"]})
                progress({"type": "caption_done", "ok": total - failed, "failed": failed,
                          "total_captions": total - failed})
        finally:
            self.release_server()

        items = _load_items(d)
        used = sum(1 for i in items if i.get("captioned"))
        info.update({"images": len(items), "captioned": used,
                     "uncaptioned": len(items) - used})
        info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2))
        job.status = "done"
        job.emit({"type": "done", "dataset": name,
                  "message": f"打标阶段完成: {used}/{len(items)} 张已有标注"
                             + (f"，{failed} 张失败可再次重跑" if failed else "")})
        job.save()

    def _run_i2i_caption(self, job: Job):
        name = job.params["name"]
        raw_dir = DATA_DIR / "raw" / name
        if not i2i_store.is_i2i(raw_dir):
            raise RuntimeError("i2i 数据集不存在")
        state = i2i_store.state(raw_dir)
        if not state.get("finalized"):
            raise RuntimeError("先完成配对并写入 start/end")
        requested = str(job.params.get("side") or "both")
        sides = ["start", "end"] if requested == "both" else [requested]
        if any(side not in {"start", "end"} for side in sides):
            raise RuntimeError("side 只能是 both/start/end")
        mode = job.params.get("mode") or state.get("caption_mode") or "long"
        scheme = scheme_mod.normalize(str(job.params.get("scheme")
                                          or state.get("scheme") or ""))
        force = bool(job.params.get("force"))
        job.status = "running"
        job.stage = "caption"
        job.emit({"type": "log",
                  "message": f"i2i 打标: {name}（{'+'.join(sides)}，模式 {mode}，"
                             f"{'覆盖全部' if force else '仅补未打标'}）"})
        url = self.ensure_server(job.emit)

        def side_progress(ev: dict, index: int, side: str):
            ev = dict(ev)
            ev["side"] = side
            if ev.get("type") == "caption_image":
                frac = (index + ev["done"] / max(1, ev["total"])) / len(sides)
            elif ev.get("type") == "caption_start":
                frac = index / len(sides)
            else:
                frac = (index + 1) / len(sides)
            job.progress = round(frac, 3)
            job.emit(ev)

        try:
            for index, side in enumerate(sides):
                folder = raw_dir / side
                if not folder.is_dir():
                    raise RuntimeError(f"缺少 {side}/ 目录")
                caption_dir(folder, url, mode=mode, overwrite=force,
                            **self.caption_options(),
                            **({"scheme": scheme} if scheme else {}),
                            progress=lambda ev, index=index, side=side:
                            side_progress(ev, index, side))
        finally:
            self.release_server()
        state = i2i_store.state(raw_dir)
        job.progress = 1.0
        job.status = "done"
        job.emit({"type": "done", "dataset": name,
                  "message": f"i2i 打标完成：start {state['sides']['start']['captioned']}/"
                             f"{state['sides']['start']['finalized']}，end "
                             f"{state['sides']['end']['captioned']}/"
                             f"{state['sides']['end']['finalized']}"})
        job.save()

    def _run_upscale_stage(self, job: Job):
        """Drive a remote ComfyUI: proportional upscale into raw/<name>/_hr/."""
        name = job.params["name"]
        raw_dir = DATA_DIR / "raw" / name
        d = DATA_DIR / "dataset" / name
        info_path = d / "dataset_info.json"
        info = json.loads(info_path.read_text()) if info_path.exists() else {}
        preset = resolve_preset(job.params.get("preset") or _recorded_preset(info))
        force = bool(job.params.get("force"))
        base_url = job.params.get("base_url") or DEFAULT_COMFYUI_URL
        workflow_path = (job.params.get("workflow") or "").strip()
        template = WorkflowTemplate.load(workflow_path) if workflow_path else None
        options = self._upscale_options()
        options.dit_model = job.params.get("dit_model") or options.dit_model
        options.vae_model = job.params.get("vae_model") or options.vae_model
        options.device = job.params.get("device") or options.device
        job.status = "running"
        plan = plan_upscale(raw_dir, preset)
        job.emit({"type": "log", "message":
                  f"等比放大: 预设 {preset.label}，目标短边 {preset.upscale_short_edge}px，"
                  f"需处理 {plan['needed']}/{plan['total']} 张（ComfyUI {base_url}）"
                  + (f"，工作流 {template.describe()}" if template else "")})
        job.save()
        summary = upscale_dir(raw_dir, preset, client=_comfy_client(base_url),
                              force=force, options=options, workflow=template,
                              progress=lambda ev: job.emit(ev))
        if summary.get("total") == 0:
            job.emit({"type": "done", "dataset": name, "message": summary.get("message", "")})
            job.status = "done"
            job.save()
            return
        # the dataset is assembled from the originals until it is rebuilt
        info = {}
        if info_path.exists():
            info = json.loads(info_path.read_text())
        cfg = info.get("cfg")
        if isinstance(cfg, dict) and cfg.get("name"):
            cfg["preset"] = preset.id          # keep the fetch config re-runnable
        else:
            info["preset"] = preset.id         # no fetch config: store it on its own
        info["hr_variants"] = summary["upscaled"]
        info_path.parent.mkdir(parents=True, exist_ok=True)
        info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2))
        job.status = "done"
        job.emit({"type": "done", "dataset": name, "message":
                  f"放大完成: 新生成 {summary['upscaled']} 张 · 复用 {summary['skipped']} 张 · "
                  f"失败 {summary['failed']} 张 -> data/raw/{name}/_hr/"
                  + ("（数据集需「重建」后才会用上放大图）" if summary["upscaled"] else "")})
        job.save()


manager = JobManager()
app = FastAPI(title="Latent Forge")

@app.get("/api/server")
def server_status():
    try:
        config = load_caption_config(DATA_DIR)
        endpoint = resolve_caption_openai(DATA_DIR, config) if config["backend"] == "openai" else {}
        url = str(endpoint.get("base_url") or "") if config["backend"] == "openai" else caption_service.default_url
        api_key = str(endpoint.get("api_key") or "") if config["backend"] == "openai" else ""
        return {"running": ok}
    except Exception:
        return {"running": False}


def _job_name(job: Job) -> str:
    return job.cfg.name if job.cfg else str(job.params.get("name", ""))


def _active_job_for(name: str) -> Job | None:
    return next((j for j in manager.jobs.values()
                 if _job_name(j) == name and j.status in ACTIVE_STATUSES), None)


def _running_job_for(name: str) -> Job | None:
    return next((j for j in manager.jobs.values()
                 if _job_name(j) == name and j.status in {"queued", "running"}), None)


def _review_jobs_for(name: str) -> list[Job]:
    return [j for j in manager.jobs.values()
            if _job_name(j) == name and j.status == "review"]


def _cancel_review_jobs_for_discard(name: str) -> list[str]:
    """Safely stop review-gate jobs before deleting their raw collection.

    Only review-stage jobs are eligible: queued/running jobs are rejected by
    the caller before reaching this helper, so no running work is force-killed.
    """
    canceled: list[str] = []
    for job in _review_jobs_for(name):
        job.canceled = True
        job.review_event.set()
        job.status = "canceled"
        job.dormant = False
        job.parked = False
        job.emit({"type": "canceled", "message": "已放弃审核任务并丢弃采集"})
        canceled.append(job.id)
    return canceled


def _forget_jobs_for_name(name: str) -> None:
    """Drop non-running job records after their raw collection is gone."""
    for job in list(manager.jobs.values()):
        if _job_name(job) != name or job.status in {"queued", "running"}:
            continue
        job.discarded = True
        manager.jobs.pop(job.id, None)


@app.post("/api/jobs")
def create_job(cfg: JobConfig):
    bad = [s.name for s in cfg.sources if s.name not in VALID_SOURCES]
    if bad:
        return JSONResponse({"error": f"未知数据源: {', '.join(bad)}"}, status_code=400)
    if cfg.preset and not preset_is_known(cfg.preset):
        return JSONResponse(
            {"error": f"未知训练底座预设: {cfg.preset}（可选 "
                      f"{'、'.join(p['id'] for p in preset_list())}）"},
            status_code=400)
    if cfg.scheme:
        if not scheme_mod.is_known(cfg.scheme):
            return JSONResponse(
                {"error": f"未知数据集 scheme: {cfg.scheme}"}, status_code=400)
        cfg.scheme = scheme_mod.normalize(cfg.scheme)
    cfg.series, series_error = _validate_series_input(cfg.series)
    if series_error:
        return JSONResponse({"error": series_error}, status_code=400)
    if _active_job_for(cfg.name):
        parked = next((j for j in manager.jobs.values()
                       if _job_name(j) == cfg.name and j.parked), None)
        if parked:
            return JSONResponse(
                {"error": f"数据集「{cfg.name}」已暂存（待审核），"
                          "可在画廊点「继续审核」或先「丢弃采集」后再用这个名字"},
                status_code=400)
        return JSONResponse(
            {"error": f"数据集「{cfg.name}」已有进行中的任务，请等它完成或换个名字"},
            status_code=400)
    job = manager.create(cfg)
    return {"id": job.id}


@app.get("/api/jobs")
def list_jobs():
    return [
        {"id": j.id, "status": j.status, "kind": j.kind, "stage": j.stage,
         "name": _job_name(j),
         "sources": [f"{s.name}({s.tags})" for s in j.cfg.sources] if j.cfg else [],
         "created": j.created, "error": j.error, "progress": j.progress,
         "dormant": j.dormant, "parked": j.parked, "crop_done": j.crop_done}
        for j in sorted(manager.jobs.values(), key=lambda x: -x.created)
    ]


@app.get("/api/jobs/{job_id}")
def job_state(job_id: str, since: int = 0):
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    return job.snapshot(since)


class ReviewBody(BaseModel):
    rejected: list[str] = []
    action: str = "approve"  # approve | refetch (re-run the fetch stage for replacements)


class BatchFilesBody(BaseModel):
    files: list[str]


class ReviewFolderBody(BaseModel):
    name: str = Field(min_length=1, max_length=160)


class ReviewFolderMoveBody(BaseModel):
    files: list[str] = Field(min_length=1, max_length=1000)
    folder_id: str | None = None


_REVIEW_FOLDER_SCHEMA = 1
_REVIEW_UNFILED_ID = "unfiled"
_REVIEW_FOLDER_ID_RE = re.compile(r"^vf_[0-9a-f]{10}$")
_REVIEW_FOLDERS_LOCK = threading.RLock()


def _review_folder_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _review_folder_path(name: str) -> Path:
    return DATA_DIR / "review" / name / "folders.json"


def _review_dataset_exists(name: str) -> bool:
    if not name or not _NAME_RE.fullmatch(name):
        return False
    return ((DATA_DIR / "raw" / name).is_dir()
            or (DATA_DIR / "dataset" / name).is_dir())


def _review_existing_items(name: str) -> set[str]:
    """Current item names for dangling-reference cleanup.

    Review items are normally raw media names, but the same metadata can be
    addressed with an assembled dataset item name. Include both sides and the
    rejected bucket so moving a review image aside does not immediately lose
    its folder membership.
    """
    found: set[str] = set()
    raw = DATA_DIR / "raw" / name
    for folder in (raw, raw / "_rejected"):
        if not folder.is_dir():
            continue
        found.update(
            path.name for path in folder.iterdir()
            if path.is_file() and path.suffix.lower() in fetch.MEDIA_EXTS
        )
    dataset = DATA_DIR / "dataset" / name
    if dataset.is_dir():
        found.update(
            path.name for path in dataset.iterdir()
            if path.is_file() and path.suffix.lower() in IMAGE_EXTS
        )
    return found


def _review_folder_state(name: str) -> dict:
    return {
        "schema": _REVIEW_FOLDER_SCHEMA,
        "dataset": name,
        "revision": 0,
        "updated_at": "",
        "folders": [],
        "assignments": {},
        "degraded": False,
    }


def _review_folder_response(state: dict, **extra) -> dict:
    return {
        **state,
        "unfiled_id": _REVIEW_UNFILED_ID,
        **extra,
    }


def _review_quarantine_metadata(path: Path) -> None:
    """Keep a damaged metadata file readable for diagnosis, never overwrite it."""
    if not path.exists():
        return
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"folders.corrupt-{stamp}.json")
    if target.exists():
        target = path.with_name(f"folders.corrupt-{stamp}-{uuid.uuid4().hex[:6]}.json")
    try:
        os.replace(path, target)
    except OSError:
        pass


def _save_review_folder_state_unlocked(name: str, state: dict) -> None:
    path = _review_folder_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": _REVIEW_FOLDER_SCHEMA,
        "dataset": name,
        "revision": int(state.get("revision") or 0),
        "updated_at": state.get("updated_at") or _review_folder_now(),
        "folders": state.get("folders") or [],
        "assignments": state.get("assignments") or {},
    }
    _write_text_atomic(
        path, json.dumps(payload, ensure_ascii=False, indent=1) + "\n")


def _load_review_folder_state_unlocked(
    name: str, *, existing_items: set[str] | None = None,
) -> dict:
    """Read, validate and prune folder metadata; malformed input degrades empty."""
    state = _review_folder_state(name)
    path = _review_folder_path(name)
    if not path.is_file():
        return state
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _review_quarantine_metadata(path)
        state["degraded"] = True
        return state
    if not isinstance(payload, dict):
        _review_quarantine_metadata(path)
        state["degraded"] = True
        return state

    raw_folders = payload.get("folders")
    raw_assignments = payload.get("assignments")
    if not isinstance(raw_folders, list) or not isinstance(raw_assignments, dict):
        _review_quarantine_metadata(path)
        state["degraded"] = True
        return state

    changed = False
    folders: list[dict] = []
    ids: set[str] = set()
    names: set[str] = set()
    for entry in raw_folders:
        if not isinstance(entry, dict):
            changed = True
            continue
        folder_id = str(entry.get("id") or "")
        folder_name = str(entry.get("name") or "").strip()
        if (not _REVIEW_FOLDER_ID_RE.fullmatch(folder_id)
                or folder_id in ids or not folder_name
                or len(folder_name) > 160
                or any(ord(char) < 32 for char in folder_name)
                or folder_name.casefold() in names):
            changed = True
            continue
        created = str(entry.get("created_at") or "")
        updated = str(entry.get("updated_at") or created or "")
        if not created:
            created = _review_folder_now()
            changed = True
        if not updated:
            updated = created
            changed = True
        ids.add(folder_id)
        names.add(folder_name.casefold())
        folders.append({
            "id": folder_id, "name": folder_name,
            "created_at": created, "updated_at": updated,
        })

    existing = (_review_existing_items(name)
                if existing_items is None else existing_items)
    assignments: dict[str, str] = {}
    for file, folder_id in raw_assignments.items():
        if (not isinstance(file, str) or not file
                or Path(file).name != file
                or file not in existing
                or folder_id not in ids):
            changed = True
            continue
        assignments[file] = str(folder_id)

    try:
        revision = max(0, int(payload.get("revision") or 0))
    except (TypeError, ValueError):
        revision = 0
        changed = True
    state.update({
        "revision": revision,
        "updated_at": str(payload.get("updated_at") or ""),
        "folders": folders,
        "assignments": assignments,
    })
    if changed:
        state["revision"] += 1
        state["updated_at"] = _review_folder_now()
        _save_review_folder_state_unlocked(name, state)
    return state


def _load_review_folder_state(name: str) -> dict:
    with _REVIEW_FOLDERS_LOCK:
        return _load_review_folder_state_unlocked(name)


def _commit_review_folder_state_unlocked(name: str, state: dict) -> dict:
    state["revision"] = int(state.get("revision") or 0) + 1
    state["updated_at"] = _review_folder_now()
    _save_review_folder_state_unlocked(name, state)
    return state


def _copy_review_folder_assignment(name: str, source: str, destination: str) -> None:
    """Carry membership from a copied item to its new stable filename."""
    if not source or not destination or source == destination:
        return
    with _REVIEW_FOLDERS_LOCK:
        state = _load_review_folder_state_unlocked(name)
        folder_id = state["assignments"].get(source)
        if not folder_id:
            return
        state["assignments"][destination] = folder_id
        _commit_review_folder_state_unlocked(name, state)


def _remove_review_folder_assignments(name: str, *files: str) -> None:
    targets = {file for file in files if file}
    if not targets:
        return
    with _REVIEW_FOLDERS_LOCK:
        state = _load_review_folder_state_unlocked(name)
        changed = [file for file in targets if file in state["assignments"]]
        if not changed:
            return
        for file in changed:
            state["assignments"].pop(file, None)
        _commit_review_folder_state_unlocked(name, state)


def _rename_review_folder_dataset(old_name: str, new_name: str) -> None:
    """Move the metadata after a dataset rename; names never become directories."""
    if old_name == new_name:
        return
    with _REVIEW_FOLDERS_LOCK:
        old_path = _review_folder_path(old_name)
        if not old_path.is_file():
            return
        # The raw/dataset directories may already carry the new name, so prune
        # against the destination's current items rather than the vanished old path.
        state = _load_review_folder_state_unlocked(
            old_name, existing_items=_review_existing_items(new_name))
        new_path = _review_folder_path(new_name)
        new_path.parent.mkdir(parents=True, exist_ok=True)
        if new_path.exists():
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = new_path.with_name(
                f"folders.superseded-{stamp}-{uuid.uuid4().hex[:6]}.json")
            os.replace(new_path, backup)
        state["dataset"] = new_name
        _commit_review_folder_state_unlocked(new_name, state)
        old_path.unlink(missing_ok=True)


def _drop_review_folder_metadata(name: str) -> None:
    with _REVIEW_FOLDERS_LOCK:
        _review_folder_path(name).unlink(missing_ok=True)


def _folder_name_or_error(raw: str, existing: list[dict], current_id: str = "") -> tuple[str, JSONResponse | None]:
    name = str(raw or "").strip()
    if not name or len(name) > 160 or any(ord(char) < 32 for char in name):
        return "", JSONResponse(
            {"error": "文件夹名需要 1–160 个可见字符"}, status_code=400)
    if any(entry["name"].casefold() == name.casefold()
           and entry["id"] != current_id for entry in existing):
        return "", JSONResponse(
            {"error": f"已存在文件夹「{name}」"}, status_code=409)
    return name, None


@app.get("/api/review/{name}/folders")
def get_review_folders(name: str):
    if not _review_dataset_exists(name):
        return JSONResponse({"error": "not found"}, status_code=404)
    with _REVIEW_FOLDERS_LOCK:
        state = _load_review_folder_state_unlocked(name)
    return _review_folder_response(state)


@app.post("/api/review/{name}/folders")
def create_review_folder(name: str, body: ReviewFolderBody):
    if not _review_dataset_exists(name):
        return JSONResponse({"error": "not found"}, status_code=404)
    with _REVIEW_FOLDERS_LOCK:
        state = _load_review_folder_state_unlocked(name)
        folder_name, error = _folder_name_or_error(body.name, state["folders"])
        if error:
            return error
        folder_id = f"vf_{uuid.uuid4().hex[:10]}"
        while any(entry["id"] == folder_id for entry in state["folders"]):
            folder_id = f"vf_{uuid.uuid4().hex[:10]}"
        now = _review_folder_now()
        state["folders"].append({
            "id": folder_id, "name": folder_name,
            "created_at": now, "updated_at": now,
        })
        _commit_review_folder_state_unlocked(name, state)
    return _review_folder_response(state)


@app.patch("/api/review/{name}/folders/{folder_id}")
def rename_review_folder(name: str, folder_id: str, body: ReviewFolderBody):
    if not _review_dataset_exists(name):
        return JSONResponse({"error": "not found"}, status_code=404)
    if not _REVIEW_FOLDER_ID_RE.fullmatch(folder_id or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    with _REVIEW_FOLDERS_LOCK:
        state = _load_review_folder_state_unlocked(name)
        folder = next((entry for entry in state["folders"]
                       if entry["id"] == folder_id), None)
        if folder is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        folder_name, error = _folder_name_or_error(
            body.name, state["folders"], current_id=folder_id)
        if error:
            return error
        folder["name"] = folder_name
        folder["updated_at"] = _review_folder_now()
        _commit_review_folder_state_unlocked(name, state)
    return _review_folder_response(state)


@app.delete("/api/review/{name}/folders/{folder_id}")
def delete_review_folder(name: str, folder_id: str):
    """Delete only the grouping; media files are never touched."""
    if not _review_dataset_exists(name):
        return JSONResponse({"error": "not found"}, status_code=404)
    if not _REVIEW_FOLDER_ID_RE.fullmatch(folder_id or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    with _REVIEW_FOLDERS_LOCK:
        state = _load_review_folder_state_unlocked(name)
        if not any(entry["id"] == folder_id for entry in state["folders"]):
            return JSONResponse({"error": "not found"}, status_code=404)
        removed_files = sorted(
            file for file, assigned in state["assignments"].items()
            if assigned == folder_id)
        state["folders"] = [entry for entry in state["folders"]
                            if entry["id"] != folder_id]
        state["assignments"] = {
            file: assigned for file, assigned in state["assignments"].items()
            if assigned != folder_id}
        _commit_review_folder_state_unlocked(name, state)
    return _review_folder_response(state, removed_files=removed_files)


@app.post("/api/review/{name}/folders/move")
def move_review_folder_items(name: str, body: ReviewFolderMoveBody):
    """Move a batch of items into a folder, or to Unfiled with null/unfiled."""
    if not _review_dataset_exists(name):
        return JSONResponse({"error": "not found"}, status_code=404)
    files = list(dict.fromkeys(body.files))
    existing = _review_existing_items(name)
    unknown = [file for file in files
               if not file or Path(file).name != file or file not in existing]
    if unknown:
        return JSONResponse(
            {"error": f"找不到审核条目: {unknown[0]}"}, status_code=404)
    target = (body.folder_id or "").strip()
    if target in {"", _REVIEW_UNFILED_ID}:
        target = ""
    with _REVIEW_FOLDERS_LOCK:
        state = _load_review_folder_state_unlocked(name)
        if target and not any(entry["id"] == target for entry in state["folders"]):
            return JSONResponse({"error": "not found"}, status_code=404)
        changed = False
        for file in files:
            if target:
                if state["assignments"].get(file) != target:
                    state["assignments"][file] = target
                    changed = True
            elif file in state["assignments"]:
                state["assignments"].pop(file)
                changed = True
        if changed:
            _commit_review_folder_state_unlocked(name, state)
    return _review_folder_response(state, moved=files)


def _unique_batch_files(files: list[str]) -> list[str]:
    """Keep request order while making each batch entry act exactly once."""
    return list(dict.fromkeys(files))


def _is_bare_media_name(file: str) -> bool:
    return (bool(file) and Path(file).name == file
            and Path(file).suffix.lower() in fetch.MEDIA_EXTS)


class ReviewExportBody(BaseModel):
    files: list[str] = Field(min_length=1, max_length=1000)
    job_id: str = Field(default="", max_length=128)


class ReviewDirectoryExportBody(ReviewExportBody):
    target_dir: str = Field(min_length=1, max_length=4096)


def _local_request_only(request: Request):
    """Path-bearing local exports must not be writable from LAN clients."""
    host = (request.client.host if request.client else "") or ""
    if host not in {"127.0.0.1", "::1", "localhost", "testclient", "testserver"}:
        return JSONResponse({"error": "导出到目录只允许本机访问"}, status_code=403)
    return None


def _review_export_paths(name: str, body: ReviewExportBody):
    """Resolve the selected active review images, all under the raw dir.

    A review job may only export images from its current round. Without a
    ``job_id`` the page's raw-collection mode is supported as well. Videos are
    intentionally excluded: this action is the image-only review export.
    """
    raw_dir = DATA_DIR / "raw" / name
    if not _review_dataset_exists(name) or not raw_dir.is_dir():
        return [], JSONResponse({"error": "没有可导出的审核图片"}, status_code=404)

    job = None
    allowed: set[str] | None = None
    if body.job_id:
        job = manager.jobs.get(body.job_id)
        if not job or job.name != name:
            return [], JSONResponse({"error": "job not found"}, status_code=404)

    selected: list[tuple[str, Path]] = []
    rejected = set(job.deleted) if job is not None else set()
    for file in _unique_batch_files(body.files):
        if not _is_bare_media_name(file):
            return [], JSONResponse({"error": f"无效图片名: {file}"}, status_code=400)
        if Path(file).suffix.lower() not in IMAGE_EXTS:
            return [], JSONResponse({"error": f"只支持导出图片: {file}"}, status_code=400)
        if file in rejected:
            return [], JSONResponse({"error": f"已排除的图片不能导出: {file}"},
                                    status_code=409)
        path = raw_dir / file
        if not _is_direct_child_file(path, raw_dir):
            return [], JSONResponse({"error": f"not found: {file}"}, status_code=404)
        selected.append((file, path))
    if not selected:
        return [], JSONResponse({"error": "files 中没有可导出的图片"}, status_code=400)
    return selected, None


def _sha256_file(path: Path) -> str:
    return dataset_cache.sha256_file(path)


def _review_export_manifest(name: str, job_id: str,
                            files: list[dict], *, title: str = "") -> dict:
    return {
        "schema": 1,
        "kind": "review",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "title": title or f"{name} · review images",
        "dataset": name,
        "job_id": job_id,
        "source": "review",
        "tool": "studio_review_export",
        "files": files,
    }


def _review_export_stem(name: str, job_id: str) -> str:
    """ASCII-only archive stem; dataset display names may contain Chinese."""
    raw = job_id or re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-._")
    return (raw or "review")[:80]


@app.post("/api/review/{name}/export.zip")
def export_review_zip(name: str, body: ReviewExportBody):
    """Download selected review images as a flat, image-only zip."""
    selected, error = _review_export_paths(name, body)
    if error:
        return error
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    filename = f"{_review_export_stem(name, body.job_id)}_review_{stamp}.zip"
    temp = tempfile.NamedTemporaryFile(
        prefix="review-export-", suffix=".zip", delete=False)
    temp_path = Path(temp.name)
    temp.close()
    try:
        with zipfile.ZipFile(temp_path, "w", zipfile.ZIP_STORED) as archive:
            for file, path in selected:
                archive.write(path, file)
    except OSError as exc:
        temp_path.unlink(missing_ok=True)
        return JSONResponse({"error": f"打包失败：{exc}"}, status_code=400)

    def stream_zip():
        try:
            with temp_path.open("rb") as handle:
                while chunk := handle.read(1 << 20):
                    yield chunk
        finally:
            temp_path.unlink(missing_ok=True)

    return StreamingResponse(
        stream_zip(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename=\"{filename}\"",
            "X-Review-Export-Count": str(len(selected)),
            "Content-Length": str(temp_path.stat().st_size),
        },
    )


@app.post("/api/jobs/{job_id}/review/export.zip")
def export_job_review_zip(job_id: str, body: ReviewExportBody):
    """Review-job alias for the image-only zip export."""
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    return export_review_zip(job.name, ReviewExportBody(
        files=body.files, job_id=job_id))


@app.post("/api/review/{name}/export")
def export_review_directory(name: str, body: ReviewDirectoryExportBody,
                            request: Request):
    """Copy selected review images into a new timestamped directory.

    The target directory is only writable from loopback clients. A unique
    child folder is published atomically, with a manifest and per-file SHA-256;
    an existing archive is never overwritten.
    """
    forbidden = _local_request_only(request)
    if forbidden:
        return forbidden
    selected, error = _review_export_paths(name, body)
    if error:
        return error

    target_value = body.target_dir.strip()
    if not target_value:
        return JSONResponse({"error": "导出目录不能为空"}, status_code=400)
    try:
        target = Path(os.path.expandvars(os.path.expanduser(target_value)))
        if not target.is_absolute():
            target = ROOT / target
        target = target.resolve()
        target.mkdir(parents=True, exist_ok=True)
        if not target.is_dir():
            raise NotADirectoryError(str(target))
    except OSError as exc:
        return JSONResponse({"error": f"无法使用导出目录：{exc}"}, status_code=400)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    suffix = uuid.uuid4().hex[:6]
    final = target / f"{_review_export_stem(name, body.job_id)}_review_{stamp}_{suffix}"
    staging = target / f".{final.name}.{uuid.uuid4().hex}.part"
    try:
        staging.mkdir()
        entries: list[dict] = []
        total = 0
        for file, source in selected:
            destination = staging / file
            source_sha = _sha256_file(source)
            _copy_new_file(source, destination)
            destination_sha = _sha256_file(destination)
            if destination_sha != source_sha:
                raise OSError(f"导出校验失败：{file}")
            size = destination.stat().st_size
            total += size
            entries.append({"path": file, "size": size, "sha256": destination_sha})
        manifest = _review_export_manifest(name, body.job_id, entries)
        manifest_path = staging / "manifest.json"
        _write_text_atomic(
            manifest_path,
            json.dumps(manifest, ensure_ascii=False, indent=1) + "\n",
        )
        os.rename(staging, final)
    except FileExistsError:
        shutil.rmtree(staging, ignore_errors=True)
        return JSONResponse({"error": "导出目录已存在，拒绝覆盖"}, status_code=409)
    except OSError as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return JSONResponse({"error": f"导出失败：{exc}"}, status_code=400)

    return {
        "ok": True,
        "kind": "directory",
        "path": str(final),
        "manifest": str(final / "manifest.json"),
        "count": len(entries),
        "size": total,
        "files": [entry["path"] for entry in entries],
    }


@app.post("/api/jobs/{job_id}/review/export")
def export_job_review_directory(job_id: str, body: ReviewDirectoryExportBody,
                                request: Request):
    """Review-job alias for the local directory export."""
    forbidden = _local_request_only(request)
    if forbidden:
        return forbidden
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    return export_review_directory(
        job.name,
        ReviewDirectoryExportBody(
            files=body.files, job_id=job_id, target_dir=body.target_dir),
        request,
    )


@app.get("/api/jobs/{job_id}/review")
def review_images(job_id: str):
    """Images awaiting human review, with metadata for judging.

    Opening the review page also resumes a dormant (restart-recovered) job:
    its thread starts and parks at the review gate with the fetched images.
    """
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    if job.dormant:
        job.dormant = False
        job.parked = False  # back at the gate for real, not shelved any more
        manager._start(job, skip_fetch=True)
    raw_dir = DATA_DIR / "raw" / job.name
    meta = {row["file"]: row for row in _meta_rows(raw_dir) if "file" in row}
    crops = read_crops(raw_dir)
    items = []
    if raw_dir.is_dir():
        for img in sorted(p for p in raw_dir.iterdir()
                          if p.is_file() and p.suffix.lower() in fetch.MEDIA_EXTS):
            row = meta.get(img.name, {})
            crop = crops.get(img.name) or {}
            width, height = row.get("width", 0), row.get("height", 0)
            if crop.get("size"):
                width, height = crop["size"]
            items.append({
                "file": img.name,
                "url": f"/data/raw/{job.name}/{img.name}",
                "media": ("video" if img.suffix.lower() in fetch.VIDEO_EXTS
                          else "image"),
                "source": row.get("source", ""),
                "width": width,
                "height": height,
                "cropped": bool(crop),
                "src_size": crop.get("orig_size") or None,
                "rating": row.get("rating", ""),
                "tags": row.get("tags", [])[:10],
            })
    return {"job_id": job.id, "status": job.status, "round": job.round,
            "can_refetch": job.cfg is not None, "items": items,
            "rejected": sorted(set(job.deleted)),
            "crop_done": job.crop_done,
            "preset": job.cfg.preset if job.cfg else job.params.get("preset", ""),
            "upscale": JobManager._wants_upscale(job)}


@app.post("/api/jobs/{job_id}/crop-done")
def mark_crop_done(job_id: str):
    """Mark the upscaled crop pass complete and resume a paused pipeline."""
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    if job.status != "review":
        return JSONResponse({"error": f"任务当前状态为 {job.status}，不在审核阶段"},
                            status_code=400)
    raw_dir = DATA_DIR / "raw" / job.name
    if raw_dir.is_dir():
        mark_upscaled_crop_done(raw_dir)
    changed = not job.crop_done
    job.crop_done = True
    if changed:
        job.emit({"type": "log",
                  "message": "裁剪完成：可回审核页「确认，开始打标」"
                             + (f"（第 {job.round + 1} 轮）" if job.round else "")})
    job.save()
    if job.stage == "crop":
        manager.resume_crop(job)
    return {"ok": True, "crop_done": True, "round": job.round}


@app.post("/api/jobs/{job_id}/review")
def submit_review(job_id: str, body: ReviewBody):
    """Approve/reject decision from the human review; unblocks the job.

    ``approve`` is gated on the crop step: the round must have been marked done
    in the 「裁剪」页 (``POST /api/jobs/{id}/crop-done``) first, so a batch cannot
    slip into captioning with the crop step skipped (the UI disables the button
    for the same reason — the server is the one that makes the rule real).
    ``refetch`` needs no such flag: it re-opens the fetch and the next round
    clears the mark anyway.
    """
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    if body.action not in {"approve", "refetch"}:
        return JSONResponse({"error": "action 必须是 approve 或 refetch"}, status_code=400)
    with _DATASET_WRITE_LOCK:
        if job.status != "review":
            return JSONResponse({"error": f"任务当前状态为 {job.status}，不在审核阶段"},
                                status_code=400)
        if job.dormant:
            # parked (or restart-recovered): no thread is waiting on the gate, so
            # setting the event alone would leave a stale decision that the next
            # resume consumes straight away. Re-arm it and let the live gate read
            # the decision instead.
            job.dormant = False
            job.parked = False
            manager._start(job, skip_fetch=True)
        job.review_decisions = {"rejected": body.rejected, "action": body.action}
        job.review_event.set()
        return {"ok": True}


@app.delete("/api/jobs/{job_id}/review/{file}")
def delete_review_item(job_id: str, file: str):
    with _DATASET_WRITE_LOCK:
        return _delete_review_item_unlocked(job_id, file)


def _delete_review_item_unlocked(job_id: str, file: str):
    """Throw one media item out of the review set, right away (the ✕ button).

    The file is parked in <raw>/_rejected/ — exactly what the batch exclusion
    and the final approve do — so the listing, the counters and the refetch
    plan all see it as gone at once, and a misclick is still recoverable on
    disk. The name is remembered on the job until the review decision, so
    "refetch" replaces these as well (their absence already shows up in the
    target/kept deficit, this keeps the count exact).
    """
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    # a bare file name only: never let a crafted path escape the raw dir
    if not file or Path(file).name != file:
        return JSONResponse({"error": "not found"}, status_code=404)
    raw_dir = DATA_DIR / "raw" / job.name
    media = raw_dir / file
    if not media.is_file() or media.suffix.lower() not in fetch.MEDIA_EXTS:
        return JSONResponse({"error": "not found"}, status_code=404)
    if job.review_files is not None and file in job.review_files:
        job.review_files.remove(file)
    reject_dir = raw_dir / "_rejected"
    if (reject_dir / file).exists():
        return JSONResponse(
            {"error": "_rejected/ 中已有同名文件，未移动任何内容"}, status_code=409)
    _park_media(raw_dir, file)
    _invalidate_raw_derivatives(raw_dir, [file])
    job.deleted.append(file)
    job.emit({"type": "log",
              "message": f"已删除 {file}（移入 _rejected/，可「补抓替换」补回数量）"})
    job.save()
    return {"ok": True, "deleted": file, "deleted_count": len(job.deleted)}


@app.post("/api/jobs/{job_id}/review/reject")
def reject_review_items(job_id: str, body: BatchFilesBody):
    with _DATASET_WRITE_LOCK:
        return _reject_review_items_unlocked(job_id, body)


def _reject_review_items_unlocked(job_id: str, body: BatchFilesBody):
    """Exclude several review items at once, without partial moves.

    The whole batch is checked before anything is touched: every entry must be
    a bare media filename in this round (or a file this job already parked).
    Repeating a name is harmless, and rejecting an already-parked file is an
    idempotent no-op.
    """
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    files = _unique_batch_files(body.files)
    if not files:
        return JSONResponse({"error": "files 不能为空"}, status_code=400)

    raw_dir = DATA_DIR / "raw" / job.name
    reject_dir = raw_dir / "_rejected"
    for file in files:
        if not _is_bare_media_name(file):
            return JSONResponse({"error": f"invalid review file: {file}"},
                                status_code=404)
        if file in job.deleted:
            if not (reject_dir / file).is_file():
                return JSONResponse({"error": f"not found: {file}"}, status_code=404)
            continue
        if not (raw_dir / file).is_file():
            return JSONResponse({"error": f"not found: {file}"}, status_code=404)

    conflicts = [file for file in files
                 if file not in job.deleted and (reject_dir / file).exists()]
    if conflicts:
        return JSONResponse(
            {"error": "_rejected/ 中已有同名文件，未移动任何内容",
             "conflicts": conflicts},
            status_code=409)

    changed = []
    for file in files:
        if file in job.deleted:
            continue
        _park_media(raw_dir, file)
        if job.review_files is not None and file in job.review_files:
            job.review_files.remove(file)
        job.deleted.append(file)
        changed.append(file)

    if changed:
        _invalidate_raw_derivatives(raw_dir, changed)

    if changed:
        message = (f"批量排除 {len(changed)} 个媒体"
                   f"（本任务已排除 {len(set(job.deleted))} 个，可撤销）")
    else:
        message = f"{len(files)} 个媒体已在排除列表中，无需重复移动"
    job.emit({"type": "log", "message": message})
    job.save()
    rejected = sorted(set(job.deleted))
    return {"ok": True, "rejected": rejected, "changed": changed,
            "rejected_count": len(rejected)}


@app.post("/api/jobs/{job_id}/review/restore")
def restore_review_items(job_id: str, body: BatchFilesBody):
    with _DATASET_WRITE_LOCK:
        return _restore_review_items_unlocked(job_id, body)


def _restore_review_items_unlocked(job_id: str, body: BatchFilesBody):
    """Bring this job's excluded media back into the current review round.

    Only names this job parked are moved. Already-restored active files are an
    idempotent no-op; an active file with the same name is never overwritten.
    Validation and destination-conflict checks cover the whole batch first, so
    a bad entry cannot leave a half-restored selection.
    """
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    files = _unique_batch_files(body.files)
    if not files:
        return JSONResponse({"error": "files 不能为空"}, status_code=400)

    raw_dir = DATA_DIR / "raw" / job.name
    reject_dir = raw_dir / "_rejected"
    for file in files:
        if not _is_bare_media_name(file):
            return JSONResponse({"error": f"invalid review file: {file}"},
                                status_code=404)
        if file in job.deleted:
            if not (reject_dir / file).is_file():
                return JSONResponse({"error": f"not found: {file}"}, status_code=404)
            if (raw_dir / file).exists():
                return JSONResponse(
                    {"error": f"raw/ 中已有同名文件，拒绝覆盖: {file}"},
                    status_code=409)
            continue

        # Already restored: it is active in this round and has no parked twin.
        if (reject_dir / file).exists() or not (raw_dir / file).is_file():
            return JSONResponse({"error": f"not found: {file}"}, status_code=404)

    changed = []
    for file in files:
        if file not in job.deleted:
            continue
        _restore_media(raw_dir, file)
        job.deleted = [name for name in job.deleted if name != file]
        if job.review_files is not None and file not in job.review_files:
            job.review_files.append(file)
        changed.append(file)

    if changed:
        _invalidate_raw_derivatives(raw_dir, changed)

    if changed:
        message = (f"已恢复 {len(changed)} 个媒体到本轮审核"
                   f"（本任务仍排除 {len(set(job.deleted))} 个）")
    else:
        message = f"{len(files)} 个媒体已在审核中，无需重复恢复"
    job.emit({"type": "log", "message": message})
    job.save()
    rejected = sorted(set(job.deleted))
    return {"ok": True, "rejected": rejected, "restored": changed,
            "rejected_count": len(rejected)}


@app.post("/api/jobs/{job_id}/review/{file}/duplicate")
def duplicate_review_item(job_id: str, file: str):
    """Duplicate one active, non-rejected review image into this round."""
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    if not file or Path(file).name != file:
        return JSONResponse({"error": "not found"}, status_code=404)
    if Path(file).suffix.lower() not in IMAGE_EXTS:
        return JSONResponse({"error": "只支持复制图片"}, status_code=400)
    try:
        item, dataset_item = _duplicate_review_image(job, file)
    except PermissionError:
        return JSONResponse(
            {"error": "已排除的图片不能复制；请先恢复它再试"},
            status_code=409)
    except FileNotFoundError:
        return JSONResponse({"error": "not found"}, status_code=404)
    except FileExistsError:
        return JSONResponse({"error": "目标序号已被占用，拒绝覆盖"}, status_code=409)
    except ReviewDuplicateConflict:
        return JSONResponse({"error": "审核状态已变化，请刷新后再试"}, status_code=409)
    except (OSError, ValueError) as exc:
        return JSONResponse({"error": f"复制失败：{exc}"}, status_code=400)
    if dataset_item is not None:
        dataset_item = {**dataset_item,
                        "url": f"/data/dataset/{job.name}/{dataset_item['file']}",
                        "built": True}
    return {"ok": True, "source": file, "item": item,
            "dataset_item": dataset_item}


class CropBody(BaseModel):
    # crop rectangle as fractions (0..1) of the current image
    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    w: float = Field(gt=0.0, le=1.0)
    h: float = Field(gt=0.0, le=1.0)


def _review_image(job: Job, file: str):
    """Validate one review image name and resolve it; returns (path, error)."""
    # a bare file name only: never let a crafted path escape the raw dir
    if not file or Path(file).name != file:
        return None, JSONResponse({"error": "not found"}, status_code=404)
    raw_dir = DATA_DIR / "raw" / job.name
    img = raw_dir / file
    if not img.is_file() or img.suffix.lower() not in IMAGE_EXTS:
        return None, JSONResponse({"error": "not found"}, status_code=404)
    return img, None


class ReviewDuplicateConflict(RuntimeError):
    """The job left review while a duplicate was waiting for the write lock."""


def _duplicate_review_image(job: Job, file: str) -> tuple[dict, dict | None]:
    """Clone an active review image plus its caption into a fresh numbered raw item.

    Rejected media is intentionally not duplicable: it is no longer part of the
    current review view and its source lives in ``_rejected/``. The API says so
    explicitly instead of silently resurrecting a discarded item.
    """
    raw_dir = DATA_DIR / "raw" / job.name
    with _DATASET_WRITE_LOCK:
        if job.status == "review" and job.review_event.is_set():
            raise ReviewDuplicateConflict()
        source = raw_dir / file
        if file in job.deleted or (raw_dir / "_rejected" / file).is_file():
            raise PermissionError(file)
        if not _is_direct_child_file(source, raw_dir) \
                or source.suffix.lower() not in IMAGE_EXTS:
            raise FileNotFoundError(file)

        _, dest = _allocate_numbered_copy(
            raw_dir, source.suffix.lower(),
            extra_dirs=tuple(raw_dir / folder for folder in
                             ("_rejected", "_original", "_norm", "_hr", "_hr_src")),
        )
        meta_path = raw_dir / "meta.jsonl"
        old_meta = meta_path.read_text() if meta_path.is_file() else None
        caps_path = raw_dir / "captions.json"
        old_caps = caps_path.read_text() if caps_path.is_file() else None
        crops_path = raw_dir / "crops.json"
        row = next((entry for entry in _meta_rows(raw_dir)
                    if entry.get("file") == file), {})
        crops = read_crops(raw_dir)
        source_crop = crops.get(file) or {}
        new_row = {**row, "file": dest.name}
        if new_row.get("post_id"):
            new_row["post_id"] = f"{new_row['post_id']}:duplicate"

        meta_text = old_meta or ""
        if meta_text and not meta_text.endswith("\n"):
            meta_text += "\n"
        meta_text += json.dumps(new_row, ensure_ascii=False) + "\n"

        caps_text = None
        caption_row = None
        if old_caps is not None:
            try:
                captions = json.loads(old_caps)
            except ValueError:
                captions = {}
            if isinstance(captions, dict) and file in captions:
                source_caption = captions[file]
                caption_row = source_caption if isinstance(source_caption, dict) else {}
                captions[dest.name] = source_caption.copy() \
                    if isinstance(source_caption, dict) else source_caption
                caps_text = json.dumps(captions, ensure_ascii=False, indent=1)

        crop_entry = None
        crops_text = None
        original_source = None
        original_dest = None
        if source_crop:
            crop_entry = {**source_crop, "file": dest.name, "dropped_variants": []}
            crops[dest.name] = crop_entry
            crops_text = json.dumps(crops, ensure_ascii=False, indent=1)
            source_backup = raw_dir / "_original" / file
            if _is_direct_child_file(source_backup, raw_dir / "_original"):
                original_source = source_backup
                original_dest = raw_dir / "_original" / dest.name

        dataset_item = None
        with _FileTransaction() as tx:
            tx.replace_text(meta_path, meta_text)
            if caps_text is not None:
                tx.replace_text(caps_path, caps_text)
            if crops_text is not None:
                tx.replace_text(crops_path, crops_text)
            tx.copy_new(source, dest)
            if original_source is not None and original_dest is not None:
                original_dest.parent.mkdir(parents=True, exist_ok=True)
                tx.copy_new(original_source, original_dest)
            tx.publish()
            out_dir = DATA_DIR / "dataset" / job.name
            if out_dir.is_dir():
                dataset_item = _clone_review_into_dataset(
                    out_dir, raw_dir, dest.name, new_row,
                    str((caption_row or {}).get("caption") or ""),
                )

        if job.review_files is not None:
            job.review_files.append(dest.name)
        job.emit({"type": "log",
                  "message": f"已复制 {file} → {dest.name}（caption 随副本保留）"})
        job.save()
        # Virtual folder membership follows the copy, using the new stable filename.
        try:
            _copy_review_folder_assignment(job.name, file, dest.name)
        except OSError:
            pass
        crop = crop_entry or {}
        width, height = new_row.get("width", 0), new_row.get("height", 0)
        if crop.get("size"):
            width, height = crop["size"]
        return {
            "file": dest.name,
            "url": f"/data/raw/{job.name}/{dest.name}",
            "media": "image",
            "source": new_row.get("source", ""),
            "width": width,
            "height": height,
            "cropped": bool(crop),
            "src_size": crop.get("orig_size") or None,
            "rating": new_row.get("rating", ""),
            "tags": new_row.get("tags", [])[:10],
        }, dataset_item


def _job_bucket(job: Job, width: int, height: int) -> dict | None:
    """The kohya bucket a WxH image lands in for the job's preset, if any."""
    preset_id = job.cfg.preset if job.cfg else job.params.get("preset", "")
    return _bucket_for(preset_id, width, height)


@app.post("/api/jobs/{job_id}/review/{file}/crop")
def crop_review_item(job_id: str, file: str, body: CropBody):
    with _DATASET_WRITE_LOCK:
        return _crop_review_item_unlocked(job_id, file, body)


def _crop_review_item_unlocked(job_id: str, file: str, body: CropBody):
    """Crop one reviewed image to the chosen rectangle (the 「✂ 裁剪」 button).

    The box comes in as fractions of the current image; the file is cropped in
    place — the pre-crop original is kept in ``_original/`` for 「恢复原图」 —
    so the caption stage captions exactly the pixels training will see. The
    response reports the new size and the bucket the crop lands in.
    """
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    _, err = _review_image(job, file)
    if err:
        return err
    raw_dir = DATA_DIR / "raw" / job.name
    try:
        entry = crop_fractions(raw_dir, file, body.x, body.y, body.w, body.h)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except OSError as exc:
        return JSONResponse({"error": f"无法读取图片：{exc}"}, status_code=400)
    job.emit({"type": "log",
              "message": f"✂ 裁剪 {file}: {entry['from_size'][0]}×{entry['from_size'][1]}"
                         f" → {entry['size'][0]}×{entry['size'][1]}"
                         f"（原图备份在 _original/）"})
    return {"ok": True, "file": file, "size": entry["size"],
            "from_size": entry["from_size"], "orig_size": entry["orig_size"],
            "bucket": _job_bucket(job, entry["size"][0], entry["size"][1])}


@app.delete("/api/jobs/{job_id}/review/{file}/crop")
def restore_review_item(job_id: str, file: str):
    with _DATASET_WRITE_LOCK:
        return _restore_review_item_unlocked(job_id, file)


def _restore_review_item_unlocked(job_id: str, file: str):
    """Undo the crop on one image: copy the pristine original back."""
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    _, err = _review_image(job, file)
    if err:
        return err
    raw_dir = DATA_DIR / "raw" / job.name
    try:
        entry = restore_image(raw_dir, file)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    job.emit({"type": "log",
              "message": f"已恢复 {file} 原图（{entry['size'][0]}×{entry['size'][1]}）"})
    return {"ok": True, "file": file, "size": entry["size"], "restored": True}


class JobPresetBody(BaseModel):
    preset: str = Field(default="", max_length=32)


@app.post("/api/jobs/{job_id}/preset")
def set_job_preset(job_id: str, body: JobPresetBody):
    """Change the training-base preset while the job waits at the review gate.

    The preset is normally locked at job creation (the collect form is disabled
    while a job is active), which left no way to pick or fix it during review.
    It drives the bucket the crop tool suggests, the geometry pass before
    captioning and the generated kohya config; "" turns those stages off.
    """
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    preset = body.preset.strip().lower()
    if preset and not preset_is_known(preset):
        return JSONResponse(
            {"error": f"未知训练底座预设: {body.preset}（可选 "
                      f"{'、'.join(p['id'] for p in preset_list())}）"},
            status_code=400)
    if job.cfg is not None:
        job.cfg.preset = preset
    else:
        job.params["preset"] = preset
    label = next((p["label"] for p in preset_list() if p["id"] == preset), "不启用")
    job.emit({"type": "log",
              "message": f"训练底座预设改为「{label}」"
                         f"（审核通过后按它做几何整理并生成训练包）"})
    job.save()
    return {"ok": True, "preset": preset}


_FRAME_FILE_RE = re.compile(r"^[\w\-]+\.(webm|mp4|mov|m4v)$", re.I)

# cached video poster frames, kept beside the raw files (never listed as media)
_THUMB_DIR = ".thumbs"


class FramesBody(BaseModel):
    frames: list[str] = Field(min_length=1, max_length=16)


@app.post("/api/jobs/{job_id}/review/{file}/frames")
def extract_video_frames(job_id: str, file: str, body: FramesBody):
    """Save browser-captured frames of a review video as new image items.

    Each frame is a data URL produced by the client's canvas. The video
    itself is parked in _rejected once its frames are extracted; the frames
    enter the review as ordinary images (adopt or reject them there).
    """
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    if not _FRAME_FILE_RE.match(file or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    raw_dir = DATA_DIR / "raw" / job.name
    video = raw_dir / file
    if not video.is_file():
        return JSONResponse({"error": "not found"}, status_code=404)
    if (raw_dir / "_rejected" / file).exists():
        return JSONResponse({"error": "_rejected/ 中已有同名文件，未移动任何内容"},
                            status_code=409)

    vmeta = next((r for r in _meta_rows(raw_dir) if r.get("file") == file), {})
    saved = []
    stem = Path(file).stem
    for i, data_url in enumerate(body.frames):
        header, _, b64 = data_url.partition(",")
        ext = ".jpg" if "image/jpeg" in header else ".png" if "image/png" in header else ""
        if not ext or not b64:
            continue
        try:
            raw = base64.b64decode(b64)
        except Exception:
            continue
        if len(raw) < 2048 or len(raw) > 20 * 1024 * 1024:
            continue
        fname = f"{stem}_f{i}{ext}"
        n = 0
        while (raw_dir / fname).exists():
            n += 1
            fname = f"{stem}_f{i}_{n}{ext}"
        (raw_dir / fname).write_bytes(raw)
        with (raw_dir / "meta.jsonl").open("a") as fh:
            fh.write(json.dumps({
                "post_id": f"{file}:{fname}", "file": fname, "url": "",
                "tags": vmeta.get("tags", []), "rating": vmeta.get("rating", ""),
                "md5": hashlib.md5(raw).hexdigest(), "dhash": "",
                "width": 0, "height": 0,
                "source": vmeta.get("source") or file.split("_", 1)[0],
                "media": "image",
            }) + "\n")
        saved.append(fname)
        if job.review_files is not None:
            job.review_files.append(fname)
    if not saved:
        return JSONResponse({"error": "没有有效的截帧数据"}, status_code=400)
    if job.review_files is not None and file in job.review_files:
        job.review_files.remove(file)
    _park_media(raw_dir, file)
    _invalidate_raw_derivatives(raw_dir, [file])
    job.emit({"type": "log",
              "message": f"视频 {file} 截取 {len(saved)} 帧进入审核（视频已排除）"})
    return {"ok": True, "frames": saved}


def _park_media(raw_dir: Path, file: str):
    """Move one raw media file out of the review set into _rejected/."""
    reject_dir = raw_dir / "_rejected"
    reject_dir.mkdir(exist_ok=True)
    src = raw_dir / file
    if src.exists():
        if (reject_dir / file).exists():
            raise FileExistsError(reject_dir / file)
        src.rename(reject_dir / file)


def _restore_media(raw_dir: Path, file: str):
    """Move one parked file back without ever replacing an active file."""
    src = raw_dir / "_rejected" / file
    dst = raw_dir / file
    if dst.exists():
        raise FileExistsError(dst)
    # hardlink + unlink is atomic and fails rather than overwriting dst on POSIX
    dst.hardlink_to(src)
    src.unlink()


def _store_extracted_frames(job: Job, raw_dir: Path, file: str,
                            images: list[bytes]) -> list[str]:
    """Save extracted stills as review image items; park the source video."""
    vmeta = next((r for r in _meta_rows(raw_dir) if r.get("file") == file), {})
    stem = Path(file).stem
    saved = []
    for i, raw in enumerate(images):
        fname = f"{stem}_f{i}.jpg"
        n = 0
        while (raw_dir / fname).exists():
            n += 1
            fname = f"{stem}_f{i}_{n}.jpg"
        (raw_dir / fname).write_bytes(raw)
        with (raw_dir / "meta.jsonl").open("a") as fh:
            fh.write(json.dumps({
                "post_id": f"{file}:{fname}", "file": fname, "url": "",
                "tags": vmeta.get("tags", []), "rating": vmeta.get("rating", ""),
                "md5": hashlib.md5(raw).hexdigest(), "dhash": "",
                "width": 0, "height": 0,
                "source": vmeta.get("source") or file.split("_", 1)[0],
                "media": "image",
            }) + "\n")
        saved.append(fname)
        if job.review_files is not None:
            job.review_files.append(fname)
    if job.review_files is not None and file in job.review_files:
        job.review_files.remove(file)
    _park_media(raw_dir, file)
    return saved


def _ffprobe_duration(path: Path) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)],
            timeout=30, capture_output=True, check=True)
        return float(r.stdout.strip())
    except Exception:
        return None


def _video_poster(raw_dir: Path, video: Path) -> bytes | None:
    """One cached JPEG still from a video, extracted with ffmpeg.

    The review grid shows these instead of live `<video>` elements: a page
    with dozens of videos opens one connection per video, but a browser only
    runs a handful per host, so most of them never load and look unplayable.
    ffmpeg grabs a frame ~12% in, which is more representative than the first
    frame. Best-effort: None without ffmpeg.
    """
    cache = raw_dir / _THUMB_DIR / f"{video.stem}.jpg"
    if cache.is_file():
        try:
            return cache.read_bytes()
        except OSError:
            return None
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    duration = _ffprobe_duration(video) or 0.0
    seek = duration * 0.12 if duration > 1.0 else 0.0
    for at in ((seek, 0.0) if seek else (0.0,)):
        try:
            r = subprocess.run(
                [ffmpeg, "-y", "-loglevel", "error", "-ss", f"{at:.3f}",
                 "-i", str(video), "-frames:v", "1", "-vf", "scale=480:-2",
                 "-q:v", "4", "-f", "mjpeg", "-"],
                timeout=60, capture_output=True, check=True)
        except Exception:
            continue
        if len(r.stdout) > 1024:
            try:
                cache.parent.mkdir(exist_ok=True)
                cache.write_bytes(r.stdout)
            except OSError:
                pass
            return r.stdout
    return None


@app.get("/api/jobs/{job_id}/review/{file}/thumb")
def review_video_thumb(job_id: str, file: str):
    """Poster frame for a review video (cached on disk after the first hit)."""
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    if not _FRAME_FILE_RE.match(file or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    raw_dir = DATA_DIR / "raw" / job.name
    video = raw_dir / file
    if not video.is_file() or video.suffix.lower() not in fetch.VIDEO_EXTS:
        return JSONResponse({"error": "not found"}, status_code=404)
    data = _video_poster(raw_dir, video)
    if not data:
        return JSONResponse({"error": "服务器无法生成视频封面（需要 ffmpeg）"}, status_code=503)
    return Response(content=data, media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=600"})


class EvenFramesBody(BaseModel):
    count: int = Field(default=6, ge=1, le=16)


@app.post("/api/jobs/{job_id}/review/{file}/frames/even")
def extract_even_frames(job_id: str, file: str, body: EvenFramesBody):
    """Server-side frame sampling for videos the browser cannot decode.

    Extracts `count` evenly-spaced stills with ffmpeg; the video is parked
    like in the manual flow. Works without any browser codec support.
    """
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    if not _FRAME_FILE_RE.match(file or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    raw_dir = DATA_DIR / "raw" / job.name
    video = raw_dir / file
    if not video.is_file():
        return JSONResponse({"error": "not found"}, status_code=404)
    if (raw_dir / "_rejected" / file).exists():
        return JSONResponse({"error": "_rejected/ 中已有同名文件，未移动任何内容"},
                            status_code=409)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return JSONResponse({"error": "服务器未安装 ffmpeg，无法服务器截帧"}, status_code=503)
    duration = _ffprobe_duration(video)
    if not duration or duration <= 0:
        return JSONResponse({"error": "无法读取视频时长（文件可能损坏）"}, status_code=400)

    images = []
    for i in range(body.count):
        t = duration * (i + 0.5) / body.count
        try:
            r = subprocess.run(
                [ffmpeg, "-y", "-loglevel", "error", "-ss", f"{t:.3f}",
                 "-i", str(video), "-frames:v", "1", "-q:v", "2", "-f", "mjpeg", "-"],
                timeout=60, capture_output=True, check=True)
            if len(r.stdout) > 2048:
                images.append(r.stdout)
        except Exception:
            continue
    if not images:
        return JSONResponse({"error": "ffmpeg 截帧失败"}, status_code=500)
    saved = _store_extracted_frames(job, raw_dir, file, images)
    job.emit({"type": "log",
              "message": f"视频 {file} 服务器匀速截取 {len(saved)} 帧进入审核（视频已排除）"})
    return {"ok": True, "frames": saved}


@app.post("/api/jobs/{job_id}/park")
def park_job(job_id: str):
    """Shelve a job waiting at the review gate, keeping everything it fetched.

    The collect form stays locked while a job is connected, so without this the
    only way to start another collection was 放弃任务 — which reads as losing
    the batch. A parked job keeps its files, round, deleted/cropped state and
    config; the gallery card offers 继续审核, which resumes it in place through
    the same dormant/skip_fetch path a restart uses.
    """
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    if job.status != "review":
        return JSONResponse({"error": "只能在审核阶段暂存任务"}, status_code=400)
    job.parked = True
    # a dormant job has no thread waiting on the gate; a live one wakes up and
    # returns through the parked branch (no files touched either way)
    job.review_event.set()
    job.save()
    return {"ok": True}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    if job.status != "review":
        return JSONResponse({"error": "只能在审核阶段取消任务"}, status_code=400)
    job.canceled = True
    job.review_event.set()
    # Mark it canceled right here: a dormant job restored after a restart has no
    # thread waiting on the gate, and a running one would only notice a moment
    # later — either way the UI's next call (delete / discard) must not see it
    # as still active.
    job.status = "canceled"
    job.dormant = False
    job.emit({"type": "canceled", "message": "任务已在审核阶段取消"})
    job.save()
    return {"ok": True}


@app.websocket("/ws/jobs/{job_id}")
async def job_ws(ws: WebSocket, job_id: str):
    job = manager.jobs.get(job_id)
    if not job:
        await ws.close(code=4404)
        return
    await ws.accept()
    sent = 0
    try:
        while True:
            snap = job.snapshot(sent)
            for ev in snap["events"]:
                await ws.send_json(ev)
            sent = snap["next"]
            if job.status in {"done", "error", "canceled"} and sent >= len(job.events):
                await ws.send_json({"type": "end", "status": job.status})
                break
            await asyncio.sleep(0.5)
    except WebSocketDisconnect:
        pass


@app.websocket("/ws/agent/{session_id}")
async def agent_ws(ws: WebSocket, session_id: str):
    """Stream one agent transcript. Reconnects always receive a full snapshot."""
    if not _agent_request_allowed(ws.client.host if ws.client else None):
        await ws.close(code=4403)
        return
    session = _agent_session(session_id)
    if session is None:
        await ws.close(code=4404)
        return
    try:
        listener = agent_manager.subscribe(session_id)
    except (KeyError, ValueError):
        await ws.close(code=4404)
        return
    await ws.accept()
    try:
        await ws.send_json({"type": "session", "session": session})
        while True:
            try:
                event = await asyncio.to_thread(listener.get, True, 15.0)
            except queue.Empty:
                await ws.send_json({"type": "ping"})
                continue
            await ws.send_json(event)
    except WebSocketDisconnect:
        pass
    finally:
        agent_manager.unsubscribe(session_id, listener)


# ---------------- dataset gallery CRUD ----------------

from fastapi import UploadFile, File, Form

from ldp.caption import CaptionClient
from ldp import __version__

_NAME_RE = re.compile(r"^[\w\u4e00-\u9fff\-]+$")
_IMAGE_EXT_ALTERNATION = "|".join(
    re.escape(ext.lstrip(".")) for ext in sorted(IMAGE_EXTS))
_FILE_RE = re.compile(rf"^[\w\-]+\.({_IMAGE_EXT_ALTERNATION})$", re.I)
_NUMBERED_ITEM_RE = re.compile(r"^(\d{4})\.")
_DATASET_WRITE_LOCK = threading.RLock()


def _dataset_dir(name: str) -> Path | None:
    if not _NAME_RE.match(name or ""):
        return None
    d = DATA_DIR / "dataset" / name
    return d if d.is_dir() else None


def _load_items(d: Path) -> list[dict]:
    """items.json is the manifest; fall back to scanning for legacy datasets."""
    items_path = d / "items.json"
    if items_path.exists():
        try:
            return json.loads(items_path.read_text())
        except ValueError:
            pass
    items = []
    for img in sorted(p for p in d.iterdir()
                      if p.is_file() and p.suffix.lower() in IMAGE_EXTS):
        txt = img.with_suffix(".txt")
        caption = txt.read_text().strip() if txt.exists() else ""
        items.append({"file": img.name, "src": None, "tags": [],
                      "caption": caption, "captioned": bool(caption)})
    return items


def _pending_raw_files(raw_dir: Path, items: list[dict]) -> list[str]:
    """Top-level raw images that have no ``src`` entry in items.json.

    Deliberately cheap: one directory listing plus the manifest's ``src`` set.
    No image is opened and no derivative is inspected. Reclaim/derivative
    folders (``_rejected``, ``_original``, ``_hr``, ``_hr_src``, ``_norm`` …)
    are subdirectories, so iterating only direct children excludes them.
    """
    if not raw_dir.is_dir():
        return []
    known_src = {str(item.get("src")) for item in items if item.get("src")}
    return sorted(
        path.name for path in raw_dir.iterdir()
        if path.is_file()
        and path.suffix.lower() in IMAGE_EXTS
        and path.name not in known_src
    )


def _pending_sync(raw_dir: Path, items: list[dict]) -> dict:
    files = _pending_raw_files(raw_dir, items)
    return {"count": len(files), "files": files}


def _dataset_source_audit(raw_dir: Path, items: list[dict]) -> dict:
    """Compare an assembled dataset's sources with the active raw set.

    Additions are reported by ``pending_sync``; deletions/rejections from raw
    and changed effective pixels (crop/upscale) make existing assembled items
    stale. These are advisory signals: callers never use them to block edits.
    """
    if not raw_dir.is_dir():
        return {"needs_rebuild": False, "stale": False, "stale_reason": "",
                "missing_from_raw": [], "rejected_raw": [], "pending_count": 0}
    active = _raw_image_names(raw_dir)
    pending = _pending_raw_files(raw_dir, items)
    missing: list[str] = []
    rejected: list[str] = []
    for item in items:
        src = str(item.get("src") or "")
        if not src or src in active:
            continue
        missing.append(src)
        if (raw_dir / "_rejected" / src).is_file():
            rejected.append(src)
    missing = sorted(set(missing))
    rejected = sorted(set(rejected))
    stale_items = [str(item.get("file") or "") for item in items if item.get("stale")]
    reasons = []
    if pending:
        reasons.append(f"{len(pending)} 张原图尚未同步")
    if missing:
        reasons.append(f"{len(missing)} 张数据集图片已从原图移出")
    if stale_items:
        reasons.append(f"{len(stale_items)} 张图片像素已变更")
    needs_rebuild = bool(pending or missing or stale_items)
    return {
        "needs_rebuild": needs_rebuild,
        "stale": needs_rebuild,
        "stale_reason": "；".join(reasons),
        "missing_from_raw": missing,
        "rejected_raw": rejected,
        "pending_count": len(pending),
    }


def _invalidate_raw_derivatives(raw_dir: Path, names: list[str]) -> list[str]:
    """Discard derivatives and reset crop completion for changed raw images."""
    dropped = discard_derivatives(raw_dir, names)
    state = read_crop_state(raw_dir)
    files = state.get("files") if isinstance(state.get("files"), dict) else {}
    changed = False
    for name in names:
        if name in files:
            files.pop(name, None)
            changed = True
    if changed or dropped:
        state["files"] = files
        state["done"] = False
        try:
            write_crop_state(raw_dir, state)
        except OSError:
            pass
    return dropped


def _dataset_counts(items: list[dict]) -> dict:
    captioned = sum(1 for item in items if item.get("captioned"))
    return {"images": len(items), "captioned": captioned,
            "uncaptioned": len(items) - captioned}


def _dataset_trigger(name: str) -> str:
    """The dataset's explicitly declared trigger, or an empty string.

    Captions are model context for prompt generation, not an implicit
    trigger: using the first caption here would leak a dataset caption into
    the user's preview prompts.
    """
    d = _dataset_dir(name)
    if d is not None:
        try:
            info = json.loads((d / "dataset_info.json").read_text())
        except (OSError, ValueError):
            info = {}
        if isinstance(info, dict):
            cfg = info.get("cfg") if isinstance(info.get("cfg"), dict) else {}
            trigger = str(info.get("trigger") or cfg.get("trigger") or "").strip()
            if trigger:
                return trigger
    raw = DATA_DIR / "raw" / name
    try:
        job = json.loads((raw / "job.json").read_text())
    except (OSError, ValueError):
        job = {}
    cfg = job.get("cfg") if isinstance(job.get("cfg"), dict) else {}
    trigger = str(job.get("trigger") or cfg.get("trigger") or "").strip()
    if trigger:
        return trigger
    try:
        raw_info = json.loads((raw / "dataset_info.json").read_text())
    except (OSError, ValueError):
        raw_info = {}
    if isinstance(raw_info, dict):
        raw_cfg = raw_info.get("cfg") if isinstance(raw_info.get("cfg"), dict) else {}
        trigger = str(raw_info.get("trigger") or raw_cfg.get("trigger") or "").strip()
        if trigger:
            return trigger
    for marker in (raw / "t2i.json", raw / "i2i.json"):
        if not marker.is_file():
            continue
        try:
            data = json.loads(marker.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        marker_cfg = data.get("cfg") if isinstance(data.get("cfg"), dict) else {}
        trigger = str(data.get("trigger") or marker_cfg.get("trigger") or "").strip()
        if trigger:
            return trigger
    return ""


def _dataset_scheme(name: str) -> str:
    """The recorded scheme for a dataset/collection, or blank for legacy data."""
    candidates = []
    d = _dataset_dir(name)
    if d is not None:
        try:
            candidates.append(json.loads((d / "dataset_info.json").read_text()))
        except (OSError, ValueError):
            pass
    raw = DATA_DIR / "raw" / name
    for path in (raw / "job.json", raw / "t2i.json", raw / "i2i.json",
                 raw / "dataset_info.json"):
        if path.is_file():
            try:
                candidates.append(json.loads(path.read_text()))
            except (OSError, ValueError):
                continue
    for data in candidates:
        if not isinstance(data, dict):
            continue
        cfg = data.get("cfg") if isinstance(data.get("cfg"), dict) else {}
        value = scheme_mod.normalize(str(data.get("scheme") or cfg.get("scheme") or ""))
        if value:
            return value
    return ""


SERIES_MAX_LENGTH = 64


def _clean_series(value: object) -> str:
    """Series is display-only metadata; never let it become a path."""
    return value.strip() if isinstance(value, str) else ""


def _series_from_metadata(data: object) -> str:
    if not isinstance(data, dict):
        return ""
    cfg = data.get("cfg") if isinstance(data.get("cfg"), dict) else {}
    params = data.get("params") if isinstance(data.get("params"), dict) else {}
    for value in (data.get("series"), cfg.get("series"), params.get("series")):
        series = _clean_series(value)
        if series:
            return series
    return ""


def _validate_series_input(value: str | None) -> tuple[str, str]:
    """Return ``(normalized, error)``; blank clears the grouping."""
    raw = value if isinstance(value, str) else ""
    if any(ord(ch) < 32 or 127 <= ord(ch) <= 159 or ch in "\u2028\u2029"
           for ch in raw):
        return "", "系列名称不能包含换行或控制字符"
    series = _clean_series(value)
    if not series:
        return "", ""
    if len(series) > SERIES_MAX_LENGTH:
        return "", f"系列名称最多 {SERIES_MAX_LENGTH} 个字符"
    if "/" in series or "\\" in series or ".." in series:
        return "", "系列名称不能包含 /、\\ 或 .."
    return series, ""


def _job_series(job: Job) -> str:
    if job.cfg is not None and job.cfg.series:
        return _clean_series(job.cfg.series)
    return _clean_series((job.params or {}).get("series"))


def _dataset_series(name: str) -> str:
    """Read the library series from assembled metadata, then raw markers."""
    paths: list[Path] = []
    d = _dataset_dir(name)
    if d is not None:
        paths.append(d / "dataset_info.json")
    if _NAME_RE.fullmatch(name or ""):
        raw = DATA_DIR / "raw" / name
        paths.extend((raw / "job.json", raw / "dataset_info.json",
                      raw / "t2i.json", raw / "i2i.json"))
    for path in paths:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        series = _series_from_metadata(data)
        if series:
            return series
    for job in manager.jobs.values():
        if _job_name(job) == name and job.status in ACTIVE_STATUSES:
            series = _job_series(job)
            if series:
                return series
    return ""


def _write_metadata_series(path: Path, series: str, *, create: bool = False) -> None:
    if not path.is_file() and not create:
        return
    try:
        data = json.loads(path.read_text()) if path.is_file() else {}
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    for key in ("cfg", "params"):
        nested = data.get(key)
        if isinstance(nested, dict):
            if series:
                nested["series"] = series
            else:
                nested.pop("series", None)
    if series:
        data["series"] = series
    else:
        data.pop("series", None)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _set_dataset_series(name: str, series: str, *, update_jobs: bool = True) -> None:
    """Persist display-only series metadata without touching raw/dataset paths."""
    series = _clean_series(series)
    d = _dataset_dir(name)
    if d is not None:
        _write_metadata_series(d / "dataset_info.json", series, create=True)
    if _NAME_RE.fullmatch(name or ""):
        raw = DATA_DIR / "raw" / name
        if raw.is_dir():
            _write_metadata_series(raw / "dataset_info.json", series,
                                   create=bool(series))
            for filename in ("job.json", "t2i.json", "i2i.json"):
                _write_metadata_series(raw / filename, series)
    if update_jobs:
        for job in manager.jobs.values():
            if _job_name(job) != name:
                continue
            if job.cfg is not None:
                job.cfg.series = series
            if isinstance(job.params, dict):
                if series:
                    job.params["series"] = series
                else:
                    job.params.pop("series", None)
            job.save()


def _apply_series_to_dataset_info(out_dir: Path, series: str) -> None:
    if not series:
        return
    info_path = out_dir / "dataset_info.json"
    if not info_path.is_file():
        return
    try:
        info = json.loads(info_path.read_text())
    except (OSError, ValueError):
        info = {}
    if not isinstance(info, dict):
        info = {}
    info["series"] = series
    info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2))


def _with_dataset_trigger(body: dict) -> dict:
    """Make every training preview prompt start with the dataset trigger."""
    # An explicit list is the caller's final prompt text.  Do not prepend a
    # trigger or dataset instruction to it; singular sample_prompt keeps the
    # legacy convenience behaviour.
    if body.get("sample_prompts") is not None:
        return body
    name = str(body.get("name") or body.get("dataset") or "")
    if not scheme_mod.uses_trigger(_dataset_scheme(name)):
        return body
    trigger = _dataset_trigger(name)
    if not trigger:
        return body
    raw = body.get("sample_prompts")
    if raw is None:
        raw = body.get("sample_prompt")
    prompts = prompts_for_trigger(raw, trigger)
    if not prompts:
        return body
    return {**body, "sample_prompt": "\n".join(prompts), "sample_prompts": prompts}


def _resolved_enqueue_body(body: dict) -> dict:
    """Apply the explicit trigger rule and resolve mode/control once.

    Both the public queue endpoint and the workflow enqueue callback use this
    helper so an i2i dataset cannot silently become a t2i run.
    """
    payload = _with_dataset_trigger(body)
    name = str(payload.get("name") or payload.get("dataset") or "")
    mode, control = train_mode_mod.resolve(
        _dataset_dir(name), name,
        train_mode=str(payload.get("train_mode") or "auto"),
        control_dataset=str(payload.get("control_dataset") or ""),
    )
    return {**payload, "train_mode": mode, "control_dataset": control}


KNOWN_OVERRIDE_KEYS = {
    "FAMILY_PRECISION", "OPTIMIZER_TYPE", "LEARNING_RATE", "NETWORK_DIM",
    "NETWORK_ALPHA", "SAVE_EVERY_N_EPOCHS", "COMPILE_BLOCKS", "BLOCKS_SWAP",
    "GRADIENT_ACCUMULATION", "STAGE_MP", "MASKED_TRAINING", "FAMILY_KIND",
    "FAMILY_EDIT", "FAMILY_EDIT_DIR", "FAMILY_EDIT_CAPTION",
    "FAMILY_EDIT_PICTURES", "LORA_NAME", "MAX_TRAIN_EPOCHS", "TRAIN_SUBFOLDERS",
    "DATASET_CAPTION_EXT", "ENABLE_BUCKET", "SAMPLE_ENABLED", "DATASET_MEGAPIXELS",
    "SAMPLE_PROMPT", "SAMPLE_CFG_SCALE", "SAMPLE_HEIGHT", "SAMPLE_WIDTH",
    "SAMPLE_STEPS", "SAMPLE_SEED", "FAMILY_TURBO_ON", "FAMILY_TURBO_STRENGTH",
}


def _dataset_image_count(name: str) -> int:
    directory = _dataset_dir(name)
    if directory is None:
        return 0
    try:
        info = json.loads((directory / "dataset_info.json").read_text())
    except (OSError, ValueError):
        info = {}
    if isinstance(info, dict):
        try:
            images = int(info.get("images") or 0)
        except (TypeError, ValueError):
            images = 0
        if images > 0:
            return images
    return len(_load_items(directory))


def _override_preview(job: dict) -> tuple[dict, list[str], list[str]]:
    """Which overrides the Fizgig family actually understands."""
    overrides = job.get("overrides") if isinstance(job.get("overrides"), dict) else {}
    if not overrides:
        return {}, [], []
    try:
        cfg = load_config(DATA_DIR)
        if not cfg.get("url"):
            raise FizgigError("尚未连接 Fizgig")
        schema = FizgigClient(cfg["url"], cfg["proxy_token"],
                              password=cfg.get("password", ""),
                              timeout=5.0).schema()
    except Exception as exc:  # noqa: BLE001 - enqueue still works offline
        applied = {}
        unknown = []
        invalid = []
        invalid_warnings = []
        for key, value in overrides.items():
            if key not in KNOWN_OVERRIDE_KEYS:
                unknown.append(key)
                continue
            if value is None:
                continue
            try:
                applied[key] = normalize_known_override(key, value)
            except ValueError as exc:
                invalid.append(key)
                invalid_warnings.append(f"overrides 取值无效，已忽略：{key}（{exc}）")
        ignored = unknown + invalid
        warnings = [f"Fizgig 暂不可达，overrides 将在启动时再校验：{exc}"]
        if unknown:
            warnings.append(f"未知 overrides 已忽略：{', '.join(unknown)}")
        warnings += invalid_warnings
        return applied, ignored, warnings
    family = family_by_key(schema, str(job.get("family") or "krea2"))
    if family is None:
        return {}, list(overrides), [
            f"未知训练系列 {job.get('family')!r}，overrides 已忽略"]
    return resolve_train_overrides(family, overrides)


def _training_estimate(job: dict) -> tuple[dict, dict]:
    """A cheap pre-queue estimate; the live run replaces it with real progress."""
    images = _dataset_image_count(str(job.get("name") or ""))
    try:
        epochs = max(1, int(job.get("epochs") or 1))
    except (TypeError, ValueError):
        epochs = 1
    try:
        megapixels = float(job.get("megapixels") or 1.0)
    except (TypeError, ValueError):
        megapixels = 1.0
    total_steps = max(0, images) * epochs
    plan = vram_estimate.plan_for_job(job)
    try:
        config = modal_runtime.launch_config()
    except Exception:  # noqa: BLE001 - estimate must never block enqueue
        config = {}
    current = gpu_catalog.head(str(config.get("gpu") or "")) or gpu_catalog.FALLBACK_GPU
    allowed = config.get("allowed_gpus") or list(gpu_catalog.DEFAULT_ALLOWED)
    if config.get("configured") and config.get("auto_gpu", True) and plan.get("known"):
        gpu_id = gpu_catalog.pick(float(plan["need_gb"]), allowed) or current
    else:
        gpu_id = current
    entry = gpu_catalog.gpu(gpu_id)
    usd_per_hour = entry.usd_per_hour if entry else 0.0
    vram_gb = entry.vram_gb if entry else 0.0
    sec_per_step = (round(7.5 * max(0.25, megapixels) * (0.8 / usd_per_hour), 2)
                    if usd_per_hour else 0.0)
    eta_seconds = int(round(total_steps * sec_per_step)) if sec_per_step else 0
    usd_estimate = round(eta_seconds / 3600 * usd_per_hour, 2) if usd_per_hour else 0.0
    need_gb = plan.get("need_gb")
    resource_plan = {
        **plan,
        "gpu": gpu_id,
        "vram_gb": vram_gb,
        "usd_per_hour": usd_per_hour,
        "fits": bool(need_gb is not None and vram_gb
                     and gpu_catalog.usable_gb(gpu_id) >= float(need_gb)),
    }
    return ({"total_steps": total_steps, "sec_per_step": sec_per_step,
             "eta_seconds": eta_seconds, "usd_estimate": usd_estimate},
            resource_plan)


def _enqueue_enrichment(job: dict) -> dict:
    estimate, resource_plan = _training_estimate(job)
    applied, ignored, warnings = _override_preview(job)
    return {
        "resolved_lora_name": str(job.get("lora_name") or job.get("target_lora") or ""),
        "overrides_applied": applied,
        "overrides_ignored": ignored,
        "estimate": estimate,
        "resource_plan": resource_plan,
        "enqueue_warnings": warnings,
    }


def _conflict_texts(values: Any) -> list[str]:
    """Normalise Fizgig's plan problems/conflicts into readable strings."""
    if not values:
        return []
    if isinstance(values, (str, dict)):
        values = [values]
    texts: list[str] = []
    for value in values:
        if isinstance(value, dict):
            text = str(value.get("message") or value.get("error") or value.get("code") or "")
        else:
            text = str(value)
        if text:
            texts.append(text)
    return texts


def _dataset_toml_preview(folder: str, megapixels: str, control_dir: str = "") -> str:
    """A local preview of Fizgig's dataset toml when /api/plan omits it."""
    try:
        area = float(str(megapixels or "")) * 1_000_000
    except (TypeError, ValueError):
        area = 0.0
    side = int((int(area ** 0.5) // 16) * 16) if area > 0 else 0
    lines = []
    if side:
        lines.append(f"resolution = [{side}, {side}]")
    if folder:
        lines.append(f'image_directory = "{folder}"')
    if control_dir:
        lines.append(f'control_directory = "{control_dir}"')
    return "\n".join(lines)


def _dry_run_enqueue(payload: dict, sample: dict) -> dict:
    """Resolve an enqueue body without creating a queue row."""
    name = str(payload.get("name") or "").strip()
    if not training_queue.dataset_ready(name):
        raise ValueError("数据集还没有组装完成")
    strategy = str(payload.get("strategy") or "test")
    if strategy not in {"test", "formal"}:
        raise ValueError("strategy 只能是 test 或 formal")
    test = strategy == "test"
    on_conflict = str(payload.get("on_conflict") or "fail")
    resolution = training_queue.resolve_lora_name(
        str(payload.get("lora_name") or name), test=test,
        on_conflict=on_conflict, raise_on_fail=False,
    )
    target = resolution["resolved_target_lora"]
    lora_name = resolution["resolved_lora_name"]
    epochs = int(payload.get("test_epochs") or (2 if test else payload.get("epochs") or 12))
    megapixels = str(payload.get("test_megapixels") or
                     ("0.25" if test else payload.get("megapixels") or "1.0"))
    remote_dir = (f"/mnt/fizgig/datasets/sample_refs/{name}"
                  if sample.get("explicit") and sample.get("refs") else "")
    resolved = [dict(item) for item in sample.get("resolved_sample_references") or []]
    if remote_dir:
        for item in resolved:
            item["remote"] = f"{remote_dir}/{item['ref']}" if item.get("ref") else ""
    prompts = list(sample.get("prompts") or []) if sample.get("explicit") else []
    preview = {
        "id": "dry_run",
        "name": name,
        "strategy": strategy,
        "status": "dry_run",
        "family": str(payload.get("family") or "krea2"),
        "target_lora": target,
        "lora_name": lora_name,
        "requested_lora_name": resolution["requested_lora_name"],
        "on_conflict": resolution["on_conflict"],
        "conflict_details": resolution["conflict_details"],
        "lora_resolution": resolution,
        "overwrite": resolution["overwrite"],
        "epochs": epochs,
        "megapixels": megapixels,
        "formal_epochs": int(payload.get("formal_epochs") or payload.get("epochs") or 12),
        "formal_megapixels": str(payload.get("formal_megapixels") or
                                 payload.get("megapixels") or "1.0"),
        "preset": str(payload.get("preset") or ""),
        "train_mode": str(payload.get("train_mode") or "t2i"),
        "control_dataset": str(payload.get("control_dataset") or ""),
        "edit_instruction": str(payload.get("edit_instruction") or ""),
        "sample_prompts": prompts if prompts else payload.get("sample_prompts") or [],
        "sample_prompt": "\n".join(prompts) if prompts else str(payload.get("sample_prompt") or ""),
        "sample_prompts_exact": prompts if prompts else None,
        "sample_reference_dataset": str(sample.get("sample_reference_dataset") or ""),
        "sample_reference_dir": str(sample.get("sample_reference_dir") or ""),
        "sample_references": list(sample.get("sample_references") or []),
        "sample_pairing": str(sample.get("sample_pairing") or "first_only"),
        "sample_use_ref_captions": bool(sample.get("sample_use_ref_captions")),
        "sample_max_outputs": int(sample.get("sample_max_outputs") or 12),
        "sample_every_n_epochs": int(sample.get("sample_every_n_epochs") or 0),
        "sample_outputs_per_epoch": int(sample.get("sample_outputs_per_epoch") or 0),
        "resolved_sample_references": resolved,
        "sample_warnings": list(sample.get("sample_warnings") or []),
        "sample_refs_remote_dir": remote_dir,
        "sample_refs_uploaded": 0,
        "sample_refs_bytes": 0,
        "sample_refs_cached": False,
        "overrides": payload.get("overrides") if isinstance(payload.get("overrides"), dict) else {},
    }
    cache_state: dict = {}
    try:
        cache_state = _ensure_fizgig_dataset(
            name,
            control_dataset=(str(preview["control_dataset"] or "")
                             if preview["train_mode"] == "i2i" else ""),
            upload=False,
        )
    except Exception as exc:  # noqa: BLE001 - dry_run still reports local facts
        cache_state = {"dataset_cached": False, "dataset_uploaded": None,
                       "dataset_cache_error": str(exc)}
    preview.update({key: cache_state.get(key) for key in (
        "dataset_cached", "dataset_fingerprint", "dataset_remote",
        "control_dataset_cached", "control_dataset_fingerprint",
        "control_dataset_remote", "dataset_cache_error")})
    preview["dataset_uploaded"] = None
    enrichment = _enqueue_enrichment(preview)
    warnings = (list(sample.get("sample_warnings") or [])
                + list(enrichment["enqueue_warnings"] or [])
                + list(resolution.get("warnings") or []))
    plan: dict = {}
    plan_error: dict | None = None
    dataset_toml = ""
    client: FizgigClient | None = None
    try:
        cfg = load_config(DATA_DIR)
        if cfg.get("url"):
            client = FizgigClient(cfg["url"], cfg["proxy_token"],
                                  password=cfg.get("password", ""), timeout=10.0)
            schema = client.schema()
            remote_payload = client.datasets()
            remote_datasets = (remote_payload.get("datasets") or []
                               if isinstance(remote_payload, dict) else [])
            remote = next((item for item in remote_datasets
                           if isinstance(item, dict) and item.get("name") == name), None)
            folder = str((remote or {}).get("path") or f"/mnt/fizgig/datasets/{name}")
            control_dir = ""
            if preview["train_mode"] == "i2i" and preview["control_dataset"]:
                control = next((item for item in remote_datasets
                                if isinstance(item, dict)
                                and item.get("name") == preview["control_dataset"]), None)
                control_dir = str((control or {}).get("path")
                                  or f"/mnt/fizgig/datasets/{preview['control_dataset']}")
            if not dataset_toml:
                dataset_toml = _dataset_toml_preview(
                    folder, preview["megapixels"], control_dir)
            family, values = build_train_values(
                schema, preview["family"], lora_name=preview["lora_name"],
                epochs=preview["epochs"], megapixels=preview["megapixels"],
                preset=preview["preset"], sample_prompt=preview["sample_prompts"],
                train_mode=preview["train_mode"], edit_instruction=preview["edit_instruction"],
                edit_dir=control_dir or "control",
                overrides=preview["overrides"],
            )
            if remote_dir:
                values["SAMPLE_REFERENCE_DIR"] = remote_dir
                values["SAMPLE_PAIRING"] = preview["sample_pairing"]
                values["SAMPLE_MAX_OUTPUTS"] = str(preview["sample_max_outputs"])
                if resolved and resolved[0].get("remote"):
                    values["SAMPLE_REFERENCE"] = resolved[0]["remote"]
            if preview["sample_prompts_exact"] is not None:
                values["SAMPLE_PROMPT"] = "\n".join(preview["sample_prompts_exact"])
            plan = client.plan(preview["family"], values, folder)
            train_cmd = plan_train_cmd(plan)
            if train_cmd and not plan.get("train_cmd"):
                plan = {**plan, "train_cmd": train_cmd}
            warnings += list(plan.get("warnings") or [])
            raw_toml = plan.get("dataset_toml") or plan.get("toml")
            if isinstance(raw_toml, str):
                dataset_toml = raw_toml
            elif raw_toml:
                dataset_toml = json.dumps(raw_toml, ensure_ascii=False, indent=2)
    except Exception as exc:  # noqa: BLE001 - dry_run still reports local facts
        plan_error = {"code": "plan_failed", "message": str(exc)}
        warnings.append(f"dry_run 未生成 Fizgig plan：{exc}")
    conflicts: list[str] = [str(item.get("message") or "")
                            for item in resolution["conflict_details"]]
    conflict_details: list[dict] = list(resolution["conflict_details"])
    plan_conflicts = _conflict_texts(plan.get("conflicts") if isinstance(plan, dict) else [])
    plan_conflicts += _conflict_texts(plan.get("problems") if isinstance(plan, dict) else [])
    for message in plan_conflicts:
        if message not in conflicts:
            conflicts.append(message)
        if not any(item.get("message") == message for item in conflict_details):
            conflict_details.append({"code": "plan_conflict", "message": message})
    return {
        "ok": True,
        "dry_run": True,
        "would_queue": bool(resolution["would_queue"]),
        "preview": True,
        "job": preview,
        "train_mode": preview["train_mode"],
        "control_dataset": preview["control_dataset"],
        "resolved_lora_name": lora_name,
        "requested_lora_name": resolution["requested_lora_name"],
        "on_conflict": resolution["on_conflict"],
        "overwrite": resolution["overwrite"],
        "conflict_resolution": resolution,
        "overrides_applied": enrichment["overrides_applied"],
        "overrides_ignored": enrichment["overrides_ignored"],
        "resource_plan": enrichment["resource_plan"],
        "estimate": enrichment["estimate"],
        "resolved_sample_references": resolved,
        "sample_pairing": preview["sample_pairing"],
        "sample_every_n_epochs": preview["sample_every_n_epochs"],
        "sample_outputs_per_epoch": preview["sample_outputs_per_epoch"],
        "sample_reference_dataset": preview["sample_reference_dataset"],
        "sample_warnings": preview["sample_warnings"],
        "sample_refs_uploaded": 0,
        "sample_refs_bytes": 0,
        "cached": False,
        "dataset_cached": bool(preview.get("dataset_cached")),
        "dataset_uploaded": None,
        "dataset_fingerprint": preview.get("dataset_fingerprint") or "",
        "dataset_remote": preview.get("dataset_remote") or {},
        "control_dataset_cached": preview.get("control_dataset_cached"),
        "dataset_cache_error": preview.get("dataset_cache_error") or "",
        "plan": plan,
        "train_cmd": plan_train_cmd(plan),
        "dataset_toml": dataset_toml,
        "plan_error": plan_error,
        "problems": plan.get("problems") or [],
        "conflicts": conflicts,
        "conflict_details": conflict_details,
        "warnings": warnings,
    }


SAMPLE_REFS_CACHE_FILE = "sample_refs_uploads.json"


def _sample_refs_cache() -> dict:
    path = DATA_DIR / SAMPLE_REFS_CACHE_FILE
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _set_sample_ref_remotes(sample: dict, remote_dir: str) -> None:
    for item in sample.get("resolved_sample_references") or []:
        ref = str(item.get("ref") or "")
        item["remote"] = f"{remote_dir}/{ref}" if ref else ""


def _upload_sample_refs(name: str, sample: dict) -> dict:
    """Upload the resolved references once per content hash."""
    remote_dir = f"/mnt/fizgig/datasets/sample_refs/{name}"
    cache = _sample_refs_cache()
    cached = cache.get(name) if isinstance(cache.get(name), dict) else {}
    if cached.get("hash") == sample.get("hash"):
        remote_dir = str(cached.get("remote_dir") or remote_dir)
        _set_sample_ref_remotes(sample, remote_dir)
        return {"sample_refs_cached": True, "sample_refs_uploaded": 0,
                "sample_refs_bytes": 0, "sample_refs_remote_dir": remote_dir}
    if not sample.get("upload_paths"):
        return {"sample_refs_cached": False, "sample_refs_uploaded": 0,
                "sample_refs_bytes": 0, "sample_refs_remote_dir": ""}
    temp = tempfile.NamedTemporaryFile(prefix="lf-sample-refs-", suffix=".zip",
                                       delete=False)
    temp.close()
    zip_path = Path(temp.name)
    try:
        sample_refs_mod.build_zip(list(sample["upload_paths"]), zip_path)
        uploaded = _fizgig_client().upload_dataset(
            zip_path, f"sample_refs/{name}", nested=True)
    finally:
        zip_path.unlink(missing_ok=True)
    remote_dir = str(uploaded.get("folder") or remote_dir).rstrip("/")
    _set_sample_ref_remotes(sample, remote_dir)
    cache[name] = {
        "hash": str(sample.get("hash") or ""),
        "remote_dir": remote_dir,
        "files": len(sample.get("refs") or []),
        "bytes": int(sample.get("bytes") or 0),
    }
    _write_text_atomic(DATA_DIR / SAMPLE_REFS_CACHE_FILE,
                       json.dumps(cache, ensure_ascii=False, indent=2) + "\n")
    return {"sample_refs_cached": False,
            "sample_refs_uploaded": len(sample.get("refs") or []),
            "sample_refs_bytes": int(sample.get("bytes") or 0),
            "sample_refs_remote_dir": remote_dir}


def _save_items(d: Path, items: list[dict]):
    with _DATASET_WRITE_LOCK:
        tx = getattr(_SAVE_ITEMS_TX, "current", None)
        if tx is not None:
            _stage_items(tx, d, items)
            return
        with _FileTransaction() as own:
            _stage_items(own, d, items)
            own.publish()


def _copy_new_file(src: Path, dest: Path):
    """Stream a file through ``.part`` and publish it without overwriting."""
    if dest.exists():
        raise FileExistsError(dest)
    part = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.part")
    try:
        with src.open("rb") as source, part.open("xb") as target:
            shutil.copyfileobj(source, target, length=1 << 20)
            target.flush()
            os.fsync(target.fileno())
        if part.stat().st_size != src.stat().st_size:
            raise OSError(f"复制大小不一致: {src.name}")
        try:
            os.link(part, dest)
        except FileExistsError:
            raise
        except OSError:
            # Some filesystems cannot hardlink. Keep the no-overwrite contract
            # for the app's concurrent requests; the dataset lock serializes them.
            if dest.exists():
                raise FileExistsError(dest)
            os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)


class _FileTransaction:
    """Publish new files and manifest replacements as one unit.

    Callers serialize with ``_DATASET_WRITE_LOCK``. Text replacements are
    staged (and fsynced) as sibling ``.part`` files before any copy is
    published; new files then go through ``_copy_new_file`` (no overwrite) and
    text files are swapped with ``os.replace``. Any failure restores replaced
    manifests to their exact prior contents (or removes them if they did not
    exist), deletes published new files and cleans every staged ``.part``.
    """

    def __init__(self) -> None:
        self._text_ops: list[dict] = []
        self._copy_ops: list[tuple[Path, Path]] = []
        self._published_texts: list[dict] = []
        self._published_copies: list[Path] = []

    def __enter__(self) -> "_FileTransaction":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        try:
            if exc_type is not None:
                self.rollback()
        finally:
            self.cleanup()
        return False

    def replace_text(self, path: Path, text: str) -> None:
        """Stage a text write, remembering the prior contents for rollback."""
        if any(op["path"] == path for op in self._text_ops):
            raise ValueError(f"重复的事务目标: {path.name}")
        old_text = (path.read_bytes().decode("utf-8")
                    if path.is_file() else None)
        self._text_ops.append({"path": path, "text": text,
                               "old": old_text, "part": None})

    def copy_new(self, source: Path, destination: Path) -> None:
        """Schedule a no-overwrite copy that is removed again on rollback."""
        if any(dest == destination for _, dest in self._copy_ops):
            raise ValueError(f"重复的事务目标: {destination.name}")
        self._copy_ops.append((source, destination))

    def publish(self) -> None:
        try:
            for op in self._text_ops:
                op["part"] = _stage_text(op["path"], op["text"])
            for source, destination in self._copy_ops:
                existed = destination.exists()
                try:
                    _copy_new_file(source, destination)
                except Exception:
                    if not existed and destination.exists():
                        try:
                            destination.unlink(missing_ok=True)
                        except Exception:
                            pass
                    raise
                self._published_copies.append(destination)
            for op in self._text_ops:
                self._published_texts.append(op)
                os.replace(op["part"], op["path"])
        except Exception:
            self.rollback()
            self.cleanup()
            raise

    def rollback(self) -> None:
        """Undo every published operation, continuing past individual errors."""
        for op in reversed(self._published_texts):
            path, old_text = op["path"], op["old"]
            try:
                _restore_text(path, old_text)
            except Exception:
                try:
                    if old_text is None:
                        path.unlink(missing_ok=True)
                    else:
                        path.write_text(old_text, encoding="utf-8")
                except Exception:
                    pass
        self._published_texts.clear()
        for destination in reversed(self._published_copies):
            try:
                destination.unlink(missing_ok=True)
            except Exception:
                pass
        self._published_copies.clear()

    def cleanup(self) -> None:
        for op in self._text_ops:
            part = op.get("part")
            if part is not None:
                try:
                    part.unlink(missing_ok=True)
                except Exception:
                    pass
                op["part"] = None


_SAVE_ITEMS_TX = threading.local()


def _is_direct_child_file(path: Path, directory: Path) -> bool:
    """A regular file that resolves to a direct child of ``directory``.

    The resolved-parent check keeps a symlink inside the folder from turning
    a bare file name into a read of somewhere else on disk.
    """
    try:
        return path.is_file() and path.resolve(strict=True).parent == directory.resolve()
    except OSError:
        return False


def _next_numbered_index(directory: Path, items: list[dict] | None = None,
                         extra_dirs: tuple[Path, ...] = ()) -> int:
    """Lowest unused ``NNNN`` across the manifest, media and caption files."""
    used = set()
    for item in items or []:
        match = _NUMBERED_ITEM_RE.match(str(item.get("file") or ""))
        if match:
            used.add(int(match.group(1)))
    for folder in (directory, *extra_dirs):
        if not folder.is_dir():
            continue
        for path in folder.iterdir():
            match = _NUMBERED_ITEM_RE.match(path.name)
            if match:
                used.add(int(match.group(1)))
    index = 0
    while index in used:
        index += 1
    if index > 9999:
        raise ValueError("四位编号已用尽")
    return index


def _allocate_numbered_copy(
    directory: Path,
    suffix: str,
    *,
    items: list[dict] | None = None,
    extra_dirs: tuple[Path, ...] = (),
    check_caption: bool = False,
) -> tuple[int, Path]:
    """Lowest unused ``NNNN`` and its destination path for a copied entry."""
    index = _next_numbered_index(directory, items, extra_dirs=extra_dirs)
    dest = directory / f"{index:04d}{suffix}"
    while dest.exists() or (check_caption and dest.with_suffix(".txt").exists()):
        index += 1
        dest = directory / f"{index:04d}{suffix}"
    return index, dest


def _load_dataset_info_file(path: Path) -> dict:
    """Read ``dataset_info.json`` for a copy transaction (malformed -> {})."""
    text = path.read_text() if path.is_file() else None
    try:
        info = json.loads(text) if text else {}
    except (TypeError, ValueError):
        info = {}
    return info if isinstance(info, dict) else {}


def _stage_dataset_manifest(tx: _FileTransaction, d: Path,
                            items: list[dict], info: dict) -> None:
    """Refresh image counts and stage items.json + dataset_info.json."""
    captioned = sum(1 for item in items if item.get("captioned"))
    info.update({"images": len(items), "captioned": captioned,
                 "uncaptioned": len(items) - captioned})
    _stage_items(tx, d, items)
    tx.replace_text(d / "dataset_info.json",
                    json.dumps(info, ensure_ascii=False, indent=2) + "\n")


def _stage_items(tx: _FileTransaction, d: Path, items: list[dict]) -> None:
    tx.replace_text(d / "items.json",
                    json.dumps(items, ensure_ascii=False, indent=1))


def _dataset_item_from_disk(d: Path, file: str) -> dict | None:
    image = d / file
    if not image.is_file():
        return None
    txt = image.with_suffix(".txt")
    caption = txt.read_text().strip() if txt.is_file() else ""
    return {"file": file, "src": None, "tags": [], "caption": caption,
            "captioned": bool(caption)}


def _restore_text(path: Path, original: str | None):
    if original is None:
        path.unlink(missing_ok=True)
    else:
        _write_text_atomic(path, original)


def _duplicate_dataset_item(d: Path, file: str) -> dict:
    """Clone one assembled dataset entry without re-encoding its pixels.

    Callers must pass a bare file name that already exists in ``items.json``
    (legacy disk-only entries are accepted). A process-wide lock serializes
    allocation and manifest publication so concurrent duplicates cannot pick
    the same ``NNNN``.
    """
    if not file or Path(file).name != file or not _FILE_RE.fullmatch(file):
        raise FileNotFoundError(file)
    with _DATASET_WRITE_LOCK:
        source = d / file
        if not _is_direct_child_file(source, d) \
                or source.suffix.lower() not in IMAGE_EXTS:
            raise FileNotFoundError(file)
        items = _load_items(d)
        source_item = next((item for item in items if item.get("file") == file), None)
        if source_item is None:
            source_item = _dataset_item_from_disk(d, file)
        if source_item is None:
            raise FileNotFoundError(file)

        _, dest = _allocate_numbered_copy(
            d, source.suffix.lower(), items=items, check_caption=True)
        new_item = {**source_item, "file": dest.name}
        new_items = [*items, new_item]

        info_path = d / "dataset_info.json"
        info = _load_dataset_info_file(info_path)
        with _FileTransaction() as tx:
            tx.copy_new(source, dest)
            caption = source.with_suffix(".txt")
            if _is_direct_child_file(caption, d):
                tx.copy_new(caption, dest.with_suffix(".txt"))
            else:
                tx.replace_text(
                    dest.with_suffix(".txt"),
                    _compose_txt(new_item, info.get("trigger", "")) + "\n",
                )
            _stage_dataset_manifest(tx, d, new_items, info)
            tx.publish()
        try:
            _copy_review_folder_assignment(d.name, file, dest.name)
        except OSError:
            pass
        return new_item


def _clone_review_into_dataset(d: Path, raw_dir: Path, raw_name: str,
                               row: dict, caption: str) -> dict | None:
    """Mirror a review duplicate into an already assembled dataset.

    The new manifest entry points ``src`` at the duplicate raw name, so a later
    top-up append treats it as already present instead of adding it twice.
    """
    with _DATASET_WRITE_LOCK:
        if i2i_store.is_i2i(raw_dir):
            return None
        items = _load_items(d)
        existing = next((item for item in items if item.get("src") == raw_name), None)
        if existing is not None:
            return existing
        source = raw_dir / raw_name
        if not _is_direct_child_file(source, raw_dir):
            return None
        info_path = d / "dataset_info.json"
        info = _load_dataset_info_file(info_path)
        _, dest = _allocate_numbered_copy(
            d, source.suffix.lower(), items=items, check_caption=True)
        try:
            with Image.open(source) as image:
                width, height = image.width, image.height
        except Exception:  # noqa: BLE001 - the source bytes still copy
            width = int(row.get("width") or 0)
            height = int(row.get("height") or 0)
        new_item = {
            "file": dest.name,
            "src": raw_name,
            "variant": "src",
            "width": width,
            "height": height,
            "tags": list(row.get("tags") or []),
            "caption": caption.strip(),
            "captioned": bool(caption.strip()),
        }
        new_items = [*items, new_item]
        scheme = scheme_mod.normalize(
            str(info.get("scheme") or (info.get("cfg") or {}).get("scheme") or ""))
        trigger = scheme_mod.effective_trigger(scheme, info.get("trigger", ""))
        caption_text = _compose_txt(new_item, trigger) + "\n"

        with _FileTransaction() as tx:
            tx.copy_new(source, dest)
            tx.replace_text(dest.with_suffix(".txt"), caption_text)
            _stage_dataset_manifest(tx, d, new_items, info)
            tx.publish()
        return new_item


def _compose_txt(item: dict, trigger: str) -> str:
    # search tags/keywords never enter the caption (see ldp.build.compose_txt)
    return compose_txt(trigger, item.get("caption") or "")


def _store_item(d: Path, item: dict, items: list[dict], trigger: str):
    with _DATASET_WRITE_LOCK:
        try:
            info = json.loads((d / "dataset_info.json").read_text())
        except (OSError, ValueError):
            info = {}
        scheme = scheme_mod.normalize(
            str(info.get("scheme") or "") if isinstance(info, dict) else "")
        trigger = scheme_mod.effective_trigger(scheme, trigger)
        with _FileTransaction() as tx:
            tx.replace_text((d / item["file"]).with_suffix(".txt"),
                            _compose_txt(item, trigger) + "\n")
            # Keep the existing _save_items seam so a failure there rolls the
            # caption back too, while both writes publish as one transaction.
            previous_tx = getattr(_SAVE_ITEMS_TX, "current", None)
            _SAVE_ITEMS_TX.current = tx
            try:
                _save_items(d, items)
            finally:
                _SAVE_ITEMS_TX.current = previous_tx
            tx.publish()


def _recapture_file(d: Path, item: dict, items: list[dict], mode: str = "long") -> dict:
    """Caption one dataset image with the local model; updates txt + manifest."""
    info = {}
    info_path = d / "dataset_info.json"
    if info_path.exists():
        try:
            info = json.loads(info_path.read_text())
        except (OSError, ValueError):
            info = {}
    if not isinstance(info, dict):
        info = {}
    scheme = scheme_mod.normalize(
        str(info.get("scheme") or "") if isinstance(info, dict) else "")
    base_url = manager.ensure_server()
    try:
        client = CaptionClient(
            base_url, mode=mode, **manager.caption_options(),
            **({"scheme": scheme} if scheme else {}))
        client.check_server()
        text = client.caption_image(d / item["file"])
    finally:
        manager.release_server()
    item["caption"] = text
    item["captioned"] = True
    _store_item(d, item, items, info.get("trigger", ""))
    return item


@app.get("/api/version")
def version():
    """Version + process facts, so the UI can say whether *this* process is current."""
    code_mtime = _code_mtime()
    return {
        "version": __version__,
        "pid": _SERVER_PID,
        "started_at": round(_SERVER_STARTED, 3),
        "uptime_seconds": round(time.time() - _SERVER_STARTED, 1),
        "code_mtime": round(code_mtime, 3),
        # 2s of slack: a save lands a fraction after the process forks.
        "stale": code_mtime > _SERVER_STARTED + 2,
        "reload": bool(os.environ.get("LDS_RELOAD")),
        "root": str(_PROJECT_ROOT),
    }


_PROJECT_ROOT = Path(__file__).resolve().parent
_SERVER_STARTED = time.time()
_SERVER_PID = os.getpid()
_RESTART_LOCK = threading.Lock()
_RESTART_IN_PROGRESS = False
_RESTART_DELAY_SECONDS = 0.6
_RESTART_SPAWN = None  # tests inject a callback here; never spawn in pytest


def _restart_request_allowed(host: str | None) -> bool:
    """Restart is local-only even when the broader agent remote flag is set."""
    return (host or "").strip().lower() in {
        "127.0.0.1", "::1", "localhost", "testclient",
    }


def _restart_environment(request: Request) -> dict[str, str]:
    """Preserve the running service's interpreter/cwd and bind settings."""
    env = os.environ.copy()
    env.pop("LDS_RELOAD", None)
    if not env.get("HOST"):
        hostname = (request.url.hostname or "").lower()
        env["HOST"] = hostname if hostname in {"127.0.0.1", "localhost", "::1"} else "127.0.0.1"
    port = str(env.get("PORT") or "").strip()
    if not port or port == "0":
        request_port = request.url.port
        port = str(request_port) if request_port and 1 <= request_port <= 65535 else "8000"
    env["PORT"] = port
    return env


def _spawn_restart(env: dict[str, str]):
    if callable(_RESTART_SPAWN):
        return _RESTART_SPAWN(env)
    script = _PROJECT_ROOT / "start.sh"
    return subprocess.Popen(
        [str(script), "restart"],
        cwd=str(_PROJECT_ROOT),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )


def _clear_restart_in_progress() -> None:
    global _RESTART_IN_PROGRESS
    with _RESTART_LOCK:
        _RESTART_IN_PROGRESS = False


def _run_scheduled_restart(env: dict[str, str]) -> None:
    try:
        proc = _spawn_restart(env)
    except Exception:  # noqa: BLE001 - old server stays up; allow a retry
        _clear_restart_in_progress()
        return
    # If start.sh refuses (e.g. a task appeared during the grace period), it
    # exits while the old server is still alive. Clear the gate so the UI can
    # retry; on success this daemon monitor disappears with the old process.
    if proc is not None and hasattr(proc, "wait"):
        def monitor():
            try:
                proc.wait()
            except Exception:  # noqa: BLE001
                pass
            _clear_restart_in_progress()

        threading.Thread(target=monitor, daemon=True).start()


def _schedule_restart(env: dict[str, str]) -> threading.Timer:
    timer = threading.Timer(max(0.0, float(_RESTART_DELAY_SECONDS)), _run_scheduled_restart, args=(env,))
    timer.daemon = True
    timer.start()
    return timer


@app.post("/api/restart")
def restart_server(request: Request):
    """Ask the detached start.sh helper to replace this process after replying."""
    global _RESTART_IN_PROGRESS
    host = request.client.host if request.client else None
    if not _restart_request_allowed(host):
        return JSONResponse(
            {"error": "重启服务仅允许本机访问", "code": "local_only"},
            status_code=403,
        )
    if bool(os.environ.get("LDS_RELOAD")):
        return JSONResponse(
            {"error": "热重载已开启，代码改动会自动生效，无需重启服务。",
             "code": "reload_enabled"},
            status_code=409,
        )
    busy = [job for job in manager.jobs.values()
            if job.status in ACTIVE_STATUSES and not job.dormant]
    if busy:
        counts: dict[str, int] = {}
        for job in busy:
            counts[job.status] = counts.get(job.status, 0) + 1
        detail = "、".join(f"{status} {count} 个" for status, count in sorted(counts.items()))
        return JSONResponse(
            {
                "error": f"还有 {len(busy)} 个活跃 Studio 任务（{detail}），重启会中断它们。"
                         "请等待任务完成；如确需强制中断，请在终端运行 ./start.sh restart --force",
                "code": "active_jobs",
                "active_jobs": len(busy),
                "reasons": counts,
            },
            status_code=409,
        )
    with _RESTART_LOCK:
        if _RESTART_IN_PROGRESS:
            return JSONResponse(
                {"error": "重启已在进行中，请等待服务重新启动。", "code": "restart_in_progress"},
                status_code=409,
            )
        _RESTART_IN_PROGRESS = True
    try:
        _schedule_restart(_restart_environment(request))
    except Exception as exc:  # noqa: BLE001
        _clear_restart_in_progress()
        return JSONResponse(
            {"error": f"无法调度重启：{exc}", "code": "schedule_failed"},
            status_code=500,
        )
    # The helper waits for _RESTART_DELAY_SECONDS, so this response is flushed
    # before start.sh stops the listening process.
    return {"ok": True, "restarting": True, "pid": _SERVER_PID}


def _code_mtime() -> float:
    """Newest mtime among the files this process actually imported."""
    newest = 0.0
    for path in (_PROJECT_ROOT / "server.py", *_PROJECT_ROOT.glob("ldp/**/*.py")):
        try:
            newest = max(newest, path.stat().st_mtime)
        except OSError:
            continue
    return newest


@app.get("/api/thumb")
def thumbnail(path: str, w: int = 360):
    """Small cached WebP for grids; full images keep using /data/..."""
    from pathlib import PurePosixPath

    rel = PurePosixPath(path or "")
    if (not rel.parts or rel.is_absolute() or ".." in rel.parts
            or len(rel.parts) < 3 or rel.parts[0] not in {"dataset", "raw"}
            or rel.suffix.lower() not in IMAGE_EXTS):
        return JSONResponse({"error": "not found"}, status_code=404)
    target = DATA_DIR.joinpath(*rel.parts)
    try:
        if not target.is_file() or not target.resolve().is_relative_to(DATA_DIR.resolve()):
            return JSONResponse({"error": "not found"}, status_code=404)
        stat = target.stat()
    except OSError:
        return JSONResponse({"error": "not found"}, status_code=404)
    width = max(160, min(800, int(w or 360)))
    key = hashlib.sha1(
        f"{rel}|{stat.st_mtime_ns}|{stat.st_size}|{width}".encode()
    ).hexdigest()
    cache_dir = DATA_DIR / ".thumbs"
    for suffix, media in ((".webp", "image/webp"), (".jpg", "image/jpeg")):
        cache = cache_dir / f"{key}{suffix}"
        if cache.is_file():
            return Response(cache.read_bytes(), media_type=media,
                            headers={"Cache-Control": "public, max-age=86400",
                                     "ETag": key})
    try:
        with Image.open(target) as source:
            if source.format == "JPEG":
                source.draft("RGB", (width * 2, width * 2))
            image = ImageOps.exif_transpose(source)
            image.thumbnail((width, width), Image.Resampling.LANCZOS)
            transparent = image.mode in {"RGBA", "LA"} or "transparency" in image.info
            image = image.convert("RGBA" if transparent else "RGB")
            buf = io.BytesIO()
            try:
                image.save(buf, "WEBP", quality=82, method=4)
                suffix, media = ".webp", "image/webp"
            except OSError:
                buf = io.BytesIO()
                if image.mode == "RGBA":
                    bg = Image.new("RGB", image.size, (255, 255, 255))
                    bg.paste(image, mask=image.getchannel("A"))
                    image = bg
                else:
                    image = image.convert("RGB")
                image.save(buf, "JPEG", quality=84, optimize=True)
                suffix, media = ".jpg", "image/jpeg"
    except (OSError, ValueError):
        return JSONResponse({"error": "无法生成缩略图"}, status_code=400)
    body = buf.getvalue()
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache = cache_dir / f"{key}{suffix}"
        temp = cache.with_suffix(cache.suffix + ".tmp")
        temp.write_bytes(body)
        temp.replace(cache)
    except OSError:
        pass
    return Response(body, media_type=media,
                    headers={"Cache-Control": "public, max-age=86400", "ETag": key})


# ---------------- persisted UI settings (server-side, not localStorage) ----------------

VALID_SOURCES = {"danbooru", "gelbooru", "rule34xxx", "rule34world", "bing", "google", "x"}


class UiSettings(BaseModel):
    """Collect-form and misc control state, saved to data/ui_settings.json."""
    sources: list[str] | None = None
    sourceTags: dict[str, str] | None = None
    limit: int | None = Field(default=None, ge=1, le=500)
    ratings: str | None = Field(default=None, max_length=32)
    mode: str | None = Field(default=None, max_length=32)
    scheme: str | None = Field(default=None, max_length=32)
    trigger: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=64)
    topupCount: int | None = Field(default=None, ge=1, le=500)
    # training base preset: "" = 不启用几何整理/训练包（保持旧行为）
    preset: str | None = Field(default=None, max_length=32)
    # run the pipeline's automatic upscale step on new jobs
    upscale: bool | None = None
    # ComfyUI used by the upscale stage ("" = env COMFYUI_BASE_URL / default)
    comfyuiUrl: str | None = Field(default=None, max_length=200)
    # optional API-format workflow for the upscale stage ("" = built-in SeedVR2 graph)
    upscaleWorkflow: str | None = Field(default=None, max_length=400)


COMFYUI_CONFIG_FILE = "comfyui.json"
COMFY_INSTANCE_PREFIX = "ep"


class ComfyUIConfigBody(BaseModel):
    url: str | None = Field(default=None, max_length=300)
    proxy_token: str | None = None
    workflow: str | None = Field(default=None, max_length=400)
    color_correction: str | None = Field(default=None, max_length=16)
    max_short_edge: int | None = Field(default=None, ge=512, le=2048)
    max_resolution: int | None = Field(default=None, ge=0, le=4096)


class ComfyInstanceBody(BaseModel):
    name: str = Field(default="", max_length=80)
    url: str = Field(default="", max_length=300)
    proxy_token: str | None = None
    workflow: str | None = Field(default=None, max_length=400)
    color_correction: str | None = Field(default=None, max_length=16)
    max_short_edge: int | None = Field(default=None, ge=512, le=2048)
    max_resolution: int | None = Field(default=None, ge=0, le=4096)


class ComfyInstancePatch(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    url: str | None = Field(default=None, max_length=300)
    proxy_token: str | None = None
    workflow: str | None = Field(default=None, max_length=400)
    color_correction: str | None = Field(default=None, max_length=16)
    max_short_edge: int | None = Field(default=None, ge=512, le=2048)
    max_resolution: int | None = Field(default=None, ge=0, le=4096)


def _comfyui_path() -> Path:
    return DATA_DIR / COMFYUI_CONFIG_FILE


def _comfy_int(value: object, default: int, *, minimum: int, maximum: int) -> int:
    try:
        number = default if value in (None, "") else int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def _coerce_comfy_instance(raw: dict) -> dict:
    """One ComfyUI backend: where it is and how the upscale stage calls it."""
    return {
        "url": _normalise_comfy_url(raw.get("url")),
        "proxy_token": str(raw.get("proxy_token") or "").strip(),
        "workflow": str(raw.get("workflow") or "").strip(),
        "color_correction": str(raw.get("color_correction") or "wavelet").strip(),
        "max_short_edge": _comfy_int(raw.get("max_short_edge"), 1280,
                                     minimum=512, maximum=2048),
        "max_resolution": _comfy_int(raw.get("max_resolution"), 2048,
                                     minimum=0, maximum=4096),
    }


def _comfy_legacy_document(data: dict) -> dict:
    """The old flat file (plus its ``endpoints`` list) as named instances."""
    defaults = _coerce_comfy_instance(data)
    url = defaults["url"]
    instances = [{
        "id": endpoint["id"],
        "name": endpoint["name"],
        "url": endpoint["url"],
        "proxy_token": endpoint["proxy_token"],
        "workflow": defaults["workflow"],
        "color_correction": defaults["color_correction"],
        "max_short_edge": defaults["max_short_edge"],
        "max_resolution": defaults["max_resolution"],
        "created": endpoint["created"],
        "updated": endpoint["updated"],
    } for endpoint in _normalise_comfy_endpoints(data.get("endpoints"))]
    if not instances:
        instances = [{**defaults, "id": "ep_default", "name": "默认"}]
    elif url and all(item["url"] != url for item in instances):
        instances.append({**defaults, "id": "ep_current",
                          "name": _comfy_endpoint_name("", url)})
    active_id = next((item["id"] for item in instances if item["url"] == url),
                     instances[0]["id"])
    return {"active_id": active_id, "instances": instances}


def _load_comfyui_document() -> dict:
    path = _comfyui_path()
    data = read_json(path, {}, expected_type=dict)
    if not data:
        # one-time migration from the old UI settings
        old = read_json(_settings_path(), {}, expected_type=dict)
        data = {
            "url": str(old.get("comfyuiUrl") or ""),
            # The v0.15 built-in graph intentionally replaced the old tiled
            # TTP/rgthree workflow; do not migrate a stale custom path that
            # the dedicated Modal App cannot execute.
            "workflow": "",
        }
    raw = data if isinstance(data.get("instances"), list) else _comfy_legacy_document(data)
    return instance_store.document(raw, prefix=COMFY_INSTANCE_PREFIX,
                                   coerce=_coerce_comfy_instance)


def _write_comfyui_document(document: dict) -> None:
    path = _comfyui_path()
    payload = {"active_id": document["active_id"], "instances": document["instances"]}
    write_private_json(path, payload, indent=1)


def _load_comfyui_config() -> dict:
    """The active instance's settings plus every instance, for the settings panel."""
    document = _load_comfyui_document()
    instance = instance_store.active(document)
    return {**instance, "active_id": document["active_id"],
            "instances": document["instances"]}


def _normalise_comfy_url(url: object) -> str:
    return str(url or "").strip().rstrip("/")


def _comfy_endpoint_name(name: object, url: str) -> str:
    value = str(name or "").strip()
    return (value or urlparse(url).netloc or url)[:80]


def _normalise_comfy_endpoints(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    endpoints = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        url = _normalise_comfy_url(item.get("url"))
        if not url:
            continue
        endpoints.append({
            "id": str(item.get("id") or f"ep_legacy_{index + 1}"),
            "name": _comfy_endpoint_name(item.get("name"), url),
            "url": url,
            "proxy_token": str(item.get("proxy_token") or ""),
            "created": float(item.get("created") or 0),
            "updated": float(item.get("updated") or 0),
        })
    return endpoints


def _public_comfyui_instance(instance: dict) -> dict:
    return {
        "id": instance["id"],
        "name": instance["name"],
        "url": instance["url"],
        "has_proxy_token": bool(instance["proxy_token"]),
        "workflow": instance["workflow"],
        "color_correction": instance["color_correction"],
        "max_short_edge": instance["max_short_edge"],
        "max_resolution": instance["max_resolution"],
        "created": instance["created"],
        "updated": instance["updated"],
    }


def _public_comfyui_config() -> dict:
    config = _load_comfyui_config()
    return {
        "url": config["url"],
        "workflow": config["workflow"],
        "color_correction": config["color_correction"],
        "max_short_edge": config["max_short_edge"],
        "max_resolution": config["max_resolution"],
        "has_proxy_token": bool(config["proxy_token"]),
        "active_id": config["active_id"],
        "instances": [_public_comfyui_instance(item) for item in config["instances"]],
    }


def _save_comfyui_config(patch: dict) -> dict:
    document = _load_comfyui_document()
    fields = {key: patch[key] for key in ("url", "proxy_token", "workflow",
                                          "color_correction", "max_short_edge",
                                          "max_resolution")
              if key in patch and patch[key] is not None}
    if fields:
        instance_store.update(document, document["active_id"],
                              coerce=_coerce_comfy_instance, patch=fields)
        _write_comfyui_document(document)
    return _load_comfyui_config()


def _write_comfyui_config(config: dict) -> None:
    """Old helper: write these fields into the active instance."""
    _save_comfyui_config(config)


def _comfy_client(url: str = "", *, timeout: float = 300.0) -> ComfyUIClient:
    config = _load_comfyui_config()
    return ComfyUIClient(url or config["url"] or DEFAULT_COMFYUI_URL,
                         timeout=timeout, proxy_token=config["proxy_token"])


class AgentCreateBody(BaseModel):
    title: str = Field(default="", max_length=120)
    context: dict = Field(default_factory=dict)


class AgentMessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    context: dict = Field(default_factory=dict)


class AgentRenameBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class AgentModelBody(BaseModel):
    provider_id: str = Field(min_length=1, max_length=120)
    model_id: str = Field(min_length=1, max_length=200)


class AgentAuthBody(BaseModel):
    provider_id: str = ""
    method: str = Field(default="api_key", max_length=20)
    api_key: str = Field(default="", max_length=4096)
    base_url: str | None = None


class ModelProviderBody(BaseModel):
    name: str = Field(default="", max_length=120)
    base_url: str = Field(default="", max_length=400)
    wire_api: str | None = None
    api_key: str | None = None
    manual_models: list[str] = Field(default_factory=list)
    allow_unverified: bool = False


class ModelSelectionBody(BaseModel):
    provider_id: str = Field(min_length=1, max_length=64)
    model_id: str = Field(min_length=1, max_length=240)


_AGENT_SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


def _agent_session(session_id: str):
    if not _AGENT_SESSION_RE.match(session_id or ""):
        return None
    try:
        return agent_manager.get_session(session_id)
    except (KeyError, ValueError):
        return None


def _agent_request_allowed(host: str | None) -> bool:
    """The agent can execute tools, so keep it loopback-only by default."""
    if os.environ.get("LDS_AGENT_ALLOW_REMOTE", "").lower() in {"1", "true", "yes"}:
        return True
    return not host or host in {"127.0.0.1", "::1", "localhost", "testclient"}


def _agent_forbidden(request: Request):
    if _agent_request_allowed(request.client.host if request.client else None):
        return None
    return JSONResponse({"error": "agent API 仅允许本机访问"}, status_code=403)


@app.get("/api/agent/status")
def agent_status():
    """Pi Agent runtime availability for the in-app task assistant."""
    return agent_manager.status()


@app.get("/api/agent/mcp")
async def agent_mcp(request: Request, refresh: bool = False):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        return await _agent_mcp_catalog(str(request.base_url).rstrip("/"), refresh=refresh)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.get("/api/agent/models")
def agent_models(request: Request, refresh: bool = False):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        return agent_manager.model_catalog(refresh=refresh)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.get("/api/agent/auth")
def get_agent_auth(request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        return agent_manager.agent_auth_config()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.put("/api/agent/auth")
def save_agent_auth(body: AgentAuthBody, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        return agent_manager.save_agent_auth(
            body.provider_id.strip(), body.method.strip().lower(), body.api_key,
            body.base_url)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.delete("/api/agent/auth/{provider_id}")
def clear_agent_auth(provider_id: str, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        return agent_manager.clear_agent_auth(provider_id)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.put("/api/agent/model")
def save_agent_model(body: AgentModelBody, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        return agent_manager.save_model_selection(
            body.provider_id.strip(), body.model_id.strip())
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.delete("/api/agent/model")
def clear_agent_model(request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    return agent_manager.clear_model_selection()


def _model_provider_error(exc: Exception):
    if isinstance(exc, ModelUnavailableError):
        return JSONResponse(exc.as_payload(), status_code=409)
    if isinstance(exc, KeyError):
        return JSONResponse({"error": "Provider 不存在"}, status_code=404)
    if isinstance(exc, (ModelProviderError, ValueError)):
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"error": str(exc)}, status_code=500)


@app.get("/api/model-settings")
def get_model_settings(request: Request, provider_id: str = "", refresh: bool = False):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        return model_provider_registry.settings_payload(
            provider_id=provider_id or None, refresh=refresh)
    except Exception as exc:  # noqa: BLE001
        return _model_provider_error(exc)


@app.put("/api/model-settings")
def save_model_settings(body: ModelSelectionBody, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        selection = model_provider_registry.save_default(body.provider_id, body.model_id)
        return {**model_provider_registry.settings_payload(
            provider_id=body.provider_id), "selection": selection}
    except Exception as exc:  # noqa: BLE001
        return _model_provider_error(exc)


@app.get("/api/model-providers")
def list_model_providers(request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    return model_provider_registry.provider_public_list()


@app.post("/api/model-providers")
def create_model_provider(body: ModelProviderBody, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        return model_provider_registry.create_provider(body.model_dump(exclude_none=True))
    except Exception as exc:  # noqa: BLE001
        return _model_provider_error(exc)


@app.put("/api/model-providers/{provider_id}")
def update_model_provider(provider_id: str, body: ModelProviderBody, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        return model_provider_registry.update_provider(provider_id, body.model_dump(exclude_none=True))
    except Exception as exc:  # noqa: BLE001
        return _model_provider_error(exc)


@app.delete("/api/model-providers/{provider_id}")
def delete_model_provider(provider_id: str, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        model_provider_registry.delete_provider(provider_id)
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        return _model_provider_error(exc)


@app.get("/api/model-providers/{provider_id}/models")
def model_provider_models(provider_id: str, request: Request, refresh: bool = False):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        return model_provider_registry.list_models(provider_id, refresh=refresh)
    except Exception as exc:  # noqa: BLE001
        return _model_provider_error(exc)


@app.post("/api/model-providers/{provider_id}/test")
def test_model_provider(provider_id: str, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    try:
        listing = model_provider_registry.list_models(provider_id, refresh=True)
        return {"ok": listing.get("status") == "ok", **listing}
    except Exception as exc:  # noqa: BLE001
        return _model_provider_error(exc)


@app.get("/api/agent/sessions")
def agent_sessions(request: Request, limit: int = 20):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    return agent_manager.list_sessions(max(1, min(limit, 100)))


@app.post("/api/agent/sessions")
def create_agent_session(body: AgentCreateBody, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    return agent_manager.create_session(context=body.context, title=body.title.strip())


@app.get("/api/agent/sessions/{session_id}")
def get_agent_session(session_id: str, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    session = _agent_session(session_id)
    if session is None:
        return JSONResponse({"error": "agent session not found"}, status_code=404)
    return session


@app.patch("/api/agent/sessions/{session_id}")
def rename_agent_session(session_id: str, body: AgentRenameBody, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    if _agent_session(session_id) is None:
        return JSONResponse({"error": "agent session not found"}, status_code=404)
    try:
        return agent_manager.rename_session(session_id, body.title)
    except (KeyError, ValueError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.delete("/api/agent/sessions/{session_id}")
def delete_agent_session(session_id: str, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    if _agent_session(session_id) is None:
        return JSONResponse({"error": "agent session not found"}, status_code=404)
    try:
        return agent_manager.delete_session(session_id)
    except AgentSessionBusyError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except (KeyError, ValueError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/api/agent/sessions/{session_id}/messages")
def send_agent_message(session_id: str, body: AgentMessageBody, request: Request):
    """Start one agent turn. The transcript streams over ``WS /ws/agent/{id}``."""
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    if _agent_session(session_id) is None:
        return JSONResponse({"error": "agent session not found"}, status_code=404)
    try:
        return agent_manager.send_message(
            session_id,
            body.text.strip(),
            context=body.context,
            studio_url=str(request.base_url).rstrip("/"),
        )
    except (KeyError, ValueError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/api/agent/sessions/{session_id}/cancel")
def cancel_agent_turn(session_id: str, request: Request):
    forbidden = _agent_forbidden(request)
    if forbidden:
        return forbidden
    if _agent_session(session_id) is None:
        return JSONResponse({"error": "agent session not found"}, status_code=404)
    try:
        return agent_manager.cancel(session_id)
    except (KeyError, ValueError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


# ---------------- Modal Fizgig training ----------------

class FizgigConnectionBody(BaseModel):
    url: str = ""
    proxy_token: str | None = None
    family: str | None = None
    preset: str | None = None
    epochs: int | None = Field(default=None, ge=1, le=500)
    megapixels: str | None = None
    lora_name: str | None = None
    sample_prompt: str | None = None
    sample_prompts: list[str] | None = None


class FizgigInstanceBody(BaseModel):
    name: str = Field(default="", max_length=80)
    url: str = Field(default="", max_length=300)
    proxy_token: str | None = None
    password: str | None = None
    launcher: dict | None = None


class FizgigInstancePatch(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    url: str | None = Field(default=None, max_length=300)
    proxy_token: str | None = None
    password: str | None = None
    launcher: dict | None = None


class FizgigUploadBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class FizgigTrainBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    family: str = ""
    lora_name: str = ""
    epochs: int | None = Field(default=None, ge=1, le=500)
    megapixels: str = ""
    test_epochs: int | None = Field(default=None, ge=1, le=50)
    test_megapixels: str = ""
    preset: str = ""
    sample_prompt: str = ""
    sample_prompts: list[str] | None = None
    edit_instruction: str = ""
    upload: bool = True
    force: bool = False
    overrides: dict = Field(default_factory=dict)


_fizgig_lock = threading.Lock()
_fizgig_client_cache: FizgigClient | None = None
_fizgig_client_signature: tuple[str, str] | None = None


def _hf_backup_after(job: dict) -> None:
    """Queue hook: archive this finished run on the Hub when it is enabled."""
    def done(updated: dict) -> None:
        training_queue.note_backup(updated)
        if (updated.get("backup") or {}).get("state") != "done":
            return
        job_id = str(updated.get("id") or "")
        freed = _remove_local_job_outputs(job_id)
        if freed:
            print(f"[hf-backup] removed {freed} bytes of local cache for {job_id}",
                  file=sys.stderr)
        try:
            training_queue.apply_recovery(job_id, artifacts=[])
        except Exception:  # noqa: BLE001 - a removed queue row needs no cleanup
            pass

    try:
        from ldp import hf_backup
        hf_backup.spawn(_fizgig_client(), job, DATA_DIR,
                        on_done=done, delete=True)
    except Exception as exc:  # noqa: BLE001 - a backup must never break the queue
        print(f"[hf-backup] skipped: {exc}", file=sys.stderr)


def _remove_local_job_outputs(job_id: str) -> int:
    """Delete the local safetensors cache for one job after its HF upload."""
    directory = DATA_DIR / "train_outputs" / job_id
    if not job_id or not directory.exists():
        return 0
    try:
        if directory.is_symlink():
            directory.unlink()
            return 0
        freed = sum(path.stat().st_size for path in directory.rglob("*")
                    if path.is_file())
        shutil.rmtree(directory, ignore_errors=True)
        return freed
    except OSError:
        return 0


def _cleanup_finished_local_caches() -> None:
    """Remove local safetensors once the Hub copy is complete."""
    try:
        jobs = training_queue.summary().get("jobs", [])
    except Exception:  # noqa: BLE001 - cleanup must never block startup
        return
    for job in jobs:
        if (job.get("backup") or {}).get("state") != "done":
            continue
        job_id = str(job.get("id") or "")
        freed = _remove_local_job_outputs(job_id)
        if freed:
            print(f"[cleanup] removed {freed} bytes of local cache for {job_id}",
                  file=sys.stderr)
        try:
            training_queue.apply_recovery(job_id, artifacts=[])
        except Exception:  # noqa: BLE001 - a removed queue row needs no cleanup
            pass


def _cleanup_orphan_train_outputs() -> None:
    """Remove tq_* caches whose queue row no longer exists."""
    root = DATA_DIR / "train_outputs"
    if not root.is_dir():
        return
    try:
        job_ids = {str(job.get("id") or "") for job in training_queue.summary().get("jobs", [])}
    except Exception:  # noqa: BLE001
        return
    for directory in root.iterdir():
        if (not directory.is_dir() or not directory.name.startswith("tq_")
                or directory.name in job_ids):
            continue
        freed = sum(path.stat().st_size for path in directory.rglob("*")
                    if path.is_file())
        shutil.rmtree(directory, ignore_errors=True)
        print(f"[cleanup] removed orphan cache {directory.name} ({freed} bytes)",
              file=sys.stderr)


def _recover_hf_backup_paths() -> None:
    """Read an existing Hub archive into the queue row; never re-upload it."""
    from ldp import hf_backup

    cfg = hf_backup.load(DATA_DIR)
    if not cfg.get("enabled") or not cfg.get("repo"):
        return
    try:
        jobs = training_queue.summary().get("jobs", [])
    except Exception:  # noqa: BLE001
        return
    token = hf_backup.token() or None
    for job in jobs:
        if job.get("status") not in {"waiting_approval", "completed"}:
            continue
        backup = dict(job.get("backup") or {})
        state = str(backup.get("state") or "")
        paths = list(backup.get("paths") or [])
        if paths:
            if state in {"running", "queued"}:
                backup.update(state="done", error="")
                try:
                    training_queue.annotate(job["id"], backup=backup)
                except Exception:  # noqa: BLE001
                    pass
            continue
        repo = str(backup.get("repo") or "")
        if not repo:
            if state in {"running", "queued"}:
                backup.update(state="error", error="Studio 重启时备份状态中断")
                try:
                    training_queue.annotate(job["id"], backup=backup)
                except Exception:  # noqa: BLE001
                    pass
            continue
        if time.time() - float(backup.get("paths_checked") or 0) < 300:
            continue
        try:
            from huggingface_hub import HfApi
            api = HfApi(token=token)
            files = api.list_repo_files(repo, repo_type="model")
        except Exception as exc:  # noqa: BLE001
            if state in {"running", "queued"}:
                backup.update(state="error", error=f"无法读取 Hugging Face 归档：{exc}")
                try:
                    training_queue.annotate(job["id"], backup=backup)
                except Exception:  # noqa: BLE001
                    pass
            continue
        loras = [path for path in files
                 if "/loras/" in path and path.endswith(".safetensors")]
        if loras:
            total = 0
            try:
                infos = api.get_paths_info(repo, loras, repo_type="model")
                total = sum(int(getattr(info, "size", 0) or 0) for info in infos)
            except Exception:  # noqa: BLE001
                pass
            backup.update(state="done", paths=loras, files=len(loras),
                          bytes=total, error="", paths_checked=time.time())
        else:
            backup.update(state=("error" if state in {"running", "queued"} else state),
                          error=("Hugging Face 归档里没有找到 LoRA 文件"
                                 if state in {"running", "queued"} else backup.get("error", "")),
                          paths_checked=time.time())
        try:
            training_queue.annotate(job["id"], backup=backup)
        except Exception:  # noqa: BLE001
            pass


def _fizgig_client() -> FizgigClient:
    """One cookie/session-aware client per saved connection."""
    global _fizgig_client_cache, _fizgig_client_signature
    cfg = load_config(DATA_DIR)
    if not cfg["url"]:
        raise FizgigError("尚未连接 Fizgig：先在训练页填写地址和 Modal 代理令牌")
    signature = (cfg["url"], cfg["proxy_token"], cfg.get("password", ""))
    with _fizgig_lock:
        if _fizgig_client_cache is None or _fizgig_client_signature != signature:
            _fizgig_client_cache = FizgigClient(cfg["url"], cfg["proxy_token"],
                                                password=cfg.get("password", ""))
            _fizgig_client_signature = signature
        return _fizgig_client_cache


def _reset_fizgig_client() -> None:
    global _fizgig_client_cache, _fizgig_client_signature
    with _fizgig_lock:
        _fizgig_client_cache = None
        _fizgig_client_signature = None


def _modal_fizgig_instance_id() -> str:
    """The Fizgig instance a Modal launch owns, never an unrelated active one."""
    payload = fizgig_public_instances(DATA_DIR)
    active_id = str(payload.get("active_id") or "")
    instances = [item for item in payload.get("instances") or []
                 if isinstance(item, dict)]
    active = next((item for item in instances if item.get("id") == active_id), None)
    if active and ".modal.run" in str(active.get("url") or ""):
        return active_id
    for item in instances:
        if ".modal.run" in str(item.get("url") or ""):
            return str(item.get("id") or "")
    for item in instances:
        if str(item.get("name") or "").strip().lower() == "modal":
            return str(item.get("id") or "")
    return ""


def _save_fizgig_connection(patch: dict) -> None:
    """Save a Modal-discovered Fizgig connection without touching other instances."""
    target = _modal_fizgig_instance_id()
    if target:
        update_fizgig_instance(DATA_DIR, target, patch)
    else:
        create_fizgig_instance(DATA_DIR, values=patch, name="Modal")
    _reset_fizgig_client()


def _fizgig_process_health() -> tuple[bool, str]:
    cfg = load_config(DATA_DIR)
    launcher = load_fizgig_process_config(DATA_DIR)
    url = str(launcher.get("health_url") or cfg.get("url") or "").strip()
    if not url:
        return False, "尚未配置 Fizgig URL"
    try:
        FizgigClient(url, proxy_token=str(cfg.get("proxy_token") or ""),
                     password=str(cfg.get("password") or ""), timeout=5.0).schema()
        return True, "Fizgig 已响应"
    except Exception as exc:  # noqa: BLE001 - health probes are expected to fail
        return False, str(exc)


fizgig_process = FizgigProcessRuntime(lambda: DATA_DIR, _fizgig_process_health)


modal_runtime = ModalRuntime(
    lambda: DATA_DIR,
    queue_summary=lambda: training_queue.summary(),
    fizgig_config=lambda: load_config(DATA_DIR),
    save_fizgig=_save_fizgig_connection,
)


_FIZGIG_PAYLOAD_CACHE: dict = {"at": 0.0, "url": "", "payload": None}
_FIZGIG_PAYLOAD_TTL = 20.0


def _fizgig_payload() -> dict:
    cfg = load_config(DATA_DIR)
    public = public_config(cfg, fizgig_public_instances(DATA_DIR))
    if not cfg["url"]:
        return {**public, "connected": False,
                "detail": "尚未连接 Fizgig：部署 modal-fizgig 后，在这里填入 Web URL 和 Modal 代理令牌"}
    cached = _FIZGIG_PAYLOAD_CACHE
    if (cached["payload"] and cached["url"] == cfg["url"]
            and time.time() - float(cached["at"]) < _FIZGIG_PAYLOAD_TTL):
        return {**cached["payload"]}
    try:
        client = _fizgig_client()
        schema = client.schema()
        stats = client.stats()
        run = client.run()
        datasets = client.datasets()
        outputs = client.outputs()
        payload = {**public, "connected": True,
                   "detail": f"Fizgig 已连接 · {stats.get('device_name') or 'GPU'}",
                   "schema": schema, "stats": stats, "run": run,
                   "datasets": datasets, "outputs": outputs}
        _FIZGIG_PAYLOAD_CACHE.update(at=time.time(), url=cfg["url"], payload=payload)
        return {**payload}
    except FizgigError as exc:
        return {**public, "connected": False, "detail": str(exc)}


def _fizgig_error(exc: FizgigError, *, status: int = 502):
    return JSONResponse({"error": str(exc)}, status_code=status)


def _fizgig_upload(name: str, *, control_dataset: str = "") -> dict:
    dataset_dir = _dataset_dir(name)
    if not dataset_dir:
        raise FizgigError("数据集尚未组装：先在「组装与导出」生成成对图片和 caption")
    try:
        info = json.loads((dataset_dir / "dataset_info.json").read_text())
    except (OSError, ValueError):
        info = {}
    if not isinstance(info, dict):
        info = {}
    fingerprint = dataset_cache.fingerprint_dataset(dataset_dir)
    zip_path = make_upload_zip(dataset_dir)
    zip_bytes = zip_path.stat().st_size
    try:
        uploaded = _fizgig_client().upload_dataset(zip_path, name)
    finally:
        zip_path.unlink(missing_ok=True)
    remote = _fizgig_client().datasets()
    dataset = next((item for item in remote.get("datasets", [])
                    if item.get("name") == name), None)
    control = None
    control_fingerprint: dict = {}
    control_zip_bytes = 0
    raw_dir = DATA_DIR / "raw" / name
    meta_i2i = (str(info.get("type") or "").strip().lower() == "i2i"
                or bool(str(info.get("control_dir") or "").strip()))
    is_i2i = i2i_store.is_i2i(raw_dir) or bool(control_dataset) or meta_i2i
    if is_i2i:
        control_dir = dataset_dir / "_control"
        if not control_dir.is_dir():
            raise FizgigError("i2i 数据集缺少 _control（start）目录，重新组装后再上传")
        control_name = (control_dataset or "").strip()
        if not control_name:
            control_name = str(info.get("control_dataset") or "").strip()
        control_name = control_name or f"{name}_start"
        control_fingerprint = dataset_cache.fingerprint_dataset(control_dir)
        control_zip = make_upload_zip(control_dir)
        control_zip_bytes = control_zip.stat().st_size
        try:
            control_uploaded = _fizgig_client().upload_dataset(
                control_zip, control_name)
        finally:
            control_zip.unlink(missing_ok=True)
        remote = _fizgig_client().datasets()
        control = next((item for item in remote.get("datasets", [])
                        if item.get("name") == control_name), None)
        if not control or not control.get("path"):
            raise FizgigError(f"Fizgig 上找不到 i2i 控制集：{control_name}")
        _record_control_dataset(dataset_dir, control_name)
    uploaded_at = datetime.now().astimezone().isoformat(timespec="seconds")
    remote_path = str((dataset or {}).get("path") or uploaded.get("folder") or "")
    if remote_path:
        dataset_cache.record_upload(
            DATA_DIR, name, fingerprint,
            remote_name=name, remote_path=remote_path,
            upload_bytes=zip_bytes, uploaded_at=uploaded_at,
            source="studio_train",
        )
    if control and control_fingerprint:
        dataset_cache.record_upload(
            DATA_DIR, str(control.get("name") or control_name), control_fingerprint,
            remote_name=str(control.get("name") or control_name),
            remote_path=str(control.get("path") or ""),
            upload_bytes=control_zip_bytes, uploaded_at=uploaded_at,
            source="studio_train_control",
        )
    return {"uploaded": uploaded, "dataset": dataset, "control_dataset": control,
            "files": uploaded.get("saved") or [],
            "folder": uploaded.get("folder") or "",
            "fingerprint": fingerprint["fingerprint"],
            "file_count": int(fingerprint["files"]),
            "bytes": zip_bytes,
            "control_fingerprint": str(control_fingerprint.get("fingerprint") or ""),
            "control_file_count": int(control_fingerprint.get("files") or 0),
            "control_bytes": control_zip_bytes}


def _remote_datasets_by_name(client: FizgigClient) -> dict[str, dict]:
    payload = client.datasets()
    rows = payload.get("datasets") if isinstance(payload, dict) else None
    return {str(item.get("name") or ""): item for item in rows or []
            if isinstance(item, dict) and item.get("name")}


def _ensure_fizgig_dataset(name: str, *, control_dataset: str = "",
                           upload: bool = True) -> dict:
    """Reuse a remote dataset only when its upload receipt matches local content.

    A remote folder with the expected name is not enough: rebuilding the local
    dataset keeps that name while changing captions/images.  The persisted
    receipt records the fingerprint that was actually uploaded.  Missing or
    legacy receipts are treated as a cache miss, so the first enqueue after an
    upgrade re-uploads once instead of silently reusing unknown content.
    """
    dataset_dir = _dataset_dir(name)
    if dataset_dir is None:
        raise FizgigError("数据集尚未组装：先在「组装与导出」生成成对图片和 caption")
    try:
        info = json.loads((dataset_dir / "dataset_info.json").read_text())
    except (OSError, ValueError):
        info = {}
    if not isinstance(info, dict):
        info = {}

    raw_dir = DATA_DIR / "raw" / name
    meta_i2i = (str(info.get("type") or "").strip().lower() == "i2i"
                or bool(str(info.get("control_dir") or "").strip()))
    is_i2i = i2i_store.is_i2i(raw_dir) or bool(control_dataset) or meta_i2i
    control_name = str(control_dataset or "").strip()
    control_dir = dataset_dir / "_control"
    if is_i2i:
        control_name = (control_name
                        or str(info.get("control_dataset") or "").strip()
                        or f"{name}_start")
    control_fingerprint: dict = {}
    if is_i2i and control_dir.is_dir():
        control_fingerprint = dataset_cache.fingerprint_dataset(control_dir)

    fingerprint = dataset_cache.fingerprint_dataset(dataset_dir)
    remote = _remote_datasets_by_name(_fizgig_client())
    target = remote.get(name) or {}
    target_path = str(target.get("path") or "")
    target_record = dataset_cache.get_record(DATA_DIR, name)
    target_cached = bool(
        target_path
        and dataset_cache.record_matches(
            target_record, fingerprint, remote_name=name, remote_path=target_path)
    )

    control = (remote.get(control_name) or {}) if is_i2i else {}
    control_path = str(control.get("path") or "")
    control_record = (dataset_cache.get_record(DATA_DIR, control_name)
                      if is_i2i else {})
    control_cached = bool(
        not is_i2i or (
            control_path and control_fingerprint
            and dataset_cache.record_matches(
                control_record, control_fingerprint,
                remote_name=control_name, remote_path=control_path)
        )
    )

    if target_cached and control_cached:
        return {
            "dataset_cached": True,
            "dataset_uploaded": None,
            "dataset_fingerprint": fingerprint["fingerprint"],
            "dataset_remote": {"name": name, "path": target_path},
            "control_dataset_cached": bool(control_cached) if is_i2i else None,
            "control_dataset_fingerprint": str(
                control_fingerprint.get("fingerprint") or ""),
            "control_dataset_remote": ({"name": control_name, "path": control_path}
                                       if is_i2i else {}),
            "dataset_cache_error": "",
        }

    if not upload:
        return {
            "dataset_cached": False,
            "dataset_uploaded": None,
            "dataset_fingerprint": fingerprint["fingerprint"],
            "dataset_remote": {"name": name, "path": target_path},
            "control_dataset_cached": bool(control_cached) if is_i2i else None,
            "control_dataset_fingerprint": str(
                control_fingerprint.get("fingerprint") or ""),
            "control_dataset_remote": ({"name": control_name, "path": control_path}
                                       if is_i2i else {}),
            "dataset_cache_error": "",
        }

    uploaded = _fizgig_upload(
        name, control_dataset=control_name if is_i2i else "")
    dataset = uploaded.get("dataset") or {}
    control = uploaded.get("control_dataset") or {}
    files = int(uploaded.get("file_count") or 0)
    upload_bytes = int(uploaded.get("bytes") or 0)
    control_files = int(uploaded.get("control_file_count") or 0)
    control_bytes = int(uploaded.get("control_bytes") or 0)
    return {
        "dataset_cached": False,
        "dataset_uploaded": {
            "files": files + control_files,
            "bytes": upload_bytes + control_bytes,
            "dataset_files": files,
            "dataset_bytes": upload_bytes,
            "control_files": control_files,
            "control_bytes": control_bytes,
        },
        "dataset_fingerprint": str(uploaded.get("fingerprint") or ""),
        "dataset_remote": {"name": name,
                           "path": str(dataset.get("path") or uploaded.get("folder") or "")},
        "control_dataset_cached": False if is_i2i else None,
        "control_dataset_fingerprint": str(
            uploaded.get("control_fingerprint") or ""),
        "control_dataset_remote": ({
            "name": str(control.get("name") or control_name),
            "path": str(control.get("path") or ""),
        } if is_i2i else {}),
        "dataset_cache_error": "",
    }


def _record_control_dataset(dataset_dir: Path, control_name: str) -> None:
    """Persist the remote control-folder name for later enqueues."""
    info_path = dataset_dir / "dataset_info.json"
    try:
        info = json.loads(info_path.read_text())
    except (OSError, ValueError):
        info = {}
    if not isinstance(info, dict):
        info = {}
    if (info.get("control_dataset") == control_name
            and str(info.get("control_dir") or "").strip()):
        return
    info["control_dataset"] = control_name
    info.setdefault("control_dir", "_control")
    _write_text_atomic(info_path,
                       json.dumps(info, ensure_ascii=False, indent=2) + "\n")


def _dataset_control_dataset(name: str) -> str:
    """The remote control-folder name persisted by a previous upload."""
    dataset_dir = _dataset_dir(name)
    if dataset_dir is None:
        return ""
    try:
        info = json.loads((dataset_dir / "dataset_info.json").read_text())
    except (OSError, ValueError):
        return ""
    if not isinstance(info, dict):
        return ""
    return str(info.get("control_dataset") or "").strip()


def _fizgig_remote_dataset(name: str) -> dict | None:
    remote = _fizgig_client().datasets()
    return next((item for item in remote.get("datasets", [])
                 if item.get("name") == name), None)


@app.get("/api/fizgig")
def fizgig_state():
    return _fizgig_payload()


@app.put("/api/fizgig")
def update_fizgig_connection(body: FizgigConnectionBody):
    patch = body.model_dump(exclude_none=True)
    url = str(patch.get("url") or "").strip()
    if url and not url.startswith(("http://", "https://")):
        return JSONResponse({"error": "Fizgig 地址必须以 http:// 或 https:// 开头"},
                            status_code=400)
    save_config(DATA_DIR, patch)
    _reset_fizgig_client()
    return _fizgig_payload()


def _fizgig_url_error(url: str):
    if not url:
        return None
    if not url.startswith(("http://", "https://")):
        return JSONResponse({"error": "Fizgig 地址必须以 http:// 或 https:// 开头"},
                            status_code=400)
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and (
            host in {"127.0.0.1", "localhost", "0.0.0.0", "::1"}
            or host.endswith(".local") or host.endswith(".localhost")):
        return JSONResponse(
            {"error": "本地/隧道地址应使用 http://，不要用 https://127.0.0.1"},
            status_code=400)
    return None


@app.get("/api/fizgig/instances")
def fizgig_instances():
    return fizgig_public_instances(DATA_DIR)


@app.post("/api/fizgig/instances")
def create_fizgig_instance_endpoint(body: FizgigInstanceBody):
    payload = body.model_dump(exclude_none=True)
    error = _fizgig_url_error(str(payload.get("url") or "").strip())
    if error:
        return error
    values = {key: payload[key]
              for key in ("url", "proxy_token", "password", "launcher")
              if key in payload}
    try:
        create_fizgig_instance(DATA_DIR, values, name=body.name)
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    _reset_fizgig_client()
    return fizgig_public_instances(DATA_DIR)


@app.patch("/api/fizgig/instances/{instance_id}")
def update_fizgig_instance_endpoint(instance_id: str, body: FizgigInstancePatch):
    patch = body.model_dump(exclude_none=True)
    if "url" in patch:
        error = _fizgig_url_error(str(patch["url"]).strip())
        if error:
            return error
    try:
        update_fizgig_instance(DATA_DIR, instance_id, patch)
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    _reset_fizgig_client()
    return fizgig_public_instances(DATA_DIR)


@app.delete("/api/fizgig/instances/{instance_id}")
def delete_fizgig_instance_endpoint(instance_id: str):
    try:
        delete_fizgig_instance(DATA_DIR, instance_id)
    except instance_store.InstanceError as exc:
        status = 400 if "保留" in str(exc) else 404
        return JSONResponse({"error": str(exc)}, status_code=status)
    _reset_fizgig_client()
    return fizgig_public_instances(DATA_DIR)


@app.post("/api/fizgig/instances/{instance_id}/select")
def select_fizgig_instance_endpoint(instance_id: str):
    try:
        select_fizgig_instance(DATA_DIR, instance_id)
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    _reset_fizgig_client()
    return fizgig_public_instances(DATA_DIR)


@app.post("/api/fizgig/instances/{instance_id}/test")
def test_fizgig_instance(instance_id: str, timeout: float = 30.0):
    """Probe one instance without switching away from the current one."""
    try:
        connection = fizgig_instance_connection(DATA_DIR, instance_id)
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    url = connection["url"]
    if not url:
        return {"reachable": False, "url": "", "detail": "这个实例还没有填 Fizgig URL",
                "device": ""}
    client = FizgigClient(url, connection["proxy_token"],
                          password=connection.get("password", ""),
                          timeout=max(1.0, min(float(timeout), 120.0)))
    try:
        result = client.probe()
    except FizgigError as exc:
        return {"reachable": False, "url": url, "detail": str(exc), "device": ""}
    return {"reachable": True, "url": url,
            "detail": str(result.get("detail") or "Fizgig 可达"),
            "device": str(result.get("device") or "")}


@app.post("/api/fizgig/upload")
def upload_fizgig_dataset(body: FizgigUploadBody):
    name = body.name.strip()
    if not _NAME_RE.match(name):
        return JSONResponse({"error": "not found"}, status_code=404)
    try:
        uploaded = _fizgig_upload(name)
        return {"ok": True, "name": name, **uploaded,
                "dataset_cached": False,
                "dataset_uploaded": {"files": uploaded["file_count"],
                                     "bytes": uploaded["bytes"]}}
    except FizgigError as exc:
        return _fizgig_error(exc)


@app.post("/api/fizgig/train")
def start_fizgig_training(body: FizgigTrainBody):
    name = body.name.strip()
    if not _NAME_RE.match(name):
        return JSONResponse({"error": "not found"}, status_code=404)
    cfg = load_config(DATA_DIR)
    try:
        uploaded = None
        dataset = _fizgig_remote_dataset(name)
        is_i2i = i2i_store.is_i2i(DATA_DIR / "raw" / name)
        if body.upload:
            uploaded = _fizgig_upload(name)
            dataset = uploaded.get("dataset")
        if not dataset or not dataset.get("path"):
            raise FizgigError("Fizgig 上找不到这个训练文件夹；先上传数据集")
        control = (uploaded or {}).get("control_dataset")
        if is_i2i and not control:
            control = _fizgig_remote_dataset(
                _dataset_control_dataset(name) or f"{name}_start")
        if is_i2i and (not control or not control.get("path")):
            raise FizgigError("Fizgig 上找不到 i2i 控制集；先上传数据集")
        family_key = body.family or cfg["family"]
        lora_name = body.lora_name or cfg["lora_name"] or name
        epochs = body.epochs or cfg["epochs"]
        megapixels = body.megapixels or cfg["megapixels"]
        preset = body.preset if body.preset else cfg["preset"]
        sample_prompts = (body.sample_prompts if body.sample_prompts is not None
                          else (body.sample_prompt or cfg["sample_prompts"]))
        trigger = _dataset_trigger(name)
        if trigger:
            triggered = prompts_for_trigger(sample_prompts, trigger)
            if triggered:
                sample_prompts = triggered
        schema = _fizgig_client().schema()
        family, values = build_train_values(
            schema, family_key, lora_name=lora_name, epochs=epochs,
            megapixels=megapixels, preset=preset,
            sample_prompt=sample_prompts,
            train_mode="i2i" if is_i2i else "t2i",
            edit_instruction=(body.edit_instruction or _i2i_edit_instruction(name)),
            edit_dir=str(control.get("path")) if control else "",
            overrides=body.overrides,
        )
        image_folder = str(dataset["path"])
        plan = _fizgig_client().plan(family_key, values, image_folder)
        problems = plan.get("problems") or []
        warnings = plan.get("warnings") or []
        if problems:
            return {"ok": False, "error": "Fizgig 无法启动这个训练",
                    "problems": problems, "plan": plan, "values": values}
        if warnings and not body.force:
            return {"ok": False, "error": "Fizgig 启动检查有警告",
                    "warnings": warnings, "plan": plan, "values": values}
        result = _fizgig_client().start(family_key, values, image_folder,
                                        anyway=body.force)
        if result.get("error") or result.get("problems"):
            return {"ok": False,
                    "error": result.get("error") or "Fizgig 无法启动训练",
                    "problems": result.get("problems") or [],
                    "warnings": result.get("warnings") or [],
                    "plan": plan, "values": values}
        if result.get("warnings") and not body.force:
            return {"ok": False, "error": "Fizgig 启动检查有警告",
                    "warnings": result.get("warnings") or [],
                    "plan": plan, "values": values}
        save_config(DATA_DIR, {"family": family_key, "preset": preset,
                              "epochs": epochs, "megapixels": megapixels,
                              "lora_name": lora_name,
                              "sample_prompts": sample_prompts})
        return {"ok": True, "uploaded": uploaded, "dataset": dataset,
                "family": family_key, "values": values, "plan": plan,
                "warnings": warnings, "start": result,
                "run": _fizgig_client().run()}
    except FizgigError as exc:
        return _fizgig_error(exc)


def _training_has_active_run() -> bool:
    try:
        jobs = training_queue.summary().get("jobs") or []
    except Exception:  # noqa: BLE001 - a broken queue must not break the log view
        return False
    return any(str(job.get("status") or "") in {"uploading", "starting", "running"}
               for job in jobs)


@app.get("/api/fizgig/run")
def fizgig_run(since: int = 0):
    # Idle: answer from memory. Polling a Modal container with nothing to train
    # keeps it warm (and billed) for as long as the page stays open.
    if not _training_has_active_run():
        return {"run": None, "logs": [], "next": since}
    try:
        client = _fizgig_client()
        run = client.run()
        logs = client.log_lines(since=since, wait=1.5)
        return {"run": run, "logs": logs.get("lines") or [],
                "next": logs.get("next") or since}
    except FizgigError as exc:
        return _fizgig_error(exc)


@app.post("/api/fizgig/stop")
def stop_fizgig_training():
    try:
        return {"ok": True, "result": _fizgig_client().stop()}
    except FizgigError as exc:
        return _fizgig_error(exc)


@app.get("/api/fizgig/outputs")
def fizgig_outputs():
    try:
        outputs = _fizgig_client().outputs()
        for run in outputs.get("runs", []):
            for item in run.get("files", []):
                item["download"] = ("/api/fizgig/download?path="
                                     + quote(str(item.get("path") or ""), safe=""))
        return outputs
    except FizgigError as exc:
        return _fizgig_error(exc)


@app.get("/api/fizgig/download")
def download_fizgig_output(path: str):
    """Proxy one LoRA checkpoint so the browser never sees Modal/Fizgig auth."""
    try:
        outputs = _fizgig_client().outputs()
        allowed = {item.get("path") for run in outputs.get("runs", [])
                   for item in run.get("files", [])}
        if path not in allowed or not str(path).lower().endswith(".safetensors"):
            return JSONResponse({"error": "not found"}, status_code=404)
        upstream = _fizgig_client().open_download(path)
    except FizgigError as exc:
        return _fizgig_error(exc)

    def chunks():
        try:
            yield from upstream.iter_content(chunk_size=1 << 20)
        finally:
            upstream.close()

    filename = Path(path).name
    return StreamingResponse(
        chunks(), media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


class ModalRuntimeBody(BaseModel):
    project_dir: str | None = None
    app_file: str | None = None
    cli_path: str | None = None
    app_name: str | None = None
    profile: str | None = None
    environment: str | None = None
    gpu: str | None = None
    allowed_gpus: list[str] | None = None
    auto_gpu: bool | None = None
    min_containers: int | None = Field(default=None, ge=0, le=1)
    scaledown_seconds: int | None = Field(default=None, ge=60, le=3600)
    prefetch_models: bool | None = None
    auto_proxy_token: bool | None = None
    auto_stop: bool | None = None
    stop_grace_seconds: int | None = Field(default=None, ge=0, le=3600)
    startup_timeout_seconds: int | None = Field(default=None, ge=60, le=7200)
    fizgig_url: str | None = None
    proxy_token: str | None = None


class ModalConfigUpdateBody(BaseModel):
    gpu: str | None = None
    auto_stop: bool | None = None
    min_containers: int | None = Field(default=None, ge=0, le=1)
    scaledown_seconds: int | None = Field(default=None, ge=60, le=3600)


class FizgigProcessBody(BaseModel):
    host: str | None = None
    workdir: str | None = None
    start_command: str | None = None
    stop_command: str | None = None
    health_url: str | None = None
    startup_timeout_seconds: int | None = Field(default=None, ge=30, le=7200)
    stop_timeout_seconds: int | None = Field(default=None, ge=5, le=600)


class CaptionLocalBody(BaseModel):
    models_dir: str | None = None
    model_file: str | None = None
    mmproj_file: str | None = None
    port: int | None = Field(default=None, ge=1024, le=65535)
    llama_server: str | None = None


class CaptionOpenAIBody(BaseModel):
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    max_tokens: int | None = Field(default=None, ge=16, le=8192)
    timeout: float | None = Field(default=None, ge=10, le=1800)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, ge=0, le=1)
    provider_id: str | None = None


class CaptionBackendBody(BaseModel):
    backend: str | None = None
    local: CaptionLocalBody | None = None
    openai: CaptionOpenAIBody | None = None


def _caption_payload() -> dict:
    config = load_caption_config(DATA_DIR)
    status = caption_service.status()
    endpoint = resolve_caption_openai(DATA_DIR, config) if config["backend"] == "openai" else {}
    url = str(endpoint.get("base_url") or status.get("url") or "")
    api_key = str(endpoint.get("api_key") or "")
    ok, detail = caption_service_up(url, api_key=api_key)
    return {
        **public_caption_config(config),
        "status": {**status, "reachable": ok, "detail": detail},
    }


@app.get("/api/modal")
def modal_runtime_state():
    try:
        return modal_runtime.status()
    except Exception as exc:  # noqa: BLE001 - configuration stays inspectable
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.put("/api/modal")
def update_modal_runtime(body: ModalRuntimeBody):
    patch = body.model_dump(exclude_none=True)
    url = str(patch.pop("fizgig_url", "") or "").strip().rstrip("/")
    proxy_token = patch.pop("proxy_token", None)
    if url and not url.startswith(("http://", "https://")):
        return JSONResponse({"error": "Fizgig URL 必须以 http:// 或 https:// 开头"},
                            status_code=400)
    try:
        state = modal_runtime.save(patch)
        fizgig_patch: dict = {}
        if url:
            fizgig_patch["url"] = url
        if proxy_token is not None:
            fizgig_patch["proxy_token"] = str(proxy_token).strip()
        if fizgig_patch:
            _save_fizgig_connection(fizgig_patch)
            state = modal_runtime.status()
        return state
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/api/modal/config")
def update_modal_config(body: ModalConfigUpdateBody):
    """Agent-facing Modal launch config with GPU validation and cost notes."""
    try:
        current = modal_runtime.status()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)
    patch = body.model_dump(exclude_none=True)
    allowed = current.get("allowed_gpus") or list(gpu_catalog.DEFAULT_ALLOWED)
    if "gpu" in patch:
        wanted = gpu_catalog.head(str(patch["gpu"]))
        if wanted not in allowed:
            return {"ok": False, "error": "gpu_not_allowed", "allowed": allowed}
        patch["gpu"] = wanted
    old_gpu = gpu_catalog.head(str(current.get("gpu") or ""))
    try:
        state = modal_runtime.save(patch)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=400)
    gpu_id = gpu_catalog.head(str(state.get("gpu") or ""))
    entry = gpu_catalog.gpu(gpu_id)
    usd_per_hour = entry.usd_per_hour if entry else 0.0
    min_containers = int(state.get("min_containers") or 0)
    auto_stop = bool(state.get("auto_stop"))
    cost_note = ""
    if min_containers > 0 and not auto_stop:
        cost_note = (f"min_containers={min_containers} 且 auto_stop=false："
                     f"容器常驻计费 ${usd_per_hour:.2f}/hr（即使无任务）")
    return {
        "ok": True,
        "config": {
            "gpu": gpu_id,
            "vram_gb": entry.vram_gb if entry else 0,
            "usd_per_hour": usd_per_hour,
            "auto_stop": auto_stop,
            "min_containers": min_containers,
            "scaledown_seconds": int(state.get("scaledown_seconds") or 0),
        },
        "requires_redeploy": bool(old_gpu and gpu_id and old_gpu != gpu_id),
        "cost_note": cost_note,
    }


@app.post("/api/modal/start")
def start_modal_runtime():
    try:
        return modal_runtime.start()
    except ModalRuntimeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.post("/api/modal/stop")
def stop_modal_runtime():
    try:
        return modal_runtime.stop()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


class ModalInstanceBody(BaseModel):
    name: str = Field(default="", max_length=80)
    project_dir: str | None = None
    app_file: str | None = None
    cli_path: str | None = None
    app_name: str | None = None
    workspace_volume: str | None = None
    profile: str | None = None
    environment: str | None = None
    gpu: str | None = None
    allowed_gpus: list[str] | None = None
    auto_gpu: bool | None = None
    min_containers: int | None = Field(default=None, ge=0, le=1)
    scaledown_seconds: int | None = Field(default=None, ge=60, le=3600)
    prefetch_models: bool | None = None
    auto_proxy_token: bool | None = None
    auto_stop: bool | None = None
    stop_grace_seconds: int | None = Field(default=None, ge=0, le=3600)
    startup_timeout_seconds: int | None = Field(default=None, ge=60, le=7200)


class ModalInstancePatch(ModalInstanceBody):
    pass


@app.get("/api/modal/instances")
def modal_instances():
    return modal_public_instances(DATA_DIR)


@app.post("/api/modal/instances")
def create_modal_instance_endpoint(body: ModalInstanceBody):
    try:
        return create_modal_instance(DATA_DIR, body.model_dump(exclude_none=True),
                                     name=body.name)
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.patch("/api/modal/instances/{instance_id}")
def update_modal_instance_endpoint(instance_id: str, body: ModalInstancePatch):
    try:
        return update_modal_instance(DATA_DIR, instance_id,
                                     body.model_dump(exclude_none=True))
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)


@app.delete("/api/modal/instances/{instance_id}")
def delete_modal_instance_endpoint(instance_id: str):
    try:
        return delete_modal_instance(DATA_DIR, instance_id)
    except instance_store.InstanceError as exc:
        status = 400 if "保留" in str(exc) else 404
        return JSONResponse({"error": str(exc)}, status_code=status)


@app.post("/api/modal/instances/{instance_id}/select")
def select_modal_instance_endpoint(instance_id: str):
    try:
        return select_modal_instance(DATA_DIR, instance_id)
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)


@app.post("/api/modal/instances/{instance_id}/check")
def check_modal_instance(instance_id: str):
    """Project/CLI/app checks for one instance without switching to it."""
    try:
        return modal_instance_diagnostics(DATA_DIR, instance_id)
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.get("/api/fizgig/process")
def fizgig_process_state():
    try:
        return fizgig_process.reconcile()
    except Exception as exc:  # noqa: BLE001 - configuration stays inspectable
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.put("/api/fizgig/process")
def update_fizgig_process(body: FizgigProcessBody):
    try:
        return fizgig_process.save(body.model_dump(exclude_none=True))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/api/fizgig/process/start")
def start_fizgig_process():
    try:
        return fizgig_process.start()
    except FizgigProcessError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.post("/api/fizgig/process/stop")
def stop_fizgig_process():
    try:
        return fizgig_process.stop()
    except FizgigProcessError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.get("/api/caption")
def caption_backend_state():
    try:
        return _caption_payload()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.put("/api/caption")
def update_caption_backend(body: CaptionBackendBody):
    try:
        save_caption_config(DATA_DIR, body.model_dump(exclude_none=True))
        return _caption_payload()
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/api/caption/test")
def test_caption_backend():
    try:
        config = load_caption_config(DATA_DIR)
        endpoint = resolve_caption_openai(DATA_DIR, config) if config["backend"] == "openai" else {}
        url = str(endpoint.get("base_url") or "") if config["backend"] == "openai" else caption_service.default_url
        api_key = str(endpoint.get("api_key") or "") if config["backend"] == "openai" else ""
        ok, detail = caption_service_up(url, api_key=api_key)
        return {"reachable": ok, "url": url, "detail": detail,
                "model": detail if ok else None, "backend": config["backend"]}
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/api/caption/start")
def start_caption_backend():
    try:
        target = caption_service.start_manual()
        return {"ok": True, "url": target["url"], **_caption_payload()}
    except CaptionServiceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.post("/api/caption/stop")
def stop_caption_backend():
    try:
        return {"ok": True, **caption_service.stop_manual()}
    except CaptionServiceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)


class CaptionInstanceBody(BaseModel):
    name: str = Field(default="", max_length=80)
    backend: str | None = None
    local: CaptionLocalBody | None = None
    openai: CaptionOpenAIBody | None = None


class CaptionInstancePatch(CaptionInstanceBody):
    pass


class CaptionModelsBody(BaseModel):
    provider_id: str = ""
    instance_id: str = ""
    base_url: str = ""
    api_key: str = ""
    refresh: bool = False


@app.get("/api/caption/instances")
def caption_instances():
    return caption_public_instances(DATA_DIR)


@app.post("/api/caption/models")
def caption_models(body: CaptionModelsBody):
    """Discover models for the caption form without persisting its draft URL/key."""
    provider_id = body.provider_id.strip()
    try:
        if provider_id:
            return {**model_provider_registry.list_models(
                provider_id, refresh=body.refresh), "source": "provider"}
        base_url = body.base_url.strip()
        api_key = body.api_key
        if body.instance_id:
            try:
                config = load_caption_instance(DATA_DIR, body.instance_id)
            except instance_store.InstanceError as exc:
                return JSONResponse({"error": str(exc)}, status_code=404)
            if config.get("backend") == "openai":
                provider_id = str(config["openai"].get("provider_id") or "").strip()
                if provider_id:
                    return {**model_provider_registry.list_models(
                        provider_id, refresh=body.refresh), "source": "provider"}
                endpoint = resolve_caption_openai(DATA_DIR, config)
                base_url = base_url or str(endpoint.get("base_url") or "")
                api_key = api_key or str(endpoint.get("api_key") or "")
        return {**model_provider_registry.discover_models(base_url, api_key),
                "source": "manual"}
    except Exception as exc:  # noqa: BLE001
        return _model_provider_error(exc)


@app.post("/api/caption/instances")
def create_caption_instance_endpoint(body: CaptionInstanceBody):
    try:
        return create_caption_instance(DATA_DIR, body.model_dump(exclude_none=True),
                                       name=body.name)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.patch("/api/caption/instances/{instance_id}")
def update_caption_instance_endpoint(instance_id: str, body: CaptionInstancePatch):
    try:
        return update_caption_instance(DATA_DIR, instance_id,
                                       body.model_dump(exclude_none=True))
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.delete("/api/caption/instances/{instance_id}")
def delete_caption_instance_endpoint(instance_id: str):
    try:
        return delete_caption_instance(DATA_DIR, instance_id)
    except instance_store.InstanceError as exc:
        status = 400 if "保留" in str(exc) else 404
        return JSONResponse({"error": str(exc)}, status_code=status)


@app.post("/api/caption/instances/{instance_id}/select")
def select_caption_instance_endpoint(instance_id: str):
    try:
        return select_caption_instance(DATA_DIR, instance_id)
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)


@app.post("/api/caption/instances/{instance_id}/test")
def test_caption_instance(instance_id: str):
    """Probe one caption instance without switching away from the current one."""
    try:
        config = load_caption_instance(DATA_DIR, instance_id)
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    if config["backend"] == "openai":
        endpoint = resolve_caption_openai(DATA_DIR, config)
        url = str(endpoint.get("base_url") or "")
        api_key = str(endpoint.get("api_key") or "")
    else:
        port = int(config["local"].get("port") or 8765)
        url, api_key = f"http://127.0.0.1:{port}/v1", ""
    ok, detail = caption_service_up(url, api_key=api_key)
    return {"reachable": ok, "url": url, "detail": detail,
            "instance_id": instance_id, "backend": config["backend"]}


class TrainingQueueBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    strategy: str = "test"
    family: str = ""
    lora_name: str = ""
    epochs: int | None = Field(default=None, ge=1, le=500)
    megapixels: str = ""
    preset: str = ""
    sample_prompt: str = ""
    sample_prompts: list[str] | None = None
    formal_epochs: int | None = Field(default=None, ge=1, le=500)
    formal_megapixels: str = ""
    train_mode: str = "auto"
    control_dataset: str = Field(default="", max_length=160)
    edit_instruction: str = ""
    sample_reference_dataset: str | None = Field(default=None, max_length=64)
    sample_reference_dir: str | None = Field(default=None, max_length=500)
    sample_references: list[str] | None = None
    sample_pairing: str = "one_to_one"
    sample_use_ref_captions: bool = False
    sample_max_outputs: int = Field(default=12, ge=1, le=200)
    sample_prompts_exact: list[str] | None = None
    dry_run: bool = False
    force: bool = False
    on_conflict: str = "fail"
    overrides: dict = Field(default_factory=dict)


class TrainingApproveBody(BaseModel):
    epochs: int | None = Field(default=None, ge=1, le=500)
    megapixels: str = ""
    on_conflict: str = "fail"


class TrainingContinueBody(BaseModel):
    target_epochs: int = Field(ge=1, le=500)
    mode: str = "after_current"
    confirm_stop: bool = False
    # ``None`` means "inherit the parent job"; an explicit value (including
    # false/empty) overrides it for this continuation only.
    sample_reference_dataset: str | None = Field(default=None, max_length=64)
    sample_reference_dir: str | None = Field(default=None, max_length=500)
    sample_references: list[str] | None = None
    sample_pairing: str | None = None
    sample_use_ref_captions: bool | None = None
    sample_max_outputs: int | None = Field(default=None, ge=1, le=200)
    sample_prompts: list[str] | None = None
    sample_prompts_exact: list[str] | None = None
    sample_every_n_epochs: int | None = Field(default=None, ge=0, le=1000)


class SamplePromptsBody(BaseModel):
    dataset: str = Field(min_length=1, max_length=64)
    count: int = Field(default=4, ge=1, le=8)
    trigger: str = Field(default="", max_length=160)
    mode: str = "test"
    direction: str = Field(default="", max_length=500)
    provider_id: str = Field(default="", max_length=64)
    model_id: str = Field(default="", max_length=240)


def _queue_error(exc: Exception):
    if isinstance(exc, KeyError):
        return JSONResponse({"error": "训练队列项不存在"}, status_code=404)
    if isinstance(exc, TrainingConflictError):
        resolution = exc.resolution
        return JSONResponse({
            "ok": False,
            "error": str(exc),
            "would_queue": False,
            "on_conflict": resolution.get("on_conflict") or "fail",
            "requested_lora_name": resolution.get("requested_lora_name") or "",
            "resolved_lora_name": None,
            "overwrite": False,
            "conflicts": exc.conflicts,
            "conflict_details": exc.details,
        }, status_code=409)
    if isinstance(exc, ValueError):
        return JSONResponse({"error": str(exc)}, status_code=400)
    if isinstance(exc, FizgigError):
        return _fizgig_error(exc)
    return JSONResponse({"error": str(exc)}, status_code=500)


def _dry_run_error(exc: Exception):
    """A failed preview is a JSON result, never a job followed by an error."""
    if isinstance(exc, KeyError):
        status, message = 404, "训练队列项不存在"
    elif isinstance(exc, ValueError):
        status, message = 400, str(exc)
    elif isinstance(exc, FizgigError):
        status, message = 502, str(exc)
    else:
        status, message = 500, str(exc)
    return JSONResponse({
        "ok": False,
        "dry_run": True,
        "would_queue": False,
        "error": message,
        "conflicts": [],
        "conflict_details": [],
        "warnings": [],
    }, status_code=status)


@app.get("/api/train/queue")
def training_queue_state():
    try:
        return training_queue.summary()
    except Exception as exc:  # noqa: BLE001 - queue remains inspectable
        return _queue_error(exc)


@app.post("/api/train/sample-prompts")
def generate_train_sample_prompts(body: SamplePromptsBody):
    """Use the configured agent provider/model to draft preview prompts."""
    dataset_dir = _dataset_dir(body.dataset.strip())
    if dataset_dir is None:
        return JSONResponse({"error": "数据集不存在"}, status_code=404)
    mode = body.mode if body.mode in {"test", "formal"} else "test"
    selection = model_provider_registry.default_selection()
    provider_id = body.provider_id.strip() or str(selection.get("provider_id") or "")
    model_id = body.model_id.strip() or str(selection.get("model_id") or "")
    if not provider_id or not model_id:
        return JSONResponse({
            "error": "还没有选择生成用的 Provider / 模型；先在设置里选择",
            "settings_route": "#/settings",
        }, status_code=400)
    context = dataset_prompt_context(dataset_dir)
    trigger = body.trigger.strip() or str(context.get("trigger") or "")
    if not scheme_mod.uses_trigger(str(context.get("scheme") or "")):
        trigger = ""
    try:
        model_provider_registry.require_available(provider_id, model_id)
        provider = model_provider_registry.provider_connection(provider_id)
        prompts = generate_sample_prompts(
            base_url=str(provider.get("base_url") or ""),
            token=str(provider.get("token") or ""),
            model_id=model_id,
            trigger=trigger,
            captions=context["captions"],
            tags=context["tags"],
            count=body.count,
            mode=mode,
            direction=body.direction,
        )
        return {
            "prompts": prompts,
            "dataset": body.dataset.strip(),
            "trigger": trigger,
            "provider_id": provider_id,
            "model_id": model_id,
        }
    except ModelUnavailableError as exc:
        return JSONResponse(exc.as_payload(), status_code=409)
    except ModelProviderError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except SamplePromptError as exc:
        return JSONResponse({"error": str(exc)}, status_code=502)


class HfBackupBody(BaseModel):
    enabled: bool | None = None
    repo: str | None = None
    path: str | None = None
    private: bool | None = None
    delete_after_upload: bool | None = None
    include: dict | None = None


@app.get("/api/hf-backup")
def get_hf_backup():
    """Where finished runs are archived (token stays in the environment)."""
    from ldp import hf_backup
    cfg = hf_backup.load(DATA_DIR)
    return {**cfg, "token_present": bool(hf_backup.token())}


@app.put("/api/hf-backup")
def set_hf_backup(body: HfBackupBody):
    from ldp import hf_backup
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    return hf_backup.save(DATA_DIR, patch)


@app.post("/api/train/queue")
def enqueue_training(body: TrainingQueueBody):
    try:
        payload = _resolved_enqueue_body(body.model_dump(exclude_none=True))
        overrides = payload.get("overrides") if isinstance(payload.get("overrides"), dict) else {}
        try:
            every = int(overrides.get("SAMPLE_EVERY_N_EPOCHS") or 0)
        except (TypeError, ValueError):
            every = 0
        sample = sample_refs_mod.resolve(
            DATA_DIR,
            name=str(payload.get("name") or ""),
            control_dataset=str(payload.get("control_dataset") or ""),
            sample_reference_dataset=str(payload.get("sample_reference_dataset") or ""),
            sample_reference_dir=str(payload.get("sample_reference_dir") or ""),
            sample_references=(payload.get("sample_references")
                               if isinstance(payload.get("sample_references"), list) else None),
            sample_pairing=str(payload.get("sample_pairing") or "one_to_one"),
            sample_prompts=(payload.get("sample_prompts")
                            if isinstance(payload.get("sample_prompts"), list)
                            else ([payload.get("sample_prompt")]
                                  if payload.get("sample_prompt") else None)),
            sample_use_ref_captions=bool(payload.get("sample_use_ref_captions")),
            sample_max_outputs=int(payload.get("sample_max_outputs") or 12),
            sample_every_n_epochs=every,
        )
        if sample["explicit"]:
            payload["sample_prompts"] = sample["prompts"]
            payload["sample_prompt"] = "\n".join(sample["prompts"])
            payload["sample_prompts_exact"] = sample["prompts"]
        payload.update({
            "sample_reference_dataset": sample["sample_reference_dataset"],
            "sample_reference_dir": sample["sample_reference_dir"],
            "sample_references": sample["sample_references"],
            "sample_pairing": sample["sample_pairing"],
            "sample_use_ref_captions": sample["sample_use_ref_captions"],
            "sample_max_outputs": sample["sample_max_outputs"],
            "sample_every_n_epochs": sample["sample_every_n_epochs"],
            "sample_outputs_per_epoch": sample["sample_outputs_per_epoch"],
            "resolved_sample_references": sample["resolved_sample_references"],
            "sample_warnings": sample["sample_warnings"],
            "sample_refs_uploaded": 0,
            "sample_refs_bytes": 0,
            "sample_refs_cached": False,
            "sample_refs_remote_dir": "",
        })
        if payload.get("dry_run"):
            return _dry_run_enqueue(payload, sample)
        if sample["explicit"] and sample["refs"]:
            payload.update(_upload_sample_refs(str(payload.get("name") or ""), sample))
            payload["resolved_sample_references"] = sample["resolved_sample_references"]
        job = training_queue.enqueue(payload)
        enrichment = _enqueue_enrichment(job)
        job = training_queue.annotate(job["id"], **enrichment)
        if payload.get("sample_prompts") is not None or payload.get("sample_prompt"):
            save_config(DATA_DIR, {"sample_prompts": (
                payload.get("sample_prompts") if payload.get("sample_prompts") is not None
                else payload.get("sample_prompt"))})
        return {
            "ok": True, "job": job, **training_queue.summary(),
            "train_mode": job.get("train_mode"),
            "control_dataset": job.get("control_dataset"),
            "dataset_cached": bool(job.get("dataset_cached")),
            "dataset_uploaded": job.get("dataset_uploaded"),
            "dataset_fingerprint": job.get("dataset_fingerprint") or "",
            "dataset_remote": job.get("dataset_remote") or {},
            "control_dataset_cached": job.get("control_dataset_cached"),
            "dataset_cache_error": job.get("dataset_cache_error") or "",
            "resolved_lora_name": job.get("resolved_lora_name"),
            "requested_lora_name": job.get("requested_lora_name") or job.get("lora_name"),
            "on_conflict": job.get("on_conflict") or "fail",
            "overwrite": bool(job.get("overwrite")),
            "conflict": bool(job.get("conflict_details")),
            "conflicts": [str(item.get("message") or "")
                          for item in job.get("conflict_details") or []],
            "conflict_details": job.get("conflict_details") or [],
            "conflict_resolution": job.get("lora_resolution") or {},
            "overrides_applied": job.get("overrides_applied") or {},
            "overrides_ignored": job.get("overrides_ignored") or [],
            "estimate": job.get("estimate") or {},
            "resource_plan": job.get("resource_plan") or {},
            "warnings": (list(job.get("enqueue_warnings") or [])
                         + list((job.get("lora_resolution") or {}).get("warnings") or [])),
            "resolved_sample_references": job.get("resolved_sample_references") or [],
            "sample_pairing": job.get("sample_pairing") or "first_only",
            "sample_every_n_epochs": job.get("sample_every_n_epochs") or 0,
            "sample_outputs_per_epoch": job.get("sample_outputs_per_epoch") or 0,
            "sample_reference_dataset": job.get("sample_reference_dataset") or "",
            "sample_warnings": job.get("sample_warnings") or [],
            "sample_refs_uploaded": job.get("sample_refs_uploaded") or 0,
            "sample_refs_bytes": job.get("sample_refs_bytes") or 0,
            "cached": bool(job.get("sample_refs_cached")),
        }
    except Exception as exc:  # noqa: BLE001
        if bool(body.dry_run):
            return _dry_run_error(exc)
        return _queue_error(exc)


@app.post("/api/train/queue/{job_id}/approve")
def approve_training(job_id: str, body: TrainingApproveBody):
    try:
        job = training_queue.approve(
            job_id, epochs=body.epochs,
            megapixels=body.megapixels.strip(),
            on_conflict=body.on_conflict,
        )
        return {
            "ok": True, "job": job, **training_queue.summary(),
            "dataset_cached": bool(job.get("dataset_cached")),
            "dataset_uploaded": job.get("dataset_uploaded"),
            "dataset_fingerprint": job.get("dataset_fingerprint") or "",
            "dataset_remote": job.get("dataset_remote") or {},
            "control_dataset_cached": job.get("control_dataset_cached"),
            "dataset_cache_error": job.get("dataset_cache_error") or "",
            "requested_lora_name": job.get("requested_lora_name") or job.get("lora_name"),
            "resolved_lora_name": job.get("lora_name"),
            "on_conflict": job.get("on_conflict") or "fail",
            "overwrite": bool(job.get("overwrite")),
            "conflict": bool(job.get("conflict_details")),
            "conflicts": [str(item.get("message") or "")
                          for item in job.get("conflict_details") or []],
            "conflict_details": job.get("conflict_details") or [],
            "conflict_resolution": job.get("lora_resolution") or {},
        }
    except Exception as exc:  # noqa: BLE001
        return _queue_error(exc)


CONTINUE_SAMPLE_SOURCE_FIELDS = (
    "sample_reference_dataset",
    "sample_reference_dir",
    "sample_references",
)
CONTINUE_SAMPLE_FIELDS = CONTINUE_SAMPLE_SOURCE_FIELDS + (
    "sample_pairing",
    "sample_use_ref_captions",
    "sample_max_outputs",
    "sample_prompts",
    "sample_prompts_exact",
    "sample_every_n_epochs",
)


def _continue_sample_overrides(parent: dict, body: dict) -> dict | None:
    """Resolve explicit continuation sampling overrides, or inherit the parent.

    ``None`` means the request carried no sample_* key: the queue copies the
    parent's plan verbatim.  Explicit values override the corresponding field
    and re-run reference pairing so prompts, resolved references and remote
    paths all describe this continuation, not the parent.
    """
    explicit = {key: body[key] for key in CONTINUE_SAMPLE_FIELDS
                if key in body and body[key] is not None}
    if not explicit:
        return None

    base = inherited_sample_fields(parent)
    parent_dataset = base["sample_reference_dataset"]
    parent_dir = base["sample_reference_dir"]
    parent_refs = list(base["sample_references"])
    parent_has_source = bool(parent_dataset or parent_dir or parent_refs
                             or base["resolved_sample_references"])
    source_explicit = any(key in explicit for key in CONTINUE_SAMPLE_SOURCE_FIELDS)

    dataset = str(explicit.get("sample_reference_dataset", parent_dataset) or "")
    reference_dir = str(explicit.get("sample_reference_dir", parent_dir) or "")
    # A newly selected source replaces the other inherited source kind; mixing
    # a dataset with the parent's directory would silently resolve the wrong
    # folder (``resolve`` prefers sample_reference_dataset).
    if "sample_reference_dataset" in explicit and dataset:
        reference_dir = str(explicit.get("sample_reference_dir", "") or "")
    elif "sample_reference_dir" in explicit and reference_dir:
        dataset = str(explicit.get("sample_reference_dataset", "") or "")
    if "sample_references" in explicit:
        refs = [str(value) for value in explicit["sample_references"] or []]
    elif source_explicit:
        # Re-enumerate a changed source; reuse the parent's exact subset when
        # the source is unchanged so an explicit dataset override is a no-op.
        moved = dataset != parent_dataset or reference_dir != parent_dir
        refs = [] if moved else parent_refs
    else:
        refs = parent_refs

    pairing = explicit.get("sample_pairing")
    if pairing is None:
        # An old parent that never stored a source also stored the implicit
        # ``first_only`` placeholder.  A fresh explicit source should use the
        # same default as a new enqueue instead of inheriting that placeholder.
        pairing = ("one_to_one" if source_explicit and not parent_has_source
                   else base["sample_pairing"])
    pairing = str(pairing or "first_only")

    if "sample_prompts_exact" in explicit:
        prompts = [str(prompt) for prompt in explicit["sample_prompts_exact"] or []]
        exact = list(prompts)
    elif "sample_prompts" in explicit:
        prompts = [str(prompt) for prompt in explicit["sample_prompts"] or []]
        exact = list(prompts)
    else:
        prompts = list(base["sample_prompts"])
        exact = copy.deepcopy(base["sample_prompts_exact"])

    use_captions = bool(explicit.get("sample_use_ref_captions",
                                     base["sample_use_ref_captions"]))
    max_outputs = int(explicit.get("sample_max_outputs", base["sample_max_outputs"]))
    every = int(explicit.get("sample_every_n_epochs", base["sample_every_n_epochs"]))
    cleared = source_explicit and not dataset and not reference_dir and not refs
    resolve_needed = (
        not cleared
        and (source_explicit or any(key in explicit for key in (
            "sample_pairing", "sample_use_ref_captions", "sample_max_outputs")))
        and bool(dataset or reference_dir or refs
                 or base["resolved_sample_references"])
    )

    if resolve_needed:
        sample = sample_refs_mod.resolve(
            DATA_DIR,
            name=str(parent.get("name") or ""),
            control_dataset=str(parent.get("control_dataset") or ""),
            sample_reference_dataset=dataset,
            sample_reference_dir=reference_dir,
            sample_references=refs or None,
            sample_pairing=pairing,
            sample_prompts=prompts or None,
            sample_use_ref_captions=use_captions,
            sample_max_outputs=max_outputs,
            sample_every_n_epochs=every,
        )
        if sample["explicit"]:
            prompts = [str(prompt) for prompt in sample["prompts"] or []]
            exact = list(prompts)
            same_refs = ([str(path) for path in sample["refs"]]
                         == list(base["sample_references"]))
            if sample["refs"] and same_refs and base["sample_refs_remote_dir"]:
                # Same files, same Fizgig folder: re-pair prompts locally and
                # keep the parent's remote paths instead of re-uploading.
                remote = str(base["sample_refs_remote_dir"])
                _set_sample_ref_remotes(sample, remote)
                upload = {
                    "sample_refs_cached": True,
                    "sample_refs_uploaded": 0,
                    "sample_refs_bytes": 0,
                    "sample_refs_remote_dir": remote,
                }
            elif sample["refs"]:
                upload = _upload_sample_refs(str(parent.get("name") or ""), sample)
            else:
                upload = {
                    "sample_refs_cached": False,
                    "sample_refs_uploaded": 0,
                    "sample_refs_bytes": 0,
                    "sample_refs_remote_dir": "",
                }
            return {
                "sample_reference_dataset": sample["sample_reference_dataset"],
                "sample_reference_dir": sample["sample_reference_dir"],
                "sample_references": list(sample["sample_references"]),
                "sample_pairing": sample["sample_pairing"],
                "sample_use_ref_captions": bool(sample["sample_use_ref_captions"]),
                "sample_max_outputs": int(sample["sample_max_outputs"]),
                "sample_every_n_epochs": int(sample["sample_every_n_epochs"]),
                "sample_outputs_per_epoch": int(sample["sample_outputs_per_epoch"]),
                "resolved_sample_references": list(sample["resolved_sample_references"]),
                "sample_warnings": list(sample["sample_warnings"]),
                **upload,
                "sample_prompt": "\n".join(prompts),
                "sample_prompts": prompts,
                "sample_prompts_exact": exact,
            }
        # A remote-only parent has no local files to re-pair.  Keep its resolved
        # references and only apply the explicit knobs.
        return {
            **base,
            "sample_pairing": pairing,
            "sample_use_ref_captions": use_captions,
            "sample_max_outputs": max_outputs,
            "sample_every_n_epochs": every,
            "sample_prompt": "\n".join(prompts),
            "sample_prompts": prompts,
            "sample_prompts_exact": exact,
        }

    if cleared:
        resolved: list[dict] = []
        warnings: list[str] = []
        uploads = 0
        uploaded_bytes = 0
        cached = False
        remote = ""
    else:
        resolved = copy.deepcopy(base["resolved_sample_references"])
        warnings = list(base["sample_warnings"])
        uploads = int(base["sample_refs_uploaded"])
        uploaded_bytes = int(base["sample_refs_bytes"])
        cached = bool(base["sample_refs_cached"])
        remote = str(base["sample_refs_remote_dir"])
    return {
        "sample_reference_dataset": dataset,
        "sample_reference_dir": reference_dir,
        "sample_references": refs,
        "sample_pairing": "first_only" if cleared else pairing,
        "sample_use_ref_captions": use_captions,
        "sample_max_outputs": max_outputs,
        "sample_every_n_epochs": every,
        "sample_outputs_per_epoch": 0 if cleared else int(base["sample_outputs_per_epoch"]),
        "resolved_sample_references": resolved,
        "sample_warnings": warnings,
        "sample_refs_uploaded": uploads,
        "sample_refs_bytes": uploaded_bytes,
        "sample_refs_cached": cached,
        "sample_refs_remote_dir": remote,
        "sample_prompt": "\n".join(prompts),
        "sample_prompts": prompts,
        "sample_prompts_exact": exact,
    }


@app.post("/api/train/queue/{job_id}/continue")
def continue_training(job_id: str, body: TrainingContinueBody):
    try:
        parent = next((job for job in training_queue.list()
                       if job.get("id") == job_id), None)
        if parent is None:
            raise KeyError(job_id)
        sample = _continue_sample_overrides(parent, body.model_dump(exclude_none=True))
        job = training_queue.continue_job(
            job_id,
            target_epochs=body.target_epochs,
            mode=body.mode,
            confirm_stop=body.confirm_stop,
            sample=sample,
        )
        return {"ok": True, "job": job, **training_queue.summary(),
                "dataset_cached": bool(job.get("dataset_cached")),
                "dataset_uploaded": job.get("dataset_uploaded"),
                "dataset_fingerprint": job.get("dataset_fingerprint") or "",
                "dataset_remote": job.get("dataset_remote") or {},
                "control_dataset_cached": job.get("control_dataset_cached"),
                "dataset_cache_error": job.get("dataset_cache_error") or ""}
    except Exception as exc:  # noqa: BLE001
        return _queue_error(exc)


@app.get("/api/hf/download-command")
def hf_download_command(request: Request, repo: str = "", path: str = "",
                        tool: str = "curl"):
    """A paste-and-run command for one private Hub file (token included).

    The command carries the local HF token, so it is only served to loopback
    callers (testclient is TestClient's host). The tool argument picks curl,
    wget or aria2c; all three resume partial downloads by default.
    """
    from ldp import hf_backup

    host = (request.client.host if request.client else "") or ""
    if host not in {"127.0.0.1", "::1", "localhost", "testclient", "testserver"}:
        return JSONResponse({"error": "只允许本机访问"}, status_code=403)

    tool = (tool or "curl").strip().lower()
    if tool not in {"curl", "wget", "aria2c"}:
        return JSONResponse({"error": "下载工具只能是 curl / wget / aria2c"},
                            status_code=400)
    repo = repo.strip().strip("/")
    path = path.strip().lstrip("/")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not path or ".." in path:
        return JSONResponse({"error": "仓库或路径不合法"}, status_code=400)
    token = hf_backup.token()
    if not token:
        return JSONResponse(
            {"error": "本机没有 Hugging Face 令牌（~/.huggingface/token 或 HF_TOKEN）"},
            status_code=400)
    url = f"https://huggingface.co/{repo}/resolve/main/{path}"
    name = path.rsplit("/", 1)[-1] or "file"
    if tool == "wget":
        command = (f"wget -c --header='Authorization: Bearer {token}' "
                   f"-O '{name}' '{url}'")
    elif tool == "aria2c":
        command = (f"aria2c -c --header='Authorization: Bearer {token}' "
                   f"-o '{name}' '{url}'")
    else:
        command = (f"curl -L -C - -H 'Authorization: Bearer {token}' "
                   f"'{url}' -o '{name}'")
    return {"command": command, "url": url, "file": name, "tool": tool}


@app.post("/api/train/queue/{job_id}/stop")
def stop_training(job_id: str):
    try:
        job = training_queue.stop(job_id)
        return {"ok": True, "job": job, **training_queue.summary()}
    except Exception as exc:  # noqa: BLE001
        return _queue_error(exc)


@app.post("/api/train/queue/{job_id}/retry")
def retry_training(job_id: str):
    try:
        job = training_queue.retry(job_id)
        return {"ok": True, "job": job, **training_queue.summary()}
    except Exception as exc:  # noqa: BLE001
        return _queue_error(exc)


@app.delete("/api/train/queue/{job_id}")
def remove_training(job_id: str):
    try:
        training_queue.remove(job_id)
        return {"ok": True, **training_queue.summary()}
    except Exception as exc:  # noqa: BLE001
        return _queue_error(exc)


@app.get("/api/train/queue/{job_id}/samples")
def training_samples(job_id: str):
    try:
        payload = training_queue.samples(job_id)
        if not payload.get("items"):
            job = next((item for item in training_queue.summary().get("jobs", [])
                        if item.get("id") == job_id), None)
            if job and job.get("status") not in {"queued", "uploading", "starting", "running"}:
                try:
                    samples, _artifacts = _recover_job_from_volume(
                        job, include_samples=True, include_artifacts=False,
                    )
                    if samples:
                        training_queue.apply_recovery(job_id, samples=samples)
                        payload = training_queue.samples(job_id)
                except (ValueError, OSError):
                    pass
        for item in payload.get("items", []):
            item["url"] = (f"/api/train/queue/{quote(job_id, safe='')}/sample?path="
                           + quote(str(item.get("path") or ""), safe=""))
        return payload
    except Exception as exc:  # noqa: BLE001
        return _queue_error(exc)


@app.get("/api/train/queue/{job_id}/sample")
def training_sample(job_id: str, path: str):
    try:
        local = training_queue.sample_file(job_id, path)
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, (KeyError, ValueError)):
            return JSONResponse({"error": "not found"}, status_code=404)
        return _queue_error(exc)
    if local is not None:
        return FileResponse(
            local,
            media_type=mimetypes.guess_type(local.name)[0] or "image/png",
            headers={"Cache-Control": "private, max-age=86400"},
        )
    try:
        upstream = training_queue.sample_response(job_id, path)
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, ValueError):
            return JSONResponse({"error": "not found"}, status_code=404)
        return _queue_error(exc)

    def chunks():
        try:
            yield from upstream.iter_content(chunk_size=1 << 20)
        finally:
            upstream.close()

    return StreamingResponse(
        chunks(),
        media_type=upstream.headers.get("Content-Type") or "image/png",
        headers={"Cache-Control": "private, max-age=300"},
    )


@app.post("/api/train/queue/{job_id}/download-outputs")
def download_training_outputs(job_id: str):
    """Archive a completed run's safetensors into data/train_outputs."""
    try:
        summary = training_queue.summary()
        job = next((item for item in summary.get("jobs", [])
                    if item.get("id") == job_id), None)
        if job is None:
            return JSONResponse({"error": "训练队列项不存在"}, status_code=404)
        if job.get("status") != "completed":
            return JSONResponse({"error": "训练尚未完成，不能下载产物"}, status_code=400)
        samples = None
        try:
            artifacts = _archive_job_outputs(job, DATA_DIR / "train_outputs" / job_id)
        except (FizgigError, ValueError) as live_error:
            try:
                samples, artifacts = _recover_job_from_volume(
                    job, include_samples=False, include_artifacts=True,
                )
            except ValueError:
                raise live_error
            if not artifacts:
                raise ValueError("Fizgig 已停止，Modal Volume 里也没有找到 .safetensors 文件")
        training_queue.apply_recovery(job_id, samples=samples, artifacts=artifacts)
        return {"ok": True, "job_id": job_id, "artifacts": artifacts}
    except FizgigError as exc:
        return _fizgig_error(exc)
    except (ValueError, OSError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


def _settings_path() -> Path:
    return DATA_DIR / "ui_settings.json"


def _saved_setting(key: str) -> str:
    """One string control from data/ui_settings.json ("" when unset/unreadable)."""
    try:
        saved = json.loads(_settings_path().read_text())
        return str(saved.get(key) or "").strip()
    except (OSError, ValueError):
        return ""


@app.get("/api/settings")
def get_settings():
    p = _settings_path()
    if p.exists():
        try:
            return json.loads(p.read_text())
        except ValueError:
            pass
    return {}


@app.put("/api/settings")
@app.post("/api/settings")  # POST exists for navigator.sendBeacon, which cannot PUT
def put_settings(body: UiSettings):
    data = body.model_dump(exclude_none=True)
    if "sources" in data:
        data["sources"] = [s for s in data["sources"] if s in VALID_SOURCES]
        if not data["sources"]:
            data.pop("sources")  # keep the last non-empty selection
    if "sourceTags" in data:
        data["sourceTags"] = {k: v[:200] for k, v in data["sourceTags"].items()
                              if k in VALID_SOURCES and isinstance(v, str)}
    if data.get("scheme") and not scheme_mod.is_known(data["scheme"]):
        data.pop("scheme")
    elif data.get("scheme"):
        data["scheme"] = scheme_mod.normalize(data["scheme"])
    p = _settings_path()
    existing: dict = {}
    if p.exists():
        try:
            existing = json.loads(p.read_text())
        except ValueError:
            pass
    existing.update(data)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(existing, ensure_ascii=False, indent=1))
    return {"ok": True}


@app.get("/api/datasets")
def list_datasets():
    """Datasets from disk, merged with in-flight jobs so a dataset shows up in
    the gallery in whatever stage it is in (fetch/caption/build)."""
    root = DATA_DIR / "dataset"
    out = []
    if root.is_dir():
        for d in sorted(root.iterdir(), key=lambda p: -p.stat().st_mtime):
            if not d.is_dir():
                continue
            items = _load_items(d)
            if not items:
                continue
            info = {}
            info_path = d / "dataset_info.json"
            if info_path.exists():
                info = json.loads(info_path.read_text())
            cover = next((i["file"] for i in items
                          if (d / i["file"]).is_file()), None)
            counts = _pipeline_counts(DATA_DIR / "raw" / d.name)
            counts["reviewed"] = True
            audit = _dataset_source_audit(DATA_DIR / "raw" / d.name, items)
            out.append({
                "name": d.name,
                "type": info.get("type", "t2i"),
                "images": len(items),
                "captioned": sum(1 for i in items if i.get("captioned")),
                "trigger": info.get("trigger", ""),
                "scheme": scheme_mod.normalize(
                    str(info.get("scheme") or (info.get("cfg") or {}).get("scheme") or "")),
                "series": _series_from_metadata(info) or _dataset_series(d.name),
                "cover": f"/data/dataset/{d.name}/{cover}" if cover else "",
                "built": True,
                "has_raw": (DATA_DIR / "raw" / d.name).is_dir(),
                "mtime": d.stat().st_mtime,
                "i2i": (i2i_store.state(DATA_DIR / "raw" / d.name)
                        if info.get("type") == "i2i"
                        and i2i_store.is_i2i(DATA_DIR / "raw" / d.name) else None),
                "edit_instruction": info.get("edit_instruction", ""),
                **audit,
                **counts,
            })
    by_name = {c["name"]: c for c in out}
    for job in manager.jobs.values():
        if job.status not in ACTIVE_STATUSES:
            continue
        name = _job_name(job)
        live = {"live": True, "kind": job.kind, "stage": job.stage,
                "stage_status": "review" if job.status == "review" else "running",
                "progress": job.progress, "dormant": job.dormant,
                "parked": job.parked}
        card = by_name.get(name)
        if card is None:
            # nothing assembled yet: build the card from the raw fetch dir
            raw_dir = DATA_DIR / "raw" / name
            raws = sorted(_raw_image_names(raw_dir))
            caps_path = raw_dir / "captions.json"
            captioned = len(json.loads(caps_path.read_text())) \
                if caps_path.exists() else 0
            card = {"name": name, "type": "t2i", "images": len(raws), "captioned": captioned,
                    "trigger": job.cfg.trigger if job.cfg else "",
                    "scheme": (scheme_mod.normalize(job.cfg.scheme) if job.cfg else ""),
                    "series": _dataset_series(name) or _job_series(job),
                    "cover": f"/data/raw/{name}/{raws[0]}" if raws else "",
                    "built": False, "has_raw": raw_dir.is_dir(), "mtime": time.time(),
                    **_pipeline_counts(raw_dir), **live}
            out.append(card)
            by_name[name] = card
        else:
            card.update(live)
    # raw dirs with fetched images but no live job: interrupted or unregistered
    # collections — they stay visible as records and can be recovered. Only
    # active jobs are drawn as live cards, so a canceled/errored collection
    # reappears here right away instead of after the next restart.
    covered = {c["name"] for c in out} | {
        _job_name(j) for j in manager.jobs.values() if j.status in ACTIVE_STATUSES}
    raw_root = DATA_DIR / "raw"
    if raw_root.is_dir():
        for d in sorted(raw_root.iterdir(), key=lambda p: -p.stat().st_mtime):
            if not d.is_dir() or d.name in covered:
                continue
            if i2i_store.is_i2i(d):
                state = i2i_store.state(d)
                built = (DATA_DIR / "dataset" / d.name).is_dir()
                end_dir = d / "end"
                cover = ""
                if end_dir.is_dir():
                    cover_name = next((p.name for p in sorted(end_dir.iterdir())
                                       if p.is_file() and p.suffix.lower() in IMAGE_EXTS), "")
                    if cover_name:
                        cover = f"/data/raw/{d.name}/end/{cover_name}"
                inbox_end = d / "_i2i" / "inbox" / "end"
                if not cover and inbox_end.is_dir():
                    cover_name = next((p.name for p in sorted(inbox_end.iterdir())
                                       if p.is_file() and p.suffix.lower() in IMAGE_EXTS), "")
                    if cover_name:
                        cover = f"/data/raw/{d.name}/_i2i/inbox/end/{cover_name}"
                pairs = len(state.get("pairs") or [])
                captioned = state["sides"]["end"]["captioned"]
                out.append({
                    "name": d.name, "type": "i2i", "images": pairs,
                    "captioned": captioned,
                    "trigger": state.get("trigger", ""),
                    "scheme": scheme_mod.normalize(
                        str(i2i_store.read_marker(d).get("scheme") or "")),
                    "series": _dataset_series(d.name),
                    "cover": cover,
                    "built": built, "has_raw": True, "mtime": d.stat().st_mtime,
                    "i2i": state,
                    "edit_instruction": state.get("edit_instruction", ""),
                })
                continue
            imgs = sorted(_raw_image_names(d))
            if not imgs:
                if (d / "t2i.json").is_file():
                    try:
                        marker = json.loads((d / "t2i.json").read_text())
                    except (OSError, ValueError):
                        marker = {}
                    out.append({
                        "name": d.name, "type": "t2i", "images": 0,
                        "captioned": 0, "trigger": str(marker.get("trigger") or ""),
                        "scheme": scheme_mod.normalize(str(marker.get("scheme") or "")),
                        "series": _dataset_series(d.name),
                        "cover": "", "built": False, "has_raw": True,
                        "mtime": d.stat().st_mtime, "empty": True,
                    })
                continue
            jp = {}
            if (d / "job.json").exists():
                try:
                    jp = json.loads((d / "job.json").read_text())
                except ValueError:
                    pass
            if jp.get("status") == "done" and (DATA_DIR / "dataset" / d.name).is_dir():
                continue  # assembled once; its dataset card (or deletion) speaks
            note = {"canceled": "已放弃", "error": "出错", "running": "已中断",
                    "queued": "已中断", "interrupted": "已中断",
                    "done": "已审核"}.get(jp.get("status"), "未登记")
            caps_path = d / "captions.json"
            captioned = len(json.loads(caps_path.read_text())) \
                if caps_path.exists() else 0
            out.append({
                "name": d.name, "type": "t2i", "images": len(imgs), "captioned": captioned,
                "trigger": str((jp.get("cfg") or {}).get("trigger") or ""),
                "scheme": scheme_mod.normalize(
                    str((jp.get("cfg") or {}).get("scheme") or "")),
                "series": _dataset_series(d.name),
                "cover": f"/data/raw/{d.name}/{imgs[0]}",
                "built": False, "has_raw": True,
                "mtime": d.stat().st_mtime,
                "orphan": jp.get("status") != "done", "note": note,
                **_pipeline_counts(d),
            })
    out.sort(key=lambda c: (not c.get("live", False), -c["mtime"]))
    return out


def _recorded_preset(info: dict) -> str:
    """The training base a dataset recorded, if any.

    Assembled datasets keep it inside the recorded fetch config (``cfg.preset``);
    a raw collection that only ran the upscale/pack stages keeps the top-level
    ``preset``. Never invent a partial ``cfg`` just to store one field.
    """
    cfg = info.get("cfg")
    if isinstance(cfg, dict):
        return str(cfg.get("preset") or info.get("preset") or "")
    return str(info.get("preset") or "")


def _pipeline_counts(raw_dir: Path) -> dict:
    if not raw_dir.is_dir():
        return {"hr_src": 0, "hr": 0, "crop_done": False, "reviewed": False}
    ensure_crop_layout(raw_dir)
    def count(sub: str) -> int:
        path = raw_dir / sub
        return sum(1 for p in path.iterdir()
                   if p.is_file() and p.suffix.lower() in IMAGE_EXTS) if path.is_dir() else 0
    reviewed = False
    try:
        job_data = json.loads((raw_dir / "job.json").read_text())
        reviewed = (job_data.get("status") == "done"
                    or (job_data.get("status") == "review" and job_data.get("stage") == "crop"))
    except (OSError, ValueError):
        pass
    crop_state = read_crop_state(raw_dir)
    reviewed = (reviewed or bool(crop_state.get("files")) or bool(crop_state.get("done"))
                or count("_hr_src") > 0)
    return {"hr_src": count("_hr_src"), "hr": count("_hr"),
            "crop_done": bool(crop_state.get("done")),
            "reviewed": reviewed}


def _upscale_progress(name: str, raw_dir: Path, counts: dict | None = None) -> dict:
    """Whether the 放大 gate is satisfied for *one* dataset.

    The nav badge used to key off ``_hr_src`` alone, so a collection whose high
    res pixels only live in the legacy ``_hr`` (or one that never needed an
    upscale) kept a permanent「放」badge even when there was nothing left to do.
    Only call this for a single dataset — it opens every source image once.
    """
    counts = counts if counts is not None else _pipeline_counts(raw_dir)
    preset = resolve_preset(_raw_preset(name))
    try:
        plan = plan_upscale(raw_dir, preset)
    except OSError:
        plan = {"total": 0, "needed": 0, "entries": []}
    src = raw_dir / "_hr_src"
    legacy = raw_dir / "_hr"
    ready = sum(1 for entry in plan["entries"]
                if entry["needed"]
                and ((src / entry["file"]).is_file() or (legacy / entry["file"]).is_file()))
    done = bool(counts.get("crop_done")) or (
        plan["total"] > 0
        and (plan["needed"] == 0 or ready >= plan["needed"])
    )
    return {"upscale_needed": plan["needed"], "upscale_ready": ready,
            "upscale_done": done}


def _caption_gate(name: str, raw_dir: Path) -> JSONResponse | None:
    """Kept as a no-op for callers that only ask whether a hard gate applies.

    Captioning remains allowed at every stage; unfinished upstream work is
    reported as a warning by :func:`_caption_warnings` instead of a 409.
    """
    return None


def _caption_warnings(name: str, raw_dir: Path) -> list[str]:
    """Advisory upstream reminders for captioning (never blocks the action)."""
    if _dataset_dir(name) or not raw_dir.is_dir():
        return []
    layout = ensure_crop_layout(raw_dir)
    warnings: list[str] = []
    preset_id = _raw_preset(name)
    if preset_id:
        plan = plan_upscale(raw_dir, resolve_preset(preset_id))
        src = raw_dir / "_hr_src"
        ready = sum(1 for p in src.iterdir()
                    if p.is_file() and p.suffix.lower() in IMAGE_EXTS) if src.is_dir() else 0
        pending = max(0, plan["needed"] - ready)
        if pending:
            warnings.append(
                f"还有 {pending} 张需要 SeedVR2 放大；可先打标，之后重新放大并重建/重打"
            )
    if not layout.get("done"):
        warnings.append("当前裁剪遍尚未完成；图像已变更时请重新裁剪/打标或重建")
    return warnings


def _live_info(job: Job) -> dict:
    return {"live": True, "kind": job.kind, "stage": job.stage,
            "stage_status": "review" if job.status == "review" else "running",
            "progress": job.progress}


def _dataset_busy_reason(name: str) -> str:
    job = next((item for item in manager.jobs.values()
                if _job_name(item) == name and item.status in ACTIVE_STATUSES), None)
    if job is not None:
        return f"这个数据集还有 {job.status} 中的采集/打标任务"
    busy = next((item for item in training_queue.summary().get("jobs", [])
                 if item.get("name") == name
                 and item.get("status") in {"queued", "uploading", "starting", "running"}), None)
    if busy is not None:
        return f"训练队列里还有这个数据集的 {busy.get('status')} 任务"
    if workflow_manager.dataset_active(name):
        return "还有运行中的工作流引用这个数据集"
    return ""


class DatasetConfigBody(BaseModel):
    name: str | None = Field(default=None, max_length=64)
    trigger: str | None = Field(default=None, max_length=160)
    scheme: str | None = Field(default=None, max_length=32)
    edit_instruction: str | None = Field(default=None, max_length=400)
    caption_mode: str | None = Field(default=None, max_length=32)
    series: str | None = None


@app.patch("/api/datasets/{name}/config")
def update_dataset_config(name: str, body: DatasetConfigBody):
    """Rename a dataset and/or update its trigger, scheme or library series."""
    old = name.strip()
    if not _NAME_RE.fullmatch(old):
        return JSONResponse({"error": "not found"}, status_code=404)
    dataset_dir = _dataset_dir(old)
    raw_dir = DATA_DIR / "raw" / old
    if dataset_dir is None and not raw_dir.is_dir():
        return JSONResponse({"error": "not found"}, status_code=404)
    old_trigger = _dataset_trigger(old)
    old_scheme = _dataset_scheme(old)
    old_series = _dataset_series(old)
    if body.scheme is not None and body.scheme.strip() and not scheme_mod.is_known(body.scheme):
        return JSONResponse(
            {"error": f"未知数据集 scheme: {body.scheme}"}, status_code=400)
    new_scheme = (scheme_mod.normalize(body.scheme)
                  if body.scheme is not None else old_scheme)
    new_name = old if body.name is None else body.name.strip()
    if not new_name or not _NAME_RE.fullmatch(new_name) or len(new_name) > 64:
        return JSONResponse({"error": "数据集名只允许字母、数字、下划线、连字符与中文"}, status_code=400)
    new_trigger = old_trigger if body.trigger is None else " ".join(body.trigger.split()).strip()
    if "," in new_trigger or "，" in new_trigger:
        return JSONResponse({"error": "触发词不能包含逗号"}, status_code=400)
    series_provided = body.series is not None
    if series_provided:
        new_series, series_error = _validate_series_input(body.series)
        if series_error:
            return JSONResponse({"error": series_error}, status_code=400)
    else:
        new_series = old_series
    renamed = new_name != old
    trigger_changed = new_trigger != old_trigger
    scheme_changed = new_scheme != old_scheme
    series_changed = new_series != old_series
    is_i2i_raw = raw_dir.is_dir() and i2i_store.is_i2i(raw_dir)
    old_edit = ""
    old_caption_mode = "long"
    if is_i2i_raw:
        try:
            marker = i2i_store.read_marker(raw_dir)
        except (OSError, ValueError):
            marker = {}
        old_edit = str(marker.get("edit_instruction") or "")
        old_caption_mode = str(marker.get("caption_mode") or "long")
    elif (raw_dir / "t2i.json").is_file():
        try:
            marker = json.loads((raw_dir / "t2i.json").read_text())
        except (OSError, ValueError):
            marker = {}
        if isinstance(marker, dict):
            old_caption_mode = str(marker.get("caption_mode") or "long")
    edit_changed = bool(is_i2i_raw and body.edit_instruction is not None
                        and body.edit_instruction.strip() != old_edit)
    caption_changed = bool(body.caption_mode is not None
                           and (body.caption_mode.strip() or "long") != old_caption_mode)
    non_series_changed = any((renamed, trigger_changed, scheme_changed,
                              edit_changed, caption_changed))
    if body.series is None or non_series_changed:
        reason = _dataset_busy_reason(old)
        if reason:
            return JSONResponse({"error": reason + "；完成或停止后再修改配置"}, status_code=409)
    # Series is display-only metadata: changing it alone must not be blocked by
    # an active job/queue/workflow, nor rewrite captions or queue records.
    if not non_series_changed:
        if series_provided and series_changed:
            _set_dataset_series(old, new_series)
        return {
            "ok": True, "old_name": old, "name": old, "trigger": old_trigger,
            "scheme": old_scheme, "scheme_changed": False,
            "recaption_required": False, "renamed": False,
            "trigger_changed": False, "captions_updated": 0,
            "queue_jobs_updated": 0, "series": new_series,
            "series_changed": series_changed,
        }
    if renamed:
        if (DATA_DIR / "dataset" / new_name).exists() or (DATA_DIR / "raw" / new_name).exists():
            return JSONResponse({"error": f"名称「{new_name}」已被占用"}, status_code=409)
        try:
            if dataset_dir is not None:
                dataset_dir.rename(DATA_DIR / "dataset" / new_name)
            if raw_dir.is_dir():
                raw_dir.rename(DATA_DIR / "raw" / new_name)
        except OSError as exc:
            return JSONResponse({"error": f"重命名失败：{exc}"}, status_code=400)
        dataset_dir = DATA_DIR / "dataset" / new_name if (DATA_DIR / "dataset" / new_name).is_dir() else None
        raw_dir = DATA_DIR / "raw" / new_name
    if dataset_dir is not None:
        info_path = dataset_dir / "dataset_info.json"
        try:
            info = json.loads(info_path.read_text())
        except (OSError, ValueError):
            info = {}
        if not isinstance(info, dict):
            info = {}
        cfg = info.get("cfg") if isinstance(info.get("cfg"), dict) else {}
        cfg["name"] = new_name
        if trigger_changed:
            cfg["trigger"] = new_trigger
            info["trigger"] = new_trigger
        if scheme_changed:
            cfg["scheme"] = new_scheme
            if new_scheme:
                info["scheme"] = new_scheme
            else:
                info.pop("scheme", None)
        info["cfg"] = cfg
        if raw_dir.is_dir():
            info["from"] = str(raw_dir)
        info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n")
    if raw_dir.is_dir():
        job_path = raw_dir / "job.json"
        if job_path.is_file():
            try:
                job = json.loads(job_path.read_text())
            except (OSError, ValueError):
                job = {}
            if isinstance(job, dict):
                job["name"] = new_name
                cfg = job.get("cfg") if isinstance(job.get("cfg"), dict) else {}
                cfg["name"] = new_name
                if trigger_changed:
                    cfg["trigger"] = new_trigger
                if scheme_changed:
                    cfg["scheme"] = new_scheme
                job["cfg"] = cfg
                job_path.write_text(json.dumps(job, ensure_ascii=False, indent=1) + "\n")
        elif (trigger_changed or scheme_changed) and not i2i_store.is_i2i(raw_dir):
            (raw_dir / "dataset_info.json").write_text(json.dumps({
                "trigger": new_trigger,
                "scheme": new_scheme,
                "cfg": {"name": new_name, "trigger": new_trigger, "scheme": new_scheme},
            }, ensure_ascii=False, indent=2) + "\n")
    for job in manager.jobs.values():
        if _job_name(job) != old:
            continue
        if job.cfg is not None:
            job.cfg.name = new_name
            if trigger_changed:
                job.cfg.trigger = new_trigger
            if scheme_changed:
                job.cfg.scheme = new_scheme
        if job.params.get("name") == old:
            job.params["name"] = new_name
        job.save()
    queue_changed = training_queue.rename_dataset(
        old, new_name, old_trigger=old_trigger, new_trigger=new_trigger,
    )
    workflow_manager.rename_dataset(
        old, new_name, old_trigger=old_trigger, new_trigger=new_trigger,
    )
    if renamed:
        try:
            _rename_review_folder_dataset(old, new_name)
        except OSError:
            # Review metadata is advisory: a failure must not undo the rename.
            pass
    if raw_dir.is_dir() and i2i_store.is_i2i(raw_dir):
        patch = {"trigger": new_trigger}
        if body.edit_instruction is not None:
            patch["edit_instruction"] = body.edit_instruction.strip()
        if body.caption_mode is not None:
            patch["caption_mode"] = body.caption_mode.strip() or "long"
        if scheme_changed:
            patch["scheme"] = new_scheme
        i2i_store.write_marker(raw_dir, **patch)
        if dataset_dir is not None:
            info_path = dataset_dir / "dataset_info.json"
            try:
                info = json.loads(info_path.read_text())
            except (OSError, ValueError):
                info = {}
            if isinstance(info, dict):
                info["trigger"] = new_trigger
                info["edit_instruction"] = patch.get(
                    "edit_instruction", info.get("edit_instruction", ""))
                info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n")
    t2i_marker = raw_dir / "t2i.json"
    if raw_dir.is_dir() and t2i_marker.is_file():
        try:
            marker = json.loads(t2i_marker.read_text())
        except (OSError, ValueError):
            marker = {}
        marker["name"] = new_name
        marker["trigger"] = new_trigger
        if body.caption_mode is not None:
            marker["caption_mode"] = body.caption_mode.strip() or "long"
        if scheme_changed:
            marker["scheme"] = new_scheme
        t2i_marker.write_text(json.dumps(marker, ensure_ascii=False, indent=2) + "\n")
    captions_updated = 0
    if trigger_changed:
        for txt in dataset_dir.glob("*.txt") if dataset_dir is not None else []:
            try:
                text = txt.read_text(errors="replace")
            except OSError:
                continue
            rest, _ = strip_trigger(text, old_trigger)
            updated = compose_txt(new_trigger, rest)
            if updated.strip() != text.strip():
                txt.write_text(updated.rstrip() + "\n")
                captions_updated += 1
        cfg = load_config(DATA_DIR)
        prompts = [retarget_trigger(prompt, old_trigger, new_trigger)
                   for prompt in (cfg.get("sample_prompts") or [])]
        if prompts and prompts != cfg.get("sample_prompts"):
            save_config(DATA_DIR, {"sample_prompts": prompts})
    if series_provided and series_changed:
        _set_dataset_series(new_name, new_series)
    return {
        "ok": True, "old_name": old, "name": new_name, "trigger": new_trigger,
        "scheme": new_scheme, "scheme_changed": scheme_changed,
        "recaption_required": bool(scheme_changed and new_scheme),
        "renamed": renamed, "trigger_changed": trigger_changed,
        "captions_updated": captions_updated, "queue_jobs_updated": queue_changed,
        "series": new_series, "series_changed": series_changed,
    }


class I2iCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    type: str = "i2i"
    trigger: str = Field(default="", max_length=160)
    scheme: str = Field(default="", max_length=32)
    series: str = ""
    edit_instruction: str = Field(default="", max_length=400)
    caption_mode: str = Field(default="long", max_length=32)


class I2iPairBody(BaseModel):
    start: str = Field(min_length=1, max_length=200)
    end: str = Field(min_length=1, max_length=200)


class I2iPairCaptionBody(BaseModel):
    start_caption: str | None = Field(default=None, max_length=8000)
    end_caption: str | None = Field(default=None, max_length=8000)
    instruction: str | None = Field(default=None, max_length=4000)


class I2iCollectionsBody(BaseModel):
    start: str = Field(min_length=1, max_length=64)
    end: str = Field(min_length=1, max_length=64)
    source: str = "raw"
    reuse_captions: bool = True


class I2iFromCollectionsBody(I2iCollectionsBody):
    name: str = Field(min_length=1, max_length=64)
    trigger: str = Field(default="", max_length=160)
    scheme: str = Field(default="", max_length=32)
    series: str = ""
    edit_instruction: str = Field(default="", max_length=400)
    caption_mode: str = Field(default="long", max_length=32)


class I2iCaptionBody(BaseModel):
    side: str = "both"
    mode: str = "long"
    force: bool = False
    instructions: dict[str, str] = Field(default_factory=dict)
    template_pool: list[str] = Field(default_factory=list)
    per_template: dict[str, list[str]] = Field(default_factory=dict)
    assignment: dict[str, str] = Field(default_factory=dict)
    keep_clause_prob: float = Field(default=0.6, ge=0.0, le=1.0)
    seed: int = 42
    max_words: int = Field(default=20, ge=1, le=100)
    language: str = Field(default="en", max_length=8)
    banned_words: list[str] = Field(default_factory=list)
    analyze: bool = False
    dry_run: bool = False
    skip_degenerate: bool = False
    preview_pairs: list[str] = Field(default_factory=list)


def _i2i_raw(name: str) -> Path | None:
    raw = DATA_DIR / "raw" / name
    return raw if raw.is_dir() and i2i_store.is_i2i(raw) else None


def _i2i_collection_dir(name: str, source: str) -> Path:
    raw = DATA_DIR / "raw" / str(name or "").strip()
    if source == "hr":
        raw = raw / "_hr"
    elif source != "raw":
        raise ValueError("source 只能是 raw 或 hr")
    return raw


def _i2i_edit_instruction(name: str) -> str:
    raw = _i2i_raw(name)
    if raw is None:
        return ""
    instruction = str(i2i_store.read_marker(raw).get("edit_instruction") or "").strip()
    if instruction:
        return instruction
    try:
        captions = json.loads((raw / "end" / "captions.json").read_text())
    except (OSError, ValueError):
        return ""
    for row in captions.values():
        text = str((row or {}).get("caption") or "").strip()
        if text:
            return text
    return ""


def _i2i_detail(name: str, raw_dir: Path) -> dict:
    state = i2i_store.state(raw_dir)
    d = DATA_DIR / "dataset" / name
    info = {}
    if d.is_dir() and (d / "dataset_info.json").is_file():
        try:
            info = json.loads((d / "dataset_info.json").read_text())
        except ValueError:
            info = {}
    return {
        "name": name, "type": "i2i", "built": d.is_dir(),
        "has_raw": True, "mtime": raw_dir.stat().st_mtime,
        "trigger": state.get("trigger", ""),
        "scheme": scheme_mod.normalize(
            str(i2i_store.read_marker(raw_dir).get("scheme")
                or (info.get("scheme") if isinstance(info, dict) else "") or "")),
        "series": _dataset_series(name),
        "edit_instruction": state.get("edit_instruction", ""),
        "caption_mode": state.get("caption_mode", "long"),
        "items": [], "i2i": state, "info": info,
        "pending_sync": {"count": 0, "files": []},
    }


def _t2i_detail(name: str, raw_dir: Path) -> dict:
    marker = raw_dir / "t2i.json"
    data = {}
    try:
        data = json.loads(marker.read_text())
    except (OSError, ValueError):
        data = {}
    images = _raw_image_names(raw_dir)
    return {
        "name": name, "type": "t2i", "built": _dataset_dir(name) is not None,
        "has_raw": True, "empty": not bool(images),
        "mtime": raw_dir.stat().st_mtime,
        "trigger": str(data.get("trigger") or ""),
        "scheme": scheme_mod.normalize(str(data.get("scheme") or "")),
        "series": _series_from_metadata(data) or _dataset_series(name),
        "caption_mode": str(data.get("caption_mode") or "long"),
        "items": [], "pending_sync": {"count": 0, "files": []},
    }


@app.get("/api/datasets/{name}")
def dataset_detail(name: str):
    raw_dir = DATA_DIR / "raw" / name
    if i2i_store.is_i2i(raw_dir) and _dataset_dir(name) is None:
        return _i2i_detail(name, raw_dir)
    is_i2i = i2i_store.is_i2i(raw_dir)
    d = _dataset_dir(name)
    job = _active_job_for(name)
    live = _live_info(job) if job else {}
    if ((raw_dir / "t2i.json").is_file() and not _raw_image_names(raw_dir)
            and not job and not d):
        return _t2i_detail(name, raw_dir)
    if d:
        info = {}
        info_path = d / "dataset_info.json"
        if info_path.exists():
            info = json.loads(info_path.read_text())
        items = _load_items(d)
        raw_dir = DATA_DIR / "raw" / name
        pending_sync = _pending_sync(raw_dir, items)
        for item in items:
            item["url"] = f"/data/dataset/{name}/{item['file']}"
            item["built"] = True
            if is_i2i:
                continue
            source_name = item.get("src") or item.get("file")
            if raw_dir.is_dir() and source_name:
                source_path, source_variant = variant_for(raw_dir, source_name)
                if source_path.is_file():
                    try:
                        with Image.open(source_path) as im:
                            effective = [im.width, im.height]
                    except Exception:  # noqa: BLE001
                        effective = None
                    if effective:
                        item["effective_variant"] = source_variant
                        item["effective_width"] = effective[0]
                        item["effective_height"] = effective[1]
                        item["effective_url"] = (
                            "/data/" + quote(source_path.relative_to(DATA_DIR).as_posix(), safe="/")
                        )
                        item["stale"] = (
                            source_variant != item.get("variant")
                            or effective != [item.get("width"), item.get("height")]
                        )
                else:
                    item["stale"] = True
        counts = _pipeline_counts(raw_dir)
        counts.update(_upscale_progress(name, raw_dir, counts))
        counts["reviewed"] = True
        audit = _dataset_source_audit(raw_dir, items)
        return {
            "name": name,
            "type": "i2i" if is_i2i else "t2i",
            "trigger": info.get("trigger", ""),
            "scheme": scheme_mod.normalize(
                str(info.get("scheme") or (info.get("cfg") or {}).get("scheme") or "")),
            "series": _series_from_metadata(info) or _dataset_series(name),
            "preset": _recorded_preset(info),
            "cfg": info.get("cfg"),
            "built": True,
            "has_raw": (DATA_DIR / "raw" / name).is_dir(),
            "mtime": d.stat().st_mtime,
            "items": items,
            "last_sync": info.get("last_sync", ""),
            "pending_sync": pending_sync,
            **audit,
            "i2i": i2i_store.state(raw_dir) if is_i2i else None,
            "edit_instruction": (i2i_store.read_marker(raw_dir).get("edit_instruction", "")
                                 if is_i2i else ""),
            "caption_mode": (i2i_store.read_marker(raw_dir).get("caption_mode", "long")
                             if is_i2i else ""),
            **counts,
            **live,
        }
    # not assembled yet — show the fetch/caption stage view from the raw dir
    raw_dir = DATA_DIR / "raw" / name
    if not job and not raw_dir.is_dir():
        return JSONResponse({"error": "not found"}, status_code=404)
    meta = {row["file"]: row for row in _meta_rows(raw_dir) if "file" in row}
    caps_path = raw_dir / "captions.json"
    caps = json.loads(caps_path.read_text()) if caps_path.exists() else {}
    items = []
    for fname in sorted(_raw_image_names(raw_dir)):
        row = meta.get(fname, {})
        cap = caps.get(fname, {}).get("caption", "")
        items.append({
            "file": fname, "src": fname, "tags": row.get("tags", []),
            "caption": cap, "captioned": bool(cap), "built": False,
            "url": f"/data/raw/{name}/{fname}",
        })
    counts = _pipeline_counts(raw_dir)
    return {"name": name, "type": "t2i", "trigger": _dataset_trigger(name),
            "scheme": _dataset_scheme(name), "built": False,
            "series": _dataset_series(name),
            "has_raw": raw_dir.is_dir(),
            "stage": live.get("stage", "fetch"),
            "mtime": raw_dir.stat().st_mtime if raw_dir.is_dir() else 0,
            "recoverable": job is None,
            "pending_sync": {"count": 0, "files": []},
            **counts, **_upscale_progress(name, raw_dir, counts),
            "items": items, **live}


class CaptionBody(BaseModel):
    caption: str = ""


@app.patch("/api/datasets/{name}/items/{file}")
def update_caption(name: str, file: str, body: CaptionBody):
    with _DATASET_WRITE_LOCK:
        d = _dataset_dir(name)
        if not d or not _FILE_RE.match(file or ""):
            return JSONResponse({"error": "not found"}, status_code=404)
        if not _is_direct_child_file(d / file, d):
            return JSONResponse({"error": "not found"}, status_code=404)
        items = _load_items(d)
        item = next((i for i in items if i["file"] == file), None)
        if item is None:
            item = {"file": file, "src": None, "tags": []}
            items.append(item)
        item["caption"] = body.caption.strip()
        item["captioned"] = bool(item["caption"])
        info = json.loads((d / "dataset_info.json").read_text()) \
            if (d / "dataset_info.json").exists() else {}
        _store_item(d, item, items, info.get("trigger", ""))
        return item


@app.delete("/api/datasets/{name}/items/{file}")
def delete_item(name: str, file: str):
    with _DATASET_WRITE_LOCK:
        d = _dataset_dir(name)
        if not d or not _FILE_RE.match(file or ""):
            return JSONResponse({"error": "not found"}, status_code=404)
        img = d / file
        if not _is_direct_child_file(img, d):
            return JSONResponse({"error": "not found"}, status_code=404)
        items = _load_items(d)
        item = next((i for i in items if i["file"] == file), None) or {}
        raw_dir = DATA_DIR / "raw" / name
        raw_src = str(item.get("src") or "")
        raw_rejected = ""
        if raw_dir.is_dir() and raw_src and Path(raw_src).name == raw_src:
            active = raw_dir / raw_src
            parked = raw_dir / "_rejected" / raw_src
            if active.is_file():
                if parked.exists():
                    return JSONResponse(
                        {"error": "_rejected/ 中已有同名文件，未删除任何内容"},
                        status_code=409)
                parked.parent.mkdir(exist_ok=True)
                active.replace(parked)
                _invalidate_raw_derivatives(raw_dir, [raw_src])
                raw_rejected = raw_src
        img.unlink()
        txt = img.with_suffix(".txt")
        if txt.exists():
            txt.unlink()
        _save_items(d, [i for i in items if i["file"] != file])
        try:
            _remove_review_folder_assignments(name, file)
        except OSError:
            pass
        return {"ok": True, "raw_rejected": raw_rejected}


@app.post("/api/datasets/{name}/items/{file}/duplicate")
def duplicate_dataset_item(name: str, file: str):
    """Copy one displayed dataset item to the next free numbered entry.

    This is an explicit manual duplicate, not content deduplication: copying
    the same source repeatedly creates independent items. Rejected review
    entries live outside the dataset manifest and are not accepted here; at
    the job review gate they return a dedicated conflict instead.
    """
    if not _NAME_RE.fullmatch(name or "") or not file or Path(file).name != file \
            or not _FILE_RE.fullmatch(file):
        return JSONResponse({"error": "not found"}, status_code=404)
    d = _dataset_dir(name)
    if d is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    if i2i_store.is_i2i(DATA_DIR / "raw" / name):
        return JSONResponse(
            {"error": "i2i 数据集按 start/end 配对管理，暂不支持单张 Duplicate；"
                      "请复制整个配对"},
            status_code=409)
    with _DATASET_WRITE_LOCK:
        try:
            item = _duplicate_dataset_item(d, file)
        except FileNotFoundError:
            return JSONResponse({"error": "not found"}, status_code=404)
        except FileExistsError:
            return JSONResponse({"error": "目标序号已被占用，拒绝覆盖"}, status_code=409)
        except (OSError, ValueError) as exc:
            return JSONResponse({"error": f"复制失败：{exc}"}, status_code=400)
        return {"ok": True, "source": file,
                "item": {**item, "url": f"/data/dataset/{name}/{item['file']}",
                         "built": True}}


@app.post("/api/datasets/{name}/items/{file}/recaption")
def recaption_item(name: str, file: str, mode: str = "long"):
    with _DATASET_WRITE_LOCK:
        d = _dataset_dir(name)
        if not d or not _FILE_RE.match(file or "") \
                or not _is_direct_child_file(d / file, d):
            return JSONResponse({"error": "not found"}, status_code=404)
        items = _load_items(d)
        item = next((i for i in items if i["file"] == file), None)
        if item is None:
            item = {"file": file, "src": None, "tags": [], "caption": "", "captioned": False}
            items.append(item)
        try:
            return _recapture_file(d, item, items, mode=mode)
        except FileNotFoundError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except RuntimeError as exc:
            return JSONResponse({"error": f"打标失败: {exc}"}, status_code=502)


def _upload_items_locked(d: Path, uploads: list[tuple[str, bytes]],
                         auto_caption: bool, mode: str) -> dict:
    items = _load_items(d)
    info = json.loads((d / "dataset_info.json").read_text()) \
        if (d / "dataset_info.json").exists() else {}
    trigger = info.get("trigger", "")

    existing = {i["file"] for i in items}
    idx = 0
    while f"{idx:04d}.jpg" in existing or any(
            i["file"].startswith(f"{idx:04d}.") for i in items):
        idx += 1

    created, failed = [], []
    for filename, data in uploads:
        try:
            info = probe_image(data, name=filename, min_short=256)
        except ImageValidationError as exc:
            if exc.code == "too_small_px":
                reason = "分辨率低于 256px"
            elif exc.code in {"invalid_image", "empty"}:
                reason = "不是有效图片"
            else:
                reason = exc.message
            failed.append({"file": filename, "reason": reason})
            continue
        ext = FORMAT_EXTENSIONS[info.format]
        fname = f"{idx:04d}{ext}"
        idx += 1
        (d / fname).write_bytes(data)
        item = {"file": fname, "src": None, "tags": [], "caption": "", "captioned": False}
        items.append(item)
        if auto_caption:
            try:
                item = _recapture_file(d, item, items, mode=mode)
            except Exception as exc:  # noqa: BLE001 - report per-file, keep others
                failed.append({"file": filename, "reason": f"自动打标失败: {exc}"})
        _store_item(d, item, items, trigger)
        created.append(item)
    return {"created": created, "failed": failed}


@app.post("/api/datasets/{name}/items")
async def upload_items(name: str, files: list[UploadFile] = File(...),
                       auto_caption: bool = False, mode: str = "long"):
    uploads = [(upload.filename or "upload", await upload.read()) for upload in files]
    with _DATASET_WRITE_LOCK:
        d = _dataset_dir(name)
        if not d:
            return JSONResponse({"error": "dataset not found"}, status_code=404)
        return _upload_items_locked(d, uploads, auto_caption, mode)


class ImportBody(BaseModel):
    source_dir: str
    name: str = ""
    trigger: str = Field(default="", max_length=64)
    series: str = ""


@app.post("/api/datasets/import")
def import_dataset(body: ImportBody):
    """Import a kohya pair folder (``01.jpg`` + ``01.txt``) as a dataset.

    The pairs are copied into ``data/raw/<name>/`` — captions become
    ``captions.json`` entries, every image gets a ``meta.jsonl`` row — and the
    dataset is assembled right away, so an externally built pair set can be
    cropped / upscaled / re-captioned / packed like anything the studio built
    itself. The source folder is only read; an existing name is refused.
    """
    source = Path(body.source_dir).expanduser()
    name = (body.name or "").strip() or source.name
    if not _NAME_RE.match(name):
        return JSONResponse(
            {"error": f"非法数据集名 {name!r}：只允许字母、数字、下划线、连字符与中文"},
            status_code=400)
    series, series_error = _validate_series_input(body.series)
    if series_error:
        return JSONResponse({"error": series_error}, status_code=400)
    raw_dir = DATA_DIR / "raw" / name
    out_dir = DATA_DIR / "dataset" / name
    if any(d.is_dir() and any(d.iterdir()) for d in (raw_dir, out_dir)):
        return JSONResponse({"error": f"数据集「{name}」已存在，不覆盖"}, status_code=409)
    try:
        summary = import_dataset_dir(source, raw_dir, out_dir, trigger=body.trigger)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except OSError as exc:
        return JSONResponse({"error": f"导入失败：{exc}"}, status_code=400)
    if series:
        _set_dataset_series(name, series, update_jobs=False)
    return {"ok": True, "name": name, **summary, "series": series}


def _sanitize_dataset_name(raw: str) -> str:
    """A picked folder/zip name that survives the ``_NAME_RE`` gate."""
    return re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", raw or "").strip("_")


def _upload_dataset_name(files: list[UploadFile]) -> str:
    """Default name: the zip stem, else the picked folder's own name."""
    first = (files[0].filename or "").replace("\\", "/")
    if len(files) == 1 and first.lower().endswith(".zip"):
        return _sanitize_dataset_name(Path(first).stem)
    parts = Path(first).parts
    return _sanitize_dataset_name(parts[0] if len(parts) > 1 else Path(first).stem)


class _UploadStageError(ValueError):
    """A browser upload payload that cannot be staged for dataset import."""


@dataclass
class _StagedUpload:
    root: Path
    origin: str
    pre_skipped: dict[str, int]
    picked: list[UploadFile]


def _upload_basename(filename: str | None) -> str:
    """Flatten a folder/zip path to one safe basename, or ``""`` to ignore it.

    Browser uploads include the picked folder path; zip archives may contain
    Unix or Windows separators and traversal components. Nothing outside the
    staging directory is ever addressed: only this single final component is
    kept, and hidden/directory entries are rejected.
    """
    inner = (filename or "").replace("\\", "/")
    if "\x00" in inner:
        return ""
    base = Path(inner).name
    if not base or base.startswith("."):
        return ""
    return base


@asynccontextmanager
async def _temporary_upload_dir(prefix: str) -> AsyncIterator[Path]:
    staged = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        yield staged
    finally:
        shutil.rmtree(staged, ignore_errors=True)


def _folder_upload_origin(files: list[UploadFile]) -> str:
    first = (files[0].filename or "").replace("\\", "/")
    parts = Path(first).parts
    root = parts[0] if len(parts) > 1 and parts[0] not in {".", "..", "/"} else ""
    return f"upload:{root}" if root else "upload"


@asynccontextmanager
async def _stage_upload_payload(files: list[UploadFile]) -> AsyncIterator[_StagedUpload]:
    """Stage one browser upload (a zip or picked folder) for dataset import.

    The context manager owns the temporary directory and always removes it on
    success, validation failure or an error from the import step. Both upload
    endpoints share the same flattening, ignore rules, duplicate-name counter,
    origin labels and user-facing validation errors.
    """
    picked = [file for file in files if _upload_basename(file.filename)]
    if not picked:
        raise _UploadStageError("没有收到文件")

    async with _temporary_upload_dir("lds-import-") as staged:
        pre_skipped: dict[str, int] = {}
        if len(picked) == 1 and picked[0].filename.lower().endswith(".zip"):
            upload = picked[0]
            origin = f"zip:{_upload_basename(upload.filename)}"
            try:
                with zipfile.ZipFile(io.BytesIO(await upload.read())) as archive:
                    for info in archive.infolist():
                        inner = info.filename.replace("\\", "/")
                        if info.is_dir() or inner.endswith("/") or "__MACOSX" in Path(inner).parts:
                            continue
                        base = _upload_basename(info.filename)
                        if not base:
                            continue
                        target = staged / base
                        if target.exists():
                            pre_skipped["duplicate_name"] = pre_skipped.get("duplicate_name", 0) + 1
                            continue
                        target.write_bytes(archive.read(info))
            except zipfile.BadZipFile as exc:
                raise _UploadStageError("这个 .zip 打不开（文件损坏或不是压缩包）") from exc
        else:
            origin = _folder_upload_origin(picked)
            for upload in picked:
                base = _upload_basename(upload.filename)
                if not base:
                    continue
                target = staged / base
                if target.exists():
                    pre_skipped["duplicate_name"] = pre_skipped.get("duplicate_name", 0) + 1
                    continue
                target.write_bytes(await upload.read())

        if not any(path.is_file() and path.suffix.lower() in IMAGE_EXTS
                   for path in staged.iterdir()):
            raise _UploadStageError(
                f"选中的内容里没有图片（支持 {IMAGE_FORMAT_LABEL}，并与同名 .txt 成对）")
        yield _StagedUpload(staged, origin, pre_skipped, picked)


def _merge_pre_skipped(summary: dict, pre_skipped: dict[str, int]) -> None:
    for reason, count in pre_skipped.items():
        summary["skipped"][reason] = summary["skipped"].get(reason, 0) + count


@app.post("/api/datasets/import/upload")
async def import_dataset_upload(files: list[UploadFile] = File(...),
                                name: str = Form(""), trigger: str = Form(""),
                                series: str = Form("")):
    """Browser import: a picked folder (webkitdirectory) or a picked .zip.

    The payload is staged into a temp dir — pairing is by same-name ``.txt``,
    the kohya contract — and then the ordinary import runs: raw collection +
    assemble. Nothing server-side is addressed by path, so the browser's own
    folder/archive pickers are enough.
    """
    series, series_error = _validate_series_input(series)
    if series_error:
        return JSONResponse({"error": series_error}, status_code=400)
    try:
        async with _stage_upload_payload(files) as staged:
            name = (name or "").strip() or _upload_dataset_name(staged.picked)
            if not _NAME_RE.match(name):
                return JSONResponse(
                    {"error": f"非法数据集名 {name!r}：只允许字母、数字、下划线、连字符与中文"},
                    status_code=400)
            raw_dir = DATA_DIR / "raw" / name
            out_dir = DATA_DIR / "dataset" / name
            if any(d.is_dir() and any(d.iterdir()) for d in (raw_dir, out_dir)):
                return JSONResponse({"error": f"数据集「{name}」已存在，不覆盖"}, status_code=409)
            summary = import_dataset_dir(staged.root, raw_dir, out_dir,
                                         trigger=trigger, origin=staged.origin)
            _merge_pre_skipped(summary, staged.pre_skipped)
            if series:
                _set_dataset_series(name, series, update_jobs=False)
            return {"ok": True, "name": name, **summary, "series": series}
    except _UploadStageError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except (ValueError, OSError) as exc:
        return JSONResponse({"error": f"导入失败：{exc}"}, status_code=400)


@app.post("/api/datasets")
def create_i2i_dataset(body: I2iCreateBody):
    """Create an empty i2i or t2i dataset; the dataset page then offers
    collection or import."""
    name = body.name.strip()
    if not _NAME_RE.match(name):
        return JSONResponse({"error": "数据集名只允许字母、数字、下划线、连字符与中文"},
                            status_code=400)
    if (DATA_DIR / "raw" / name).exists() or (DATA_DIR / "dataset" / name).exists():
        return JSONResponse({"error": f"数据集「{name}」已存在"}, status_code=409)
    if body.scheme and not scheme_mod.is_known(body.scheme):
        return JSONResponse({"error": f"未知数据集 scheme: {body.scheme}"}, status_code=400)
    scheme = scheme_mod.normalize(body.scheme)
    series, series_error = _validate_series_input(body.series)
    if series_error:
        return JSONResponse({"error": series_error}, status_code=400)
    if body.type == "t2i":
        raw = DATA_DIR / "raw" / name
        raw.mkdir(parents=True, exist_ok=True)
        (raw / "t2i.json").write_text(json.dumps({
            "type": "t2i", "version": 1, "created": time.time(),
            "trigger": body.trigger.strip(),
            "scheme": scheme,
            "series": series,
            "caption_mode": body.caption_mode or "long",
        }, ensure_ascii=False, indent=2) + "\n")
        return {"ok": True, **_t2i_detail(name, raw)}
    if body.type != "i2i":
        return JSONResponse({"error": "type 只能是 t2i 或 i2i"}, status_code=400)
    try:
        i2i_store.create_i2i(DATA_DIR / "raw" / name, trigger=body.trigger,
                             edit_instruction=body.edit_instruction,
                             caption_mode=body.caption_mode, scheme=scheme)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    if series:
        _set_dataset_series(name, series, update_jobs=False)
    return {"ok": True, **_i2i_detail(name, DATA_DIR / "raw" / name)}


@app.get("/api/datasets/{name}/i2i")
def i2i_state(name: str):
    raw = _i2i_raw(name)
    if raw is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return _i2i_detail(name, raw)


@app.post("/api/datasets/i2i/from-collections")
def i2i_from_collections(body: I2iFromCollectionsBody):
    """Create an i2i dataset by pairing two existing raw collections."""
    name = body.name.strip()
    if not _NAME_RE.match(name):
        return JSONResponse({"error": "数据集名只允许字母、数字、下划线、连字符与中文"},
                            status_code=400)
    if (DATA_DIR / "raw" / name).exists() or (DATA_DIR / "dataset" / name).exists():
        return JSONResponse({"error": f"数据集「{name}」已存在"}, status_code=409)
    if body.scheme and not scheme_mod.is_known(body.scheme):
        return JSONResponse({"error": f"未知数据集 scheme: {body.scheme}"}, status_code=400)
    series, series_error = _validate_series_input(body.series)
    if series_error:
        return JSONResponse({"error": series_error}, status_code=400)
    try:
        start_dir = _i2i_collection_dir(body.start, body.source)
        end_dir = _i2i_collection_dir(body.end, body.source)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    if not start_dir.is_dir() or not end_dir.is_dir():
        return JSONResponse({"error": "选择的 start/end 采集不存在"}, status_code=404)
    try:
        summary = i2i_store.from_collections(
            DATA_DIR / "raw" / name, start_dir, end_dir,
            trigger=body.trigger, edit_instruction=body.edit_instruction,
            caption_mode=body.caption_mode, scheme=scheme_mod.normalize(body.scheme),
            reuse_captions=body.reuse_captions,
        )
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    if series:
        _set_dataset_series(name, series, update_jobs=False)
    return {"ok": True, **summary, **_i2i_detail(name, DATA_DIR / "raw" / name)}


@app.post("/api/datasets/{name}/i2i/from-collections")
def i2i_add_collections(name: str, body: I2iCollectionsBody):
    """Pair two existing raw collections into an existing empty i2i dataset."""
    raw = _i2i_raw(name)
    if raw is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    try:
        start_dir = _i2i_collection_dir(body.start, body.source)
        end_dir = _i2i_collection_dir(body.end, body.source)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    if not start_dir.is_dir() or not end_dir.is_dir():
        return JSONResponse({"error": "选择的 start/end 采集不存在"}, status_code=404)
    try:
        summary = i2i_store.from_collections(
            raw, start_dir, end_dir, append=True,
            reuse_captions=body.reuse_captions,
        )
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"ok": True, **summary, **_i2i_detail(name, raw)}


@app.post("/api/datasets/{name}/i2i/import")
async def i2i_import(name: str, side: str, files: list[UploadFile] = File(...)):
    raw = _i2i_raw(name)
    if raw is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    if side not in i2i_store.SIDES:
        return JSONResponse({"error": "side 只能是 start 或 end"}, status_code=400)
    payload = []
    for index, upload in enumerate(files):
        data = await upload.read()
        filename = upload.filename or f"{side}-{int(time.time())}-{index}.png"
        payload.append((filename, data))
    result = i2i_store.import_side(raw, side, payload)
    return {"ok": True, "side": side, **result, **_i2i_detail(name, raw)}


@app.post("/api/datasets/{name}/import/upload")
async def import_into_dataset(name: str, files: list[UploadFile] = File(...),
                              trigger: str = Form("")):
    """Import a folder/zip into an existing t2i dataset (the start page)."""
    raw = DATA_DIR / "raw" / name
    if not (raw / "t2i.json").is_file():
        return JSONResponse({"error": "not found"}, status_code=404)
    old_series = _dataset_series(name)
    try:
        async with _stage_upload_payload(files) as staged:
            summary = import_dataset_dir(staged.root, raw, DATA_DIR / "dataset" / name,
                                         trigger=trigger, origin=staged.origin, append=True)
            _merge_pre_skipped(summary, staged.pre_skipped)
            _apply_series_to_dataset_info(DATA_DIR / "dataset" / name, old_series)
            return {"ok": True, "name": name, **summary, "series": old_series}
    except _UploadStageError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except (ValueError, OSError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.delete("/api/datasets/{name}/i2i/inbox/{side}/{file}")
def i2i_remove_inbox(name: str, side: str, file: str):
    raw = _i2i_raw(name)
    if raw is None or side not in i2i_store.SIDES or Path(file).name != file:
        return JSONResponse({"error": "not found"}, status_code=404)
    if not i2i_store.remove_inbox(raw, side, file):
        return JSONResponse({"error": "not found"}, status_code=404)
    return {"ok": True, **_i2i_detail(name, raw)}


@app.post("/api/datasets/{name}/i2i/pairs")
def i2i_add_pair(name: str, body: I2iPairBody):
    raw = _i2i_raw(name)
    if raw is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    try:
        pair = i2i_store.add_pair(raw, body.start, body.end)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"ok": True, "pair": pair, **_i2i_detail(name, raw)}


@app.delete("/api/datasets/{name}/i2i/pairs/{pair_id}")
def i2i_remove_pair(name: str, pair_id: str):
    raw = _i2i_raw(name)
    if raw is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    if not i2i_store.remove_pair(raw, pair_id):
        return JSONResponse({"error": "not found"}, status_code=404)
    return {"ok": True, **_i2i_detail(name, raw)}


@app.patch("/api/datasets/{name}/i2i/pairs/{pair_id}")
def i2i_update_pair_caption(name: str, pair_id: str, body: I2iPairCaptionBody):
    """Edit one pair's captions/instruction from the caption sidebar."""
    raw = _i2i_raw(name)
    if raw is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    with _DATASET_WRITE_LOCK:
        try:
            i2i_store.update_pair_caption(
                raw, pair_id,
                start_caption=body.start_caption,
                end_caption=body.end_caption,
                instruction=body.instruction,
            )
        except KeyError:
            return JSONResponse({"error": "pair 不存在"}, status_code=404)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
    return {"ok": True, **_i2i_detail(name, raw)}


@app.post("/api/datasets/{name}/i2i/finalize")
def i2i_finalize(name: str):
    raw = _i2i_raw(name)
    if raw is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    try:
        summary = i2i_store.finalize(raw)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"ok": True, **summary, **_i2i_detail(name, raw)}


@app.post("/api/datasets/{name}/i2i/caption")
def i2i_caption(name: str, body: I2iCaptionBody):
    raw = _i2i_raw(name)
    if raw is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    state = i2i_store.state(raw)
    if not state.get("finalized"):
        return JSONResponse({"error": "先完成配对并写入 start/end"}, status_code=400)
    if body.side not in {"both", "start", "end"}:
        return JSONResponse({"error": "side 只能是 both/start/end"}, status_code=400)
    busy = _active_job_for(name)
    if busy:
        return JSONResponse({"error": f"该数据集有进行中的任务（{busy.stage}）"},
                            status_code=409)
    mode = body.mode or state.get("caption_mode") or "long"
    if mode == "instruction":
        try:
            report = i2i_instruction.write_instructions(
                raw,
                instructions=body.instructions,
                template_pool=body.template_pool,
                per_template=body.per_template,
                assignment=body.assignment,
                keep_clause_prob=body.keep_clause_prob,
                seed=body.seed,
                max_words=body.max_words,
                language=body.language,
                banned_words=body.banned_words,
                analyze=body.analyze,
                dry_run=body.dry_run,
                skip_degenerate=body.skip_degenerate,
                force=body.force,
                preview_pairs=body.preview_pairs,
            )
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        return {"job_id": None, **report}
    if mode not in {"long", "casual", "booru", "sd"}:
        return JSONResponse(
            {"error": "mode 只能是 long/casual/booru/sd/instruction"},
            status_code=400,
        )
    job = manager.create(None, kind="i2i_caption",
                         params={"name": name, "side": body.side,
                                 "mode": mode, "force": body.force})
    return {"job_id": job.id, "side": body.side, "mode": mode, "force": body.force}


@app.post("/api/datasets/{name}/i2i/instruction/rollback")
def i2i_instruction_rollback(name: str):
    raw = _i2i_raw(name)
    if raw is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    try:
        result = i2i_instruction.rollback_instructions(raw)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return result


@app.post("/api/datasets/{name}/i2i/build")
def i2i_build(name: str):
    raw = _i2i_raw(name)
    if raw is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    series = _dataset_series(name)
    try:
        info = i2i_store.build_i2i(raw, DATA_DIR / "dataset" / name)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    if series:
        info["series"] = series
        info_path = DATA_DIR / "dataset" / name / "dataset_info.json"
        info_path.write_text(json.dumps(info, ensure_ascii=False, indent=2))
    return {"ok": True, "info": info, **_i2i_detail(name, raw)}


@app.get("/api/datasets/{name}/export")
def export_dataset(name: str, trigger: str = ""):
    """Download the assembled dataset as a zip: every image + its .txt.

    This is the shippable pair set (kohya wants exactly image_dir with
    <stem>.jpg + <stem>.txt); the manifest files (items.json, dataset_info.json,
    train_network.toml) stay behind — their paths are local absolute paths.

    ``?trigger=`` puts that word at the head of every caption *in the archive
    only* — the dataset on disk is never touched. A caption that already leads
    with the word (any case, ``,``/``，``/``;``/``:``/space separator) is moved
    over instead of doubled, and images without a ``.txt`` stay uncaptioned
    rather than gaining an invented one. The shipped line is always the plain
    ``<trigger>, <caption>`` form — one ASCII comma and one space, the same
    line :func:`ldp.build.compose_txt` writes at assembly time.
    """
    d = _dataset_dir(name)
    if not d:
        if _NAME_RE.match(name or "") and (DATA_DIR / "raw" / name).is_dir():
            return JSONResponse(
                {"error": "该采集尚未组装数据集，无法导出（先在画廊「重建」组装）"},
                status_code=400)
        return JSONResponse({"error": "not found"}, status_code=404)
    # Virtual review folders live under data/review and are UI-only. Never
    # resolve assignments here: every export kind stays a flat archive of
    # direct dataset children (and on-disk layout never has review folders).
    images = sorted(p for p in d.iterdir()
                    if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
    if not images:
        return JSONResponse({"error": "数据集里没有图片，无法导出"}, status_code=400)
    # a typed "miku," must not become "miku,, caption"
    head = trigger.strip().strip(TRIGGER_SEPARATORS)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for img in images:
            z.write(img, img.name)
            txt = img.with_suffix(".txt")
            if not txt.is_file():
                continue
            if not head:
                z.write(txt, txt.name)
                continue
            caption, _ = strip_trigger(txt.read_text(errors="replace"), head)
            # strip_trigger only eats separators after *its* trigger: a caption
            # that opens with ", sunset" would otherwise gain a second comma
            caption = caption.lstrip(TRIGGER_SEPARATORS)
            z.writestr(txt.name, compose_txt(head, caption) + "\n")
    # non-ASCII dataset names need RFC 5987 encoding in the header
    return Response(
        buf.getvalue(), media_type="application/zip",
        headers={"Content-Disposition":
                 f"attachment; filename*=UTF-8''{quote(name)}.zip"})


@app.delete("/api/datasets/{name}")
def delete_dataset(name: str, raw: bool = False):
    with _DATASET_WRITE_LOCK:
        return _delete_dataset_unlocked(name, raw=raw)


def _delete_dataset_unlocked(name: str, raw: bool = False):
    """Delete an assembled dataset.

    The raw fetch directory is a separate record (the gallery shows it as an
    "未登记/可恢复" card), so deleting only the assembled dataset made the same
    name reappear in the gallery right after the delete. `?raw=1` removes that
    record too — the UI asks for it explicitly, because those are the fetched
    source images and cannot be recovered.
    """
    d = _dataset_dir(name)
    raw_dir = DATA_DIR / "raw" / name
    is_i2i = i2i_store.is_i2i(raw_dir)
    empty_t2i = ((raw_dir / "t2i.json").is_file()
                 and not _raw_image_names(raw_dir))
    if not d:
        if is_i2i or empty_t2i:
            busy = _active_job_for(name)
            if busy:
                return JSONResponse(
                    {"error": f"该 i2i 数据集有进行中的任务（状态 {busy.status}，阶段 {busy.stage}），"
                              "请等待完成或先停止任务后再删除"},
                    status_code=400)
            shutil.rmtree(raw_dir)
            _drop_review_folder_metadata(name)
            _forget_jobs_for_name(name)
            return {"ok": True, "raw_removed": True, "raw_dir": str(raw_dir)}
        if (DATA_DIR / "raw" / name).is_dir():
            return JSONResponse(
                {"error": "该名称还没有组装好的数据集（只有原始采集），请用「丢弃采集」"},
                status_code=404)
        return JSONResponse({"error": "not found"}, status_code=404)
    busy = _active_job_for(name)
    if busy:
        return JSONResponse(
            {"error": f"该数据集有进行中的任务（状态 {busy.status}，阶段 {busy.stage}），"
                      "请等待完成或先停止任务后再删除"},
            status_code=400)
    raw_removed = False
    if (raw or is_i2i) and raw_dir.is_dir():
        # only ever the canonical raw dir for this name, never a path recorded
        # in dataset_info.json ("from" can point anywhere)
        shutil.rmtree(raw_dir)
        raw_removed = True
        _drop_review_folder_metadata(name)
    shutil.rmtree(d)
    if raw_dir.is_dir():
        # the raw collection remains as its own (now ungrouped) record; deleting
        # the dataset must not leave a ghost series member behind
        _set_dataset_series(name, "", update_jobs=True)
    if not raw_dir.is_dir():
        _drop_review_folder_metadata(name)
        _forget_jobs_for_name(name)
    return {"ok": True, "raw_removed": raw_removed,
            "raw_dir": str(raw_dir) if raw_removed else ""}


def _discard_raw_unlocked(name: str, *, cancel_review: bool = False):
    """Delete a raw-only collection, optionally canceling its review job."""
    if not _NAME_RE.match(name or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    if _dataset_dir(name):
        return JSONResponse({"error": "该名称已有数据集，请改用数据集删除"}, status_code=400)
    raw = DATA_DIR / "raw" / name
    if not raw.is_dir():
        return JSONResponse({"error": "not found"}, status_code=404)
    running = _running_job_for(name)
    if running:
        return JSONResponse(
            {"error": f"该采集有进行中的任务（状态 {running.status}，阶段 {running.stage}），"
                      "请等待完成或先停止任务后再删除"},
            status_code=400)
    review_jobs = _review_jobs_for(name)
    if review_jobs and not cancel_review:
        return JSONResponse(
            {"error": "该采集有待审核任务（进行中），请先完成审核，"
                      "或确认放弃本轮审核后再删除"},
            status_code=400)
    if review_jobs:
        _cancel_review_jobs_for_discard(name)
        for job in review_jobs:
            job.discarded = True
    try:
        shutil.rmtree(raw)
    except OSError as exc:
        for job in review_jobs:
            job.discarded = False
            try:
                job.save()
            except OSError:
                pass
        return JSONResponse({"error": f"删除原始采集失败：{exc}"}, status_code=500)
    _drop_review_folder_metadata(name)
    _forget_jobs_for_name(name)
    return {"ok": True}


class BulkDeleteDatasetsBody(BaseModel):
    names: list[str] = Field(min_length=1, max_length=100)
    raw: bool = False
    cancel_review: bool = False


class MergeDatasetsBody(BaseModel):
    names: list[str] = Field(min_length=2, max_length=50)
    name: str = Field(min_length=1, max_length=64)
    trigger: str = Field(default="", max_length=64)
    overwrite: bool = False
    # the merged result already holds every image + caption, so the sources are
    # usually just clutter afterwards. Off by default: deleting the raw
    # collection is irreversible.
    delete_sources: bool = False


@app.post("/api/datasets/bulk-delete")
def bulk_delete_datasets(body: BulkDeleteDatasetsBody):
    """Delete mixed assembled/raw-only collections, reporting per-name failures."""
    deleted: list[str] = []
    failed: list[dict] = []
    with _DATASET_WRITE_LOCK:
        for name in dict.fromkeys(body.names):
            if _dataset_dir(name) is not None:
                result = _delete_dataset_unlocked(name, raw=body.raw)
            elif _NAME_RE.match(name or "") and (DATA_DIR / "raw" / name).is_dir():
                result = _discard_raw_unlocked(name, cancel_review=body.cancel_review)
            else:
                result = _delete_dataset_unlocked(name, raw=body.raw)
            if isinstance(result, JSONResponse):
                try:
                    detail = json.loads(result.body).get("error", "删除失败")
                except (ValueError, AttributeError):
                    detail = "删除失败"
                failed.append({"name": name, "error": detail})
            else:
                deleted.append(name)
    return {"ok": not failed, "deleted": deleted, "failed": failed}


@app.post("/api/datasets/merge")
def merge_datasets(body: MergeDatasetsBody):
    """Create one assembled dataset from compatible built datasets.

    Sources are left untouched. The merged result contains only the assembled
    image/caption pairs, so it is immediately usable for training and export;
    it has no raw collection to rebuild from.
    """
    name = body.name.strip()
    if not _NAME_RE.match(name or ""):
        return JSONResponse({"error": "数据集名只允许字母、数字、下划线、连字符与中文"},
                            status_code=400)
    sources = list(dict.fromkeys(n.strip() for n in body.names if n.strip()))
    if len(sources) < 2:
        return JSONResponse({"error": "至少选择两个数据集"}, status_code=400)
    root = DATA_DIR / "dataset"
    target = root / name
    has_dataset = target.exists()
    has_raw = (DATA_DIR / "raw" / name).exists()
    existing_target_series = _dataset_series(name) if has_dataset else ""
    if (has_dataset or has_raw) and not body.overwrite:
        return JSONResponse({"error": f"数据集「{name}」已存在"}, status_code=409)
    if body.overwrite:
        if has_raw and not has_dataset:
            return JSONResponse({"error": f"「{name}」是未组装的采集，不能作为合并目标"},
                                status_code=400)
    src_dirs: list[Path] = []
    infos: list[dict] = []
    types: set[str] = set()
    for source in sources:
        src = _dataset_dir(source)
        busy = _active_job_for(source)
        if busy:
            return JSONResponse({"error": f"「{source}」有进行中的任务，不能合并"},
                                status_code=400)
        if src is None:
            return JSONResponse({"error": f"「{source}」尚未组装，不能合并"}, status_code=400)
        try:
            info = json.loads((src / "dataset_info.json").read_text()) \
                if (src / "dataset_info.json").exists() else {}
        except ValueError:
            info = {}
        items = _load_items(src)
        if not items:
            return JSONResponse({"error": f"「{source}」没有图片"}, status_code=400)
        src_dirs.append(src)
        infos.append(info)
        types.add(str(info.get("type") or "t2i"))
    if len(types) != 1:
        return JSONResponse({"error": "只能合并同类型数据集（全部 T2I 或全部 I2I）"},
                            status_code=400)
    root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".merge-{name}-", dir=root))
    merged_items: list[dict] = []
    try:
        index = 0
        for src, info in zip(src_dirs, infos):
            for item in _load_items(src):
                file = Path(str(item.get("file") or "")).name
                image = src / file
                if not image.is_file() or image.suffix.lower() not in IMAGE_EXTS:
                    continue
                target_name = f"{index:04d}{image.suffix.lower()}"
                shutil.copy2(image, staging / target_name)
                caption = str(item.get("caption") or "")
                txt = image.with_suffix(".txt")
                if not caption and txt.is_file():
                    caption = txt.read_text(errors="replace").strip()
                if caption:
                    (staging / f"{index:04d}.txt").write_text(caption + "\n")
                merged_items.append({
                    "file": target_name,
                    "src": None,
                    "variant": item.get("variant") or "src",
                    "width": item.get("width"),
                    "height": item.get("height"),
                    "tags": item.get("tags") or [],
                    "caption": caption,
                    "captioned": bool(caption),
                })
                index += 1
        if not merged_items:
            raise ValueError("没有可合并的图片")
        (staging / "items.json").write_text(
            json.dumps(merged_items, ensure_ascii=False, indent=1))
        triggers = {str(info.get("trigger") or "").strip() for info in infos
                    if str(info.get("trigger") or "").strip()}
        trigger = body.trigger.strip() or (next(iter(triggers)) if len(triggers) == 1 else "")
        captioned = sum(1 for item in merged_items if item["captioned"])
        source_series = [_dataset_series(source) for source in sources]
        if source_series and source_series[0] and all(
                value == source_series[0] for value in source_series):
            merged_series = source_series[0]
        elif has_dataset and existing_target_series:
            merged_series = existing_target_series
        else:
            merged_series = ""
        merged_info = {
            "type": next(iter(types)),
            "trigger": trigger,
            "images": len(merged_items),
            "captioned": captioned,
            "uncaptioned": len(merged_items) - captioned,
            "merged_from": sources,
        }
        if merged_series:
            merged_info["series"] = merged_series
        for key in ("edit_instruction", "caption_mode", "preset", "scheme"):
            values = {str(info.get(key) or "") for info in infos if info.get(key)}
            if len(values) == 1:
                merged_info[key] = next(iter(values))
        (staging / "dataset_info.json").write_text(
            json.dumps(merged_info, ensure_ascii=False, indent=2))
        if has_dataset:
            # Swap atomically: park the old dataset, move the merge in, then drop
            # the old one. A failed replace rolls the old directory back.
            backup = root / f".replaced-{name}-{uuid.uuid4().hex[:8]}"
            os.replace(target, backup)
            try:
                os.replace(staging, target)
            except OSError:
                os.replace(backup, target)
                raise
            shutil.rmtree(backup, ignore_errors=True)
        else:
            os.replace(staging, target)
        removed: list[str] = []
        if body.delete_sources:
            for source in sources:
                if source == name:
                    continue  # that IS the merged result when overwriting
                # delete raw too: a leftover collection would come straight
                # back as an 「未登记」 card in the library
                delete_dataset(source, raw=True)
                removed.append(source)
        return {"ok": True, "name": name, "images": len(merged_items),
                "captioned": captioned, "sources": sources,
                "deleted_sources": removed, "replaced": has_dataset,
                "series": merged_series}
    except (OSError, ValueError) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return JSONResponse({"error": f"合并失败：{exc}"}, status_code=400)


class RebuildBody(BaseModel):
    trigger: str = ""


@app.post("/api/datasets/{name}/sync-pending")
def sync_pending_dataset(name: str):
    """Append raw images that are missing from an already assembled dataset.

    Existing ``NNNN`` numbering, captions and manual edits in items.json are
    left alone: only newcomers get the next free indexes. ``append_to_dataset``
    also dedupes by ``src``, so a repeated or concurrent call is a no-op once
    the first one has published the new entries.
    """
    if not _NAME_RE.fullmatch(name or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    with _DATASET_WRITE_LOCK:
        d = _dataset_dir(name)
        if d is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        raw_dir = DATA_DIR / "raw" / name
        if i2i_store.is_i2i(raw_dir):
            return JSONResponse(
                {"error": "i2i 数据集按 start/end 配对管理，暂不支持增量并入；"
                          "请重新组装配对集合"}, status_code=409)
        items = _load_items(d)
        pending = _pending_raw_files(raw_dir, items)
        info_path = d / "dataset_info.json"
        try:
            info = json.loads(info_path.read_text()) if info_path.exists() else {}
        except (OSError, ValueError):
            info = {}
        if not isinstance(info, dict):
            info = {}
        try:
            appended = append_to_dataset(
                raw_dir, d, pending,
                trigger=str(info.get("trigger") or _dataset_trigger(name) or ""),
                scheme=_dataset_scheme(name),
            )
        except (OSError, ValueError) as exc:
            return JSONResponse({"error": f"增量并入失败：{exc}"}, status_code=400)
        items = _load_items(d)
        counts = _dataset_counts(items)
        appended_items = [
            {**item, "url": f"/data/dataset/{name}/{item['file']}", "built": True}
            for item in appended
        ]
        try:
            info = json.loads(info_path.read_text()) if info_path.exists() else {}
        except (OSError, ValueError):
            info = {}
        return {
            "ok": True,
            "appended": appended_items,
            "appended_count": len(appended),
            "counts": counts,
            **counts,
            "pending_sync": _pending_sync(raw_dir, items),
            "last_sync": (info.get("last_sync", "")
                          if isinstance(info, dict) else ""),
        }


@app.post("/api/datasets/{name}/rebuild")
def rebuild_dataset(name: str, body: RebuildBody):
    with _DATASET_WRITE_LOCK:
        return _rebuild_dataset_unlocked(name, body)


def _rebuild_dataset_unlocked(name: str, body: RebuildBody):
    d = _dataset_dir(name)
    if not d:
        return JSONResponse({"error": "not found"}, status_code=404)
    info = json.loads((d / "dataset_info.json").read_text()) \
        if (d / "dataset_info.json").exists() else {}
    series = _dataset_series(name) or _series_from_metadata(info)
    raw_dir = Path(info.get("from") or "")
    if not raw_dir.is_dir():
        return JSONResponse({"error": "原始采集目录不存在，无法重建"}, status_code=400)
    scheme = scheme_mod.normalize(
        str(info.get("scheme") or (info.get("cfg") or {}).get("scheme") or ""))
    trigger = body.trigger or info.get("trigger", "")
    if i2i_store.is_i2i(raw_dir):
        try:
            new_info = i2i_store.build_i2i(raw_dir, d, trigger=trigger)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        changed = False
        if scheme:
            new_info["scheme"] = scheme
            changed = True
        if series:
            new_info["series"] = series
            changed = True
        if changed:
            (d / "dataset_info.json").write_text(
                json.dumps(new_info, ensure_ascii=False, indent=2))
        return {"ok": True, "info": new_info}
    build_dataset(raw_dir, d, trigger=trigger, scheme=scheme)
    new_info = json.loads((d / "dataset_info.json").read_text())
    changed = False
    if info.get("cfg"):
        # keep the recorded fetch config so the fetch stage can still be re-run
        new_info["cfg"] = info["cfg"]
        changed = True
    if series:
        new_info["series"] = series
        changed = True
    if changed:
        (d / "dataset_info.json").write_text(json.dumps(new_info, ensure_ascii=False, indent=2))
    return {"ok": True, "info": new_info}


class StageBody(BaseModel):
    count: int | None = Field(default=None, ge=1, le=500)  # fetch: how many to add
    mode: str | None = None  # caption: captioning mode, defaults to the job's
    force: bool = False  # caption: also re-caption already captioned items /
                         # normalize: redo existing derivatives
    preset: str = ""  # normalize + pack: training base preset
    no_trim: bool = False  # normalize: keep uniform borders
    repeats: int = Field(default=10, ge=1, le=100)  # pack: num_repeats
    batch_size: int = Field(default=1, ge=1, le=64)  # pack: batch_size
    tag_dropout: float = Field(default=0.0, ge=0.0, le=1.0)  # pack
    no_shuffle: bool = False  # pack: shuffle_caption = false
    base_url: str = ""  # upscale: ComfyUI base url ("" = COMFYUI_BASE_URL/default)
    workflow: str = ""  # upscale: API-format workflow file ("" = saved setting/built-in)


@app.post("/api/datasets/{name}/stages/{stage}")
def rerun_stage(name: str, stage: str, body: StageBody):
    """Re-execute one stage of a dataset's lifecycle.

    fetch:   top the dataset up with fresh images via the recorded source
             config; the new batch goes through the review gate (with the
             same reject -> refetch loop) and is appended after captioning.
    caption: re-run local captioning — fills uncaptioned items, or all of
             them with force=true; then syncs captions into the .txt files.
    normalize: geometry pass over the raw set (trim borders, cap the long edge);
             runs in place, idempotent, no upscaling. `preset` picks the cap.
    pack:    write train_network.toml + preflight report for the chosen preset.
    build:   use POST /api/datasets/{name}/rebuild instead.
    """
    d = _dataset_dir(name)
    if not d:
        if stage == "caption" and _NAME_RE.match(name or "") \
                and (DATA_DIR / "raw" / name).is_dir():
            raw_dir = DATA_DIR / "raw" / name
            warnings = _caption_warnings(name, raw_dir)
            mode = body.mode or "long"
            trigger = ""
            try:
                raw_job = json.loads((raw_dir / "job.json").read_text())
                trigger = str((raw_job.get("params") or {}).get("trigger")
                              or (raw_job.get("cfg") or {}).get("trigger") or "")
            except (OSError, ValueError):
                pass
            job = manager.create(None, kind="caption",
                                 params={"name": name, "mode": mode, "force": body.force,
                                         "trigger": trigger})
            return {"job_id": job.id, "mode": mode, "force": body.force,
                    "warnings": warnings}
        return JSONResponse({"error": "not found"}, status_code=404)
    busy = _active_job_for(name)
    if busy:
        return JSONResponse(
            {"error": f"该数据集有进行中的任务（阶段 {busy.stage}），请等它完成"},
            status_code=400)
    info = json.loads((d / "dataset_info.json").read_text()) \
        if (d / "dataset_info.json").exists() else {}
    if stage == "fetch":
        cfg_data = info.get("cfg")
        if not cfg_data:
            return JSONResponse(
                {"error": "该数据集没有记录原始采集配置，无法补抓"}, status_code=400)
        try:
            cfg = JobConfig.model_validate(cfg_data)
        except ValidationError:
            return JSONResponse({"error": "原始采集配置已失效，无法补抓"}, status_code=400)
        raw_dir = DATA_DIR / "raw" / name
        count = body.count or max(cfg.limit - fetch.count_images(raw_dir), 1)
        job = manager.create(cfg, kind="topup", params={"count": count})
        return {"job_id": job.id, "count": count}
    if stage == "caption":
        raw_dir = DATA_DIR / "raw" / name
        warnings = _caption_warnings(name, raw_dir)
        mode = body.mode or (info.get("cfg") or {}).get("mode") or "long"
        job = manager.create(None, kind="caption",
                             params={"name": name, "mode": mode, "force": body.force})
        return {"job_id": job.id, "mode": mode, "force": body.force,
                "warnings": warnings}
    if stage == "normalize":
        raw_dir = DATA_DIR / "raw" / name
        if not raw_dir.is_dir():
            return JSONResponse({"error": f"没有原始目录 data/raw/{name}"}, status_code=404)
        preset = resolve_preset(body.preset or _recorded_preset(info))
        summary = normalize_dir(raw_dir, preset, trim=not body.no_trim,
                                overwrite=body.force)
        # deliberately no implicit rebuild: assembling renumbers items and
        # would drop manual caption edits. The dataset page offers 重建 for that.
        return {"ok": True, "stage": "normalize", "preset": preset.id,
                "total": summary["total"], "normalized": summary["normalized"],
                "unchanged": summary["unchanged"], "cached": summary["cached"],
                "failed": summary["failed"], "long_edge_cap": preset.bucket_max,
                "note": "衍生图已生成；数据集需要「重建」后才会用上新像素"}
    if stage == "pack":
        raw_dir = DATA_DIR / "raw" / name
        preset = resolve_preset(body.preset or _recorded_preset(info))
        report = write_pack(
            d, preset, raw_dir=raw_dir if raw_dir.is_dir() else None,
            trigger=(info.get("cfg") or {}).get("trigger") or info.get("trigger", ""),
            train_kwargs={"num_repeats": body.repeats, "batch_size": body.batch_size,
                          "tag_dropout": body.tag_dropout,
                          "shuffle_caption": not body.no_shuffle})
        return {"ok": True, "stage": "pack", "preset": preset.id,
                "train_config": report["train_config"], "status": report["status"],
                "warnings": report["warnings"], "report": report}
    if stage == "upscale":
        raw_dir = DATA_DIR / "raw" / name
        if not raw_dir.is_dir():
            return JSONResponse({"error": f"没有原始目录 data/raw/{name}"}, status_code=404)
        preset = resolve_preset(body.preset or _recorded_preset(info))
        plan = plan_upscale(raw_dir, preset)
        workflow_path = (body.workflow or _load_comfyui_config()["workflow"]).strip()
        if workflow_path:
            try:  # fail before queueing a job that would only find out later
                WorkflowTemplate.load(workflow_path)
            except ValueError as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)
        done = [e for e in plan["entries"]
                if e["needed"] and (raw_dir / "_hr_src" / e["file"]).is_file()]
        pending = plan["needed"] - len(done)
        if not plan["needed"]:
            return {"ok": True, "stage": "upscale", "needed": 0, "pending": 0,
                    "message": f"没有需要放大的图（都已经达到 {preset.resolution}px 训练分辨率）"}
        if pending == 0 and not body.force:
            return {"ok": True, "stage": "upscale", "needed": plan["needed"],
                    "pending": 0, "cached": len(done),
                    "message": f"{plan['needed']} 张需要放大的图都已有 _hr_src 结果，无需重复处理"
                               f"（要重做：ldp upscale --force，或换更强的预设）"}
        job = manager.create(None, kind="upscale", params={
            "name": name, "preset": preset.id, "force": body.force,
            "base_url": body.base_url or "", "workflow": workflow_path,
        })
        return {"job_id": job.id, "stage": "upscale", "preset": preset.id,
                "needed": plan["needed"], "pending": pending, "total": plan["total"],
                "workflow": workflow_path or "builtin",
                "target_short_edge": preset.upscale_short_edge}
    return JSONResponse(
        {"error": "未知阶段: {0}（可选 fetch / caption / normalize / pack / upscale；"
                  "build 用 /rebuild）".format(stage)},
        status_code=400)


@app.get("/api/comfyui")
def get_comfyui_config():
    return _public_comfyui_config()


@app.put("/api/comfyui")
def put_comfyui_config(body: ComfyUIConfigBody):
    _save_comfyui_config(body.model_dump(exclude_none=True))
    return _public_comfyui_config()


@app.get("/api/comfyui/instances")
def list_comfyui_instances():
    return _public_comfyui_config()


@app.post("/api/comfyui/instances")
def create_comfyui_instance(body: ComfyInstanceBody):
    url = _normalise_comfy_url(body.url)
    if not url:
        return JSONResponse({"error": "ComfyUI 地址不能为空"}, status_code=400)
    document = _load_comfyui_document()
    if any(item["url"] == url for item in document["instances"]):
        return JSONResponse({"error": "这个 ComfyUI 地址已经在实例列表里"}, status_code=409)
    values = {**body.model_dump(exclude_none=True), "url": url}
    if instance_store.is_placeholder(document):
        # A fresh install starts with one empty instance; configure it in place.
        instance = instance_store.update(
            document, document["active_id"], coerce=_coerce_comfy_instance,
            patch={**values,
                   "name": body.name or instance_store.fallback_name(values)})
    else:
        instance = instance_store.create(
            document, prefix=COMFY_INSTANCE_PREFIX, coerce=_coerce_comfy_instance,
            values=values, name=body.name)
    # Saving a connection means the user wants to use it now.
    document["active_id"] = instance["id"]
    _write_comfyui_document(document)
    return _public_comfyui_config()


@app.patch("/api/comfyui/instances/{instance_id}")
def update_comfyui_instance(instance_id: str, body: ComfyInstancePatch):
    document = _load_comfyui_document()
    patch = body.model_dump(exclude_none=True)
    if "url" in patch:
        url = _normalise_comfy_url(patch["url"])
        if not url:
            return JSONResponse({"error": "ComfyUI 地址不能为空"}, status_code=400)
        if any(item["id"] != instance_id and item["url"] == url
               for item in document["instances"]):
            return JSONResponse({"error": "这个 ComfyUI 地址已经在实例列表里"},
                                status_code=409)
        patch["url"] = url
        patch["proxy_token"] = patch.get("proxy_token", "")
    try:
        instance_store.update(document, instance_id,
                              coerce=_coerce_comfy_instance, patch=patch)
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    _write_comfyui_document(document)
    return _public_comfyui_config()


@app.delete("/api/comfyui/instances/{instance_id}")
def delete_comfyui_instance(instance_id: str):
    document = _load_comfyui_document()
    try:
        instance_store.delete(document, instance_id)
    except instance_store.InstanceError as exc:
        status = 400 if "保留" in str(exc) else 404
        return JSONResponse({"error": str(exc)}, status_code=status)
    _write_comfyui_document(document)
    return _public_comfyui_config()


@app.post("/api/comfyui/instances/{instance_id}/select")
def select_comfyui_instance(instance_id: str):
    document = _load_comfyui_document()
    try:
        instance_store.select(document, instance_id)
    except instance_store.InstanceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    _write_comfyui_document(document)
    return _public_comfyui_config()


@app.post("/api/comfyui/instances/{instance_id}/test")
def test_comfyui_instance(instance_id: str, timeout: float = 300.0):
    """Probe one instance without switching away from the current one."""
    instance = instance_store.find(_load_comfyui_document(), instance_id)
    if instance is None:
        return JSONResponse({"error": "实例不存在"}, status_code=404)
    client = ComfyUIClient(instance["url"] or DEFAULT_COMFYUI_URL,
                          timeout=max(1.0, min(float(timeout), 300.0)),
                          proxy_token=instance["proxy_token"])
    ok, detail = client.reachable()
    return {"reachable": ok, "url": client.base_url, "detail": detail,
            "instance_id": instance_id}


@app.post("/api/comfyui/test")
def test_comfyui_config(body: ComfyUIConfigBody):
    config = _load_comfyui_config()
    url = (body.url or config["url"] or "").strip()
    token = config["proxy_token"] if body.proxy_token is None else str(body.proxy_token)
    client = ComfyUIClient(url or DEFAULT_COMFYUI_URL, timeout=300.0, proxy_token=token)
    ok, detail = client.reachable()
    return {"reachable": ok, "url": client.base_url, "detail": detail}


@app.get("/api/comfyui/status")
def comfyui_status(url: str = ""):
    """Is the ComfyUI that would run the upscale stage reachable right now?"""
    client = _comfy_client(url, timeout=300.0)
    ok, detail = client.reachable()
    return {"reachable": ok, "url": client.base_url, "detail": detail,
            "dit_model": UpscaleOptions.dit_model, "vae_model": UpscaleOptions.vae_model,
            "config": _public_comfyui_config()}


@app.get("/api/datasets/{name}/stages/upscale")
def upscale_status(name: str):
    """What the upscale stage has produced for this dataset — durable.

    The in-memory job log dies with the server, but ``_hr/`` does not: this
    reads the manifest so the 「放大」页 can still say what the last run did
    (how many, with which workflow, what failed) after a reload or a restart.
    """
    raw = DATA_DIR / "raw" / name
    if not raw.is_dir():
        return JSONResponse({"error": f"没有原始目录 data/raw/{name}"}, status_code=404)
    ensure_crop_layout(raw)
    hr = raw / "_hr_src"
    legacy_hr = raw / "_hr"
    hr_variant = "hr_src"
    if not hr.is_dir() and legacy_hr.is_dir():
        hr = legacy_hr
        hr_variant = "hr"
    done = [p.name for p in sorted(hr.iterdir())
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS] if hr.is_dir() else []
    manifest: dict = {}
    mp = hr / "manifest.json"
    if not mp.is_file() and (legacy_hr / "manifest.json").is_file():
        mp = legacy_hr / "manifest.json"
    if mp.is_file():
        try:
            manifest = json.loads(mp.read_text())
        except ValueError:
            manifest = {}
    info_path = DATA_DIR / "dataset" / name / "dataset_info.json"
    info = json.loads(info_path.read_text()) if info_path.exists() else {}
    preset = resolve_preset(_recorded_preset(info) or manifest.get("preset") or "")
    plan = plan_upscale(raw, preset)
    failures = [{"file": name_, "error": rec.get("error", "")}
                for name_, rec in (manifest.get("files") or {}).items()
                if rec.get("status") == "failed"]
    return {"name": name, "preset": preset.id, "preset_label": preset.label,
            "target_short_edge": preset.upscale_short_edge,
            "workflow": manifest.get("workflow", ""),
            "finished": manifest.get("finished"),
            "summary": manifest.get("summary"),
            "hr_variant": hr_variant,
            "hr_src_files": len(done), "hr_files": len([p for p in (raw / "_hr").iterdir()
                                                       if p.is_file() and p.suffix.lower() in IMAGE_EXTS]) if (raw / "_hr").is_dir() else 0,
            "crop_done": bool(ensure_crop_layout(raw).get("done")),
            "total": plan["total"], "needed": plan["needed"],
            "pending": max(0, plan["needed"] - len(done)),
            "files": done, "failures": failures}


@app.get("/api/presets")
def list_presets():
    """Training-base presets for the UI selector and the geometry/upscale targets."""
    return {"default": DEFAULT_PRESET, "presets": preset_list()}


@app.get("/api/schemes")
def list_schemes():
    """Dataset schemes: caption/trigger policy plus starting training budgets."""
    return {"default": scheme_mod.DEFAULT_SCHEME, "schemes": scheme_mod.scheme_list()}


class RecoverBody(BaseModel):
    trigger: str = Field(default="", max_length=64)
    mode: str = Field(default="long", max_length=32)


@app.post("/api/datasets/{name}/recover")
def recover_raw_dataset(name: str, body: RecoverBody):
    """Continue an unregistered/aborted fetch: review -> caption -> build.

    The images were collected but no job record survived (older version,
    process killed); this runs them through the review gate and assembles
    the dataset. Refetching is unavailable without the recorded config.
    """
    if not _NAME_RE.match(name or "") or not (DATA_DIR / "raw" / name).is_dir():
        return JSONResponse({"error": "not found"}, status_code=404)
    if _dataset_dir(name):
        return JSONResponse({"error": "该数据集已组装"}, status_code=400)
    busy = _active_job_for(name)
    if busy:
        return JSONResponse(
            {"error": f"该数据集有进行中的任务（阶段 {busy.stage}）"}, status_code=400)
    if not _raw_image_names(DATA_DIR / "raw" / name):
        return JSONResponse({"error": "该采集目录没有图片"}, status_code=400)
    job = manager.create(None, kind="recover",
                         params={"name": name, "trigger": body.trigger,
                                 "mode": body.mode})
    return {"job_id": job.id}


def _raw_file(name: str, file: str) -> Path | None:
    """A validated image file inside ``data/raw/<name>/``, or None."""
    if not _NAME_RE.match(name or "") or not _FILE_RE.match(file or ""):
        return None
    path = DATA_DIR / "raw" / name / file
    return path if path.is_file() else None


def _crop_source_url(name: str, file: str, variant: str) -> str:
    if variant == "hr_src":
        return f"/data/raw/{name}/_hr_src/{file}"
    if variant == "norm":
        return f"/data/raw/{name}/_norm/{file}"
    return f"/data/raw/{name}/{file}"


def _crop_upscale_plan(name: str, raw: Path, info: dict) -> tuple[object | None, dict]:
    """The upscale plan that applies to this crop pass.

    A pipeline job created with upscale=false deliberately skips SeedVR2.
    The crop page and the crop-done endpoint must both honour that decision;
    otherwise the page says "0 pending" while the POST refuses with "N pending".
    """
    preset_id = _raw_preset(name) or _recorded_preset(info)
    preset = resolve_preset(preset_id) if preset_id else None
    enabled = True
    job = _active_job_for(name)
    if job is not None:
        enabled = JobManager._wants_upscale(job)
    else:
        cfg = info.get("cfg") if isinstance(info.get("cfg"), dict) else {}
        if cfg.get("upscale") is False:
            enabled = False
    plan = plan_upscale(raw, preset) if preset is not None and enabled else {
        "needed": 0, "entries": [],
    }
    return preset, plan


@app.get("/api/datasets/{name}/crop")
def crop_stage(name: str):
    """The upscale-first crop workbench: source is _hr_src, final is _hr."""
    if not _NAME_RE.match(name or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    raw = DATA_DIR / "raw" / name
    if not raw.is_dir():
        return JSONResponse({"error": f"没有原始目录 data/raw/{name}"}, status_code=404)
    status = upscaled_crop_status(raw)
    for item in status["items"]:
        item["source_url"] = _crop_source_url(name, item["file"], item["source_variant"])
        item["url"] = item["source_url"]
        item["final_url"] = f"/data/raw/{name}/_hr/{item['file']}"
    info_path = DATA_DIR / "dataset" / name / "dataset_info.json"
    info = json.loads(info_path.read_text()) if info_path.exists() else {}
    preset, plan = _crop_upscale_plan(name, raw, info)
    plan_by_file = {entry["file"]: entry for entry in plan.get("entries", [])}
    src = raw / "_hr_src"
    ready = sum(1 for p in src.iterdir()
                if p.is_file() and p.suffix.lower() in IMAGE_EXTS) if src.is_dir() else 0
    for item in status["items"]:
        entry = plan_by_file.get(item["file"], {})
        item["upscale_pending"] = bool(
            entry.get("needed") and not (src / item["file"]).is_file()
        )
        item["upscale_target"] = entry.get("target_short_edge")
        item["cropable"] = not item["upscale_pending"]
    return {"name": name, **status, "preset": preset.id if preset else "",
            "preset_label": preset.label if preset else "",
            "upscale_needed": max(0, plan["needed"] - ready)}


@app.post("/api/datasets/{name}/{file}/crop")
def crop_stage_item(name: str, file: str, body: CropBody):
    if not _NAME_RE.match(name or "") or not _FILE_RE.match(file or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    raw = DATA_DIR / "raw" / name
    if not raw.is_dir():
        return JSONResponse({"error": "not found"}, status_code=404)
    try:
        entry = crop_upscaled_fractions(raw, file, body.x, body.y, body.w, body.h)
    except FileNotFoundError:
        return JSONResponse({"error": "not found"}, status_code=404)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return {"ok": True, **entry}


@app.delete("/api/datasets/{name}/{file}/crop")
def restore_crop_stage_item(name: str, file: str):
    if not _NAME_RE.match(name or "") or not _FILE_RE.match(file or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    raw = DATA_DIR / "raw" / name
    try:
        entry = restore_upscaled_crop(raw, file)
    except FileNotFoundError:
        return JSONResponse({"error": "not found"}, status_code=404)
    return {"ok": True, **entry}


@app.post("/api/datasets/{name}/{file}/crop-skip")
def skip_crop_stage_item(name: str, file: str):
    """Keep this image uncropped but mark it reviewed for the crop pass."""
    if not _NAME_RE.match(name or "") or not _FILE_RE.match(file or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    raw = DATA_DIR / "raw" / name
    if not raw.is_dir():
        return JSONResponse({"error": "not found"}, status_code=404)
    try:
        entry = skip_upscaled_crop(raw, file)
    except FileNotFoundError:
        return JSONResponse({"error": "not found"}, status_code=404)
    warnings = []
    preset_id = _raw_preset(name)
    if preset_id:
        plan = plan_upscale(raw, resolve_preset(preset_id))
        entry_plan = next((item for item in plan["entries"] if item["file"] == file), None)
        if entry_plan and entry_plan.get("needed") and not (raw / "_hr_src" / file).is_file():
            warnings.append("这张图仍在等待 SeedVR2 放大；当前先按现有像素跳过裁剪")
    return {"ok": True, **entry, "warnings": warnings}


@app.post("/api/datasets/{name}/crop-done")
def finish_crop_stage(name: str):
    if not _NAME_RE.match(name or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    raw = DATA_DIR / "raw" / name
    if not raw.is_dir():
        return JSONResponse({"error": "not found"}, status_code=404)
    info_path = DATA_DIR / "dataset" / name / "dataset_info.json"
    info = json.loads(info_path.read_text()) if info_path.exists() else {}
    _preset, plan = _crop_upscale_plan(name, raw, info)
    src = raw / "_hr_src"
    ready = sum(1 for p in src.iterdir()
                if p.is_file() and p.suffix.lower() in IMAGE_EXTS) if src.is_dir() else 0
    warnings = []
    if plan["needed"] > ready:
        warnings.append(
            f"还有 {plan['needed'] - ready} 张需要 SeedVR2 放大；已按现有像素标记裁剪完成"
        )
    state = mark_upscaled_crop_done(raw)
    job = _active_job_for(name)
    if job is not None:
        job.crop_done = True
        job.save()
        if job.stage == "crop" and job.status == "review":
            manager.resume_crop(job)
    return {"ok": True, "done": True, "files": len(state.get("files") or {}),
            "warnings": warnings}


@app.get("/api/datasets/{name}/stages/crop")
def crop_stage_status(name: str):
    return crop_stage(name)


def _raw_preset(name: str) -> str:
    """The training base a collection recorded (dataset_info, then job.json)."""
    info_path = DATA_DIR / "dataset" / name / "dataset_info.json"
    try:
        info = json.loads(info_path.read_text())
    except (OSError, ValueError):
        info = {}
    preset = _recorded_preset(info)
    if preset:
        return preset
    try:
        job = json.loads((DATA_DIR / "raw" / name / "job.json").read_text())
    except (OSError, ValueError):
        return ""
    cfg = job.get("cfg") or {}
    params = job.get("params") or {}
    return str(cfg.get("preset") or job.get("preset")
               or params.get("preset") or "")


def _bucket_for(preset_id: str, width: int, height: int) -> dict | None:
    """The kohya bucket a WxH image lands in for a preset, if one is set."""
    if not preset_id:
        return None
    bw, bh, crop, upscaled = bucket_fit(width, height, resolve_preset(preset_id))
    return {"w": bw, "h": bh, "crop": round(crop, 4), "upscaled": bool(upscaled)}


@app.get("/api/raw/{name}")
def raw_listing(name: str):
    """Raw files of a collection, for the #/crop workbench without a job.

    An imported (or long-finished) dataset has no review job to hang the crop
    page off, but ``data/raw/<name>/`` is still the source of truth every
    derivative is built from — this lists it in the same shape the review
    listing uses, plus the collection's recorded preset for bucket estimates.
    """
    if not _NAME_RE.match(name or "") or not (DATA_DIR / "raw" / name).is_dir():
        return JSONResponse({"error": "not found"}, status_code=404)
    raw_dir = DATA_DIR / "raw" / name
    meta = {row["file"]: row for row in _meta_rows(raw_dir) if "file" in row}
    crops = read_crops(raw_dir)
    items = []
    for img in sorted(p for p in raw_dir.iterdir()
                      if p.is_file() and p.suffix.lower() in fetch.MEDIA_EXTS):
        row = meta.get(img.name, {})
        crop = crops.get(img.name) or {}
        width, height = row.get("width", 0), row.get("height", 0)
        if crop.get("size"):
            width, height = crop["size"]
        items.append({
            "file": img.name,
            "url": f"/data/raw/{name}/{img.name}",
            "media": ("video" if img.suffix.lower() in fetch.VIDEO_EXTS
                      else "image"),
            "source": row.get("source", ""),
            "width": width,
            "height": height,
            "cropped": bool(crop),
            "src_size": crop.get("orig_size") or None,
            # busts the browser cache after a crop, like the review flow does
            "cropV": int(img.stat().st_mtime) if crop else 0,
        })
    rejected = sorted(
        path.name for path in (raw_dir / "_rejected").iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_EXTS
    ) if (raw_dir / "_rejected").is_dir() else []
    return {"name": name, "preset": _raw_preset(name), "items": items,
            "rejected": rejected, "rejected_count": len(rejected)}


def _raw_parked_images(raw_dir: Path) -> list[str]:
    parked = raw_dir / "_rejected"
    if not parked.is_dir():
        return []
    return sorted(path.name for path in parked.iterdir()
                  if path.is_file() and path.suffix.lower() in IMAGE_EXTS)


@app.post("/api/raw/{name}/reject")
def reject_raw_items(name: str, body: BatchFilesBody):
    """Move raw images into ``_rejected/`` without overwriting anything."""
    with _DATASET_WRITE_LOCK:
        if not _NAME_RE.match(name or "") or not (DATA_DIR / "raw" / name).is_dir():
            return JSONResponse({"error": "not found"}, status_code=404)
        raw_dir = DATA_DIR / "raw" / name
        files = _unique_batch_files(body.files)
        if not files:
            return JSONResponse({"error": "files 不能为空"}, status_code=400)
        reject_dir = raw_dir / "_rejected"
        conflicts: list[str] = []
        for file in files:
            if not _is_bare_media_name(file) or Path(file).suffix.lower() not in IMAGE_EXTS:
                return JSONResponse({"error": f"invalid raw image: {file}"}, status_code=404)
            active = raw_dir / file
            parked = reject_dir / file
            if not active.is_file():
                if parked.is_file():
                    continue  # already rejected: idempotent
                return JSONResponse({"error": f"not found: {file}"}, status_code=404)
            if parked.exists():
                conflicts.append(file)
        if conflicts:
            return JSONResponse(
                {"error": "_rejected/ 中已有同名文件，未移动任何内容",
                 "conflicts": conflicts}, status_code=409)
        result = reject_files(raw_dir, files)
        changed = list(result["moved"])
        dropped = _invalidate_raw_derivatives(raw_dir, changed)
        rejected = _raw_parked_images(raw_dir)
        return {
            "ok": True, "name": name, "rejected": rejected,
            "changed": changed, "rejected_count": len(rejected),
            "images": result["images"], "dropped_variants": dropped,
            "skipped": result["skipped"],
        }


@app.post("/api/raw/{name}/restore")
def restore_raw_items(name: str, body: BatchFilesBody):
    """Restore raw images from ``_rejected/`` without overwriting active files."""
    with _DATASET_WRITE_LOCK:
        if not _NAME_RE.match(name or "") or not (DATA_DIR / "raw" / name).is_dir():
            return JSONResponse({"error": "not found"}, status_code=404)
        raw_dir = DATA_DIR / "raw" / name
        files = _unique_batch_files(body.files)
        if not files:
            return JSONResponse({"error": "files 不能为空"}, status_code=400)
        reject_dir = raw_dir / "_rejected"
        conflicts: list[str] = []
        for file in files:
            if not _is_bare_media_name(file) or Path(file).suffix.lower() not in IMAGE_EXTS:
                return JSONResponse({"error": f"invalid raw image: {file}"}, status_code=404)
            active = raw_dir / file
            parked = reject_dir / file
            if active.is_file():
                if parked.is_file():
                    conflicts.append(file)
                continue  # already restored: idempotent
            if not parked.is_file():
                return JSONResponse({"error": f"not found: {file}"}, status_code=404)
        if conflicts:
            return JSONResponse(
                {"error": "raw/ 中已有同名文件，拒绝覆盖", "conflicts": conflicts},
                status_code=409)
        result = restore_files(raw_dir, files)
        changed = list(result["restored"])
        dropped = _invalidate_raw_derivatives(raw_dir, changed)
        rejected = _raw_parked_images(raw_dir)
        return {
            "ok": True, "name": name, "rejected": rejected,
            "changed": changed, "restored": changed,
            "rejected_count": len(rejected), "images": result["images"],
            "remaining": result["remaining"], "dropped_variants": dropped,
            "skipped": result["skipped"],
        }


def _attach_imports_to_review(name: str, files: list[str]) -> int:
    """Let images imported during a review join that round.

    A topup job reviews a fixed snapshot (job.review_files); anything dropped,
    pasted or picked into the raw folder afterwards would otherwise never show
    up in the gallery or the approve.
    """
    if not files:
        return 0
    job = next((item for item in manager.jobs.values()
                if item.name == name and item.status == "review"), None)
    if job is None or job.review_files is None:
        return 0
    added = [item for item in files if item not in job.review_files]
    if added:
        job.review_files.extend(added)
        job.emit({"type": "log",
                  "message": f"审核批次新增 {len(added)} 张（手动导入）"})
        job.save()
    return len(added)


@app.post("/api/raw/{name}/import")
async def import_raw_images(name: str, files: list[UploadFile] = File(...),
                            origin: str = Form("upload")):
    """Append pasted, dropped or picked images to an existing raw collection.

    The upload is staged first so ``import_dir`` keeps its md5/dhash dedupe,
    collision-safe names and ``meta.jsonl`` rows identical to every other
    import path. The assembled dataset is intentionally left alone until the
    user confirms: ``GET /api/datasets/{name}`` reports the newcomers as
    ``pending_sync`` and ``POST .../sync-pending`` appends them without a full
    rebuild. A top-up job still appends its reviewed batch automatically.
    """
    raw = DATA_DIR / "raw" / name
    if not _NAME_RE.match(name or "") or not raw.is_dir():
        return JSONResponse({"error": "not found"}, status_code=404)
    picked = [f for f in files
              if _upload_basename(f.filename)
              and Path(_upload_basename(f.filename)).suffix.lower() in IMAGE_EXTS]
    if not picked:
        return JSONResponse({"error": f"没有收到图片（支持 {IMAGE_FORMAT_LABEL}）"},
                            status_code=400)
    pre_skipped: dict[str, int] = {}
    label = (origin or "upload").strip()[:40] or "upload"
    try:
        async with _temporary_upload_dir("lds-raw-import-") as staged:
            for upload in picked:
                base = _upload_basename(upload.filename)
                target = staged / base
                n = 1
                while target.exists():
                    target = staged / f"{Path(base).stem}_{n}{Path(base).suffix}"
                    n += 1
                try:
                    target.write_bytes(await upload.read())
                except OSError:
                    pre_skipped["unreadable"] = pre_skipped.get("unreadable", 0) + 1
            summary = import_raw_dir(staged, raw, recursive=False, origin=label)
            _merge_pre_skipped(summary, pre_skipped)
            added = _attach_imports_to_review(name, summary.get("files") or [])
            return {"ok": True, "name": name, **summary, "review_added": added}
    except (ValueError, OSError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/api/raw/{name}/{file}/crop")
def crop_raw_item(name: str, file: str, body: CropBody):
    """Crop one raw file outside the review gate (imported/finished datasets).

    Same contract as the review crop: in place, the pristine original backup
    in ``_original/``, journaled in ``crops.json``, ``_norm``/``_hr`` copies
    of the old pixels dropped. The assembled dataset keeps the old pixels
    until 「重建」.
    """
    with _DATASET_WRITE_LOCK:
        path = _raw_file(name, file)
        if path is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        try:
            entry = crop_fractions(path.parent, file, body.x, body.y, body.w, body.h)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except OSError as exc:
            return JSONResponse({"error": f"无法读取图片：{exc}"}, status_code=400)
    return {"ok": True, "file": file, "size": entry["size"],
            "from_size": entry["from_size"], "orig_size": entry["orig_size"],
            "bucket": _bucket_for(_raw_preset(name),
                                  entry["size"][0], entry["size"][1])}


@app.delete("/api/raw/{name}/{file}/crop")
def restore_raw_item(name: str, file: str):
    """Undo the crop on one raw file: copy the pristine original back."""
    with _DATASET_WRITE_LOCK:
        path = _raw_file(name, file)
        if path is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        try:
            entry = restore_image(path.parent, file)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
    return {"ok": True, "file": file, "size": entry["size"], "restored": True}


@app.delete("/api/raw/{name}")
def delete_raw_collection(name: str, cancel_review: bool = False):
    """Discard an unregistered/aborted fetch record together with its images."""
    with _DATASET_WRITE_LOCK:
        return _discard_raw_unlocked(name, cancel_review=cancel_review)


class WorkflowBody(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    mode: str = "existing"
    sources: list[SourceSpec] = Field(default_factory=list)
    limit: int = Field(default=30, ge=1, le=500)
    ratings: str = "g,s"
    min_size: int = Field(default=512, ge=1)
    caption_mode: str = "long"
    trigger: str = ""
    scheme: str = ""
    preset: str = ""
    normalize: bool = False
    upscale: bool = False
    family: str = "krea2"
    lora_name: str = ""
    sample_prompt: str = ""
    sample_prompts: list[str] | None = None
    test_epochs: int = Field(default=2, ge=1, le=50)
    test_megapixels: str = "0.25"
    formal_epochs: int = Field(default=12, ge=1, le=500)
    formal_megapixels: str = "1.0"
    on_conflict: str = "fail"
    repeats: int = Field(default=10, ge=1, le=100)
    batch_size: int = Field(default=1, ge=1, le=64)
    tag_dropout: float = Field(default=0.0, ge=0.0, le=1.0)
    no_shuffle: bool = False
    download_artifacts: bool = True
    confirm_spend: bool = False


class WorkflowResumeBody(BaseModel):
    confirm_spend: bool = False


class WorkflowApproveBody(BaseModel):
    epochs: int | None = Field(default=None, ge=1, le=500)
    megapixels: str = ""
    on_conflict: str = "fail"


def _api_payload(result):
    """Call a route helper directly and surface its JSON error as ValueError."""
    if isinstance(result, JSONResponse):
        try:
            body = json.loads(result.body)
        except (TypeError, ValueError):
            body = {}
        raise ValueError(str(body.get("error") or body.get("detail") or "Studio 请求失败"))
    return result


def _workflow_create_job(body: dict) -> dict:
    return _api_payload(create_job(JobConfig.model_validate(body)))


def _workflow_job_status(job_id: str, since: int = 0) -> dict:
    job = manager.jobs.get(job_id)
    if job is None:
        raise KeyError(job_id)
    return job.snapshot(since)


def _workflow_find_job(name: str) -> dict | None:
    jobs = [job for job in manager.jobs.values() if _job_name(job) == name]
    if not jobs:
        return None
    job = max(jobs, key=lambda item: item.created)
    return {"id": job.id, "status": job.status, "stage": job.stage,
            "error": job.error, "crop_done": job.crop_done}


def _workflow_dataset_state(name: str) -> dict | None:
    return next((card for card in list_datasets() if card.get("name") == name), None)


def _workflow_stage(name: str, stage: str, body: dict) -> dict:
    return _api_payload(rerun_stage(name, stage, StageBody.model_validate(body)))


def _workflow_rebuild(name: str, body: dict) -> dict:
    return _api_payload(rebuild_dataset(name, RebuildBody.model_validate(body)))


def _workflow_queue_summary() -> dict:
    return training_queue.summary()


def _workflow_enqueue(body: dict) -> dict:
    return training_queue.enqueue(_resolved_enqueue_body(body))


def _workflow_approve_training(job_id: str, body: dict) -> dict:
    return training_queue.approve(
        job_id, epochs=body.get("epochs"),
        megapixels=str(body.get("megapixels") or ""),
        on_conflict=str(body.get("on_conflict") or "fail"),
    )


def _workflow_retry_training(job_id: str) -> dict:
    return training_queue.retry(job_id)


def _workflow_stop_training(job_id: str) -> None:
    training_queue.stop(job_id)


_SAMPLE_MEDIA_EXT = IMAGE_EXTS | {".gif", ".mp4", ".webm"}


def _recover_job_from_volume(queue_job: dict, *, include_samples: bool = True,
                             include_artifacts: bool = True,
                             include_checkpoints: bool = False
                             ) -> tuple[list[dict] | None, list[dict] | None]:
    """Recover previews and safetensors from the Modal volume without the app."""
    job_id = str(queue_job.get("id") or "").strip()
    if not job_id:
        raise ValueError("训练队列项没有 ID")
    run = queue_job.get("run") or {}
    output_dir = str(run.get("output_dir") or "/mnt/fizgig/output_loras").rstrip("/")
    lora = str(run.get("lora") or queue_job.get("lora_name") or "").strip()
    if not lora:
        raise ValueError("这个训练队列项没有记录 LoRA 名称，无法恢复产物")
    entries = modal_runtime.list_volume_dir(output_dir)
    if not entries:
        raise ValueError("Modal Volume 里读不到训练输出目录；请确认启动配置中的 Volume 名称")
    artifacts = None
    samples = None
    if include_artifacts:
        pattern = re.compile(rf"^{re.escape(lora)}(?:-(?:\d{{6}}|step\d{{7}}))?\.safetensors$", re.I)
        files = [entry for entry in entries
                 if entry.get("type") == "file" and pattern.fullmatch(str(entry.get("name") or ""))]
        final = next((entry for entry in files
                      if str(entry.get("name") or "").lower() == f"{lora.lower()}.safetensors"), None)
        checkpoints = sorted(
            (entry for entry in files if entry is not final),
            key=lambda entry: str(entry.get("modified") or ""), reverse=True,
        )
        selected = ([final] if final else []) + (checkpoints if include_checkpoints else [])
        if not selected and checkpoints:
            selected = checkpoints[:1]
        destination = DATA_DIR / "train_outputs" / job_id
        artifacts = []
        for entry in selected:
            name = Path(str(entry.get("name") or "")).name
            if not name.lower().endswith(".safetensors"):
                continue
            target = destination / name
            if not target.is_file() or target.stat().st_size <= 0:
                modal_runtime.fetch_volume_file(str(entry.get("path") or ""), target)
            if not target.is_file() or target.stat().st_size <= 0:
                continue
            target = _finalize_artifact(destination, target, queue_job)
            relative = target.relative_to(DATA_DIR).as_posix()
            artifacts.append({
                "name": target.name,
                "path": relative,
                "size": target.stat().st_size,
                "url": "/data/" + quote(relative, safe="/"),
            })
    if include_samples:
        sample_dir = output_dir + "/sample"
        sample_entries = modal_runtime.list_volume_dir(sample_dir)
        marker = re.compile(rf"^{re.escape(lora)}_e(\d+)_", re.I)
        try:
            epoch_limit = int(queue_job.get("epochs") or 0)
        except (TypeError, ValueError):
            epoch_limit = 0
        candidates = []
        for entry in sample_entries:
            name = str(entry.get("name") or "")
            if entry.get("type") != "file" or Path(name).suffix.lower() not in _SAMPLE_MEDIA_EXT:
                continue
            match = marker.match(name)
            if match:
                epoch = int(match.group(1))
                # A continued Fizgig run keeps the same output directory.  An
                # older job must not recover previews from later epochs.
                if epoch_limit and epoch > epoch_limit:
                    continue
                candidates.append({**entry, "epoch": epoch})
        candidates.sort(key=lambda entry: (entry["epoch"], str(entry.get("modified") or "")), reverse=True)
        prompts = normalise_prompts(queue_job.get("sample_prompts")
                                    or queue_job.get("sample_prompt"))
        destination = DATA_DIR / "train_samples" / job_id
        samples = []
        for index, entry in enumerate(candidates[:32]):
            name = Path(str(entry.get("name") or "")).name
            clean = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "sample.png"
            target = destination / f"{index:02d}_{clean[:150]}"
            if not target.is_file() or target.stat().st_size <= 0:
                modal_runtime.fetch_volume_file(str(entry.get("path") or ""), target)
            if not target.is_file() or target.stat().st_size <= 0:
                continue
            samples.append({
                "name": name,
                "path": str(entry.get("path") or ""),
                "epoch": entry["epoch"],
                "time": 0,
                "prompt": prompt_for_sample(name, prompts),
                "local": target.name,
            })
    return samples, artifacts


def _safetensors_metadata(path: Path) -> dict:
    try:
        with path.open("rb") as handle:
            length = struct.unpack("<Q", handle.read(8))[0]
            if not 0 < length < (64 << 20):
                return {}
            return json.loads(handle.read(length)).get("__metadata__") or {}
    except (OSError, ValueError, struct.error):
        return {}


def _artifact_filename(original: str, path: Path, job: dict) -> str:
    """Name an archived LoRA with its rank and epoch/checkpoint number."""
    stem = Path(original).stem
    if re.search(r"_r\d+(?:_e\d+)?$", stem, re.I):
        return Path(original).name
    meta = _safetensors_metadata(path)
    run = job.get("run") or {}
    values = run.get("values") if isinstance(run.get("values"), dict) else {}
    if not values and isinstance(job.get("values"), dict):
        values = job["values"]
    try:
        rank = int(meta.get("ss_network_dim") or values.get("NETWORK_DIM") or 0)
    except (TypeError, ValueError):
        rank = 0
    try:
        epoch = int(meta.get("ss_epoch") or 0)
    except (TypeError, ValueError):
        epoch = 0
    if not epoch:
        match = re.search(r"-(\d{6})(?:-state)?$", stem)
        if match:
            epoch = int(match.group(1))
    if not epoch:
        try:
            epoch = int((job.get("progress") or {}).get("epoch") or job.get("epochs") or 0)
        except (TypeError, ValueError):
            epoch = 0
    if not rank:
        return Path(original).name
    lora = str(run.get("lora") or job.get("lora_name") or "")
    if epoch and (not lora or stem == lora):
        return f"{stem}_r{rank}_e{epoch}.safetensors"
    return f"{stem}_r{rank}.safetensors"


def _finalize_artifact(destination: Path, target: Path, job: dict) -> Path:
    name = _artifact_filename(target.name, target, job)
    if name == target.name:
        return target
    renamed = destination / name
    target.replace(renamed)
    return renamed


def _migrate_job_artifacts(job: dict) -> bool:
    """Rename artifacts archived before rank/epoch naming existed."""
    changed = False
    for artifact in job.get("artifacts") or []:
        relative = str(artifact.get("path") or "")
        path = DATA_DIR / relative
        if not relative or not path.is_file():
            continue
        new_name = _artifact_filename(path.name, path, job)
        if new_name == path.name:
            continue
        target = path.with_name(new_name)
        path.replace(target)
        new_relative = target.relative_to(DATA_DIR).as_posix()
        artifact.update({
            "name": target.name,
            "path": new_relative,
            "size": target.stat().st_size,
            "url": "/data/" + quote(new_relative, safe="/"),
        })
        changed = True
    return changed


def _archive_job_outputs(queue_job: dict, destination: Path) -> list[dict]:
    """Archive one completed queue job's safetensors to a local folder."""
    run = queue_job.get("run") or {}
    output_dir = str(run.get("output_dir") or "").rstrip("/")
    lora = str(run.get("lora") or queue_job.get("lora_name") or "")
    outputs = _fizgig_client().outputs()
    rows = list(outputs.get("runs", []))
    candidates = [output for output in rows
                  if lora and str(output.get("name") or "") == lora]
    if not candidates and lora:
        candidates = [output for output in rows
                      if lora in str(output.get("name") or "")]
    if not candidates and output_dir:
        candidates = [output for output in rows
                      if str(output.get("folder") or "").rstrip("/") == output_dir]
    if not candidates:
        raise ValueError("Fizgig 输出里找不到这次正式训练的目录")
    files = [item for output in candidates for item in output.get("files", [])
             if str(item.get("path") or "").lower().endswith(".safetensors")]
    if not files:
        raise ValueError("正式训练没有生成 .safetensors 文件")
    destination.mkdir(parents=True, exist_ok=True)
    client = _fizgig_client()
    archived = []
    for item in files:
        source = str(item.get("path") or "")
        filename = Path(source).name
        if not filename or Path(filename).suffix.lower() != ".safetensors":
            continue
        target = destination / filename
        expected = int(item.get("size") or 0)
        if not target.is_file() or (expected and target.stat().st_size != expected):
            upstream = client.open_download(source)
            part = target.with_suffix(target.suffix + ".part")
            try:
                with part.open("wb") as handle:
                    for chunk in upstream.iter_content(chunk_size=1 << 20):
                        if chunk:
                            handle.write(chunk)
                part.replace(target)
            finally:
                upstream.close()
                part.unlink(missing_ok=True)
        target = _finalize_artifact(destination, target, queue_job)
        relative = target.relative_to(DATA_DIR).as_posix()
        archived.append({
            "name": target.name,
            "path": relative,
            "size": target.stat().st_size,
            "url": "/data/" + quote(relative, safe="/"),
        })
    if not archived:
        raise ValueError("没有成功归档任何 .safetensors 文件")
    return archived


def _workflow_download_outputs(flow: dict) -> list[dict]:
    """Archive a formal run's safetensors before Modal is released."""
    formal_id = (flow.get("queue") or {}).get("formal")
    if not formal_id:
        raise ValueError("工作流没有正式训练队列项")
    summary = training_queue.summary()
    queue_job = next((job for job in summary.get("jobs", [])
                      if job.get("id") == formal_id), None)
    if queue_job is None:
        raise ValueError("正式训练队列项不存在")
    if queue_job.get("status") != "completed":
        raise ValueError("正式训练尚未完成，不能归档产物")
    return _archive_job_outputs(queue_job, DATA_DIR / "train_outputs" / str(flow["id"]))


workflow_manager = WorkflowManager(
    lambda: DATA_DIR / "workflows.json",
    create_job=_workflow_create_job,
    job_status=_workflow_job_status,
    find_job=_workflow_find_job,
    dataset_state=_workflow_dataset_state,
    stage=_workflow_stage,
    rebuild=_workflow_rebuild,
    modal_status=lambda: modal_runtime.status(),
    modal_start=lambda: modal_runtime.start(),
    modal_stop=lambda: modal_runtime.stop(),
    hold_runtime=lambda hold_id, reason: modal_runtime.hold_runtime(hold_id, reason),
    release_runtime=lambda hold_id: modal_runtime.release_runtime(hold_id),
    enqueue_training=_workflow_enqueue,
    approve_training=_workflow_approve_training,
    retry_training=_workflow_retry_training,
    stop_training=_workflow_stop_training,
    queue_summary=_workflow_queue_summary,
    download_outputs=_workflow_download_outputs,
)

WORKFLOW_AGENTS_ENABLED = os.environ.get("LDS_WORKFLOW_AGENTS", "").lower() in {
    "1", "true", "yes", "on",
}
node_workflow_manager = NodeWorkflowManager(
    lambda: DATA_DIR / "workflows_agents.json",
    root=ROOT,
    data_dir=lambda: DATA_DIR,
    studio_url=os.environ.get("LDS_STUDIO_URL", "http://127.0.0.1:8000"),
    model_provider=lambda: agent_manager._read_model_selection(),
    max_concurrency=int(os.environ.get("LDS_WORKFLOW_CONCURRENCY", "2") or 2),
    autostart=WORKFLOW_AGENTS_ENABLED,
)


def _workflow_error(exc: Exception):
    if isinstance(exc, KeyError):
        return JSONResponse({"error": "工作流不存在"}, status_code=404)
    if isinstance(exc, (ValueError, NodeWorkflowError)):
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"error": str(exc)}, status_code=500)


@app.get("/api/workflows")
def list_workflows():
    rows = workflow_manager.list()
    if WORKFLOW_AGENTS_ENABLED:
        rows = rows + node_workflow_manager.list()
    return sorted(rows, key=lambda item: item.get("created", 0), reverse=True)


class WorkflowPlanBody(BaseModel):
    goal: str = Field(min_length=1, max_length=4000)
    name: str = Field(default="", max_length=64)
    template: str = "custom"
    mode: str = "existing"
    nodes: list[dict] = Field(default_factory=list)
    config: dict = Field(default_factory=dict)
    origin_session_id: str = Field(default="", max_length=128)


@app.post("/api/workflows/plan")
def create_workflow_plan(body: WorkflowPlanBody):
    if not WORKFLOW_AGENTS_ENABLED:
        return JSONResponse(
            {"error": "节点工作流实验未启用；请设置 LDS_WORKFLOW_AGENTS=1"},
            status_code=409,
        )
    try:
        return node_workflow_manager.create_plan(body.model_dump())
    except Exception as exc:  # noqa: BLE001
        return _workflow_error(exc)


@app.post("/api/workflows")
def create_workflow(body: WorkflowBody):
    try:
        return workflow_manager.create(body.model_dump())
    except Exception as exc:  # noqa: BLE001
        return _workflow_error(exc)


@app.get("/api/workflows/{workflow_id}")
def get_workflow(workflow_id: str):
    if workflow_id.startswith("wfg_"):
        try:
            return node_workflow_manager.get(workflow_id)
        except KeyError:
            pass
    try:
        return workflow_manager.get(workflow_id)
    except Exception as exc:  # noqa: BLE001
        return _workflow_error(exc)


@app.post("/api/workflows/{workflow_id}/resume")
def resume_workflow(workflow_id: str, body: WorkflowResumeBody = WorkflowResumeBody()):
    if workflow_id.startswith("wfg_"):
        try:
            return node_workflow_manager.resume(
                workflow_id, confirm_spend=body.confirm_spend)
        except Exception as exc:  # noqa: BLE001
            return _workflow_error(exc)
    try:
        return workflow_manager.resume(workflow_id, confirm_spend=body.confirm_spend)
    except Exception as exc:  # noqa: BLE001
        return _workflow_error(exc)


@app.post("/api/workflows/{workflow_id}/approve-test")
def approve_workflow_test(workflow_id: str, body: WorkflowApproveBody = WorkflowApproveBody()):
    if workflow_id.startswith("wfg_"):
        try:
            flow = node_workflow_manager.get(workflow_id)
            node = next((item for item in flow.get("nodes", [])
                         if item.get("status") == "waiting"
                         and item.get("gate") == "test_approval"), None)
            if node is None:
                raise NodeWorkflowError("工作流当前没有测试确认门禁")
            return node_workflow_manager.release_gate(
                workflow_id, node["id"], decision="approve")
        except Exception as exc:  # noqa: BLE001
            return _workflow_error(exc)
    try:
        return workflow_manager.approve_test(
            workflow_id, epochs=body.epochs, megapixels=body.megapixels.strip(),
            on_conflict=body.on_conflict)
    except Exception as exc:  # noqa: BLE001
        return _workflow_error(exc)


@app.post("/api/workflows/{workflow_id}/cancel")
def cancel_workflow(workflow_id: str):
    if workflow_id.startswith("wfg_"):
        try:
            return node_workflow_manager.cancel(workflow_id)
        except Exception as exc:  # noqa: BLE001
            return _workflow_error(exc)
    try:
        return workflow_manager.cancel(workflow_id)
    except Exception as exc:  # noqa: BLE001
        return _workflow_error(exc)


@app.post("/api/workflows/{workflow_id}/retry")
def retry_workflow(workflow_id: str):
    if workflow_id.startswith("wfg_"):
        try:
            return node_workflow_manager.retry_failed(workflow_id)
        except Exception as exc:  # noqa: BLE001
            return _workflow_error(exc)
    try:
        return workflow_manager.retry(workflow_id)
    except Exception as exc:  # noqa: BLE001
        return _workflow_error(exc)


class WorkflowGateBody(BaseModel):
    decision: str = "approve"


@app.post("/api/workflows/{workflow_id}/nodes/{node_id}/gate")
def release_workflow_gate(workflow_id: str, node_id: str,
                          body: WorkflowGateBody = WorkflowGateBody()):
    try:
        return node_workflow_manager.release_gate(
            workflow_id, node_id, decision=body.decision)
    except Exception as exc:  # noqa: BLE001
        return _workflow_error(exc)


@app.post("/api/workflows/{workflow_id}/nodes/{node_id}/retry")
def retry_workflow_node(workflow_id: str, node_id: str):
    try:
        return node_workflow_manager.retry_node(workflow_id, node_id)
    except Exception as exc:  # noqa: BLE001
        return _workflow_error(exc)


@app.on_event("startup")
def _load_interrupted_jobs():
    manager.load_orphans()  # revive jobs interrupted by a restart (parked at review)
    training_queue.ensure_worker()  # resume the global queue after a restart
    try:
        for job in training_queue.summary().get("jobs", []):
            if _migrate_job_artifacts(job):
                training_queue.apply_recovery(job["id"], artifacts=job.get("artifacts") or [])
    except Exception:  # noqa: BLE001 - old artifacts must never block startup
        pass
    _cleanup_finished_local_caches()
    _cleanup_orphan_train_outputs()
    _recover_hf_backup_paths()
    workflow_manager.restore_holds()
    workflow_manager.ensure_worker()
    if WORKFLOW_AGENTS_ENABLED:
        node_workflow_manager.ensure_worker()
    modal_runtime.ensure_monitor()  # release Modal once training work has drained


@app.on_event("shutdown")
def _stop_agent_turns():
    agent_manager.close_all()
    training_queue.stop_worker()
    workflow_manager.stop_worker()
    node_workflow_manager.close_all()
    node_workflow_manager.stop_worker()
    modal_runtime.stop_monitor()
    caption_service.stop()


app.mount("/data", StaticFiles(directory=DATA_DIR), name="data")
FRONTEND_DIST = ROOT / "frontend" / "dist"
if (FRONTEND_DIST / "index.html").is_file():
    app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="web")
else:
    @app.get("/", include_in_schema=False)
    def frontend_build_missing():
        return JSONResponse(
            {"error": "前端尚未构建。先在项目根目录运行 ./start.sh setup，"
                      "再用 ./start.sh 启动。"},
            status_code=503,
        )
