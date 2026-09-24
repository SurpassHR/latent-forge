"""lora-dataset-studio web backend.

Run:  .venv/bin/python -m uvicorn server:app --port 8000
Then open http://127.0.0.1:8000
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid

from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ldp import fetch
from ldp.build import build_dataset
from ldp.caption import caption_dir
from ldp.serve import LlamaServer, find_models

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
MODELS_DIR = Path(__file__).resolve().parent / "models"
if not MODELS_DIR.is_dir():
    # fall back to a sibling pipeline checkout that already has models
    sibling = ROOT.parent / "lora-dataset-pipeline" / "models"
    if sibling.is_dir():
        MODELS_DIR = sibling

DEFAULT_SERVER_URL = "http://127.0.0.1:8765/v1"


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
    with_tags: bool = True
    safe: str = "strict"


class Job:
    def __init__(self, job_id: str, cfg: JobConfig):
        self.id = job_id
        self.cfg = cfg
        self.status = "queued"  # queued|running|review|captioning|building|done|error|canceled
        self.error = ""
        self.created = time.time()
        self.events: list[dict] = []  # progress events + log lines, in order
        self._lock = threading.Lock()
        self.review_event = threading.Event()
        self.review_decisions: dict | None = None
        self.canceled = False

    def emit(self, event: dict):
        event = {"ts": time.time(), **event}
        with self._lock:
            self.events.append(event)

    def snapshot(self, since: int = 0) -> dict:
        with self._lock:
            return {
                "id": self.id,
                "status": self.status,
                "error": self.error,
                "cfg": self.cfg.model_dump(),
                "events": self.events[since:],
                "next": len(self.events),
            }


class JobManager:
    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self.server: LlamaServer | None = None
        self.server_refcount = 0
        self._lock = threading.Lock()

    def create(self, cfg: JobConfig) -> Job:
        job = Job(uuid.uuid4().hex[:12], cfg)
        self.jobs[job.id] = job
        t = threading.Thread(target=self._run, args=(job,), daemon=True)
        t.start()
        return job

    # ---- llama-server lifecycle (shared across jobs and gallery recaption) ----
    def ensure_server(self, emit=None) -> str:
        with self._lock:
            import requests
            try:
                if requests.get(f"{DEFAULT_SERVER_URL}/models", timeout=2).status_code == 200:
                    if emit:
                        emit({"type": "server", "message": "复用已运行的本地打标服务"})
                    return DEFAULT_SERVER_URL
            except Exception:
                pass
            if self.server is None or self.server.proc.poll() is not None:
                model, mmproj = find_models(MODELS_DIR)
                if emit:
                    emit({"type": "server", "message": f"启动本地打标服务: {model.name}"})
                self.server = LlamaServer(model, mmproj)
                self.server.wait_ready()
            self.server_refcount += 1
            if emit:
                emit({"type": "server", "message": "打标服务就绪"})
            return self.server.url

    def release_server(self):
        with self._lock:
            if self.server_refcount > 0:
                self.server_refcount -= 1
            if self.server_refcount == 0 and self.server is not None:
                self.server.stop()
                self.server = None

    # ---- the pipeline ----
    def _run(self, job: Job):
        cfg = job.cfg
        raw_dir = DATA_DIR / "raw" / cfg.name
        out_dir = DATA_DIR / "dataset" / cfg.name

        def raw_count() -> int:
            return fetch.count_images(raw_dir)

        def progress(ev: dict):
            with job._lock:
                ev_type = ev.get("type", "")
                if ev_type == "caption_start":
                    stage, frac = "caption", 0.0
                elif ev_type == "caption_image":
                    stage, frac = "caption", min(1.0, ev["done"] / max(1, ev["total"]))
                elif ev_type == "caption_done":
                    stage, frac = "caption", 1.0
                elif ev_type == "build_start":
                    stage, frac = "build", 0.5
                elif ev_type == "build_done":
                    stage, frac = "build", 1.0
                else:  # all fetch events: progress = files on disk / target
                    stage, frac = "fetch", min(1.0, raw_count() / max(1, cfg.limit))
                ev["stage"] = stage
                ev["progress"] = round(
                    0.3 * frac if stage == "fetch"
                    else 0.3 + 0.6 * frac if stage == "caption"
                    else 0.9 + 0.1 * frac, 3)
            job.emit(ev)

        job.status = "running"
        job.emit({"type": "log", "message": "任务开始: " + " + ".join(
            f"{s.name}({s.tags})" for s in cfg.sources) + f" / 目标 {cfg.limit} 张"})
        try:
            tags_map = {
                s.name: [t for t in s.tags.replace(",", " ").split() if t]
                for s in cfg.sources
            }
            fetch.fetch_multi([s.name for s in cfg.sources], tags_map[cfg.sources[0].name],
                              cfg.limit, raw_dir, ratings=cfg.ratings, min_size=cfg.min_size,
                              tags_map=tags_map, progress=progress)

            n_images = raw_count()
            if n_images == 0:
                raise RuntimeError("没有抓到任何符合条件的图片，请调整标签或放宽过滤条件")

            # ---- human review gate ----
            job.status = "review"
            job.emit({"type": "review_needed", "count": n_images,
                      "message": f"抓取完成，{n_images} 张图片待人工审核"})

            job.review_event.wait()
            if job.canceled:
                job.status = "canceled"
                job.emit({"type": "canceled", "message": "任务已在审核阶段取消"})
                return

            rejected = (job.review_decisions or {}).get("rejected", [])
            approved = n_images - len(rejected)
            if approved <= 0:
                raise RuntimeError("所有图片都被拒绝，没有可打标的内容")
            reject_dir = raw_dir / "_rejected"
            reject_dir.mkdir(exist_ok=True)
            for fname in rejected:
                src = raw_dir / fname
                if src.exists():
                    src.rename(reject_dir / fname)
            job.status = "running"
            job.emit({"type": "review_done", "approved": approved, "rejected": len(rejected),
                      "message": f"审核完成：通过 {approved} 张，排除 {len(rejected)} 张"})

            url = self.ensure_server(job.emit)
            try:
                caption_dir(raw_dir, url, mode=cfg.mode, progress=progress)
            finally:
                self.release_server()

            build_dataset(raw_dir, out_dir, trigger=cfg.trigger,
                          with_tags=cfg.with_tags, progress=progress)
            job.emit({"type": "done", "dataset": cfg.name,
                      "message": f"数据集就绪: data/dataset/{cfg.name}（{approved} 张）"})
            job.status = "done"
        except Exception as exc:  # noqa: BLE001 - job failures surface in the UI
            job.status = "error"
            job.error = str(exc)
            job.emit({"type": "error", "message": str(exc)})


manager = JobManager()
app = FastAPI(title="LoRA Dataset Studio")


@app.get("/api/server")
def server_status():
    import requests
    try:
        r = requests.get(f"{DEFAULT_SERVER_URL}/models", timeout=2)
        return {"running": r.status_code == 200}
    except Exception:
        return {"running": False}


@app.post("/api/jobs")
def create_job(cfg: JobConfig):
    valid = {"danbooru", "gelbooru", "rule34xxx", "rule34world", "bing"}
    bad = [s.name for s in cfg.sources if s.name not in valid]
    if bad:
        return JSONResponse({"error": f"未知数据源: {', '.join(bad)}"}, status_code=400)
    job = manager.create(cfg)
    return {"id": job.id}


@app.get("/api/jobs")
def list_jobs():
    return [
        {"id": j.id, "status": j.status, "name": j.cfg.name,
         "sources": [f"{s.name}({s.tags})" for s in j.cfg.sources],
         "created": j.created, "error": j.error}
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


@app.get("/api/jobs/{job_id}/review")
def review_images(job_id: str):
    """Images awaiting human review, with metadata for judging."""
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    raw_dir = DATA_DIR / "raw" / job.cfg.name
    meta: dict[str, dict] = {}
    meta_path = raw_dir / "meta.jsonl"
    if meta_path.exists():
        for line in meta_path.read_text().splitlines():
            try:
                row = json.loads(line)
                meta[row["file"]] = row
            except ValueError:
                continue
    items = []
    for img in sorted(p for p in raw_dir.iterdir()
                      if p.is_file() and p.suffix.lower() in fetch.IMAGE_EXTS):
        row = meta.get(img.name, {})
        items.append({
            "file": img.name,
            "url": f"/data/raw/{job.cfg.name}/{img.name}",
            "source": row.get("source", ""),
            "width": row.get("width", 0),
            "height": row.get("height", 0),
            "rating": row.get("rating", ""),
            "tags": row.get("tags", [])[:10],
        })
    return {"job_id": job.id, "status": job.status, "items": items}


@app.post("/api/jobs/{job_id}/review")
def submit_review(job_id: str, body: ReviewBody):
    """Approve/reject decision from the human review; unblocks the job."""
    job = manager.jobs.get(job_id)
    if not job:
        return JSONResponse({"error": "job not found"}, status_code=404)
    if job.status != "review":
        return JSONResponse({"error": f"任务当前状态为 {job.status}，不在审核阶段"}, status_code=400)
    job.review_decisions = {"rejected": body.rejected}
    job.review_event.set()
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


# ---------------- dataset gallery CRUD ----------------

import shutil
import re

from fastapi import UploadFile, File

from ldp.caption import CaptionClient
from ldp import __version__

_NAME_RE = re.compile(r"^[\w\u4e00-\u9fff\-]+$")
_FILE_RE = re.compile(r"^[\w\-]+\.(jpg|jpeg|png|webp)$", re.I)
_DATASET_EXTS = {".jpg", ".jpeg", ".png", ".webp"}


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
                      if p.is_file() and p.suffix.lower() in _DATASET_EXTS):
        txt = img.with_suffix(".txt")
        caption = txt.read_text().strip() if txt.exists() else ""
        items.append({"file": img.name, "src": None, "tags": [],
                      "caption": caption, "captioned": bool(caption)})
    return items


def _save_items(d: Path, items: list[dict]):
    (d / "items.json").write_text(json.dumps(items, ensure_ascii=False, indent=1))


def _compose_txt(item: dict, trigger: str) -> str:
    parts = ([trigger] if trigger else []) + list(item.get("tags") or [])
    if item.get("caption"):
        parts.append(item["caption"])
    return ", ".join(parts)


def _store_item(d: Path, item: dict, items: list[dict], trigger: str):
    (d / item["file"]).with_suffix(".txt").write_text(_compose_txt(item, trigger) + "\n")
    _save_items(d, items)


def _recapture_file(d: Path, item: dict, items: list[dict], mode: str = "long") -> dict:
    """Caption one dataset image with the local model; updates txt + manifest."""
    base_url = manager.ensure_server()
    try:
        client = CaptionClient(base_url, mode=mode)
        client.check_server()
        text = client.caption_image(d / item["file"])
    finally:
        manager.release_server()
    item["caption"] = text
    item["captioned"] = True
    info = {}
    info_path = d / "dataset_info.json"
    if info_path.exists():
        info = json.loads(info_path.read_text())
    _store_item(d, item, items, info.get("trigger", ""))
    return item


@app.get("/api/version")
def version():
    return {"version": __version__}


@app.get("/api/datasets")
def list_datasets():
    root = DATA_DIR / "dataset"
    if not root.is_dir():
        return []
    out = []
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
        out.append({
            "name": d.name,
            "images": len(items),
            "captioned": sum(1 for i in items if i.get("captioned")),
            "trigger": info.get("trigger", ""),
            "cover": f"/data/dataset/{d.name}/{cover}" if cover else "",
            "mtime": d.stat().st_mtime,
        })
    return out


@app.get("/api/datasets/{name}")
def dataset_detail(name: str):
    d = _dataset_dir(name)
    if not d:
        return JSONResponse({"error": "not found"}, status_code=404)
    info = {}
    info_path = d / "dataset_info.json"
    if info_path.exists():
        info = json.loads(info_path.read_text())
    items = _load_items(d)
    for item in items:
        item["url"] = f"/data/dataset/{name}/{item['file']}"
    return {
        "name": name,
        "trigger": info.get("trigger", ""),
        "items": items,
    }


class CaptionBody(BaseModel):
    caption: str = ""


@app.patch("/api/datasets/{name}/items/{file}")
def update_caption(name: str, file: str, body: CaptionBody):
    d = _dataset_dir(name)
    if not d or not _FILE_RE.match(file or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    if not (d / file).is_file():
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
    d = _dataset_dir(name)
    if not d or not _FILE_RE.match(file or ""):
        return JSONResponse({"error": "not found"}, status_code=404)
    img = d / file
    if not img.is_file():
        return JSONResponse({"error": "not found"}, status_code=404)
    img.unlink()
    txt = img.with_suffix(".txt")
    if txt.exists():
        txt.unlink()
    items = _load_items(d)
    _save_items(d, [i for i in items if i["file"] != file])
    return {"ok": True}


@app.post("/api/datasets/{name}/items/{file}/recaption")
def recaption_item(name: str, file: str, mode: str = "long"):
    d = _dataset_dir(name)
    if not d or not _FILE_RE.match(file or "") or not (d / file).is_file():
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


@app.post("/api/datasets/{name}/items")
async def upload_items(name: str, files: list[UploadFile] = File(...),
                       auto_caption: bool = False, mode: str = "long"):
    d = _dataset_dir(name)
    if not d:
        return JSONResponse({"error": "dataset not found"}, status_code=404)
    items = _load_items(d)
    info = json.loads((d / "dataset_info.json").read_text()) \
        if (d / "dataset_info.json").exists() else {}
    trigger = info.get("trigger", "")

    existing = {i["file"] for i in items}
    idx = 0
    while f"{idx:04d}.jpg" in existing or any(
            i["file"].startswith(f"{idx:04d}.") for i in items):
        idx += 1

    import io as _io
    from PIL import Image as _Image
    created, failed = [], []
    for upload in files:
        data = await upload.read()
        try:
            img = _Image.open(_io.BytesIO(data))
            img.verify()
            img = _Image.open(_io.BytesIO(data))
            img.load()
            ext = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}[img.format]
        except Exception:
            failed.append({"file": upload.filename, "reason": "不是有效图片"})
            continue
        if img.width < 256 or img.height < 256:
            failed.append({"file": upload.filename, "reason": "分辨率低于 256px"})
            continue
        fname = f"{idx:04d}{ext}"
        idx += 1
        (d / fname).write_bytes(data)
        item = {"file": fname, "src": None, "tags": [], "caption": "", "captioned": False}
        items.append(item)
        if auto_caption:
            try:
                item = _recapture_file(d, item, items, mode=mode)
            except Exception as exc:  # noqa: BLE001 - report per-file, keep others
                failed.append({"file": upload.filename, "reason": f"自动打标失败: {exc}"})
        _store_item(d, item, items, trigger)
        created.append(item)
    return {"created": created, "failed": failed}


@app.delete("/api/datasets/{name}")
def delete_dataset(name: str):
    d = _dataset_dir(name)
    if not d:
        return JSONResponse({"error": "not found"}, status_code=404)
    shutil.rmtree(d)
    return {"ok": True}


class RebuildBody(BaseModel):
    trigger: str = ""
    with_tags: bool = True


@app.post("/api/datasets/{name}/rebuild")
def rebuild_dataset(name: str, body: RebuildBody):
    d = _dataset_dir(name)
    if not d:
        return JSONResponse({"error": "not found"}, status_code=404)
    info = json.loads((d / "dataset_info.json").read_text()) \
        if (d / "dataset_info.json").exists() else {}
    raw_dir = Path(info.get("from") or "")
    if not raw_dir.is_dir():
        return JSONResponse({"error": "原始采集目录不存在，无法重建"}, status_code=400)
    build_dataset(raw_dir, d, trigger=body.trigger or info.get("trigger", ""),
                  with_tags=body.with_tags)
    return {"ok": True, "info": json.loads((d / "dataset_info.json").read_text())}


app.mount("/data", StaticFiles(directory=DATA_DIR), name="data")
app.mount("/", StaticFiles(directory=ROOT / "web", html=True), name="web")
