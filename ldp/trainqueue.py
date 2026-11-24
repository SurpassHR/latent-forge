"""Global training queue for Modal Fizgig.

Training is no longer owned by one project page: jobs from every dataset share
one FIFO queue, one GPU run at a time.  A job can be a low-resolution test run
(``strategy="test"``) or a full-resolution formal run.  A test that finishes
parks at ``waiting_approval`` with its generated samples; approving it creates
the formal job.  The queue is persisted under ``data/train_queue.json`` so a
Studio restart does not lose the plan.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import threading
import time
import uuid

from pathlib import Path
from typing import Any, Callable

from .fizgig import FizgigError, build_train_values
from .sample_prompts import normalise_prompts


ACTIVE = {"uploading", "starting", "running"}
TERMINAL = {"completed", "approved", "failed", "stopped", "canceled"}


def _now() -> float:
    return round(time.time(), 3)


def _safe_lora(value: str) -> str:
    import re
    return re.sub(r'[\\/:*?"<>|]+', "_", str(value or "").strip()).strip(". ")[:80]


class TrainingQueue:
    """Persisted FIFO training plans with a test -> approval -> formal gate."""

    def __init__(
        self,
        state_path: Callable[[], Path],
        *,
        client_factory: Callable[[], Any],
        dataset_check: Callable[[str], bool],
        upload_dataset: Callable[[str], dict],
        ready_check: Callable[[], tuple[bool, str]] | None = None,
        samples_dir: Callable[[], Path] | None = None,
        sample_fallback: Callable[[str, Path], bool] | None = None,
        interval: float = 4.0,
        autostart: bool = True,
    ):
        self._state_path = state_path
        self._client_factory = client_factory
        self._dataset_check = dataset_check
        self._upload_dataset = upload_dataset
        self._ready_check = ready_check
        self._samples_dir = samples_dir
        self._sample_fallback = sample_fallback
        self._interval = interval
        self._autostart = autostart
        self._lock = threading.RLock()
        self._jobs: list[dict] = []
        self._loaded_path = ""
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # -- state -----------------------------------------------------------
    def _path(self) -> Path:
        return Path(self._state_path())

    def _ensure_loaded(self) -> None:
        path = self._path()
        if str(path) == self._loaded_path:
            return
        self._loaded_path = str(path)
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            data = {}
        jobs = data.get("jobs") if isinstance(data, dict) else None
        self._jobs = jobs if isinstance(jobs, list) else []
        # A Studio restart cannot keep the in-memory subprocess.  Leave the
        # record visible and retryable rather than silently pretending it runs.
        changed = False
        for job in self._jobs:
            if job.get("status") in ACTIVE:
                job["status"] = "interrupted"
                job["error"] = "Studio 重启时这个训练还没有结束；可在队列里重试"
                changed = True
        if changed:
            self._save_locked()

    def _save_locked(self) -> None:
        path = self._path()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"jobs": self._jobs}, ensure_ascii=False, indent=1)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(payload + "\n")
        temp.replace(path)

    def _find(self, job_id: str) -> dict | None:
        return next((job for job in self._jobs if job.get("id") == job_id), None)

    def list(self) -> list[dict]:
        with self._lock:
            self._ensure_loaded()
            self.ensure_worker()
            return copy.deepcopy(sorted(self._jobs, key=lambda job: job.get("created", 0)))

    def summary(self) -> dict:
        jobs = self.list()
        counts: dict[str, int] = {}
        for job in jobs:
            counts[job.get("status", "queued")] = counts.get(job.get("status", "queued"), 0) + 1
        active = next((job for job in jobs if job.get("status") in ACTIVE), None)
        return {"jobs": jobs, "counts": counts, "active": active}

    # -- worker ----------------------------------------------------------
    def ensure_worker(self) -> None:
        if not self._autostart:
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="lds-train-queue", daemon=True)
        self._thread.start()

    def stop_worker(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                pass
            self._stop.wait(self._interval)

    def tick(self) -> None:
        """Advance at most one job (poll the active run, or start the next)."""
        with self._lock:
            self._ensure_loaded()
            active = next((job for job in self._jobs if job.get("status") in ACTIVE), None)
            if active is not None:
                self._poll_locked(active)
                return
            queued = next((job for job in self._jobs if job.get("status") == "queued"), None)
            if queued is None:
                return
            if self._ready_check is not None:
                try:
                    ready, detail = self._ready_check()
                except Exception as exc:  # noqa: BLE001 - keep the queue parked
                    ready, detail = False, str(exc)
                if not ready:
                    detail = detail or "Modal/Fizgig 尚未就绪，训练会继续排队"
                    if queued.get("error") != detail or not queued.get("waiting_for_runtime"):
                        queued["error"] = detail
                        queued["waiting_for_runtime"] = True
                        self._save_locked()
                    return
            self._start_locked(queued)

    def _client(self):
        return self._client_factory()

    def _poll_locked(self, job: dict) -> None:
        try:
            run = self._client().run()
        except FizgigError as exc:
            # A transient connection failure must not throw the job away.  The
            # queue keeps polling; the detail is visible on the card.
            job["error"] = str(exc)
            self._save_locked()
            return
        job["run"] = run
        job["progress"] = run.get("progress")
        state = str(run.get("state") or "idle")
        if state in {"starting", "running"}:
            job["status"] = "running"
            job["error"] = ""
            job["started"] = job.get("started") or _now()
        elif state == "completed":
            job["status"] = "waiting_approval" if job.get("strategy") == "test" else "completed"
            job["ended"] = _now()
            job["error"] = ""
            job["samples"] = self._samples_locked(job)
        elif state == "paused":
            job["status"] = "paused"
        elif state == "failed":
            job["status"] = "failed"
            job["ended"] = _now()
            job["error"] = str(run.get("error") or "Fizgig 训练失败")
        elif state == "stopped":
            job["status"] = "stopped"
            job["ended"] = _now()
        elif state == "idle" and job.get("status") in ACTIVE:
            job["status"] = "failed"
            job["ended"] = _now()
            job["error"] = "Fizgig 上已经找不到这个 run（可能被外部停止或重启）"
        self._save_locked()

    def _samples_locked(self, job: dict) -> list[dict]:
        run = job.get("run") or {}
        output_dir = str(run.get("output_dir") or "")
        lora = str(run.get("lora") or job.get("lora_name") or "")
        if not output_dir:
            return []
        try:
            payload = self._client().samples(str(Path(output_dir) / "sample"), lora)
        except FizgigError:
            items = copy.deepcopy(job.get("samples") or [])
        else:
            items = []
            for item in payload.get("items") or []:
                path = str(item.get("path") or "")
                if not path:
                    continue
                items.append({
                    "name": item.get("name") or Path(path).name,
                    "path": path,
                    "epoch": item.get("epoch"),
                    "time": item.get("time"),
                    "prompt": item.get("prompt") or "",
                })
        return self._cache_samples_locked(job, items[:32])

    def _samples_root(self) -> Path:
        if self._samples_dir is not None:
            return Path(self._samples_dir())
        return self._path().parent / "train_samples"

    @staticmethod
    def _sample_name(value: str) -> str:
        name = Path(str(value or "sample.png")).name
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
        if not name:
            name = "sample.png"
        if not Path(name).suffix:
            name += ".png"
        return name[:140]

    @staticmethod
    def _safe_component(value: str) -> str:
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "")).strip("._")
        return name[:80] or "job"

    def _cache_samples_locked(self, job: dict, items: list[dict]) -> list[dict]:
        """Persist previews before Modal releases the GPU container.

        Fizgig serves previews through ``/api/media`` from the live container;
        after a test finishes the container may be stopped, making those URLs
        useless.  Copy each preview into ``data/train_samples/<job>/`` and
        serve that local copy first.  If the live endpoint is already gone,
        the Modal volume fallback can still recover the file.
        """
        job_id = str(job.get("id") or "").strip()
        if not job_id or not items:
            return items
        root = self._samples_root() / self._safe_component(job_id)
        root.mkdir(parents=True, exist_ok=True)
        failures: list[str] = []
        for index, item in enumerate(items):
            path = str(item.get("path") or "")
            if not path:
                continue
            name = f"{index:02d}_{self._sample_name(str(item.get('name') or path))}"
            target = root / name
            if target.is_file() and target.stat().st_size > 0:
                item["local"] = name
                continue
            saved = False
            try:
                response = self._client().media(path)
                try:
                    with target.open("wb") as handle:
                        for chunk in response.iter_content(chunk_size=1 << 20):
                            if chunk:
                                handle.write(chunk)
                finally:
                    response.close()
                saved = target.is_file() and target.stat().st_size > 0
            except Exception:  # noqa: BLE001 - fallback below
                saved = False
            if not saved:
                target.unlink(missing_ok=True)
                if self._sample_fallback is not None:
                    try:
                        saved = bool(self._sample_fallback(path, target))
                    except Exception:  # noqa: BLE001 - leave the remote item
                        saved = False
            if saved and target.is_file() and target.stat().st_size > 0:
                item["local"] = name
            else:
                target.unlink(missing_ok=True)
                failures.append(name)
        job["samples_error"] = (
            f"{len(failures)} 张样例未能保存到本地；容器停止后可能无法查看"
            if failures else ""
        )
        return items

    def sample_file(self, job_id: str, path: str) -> Path | None:
        with self._lock:
            self._ensure_loaded()
            job = self._find(job_id)
            if job is None:
                raise KeyError(job_id)
            item = next((entry for entry in (job.get("samples") or [])
                         if entry.get("path") == path), None)
            if item is None:
                raise ValueError("sample not found")
            local = str(item.get("local") or "")
            if not local:
                return None
            root = (self._samples_root() / self._safe_component(job_id)).resolve()
            candidate = (root / self._sample_name(local)).resolve()
            if root not in candidate.parents or not candidate.is_file():
                return None
            return candidate

    def _start_locked(self, job: dict) -> None:
        job["status"] = "starting"
        job["error"] = ""
        job["waiting_for_runtime"] = False
        job["warnings"] = []
        job["problems"] = []
        job["started"] = _now()
        self._save_locked()
        try:
            client = self._client()
            current = client.run()
            if str(current.get("state") or "idle") in {"starting", "running", "paused"}:
                job["status"] = "queued"
                job["error"] = "Fizgig 当前有外部 run 占用 GPU，队列会自动等待"
                self._save_locked()
                return
            remote = next((item for item in client.datasets().get("datasets", [])
                           if item.get("name") == job["name"]), None)
            if remote is None:
                uploaded = self._upload_dataset(job["name"])
                remote = uploaded.get("dataset")
            if not remote or not remote.get("path"):
                raise FizgigError("Fizgig 上找不到这个训练文件夹")
            schema = client.schema()
            family, values = build_train_values(
                schema, job["family"], lora_name=job["lora_name"],
                epochs=int(job.get("epochs") or 1),
                megapixels=str(job.get("megapixels") or ""),
                preset=str(job.get("preset") or ""),
                sample_prompt=(job.get("sample_prompts")
                               or job.get("sample_prompt") or ""),
                overrides=job.get("overrides") or {},
            )
            plan = client.plan(job["family"], values, str(remote["path"]))
            job["values"] = values
            job["plan"] = plan
            problems = plan.get("problems") or []
            warnings = plan.get("warnings") or []
            if problems:
                job["status"] = "blocked"
                job["problems"] = problems
                self._save_locked()
                return
            if warnings and not job.get("force"):
                job["status"] = "blocked"
                job["warnings"] = warnings
                self._save_locked()
                return
            result = client.start(job["family"], values, str(remote["path"]),
                                  anyway=bool(job.get("force")))
            if result.get("error") or result.get("problems"):
                job["status"] = "blocked"
                job["problems"] = result.get("problems") or [result.get("error")]
                job["warnings"] = result.get("warnings") or []
                self._save_locked()
                return
            if result.get("warnings") and not job.get("force"):
                job["status"] = "blocked"
                job["warnings"] = result.get("warnings") or []
                self._save_locked()
                return
            job["status"] = "running"
            job["started"] = _now()
            job["error"] = ""
        except Exception as exc:  # noqa: BLE001 - surfaced on the queue card
            job["status"] = "failed"
            job["error"] = str(exc)
            job["ended"] = _now()
        self._save_locked()

    # -- public mutations -------------------------------------------------
    def enqueue(self, body: dict) -> dict:
        name = str(body.get("name") or "").strip()
        if not name or not self._dataset_check(name):
            raise ValueError("数据集还没有组装完成")
        strategy = str(body.get("strategy") or "test")
        if strategy not in {"test", "formal"}:
            raise ValueError("strategy 只能是 test 或 formal")
        target = _safe_lora(str(body.get("lora_name") or name))
        test = strategy == "test"
        formal_epochs = int(body.get("formal_epochs") or body.get("epochs") or 12)
        formal_megapixels = str(body.get("formal_megapixels") or body.get("megapixels") or "1.0")
        epochs = int(body.get("test_epochs") or (2 if test else body.get("epochs") or 12))
        megapixels = str(body.get("test_megapixels") or ("0.25" if test else body.get("megapixels") or "1.0"))
        raw_prompts = body.get("sample_prompts")
        if raw_prompts is None:
            raw_prompts = body.get("sample_prompt")
        prompts = normalise_prompts(raw_prompts)
        job = {
            "id": f"tq_{uuid.uuid4().hex[:10]}",
            "name": name,
            "strategy": strategy,
            "status": "queued",
            "family": str(body.get("family") or "krea2"),
            "target_lora": target,
            "lora_name": f"{target}_test" if test else target,
            "epochs": epochs,
            "megapixels": megapixels,
            "formal_epochs": formal_epochs,
            "formal_megapixels": formal_megapixels,
            "preset": str(body.get("preset") or ""),
            "sample_prompt": "\n".join(prompts),
            "sample_prompts": prompts,
            "force": bool(body.get("force")),
            "overrides": body.get("overrides") if isinstance(body.get("overrides"), dict) else {},
            "created": _now(),
            "started": None,
            "ended": None,
            "error": "",
            "waiting_for_runtime": False,
            "warnings": [],
            "problems": [],
            "progress": None,
            "run": {},
            "samples": [],
            "parent_test": None,
        }
        with self._lock:
            self._ensure_loaded()
            self._jobs.append(job)
            self._save_locked()
            self.ensure_worker()
            return copy.deepcopy(job)

    def approve(self, job_id: str, *, epochs: int | None = None,
                megapixels: str = "") -> dict:
        with self._lock:
            self._ensure_loaded()
            test = self._find(job_id)
            if test is None:
                raise KeyError(job_id)
            if test.get("strategy") != "test" or test.get("status") != "waiting_approval":
                raise ValueError("这个测试还不能通过（需要先完成测试训练）")
            if any(job.get("parent_test") == job_id for job in self._jobs):
                raise ValueError("这个测试已经安排过正式训练")
            formal = {
                **{key: test.get(key) for key in (
                    "name", "family", "target_lora", "preset", "sample_prompt",
                    "sample_prompts",
                    "force", "overrides")},
                "id": f"tq_{uuid.uuid4().hex[:10]}",
                "strategy": "formal",
                "status": "queued",
                "lora_name": test.get("target_lora") or test.get("name"),
                "epochs": int(epochs or test.get("formal_epochs") or 12),
                "megapixels": str(megapixels or test.get("formal_megapixels") or "1.0"),
                "formal_epochs": int(test.get("formal_epochs") or 12),
                "formal_megapixels": str(test.get("formal_megapixels") or "1.0"),
                "created": _now(),
                "started": None,
                "ended": None,
                "error": "",
                "warnings": [],
                "problems": [],
                "progress": None,
                "run": {},
                "samples": [],
                "parent_test": job_id,
            }
            self._jobs.append(formal)
            test["status"] = "approved"
            test["approved_job"] = formal["id"]
            test["ended"] = test.get("ended") or _now()
            self._save_locked()
            self.ensure_worker()
            return copy.deepcopy(formal)

    def stop(self, job_id: str) -> dict:
        with self._lock:
            self._ensure_loaded()
            job = self._find(job_id)
            if job is None:
                raise KeyError(job_id)
            if job.get("status") in ACTIVE:
                try:
                    self._client().stop()
                except FizgigError:
                    pass
                job["status"] = "stopped"
                job["ended"] = _now()
            elif job.get("status") in {"queued", "waiting_approval", "blocked", "paused"}:
                job["status"] = "stopped"
                job["ended"] = _now()
            self._save_locked()
            return copy.deepcopy(job)

    def retry(self, job_id: str) -> dict:
        with self._lock:
            self._ensure_loaded()
            job = self._find(job_id)
            if job is None:
                raise KeyError(job_id)
            if job.get("status") not in {"failed", "blocked", "stopped", "interrupted", "paused"}:
                raise ValueError("当前状态不能重试")
            job["status"] = "queued"
            job["error"] = ""
            job["warnings"] = []
            job["problems"] = []
            job["progress"] = None
            job["run"] = {}
            job["started"] = None
            job["ended"] = None
            job["force"] = True
            job["waiting_for_runtime"] = False
            self._save_locked()
            self.ensure_worker()
            return copy.deepcopy(job)

    def remove(self, job_id: str) -> None:
        with self._lock:
            self._ensure_loaded()
            job = self._find(job_id)
            if job is None:
                raise KeyError(job_id)
            if job.get("status") in ACTIVE:
                raise ValueError("训练进行中；先停止再移除")
            self._jobs = [item for item in self._jobs if item.get("id") != job_id]
            self._save_locked()
            shutil.rmtree(
                self._samples_root() / self._safe_component(job_id),
                ignore_errors=True,
            )

    def samples(self, job_id: str) -> dict:
        with self._lock:
            self._ensure_loaded()
            job = self._find(job_id)
            if job is None:
                raise KeyError(job_id)
            samples = self._samples_locked(job) if job.get("status") in {
                "waiting_approval", "completed", "approved"} else job.get("samples") or []
            if samples != job.get("samples"):
                job["samples"] = samples
                self._save_locked()
            return {
                "job_id": job_id,
                "items": copy.deepcopy(samples),
                "error": job.get("samples_error") or "",
            }

    def sample_response(self, job_id: str, path: str):
        with self._lock:
            self._ensure_loaded()
            job = self._find(job_id)
            if job is None:
                raise KeyError(job_id)
            allowed = {item.get("path") for item in (job.get("samples") or [])}
            if path not in allowed:
                raise ValueError("sample not found")
        return self._client().media(path)
