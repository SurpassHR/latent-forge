"""Global training queue for Modal Fizgig.

Training is no longer owned by one project page: jobs from every dataset share
one FIFO queue, one GPU run at a time.  A job can be a low-resolution test run
(``strategy="test"``) or a full-resolution formal run.  A test that finishes
parks at ``waiting_approval`` with its generated samples; approving it creates
the formal job.  A formal run can also be continued from its newest Fizgig
checkpoint (``strategy="continue"``) without editing the running job.  The
queue lives in SQLite (``data/train_queue.sqlite3``, one row per job) so a Studio
restart does not lose the plan and a single bad write cannot wipe it.
"""

from __future__ import annotations

import copy
import re
import shutil
import threading
import time
import uuid

from pathlib import Path
from typing import Any, Callable

from .train_store import TrainingStore
from .fizgig import FizgigError, build_train_values, plan_train_cmd
from .sample_prompts import normalise_prompts, prompt_for_sample, retarget_trigger


ACTIVE = {"uploading", "starting", "running"}
TERMINAL = {"completed", "approved", "failed", "stopped", "canceled"}
CONFLICT_POLICIES = {"fail", "suffix", "overwrite"}


class TrainingConflictError(ValueError):
    """A resolved LoRA output name already exists and ``on_conflict=fail``."""

    def __init__(self, resolution: dict[str, Any]):
        self.resolution = resolution
        self.lora_name = str(resolution.get("requested_lora_name") or "")
        self.details = list(resolution.get("conflict_details") or [])
        self.conflicts = [str(item.get("message") or "") for item in self.details]
        message = (resolution.get("message")
                   or f"同名 LoRA 已存在：{self.lora_name}；on_conflict=fail 拒绝入队")
        super().__init__(message)


def _normalise_on_conflict(value: Any) -> str:
    policy = str(value or "fail").strip().lower()
    if policy not in CONFLICT_POLICIES:
        raise ValueError("on_conflict 只能是 fail、suffix 或 overwrite")
    return policy


def _now() -> float:
    return round(time.time(), 3)


def _safe_lora(value: str) -> str:
    import re
    return re.sub(r'[\\/:*?"<>|]+', "_", str(value or "").strip()).strip(". ")[:80]


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


SAMPLE_JOB_FIELDS = (
    "sample_reference_dataset",
    "sample_reference_dir",
    "sample_references",
    "sample_pairing",
    "sample_use_ref_captions",
    "sample_max_outputs",
    "sample_every_n_epochs",
    "sample_outputs_per_epoch",
    "resolved_sample_references",
    "sample_warnings",
    "sample_refs_uploaded",
    "sample_refs_bytes",
    "sample_refs_cached",
    "sample_refs_remote_dir",
    "sample_prompt",
    "sample_prompts",
    "sample_prompts_exact",
)


def inherited_sample_fields(parent: dict) -> dict[str, Any]:
    """Copy a parent job's sampling plan, including pre-multi-ref rows.

    Queue rows created before multi-reference sampling existed only stored
    prompts at the top level; their actual sampling values live in the Fizgig
    run snapshot.  Reading both keeps a continuation on the same plan instead
    of silently falling back to ``first_only``/empty references.
    """
    run = parent.get("run") if isinstance(parent.get("run"), dict) else {}
    values = run.get("values") if isinstance(run.get("values"), dict) else {}
    overrides = parent.get("overrides") if isinstance(parent.get("overrides"), dict) else {}

    exact = parent.get("sample_prompts_exact")
    exact = [str(prompt) for prompt in exact] if isinstance(exact, list) else None
    prompts = parent.get("sample_prompts")
    if isinstance(exact, list):
        prompts = list(exact)
    elif not isinstance(prompts, list) or not prompts:
        prompts = normalise_prompts(parent.get("sample_prompt")
                                    or values.get("SAMPLE_PROMPT") or "")
    prompts = [str(prompt) for prompt in prompts or []]

    refs = parent.get("sample_references")
    refs = [str(value) for value in refs] if isinstance(refs, list) else []
    raw_resolved = parent.get("resolved_sample_references")
    resolved = ([copy.deepcopy(item) for item in raw_resolved
                 if isinstance(item, dict)] if isinstance(raw_resolved, list) else [])
    remote_dir = str(parent.get("sample_refs_remote_dir")
                     or values.get("SAMPLE_REFERENCE_DIR") or "")
    if not resolved and values.get("SAMPLE_REFERENCE"):
        remote = str(values["SAMPLE_REFERENCE"])
        resolved = [{
            "ref": Path(remote).name,
            "local": "",
            "remote": remote,
            "prompt": prompts[0] if prompts else "",
        }]
    if not refs and resolved:
        refs = [str(item["local"]) for item in resolved if item.get("local")]

    pairing = str(parent.get("sample_pairing") or values.get("SAMPLE_PAIRING") or "")
    if not pairing:
        pairing = "one_to_one" if len(resolved) > 1 or len(refs) > 1 else "first_only"

    every = parent.get("sample_every_n_epochs")
    if not _as_int(every, 0):
        # Rows written before the field was inherited can carry 0 while the
        # override/run snapshot still remembers the real interval.
        for candidate in (overrides.get("SAMPLE_EVERY_N_EPOCHS"),
                          values.get("SAMPLE_EVERY_N_EPOCHS")):
            if _as_int(candidate, 0) > 0:
                every = candidate
                break
    outputs = parent.get("sample_outputs_per_epoch")
    if outputs is None:
        outputs = len(resolved) if resolved else len(prompts)
    max_outputs = parent.get("sample_max_outputs")
    if max_outputs is None:
        max_outputs = values.get("SAMPLE_MAX_OUTPUTS")

    return {
        "sample_reference_dataset": str(parent.get("sample_reference_dataset") or ""),
        "sample_reference_dir": str(parent.get("sample_reference_dir") or ""),
        "sample_references": refs,
        "sample_pairing": pairing,
        "sample_use_ref_captions": bool(parent.get("sample_use_ref_captions")),
        "sample_max_outputs": max(1, _as_int(max_outputs, 12)),
        "sample_every_n_epochs": max(0, _as_int(every, 0)),
        "sample_outputs_per_epoch": max(0, _as_int(outputs, 0)),
        "resolved_sample_references": resolved,
        "sample_warnings": ([str(item) for item in parent.get("sample_warnings") or []]
                            if isinstance(parent.get("sample_warnings"), list) else []),
        "sample_refs_uploaded": max(0, _as_int(parent.get("sample_refs_uploaded"), 0)),
        "sample_refs_bytes": max(0, _as_int(parent.get("sample_refs_bytes"), 0)),
        "sample_refs_cached": bool(parent.get("sample_refs_cached")),
        "sample_refs_remote_dir": remote_dir,
        "sample_prompt": "\n".join(prompts),
        "sample_prompts": prompts,
        "sample_prompts_exact": exact,
    }


class TrainingQueue:
    """Persisted FIFO training plans with a test -> approval -> formal gate."""

    def __init__(
        self,
        state_path: Callable[[], Path],
        *,
        client_factory: Callable[[], Any],
        dataset_check: Callable[[str], bool],
        upload_dataset: Callable[[str], dict],
        ensure_dataset: Callable[[str, str], dict] | None = None,
        check_dataset: Callable[[str, str], dict] | None = None,
        ready_check: Callable[[], tuple[bool, str]] | None = None,
        preflight: Callable[[dict], tuple[bool, str]] | None = None,
        samples_dir: Callable[[], Path] | None = None,
        sample_fallback: Callable[[str, Path], bool] | None = None,
        on_completed: Callable[[dict], None] | None = None,
        interval: float = 4.0,
        autostart: bool = True,
    ):
        self._state_path = state_path
        self._store = TrainingStore(state_path)
        self._client_factory = client_factory
        self._dataset_check = dataset_check
        self._upload_dataset = upload_dataset
        self._ensure_dataset = ensure_dataset
        self._check_dataset = check_dataset
        self._ready_check = ready_check
        self._preflight = preflight
        self._samples_dir = samples_dir
        self._sample_fallback = sample_fallback
        self._on_completed = on_completed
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
        self._jobs = self._store.list()
        self._loaded_path = str(path)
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
        """Persist pending changes: one row per job, never a whole-queue rewrite."""
        self._store.flush(self._jobs)

    def _find(self, job_id: str) -> dict | None:
        return next((job for job in self._jobs if job.get("id") == job_id), None)

    def list(self) -> list[dict]:
        with self._lock:
            self._ensure_loaded()
            self.ensure_worker()
            return copy.deepcopy(sorted(self._jobs, key=lambda job: job.get("created", 0)))

    def snapshot(self) -> list[dict]:
        """Read the queue without starting or waking the worker.

        Dry-run conflicts must never turn into a side effect such as starting a
        previously queued GPU run.
        """
        with self._lock:
            self._ensure_loaded()
            return copy.deepcopy(sorted(self._jobs, key=lambda job: job.get("created", 0)))

    def dataset_ready(self, name: str) -> bool:
        """Whether the enqueue dataset check accepts ``name``.

        Dry-run previews must apply the same check as :meth:`enqueue` without
        creating a row; this keeps a failed preview identical to a failed
        enqueue.
        """
        name = str(name or "").strip()
        return bool(name and self._dataset_check(name))

    # -- LoRA output-name conflicts -------------------------------------
    def _lora_claims_locked(self, *, exclude_job_id: str | None = None
                            ) -> tuple[dict[str, list[dict]], list[str]]:
        """Every non-terminal queue/output name that already claims a LoRA.

        Queue rows are authoritative locally.  Fizgig's output listing is a
        best-effort read: an offline preview must still resolve a suffix from
        the local queue instead of turning an unreachable backend into a false
        conflict.
        """
        claims: dict[str, list[dict]] = {}
        for job in self._jobs:
            if exclude_job_id and str(job.get("id") or "") == exclude_job_id:
                continue
            name = str(job.get("lora_name") or "").strip()
            status = str(job.get("status") or "")
            if not name or status in TERMINAL:
                continue
            claims.setdefault(name, []).append({
                "code": "lora_name_in_queue",
                "message": f"队列中已有同名 LoRA：{name}（{job.get('id') or '?'}，{status}）",
                "lora_name": name,
                "job_id": str(job.get("id") or ""),
                "status": status,
                "source": "queue",
            })

        warnings: list[str] = []
        try:
            client = self._client()
            outputs = client.outputs()
        except Exception as exc:  # noqa: BLE001 - preview must not fail on this
            warnings.append(f"未能检查 Fizgig 输出中的同名 LoRA：{exc}")
            return claims, warnings
        runs = outputs.get("runs") if isinstance(outputs, dict) else None
        if not isinstance(runs, list):
            return claims, warnings
        for run in runs:
            if not isinstance(run, dict):
                continue
            name = str(run.get("name") or "").strip()
            if not name:
                continue
            files = run.get("files")
            count = len(files) if isinstance(files, list) else 0
            message = f"Fizgig 输出里已有同名 LoRA：{name}"
            if count:
                message = f"{message}（{count} 个文件）"
            claim = {
                "code": "lora_name_in_outputs",
                "message": message,
                "lora_name": name,
                "folder": str(run.get("folder") or ""),
                "source": "outputs",
            }
            if count:
                claim["files"] = count
            claims.setdefault(name, []).append(claim)
        return claims, warnings

    def resolve_lora_name(self, target_lora: str, *, test: bool = False,
                          on_conflict: str = "fail",
                          exclude_job_id: str | None = None,
                          raise_on_fail: bool = True) -> dict:
        """Resolve the actual output name for a test/formal run.

        ``fail`` raises :class:`TrainingConflictError` unless ``raise_on_fail``
        is false (the dry-run path wants to show the conflict without creating
        a job).  ``suffix`` appends ``_2``, ``_3``… until both the local queue
        and Fizgig outputs are free.  ``overwrite`` keeps the requested name and
        asks the start path to use Fizgig's explicit ``anyway`` bypass.
        """
        policy = _normalise_on_conflict(on_conflict)
        target = _safe_lora(target_lora)
        with self._lock:
            self._ensure_loaded()
            claims, warnings = self._lora_claims_locked(exclude_job_id=exclude_job_id)
            requested = f"{target}_test" if test else target
            details = list(claims.get(requested) or [])
            resolution = {
                "on_conflict": policy,
                "requested_lora_name": requested,
                "requested_target_lora": target,
                "resolved_lora_name": requested,
                "resolved_target_lora": target,
                "conflict": bool(details),
                "conflict_details": details,
                "action": "none" if not details else policy,
                "overwrite": False,
                "suffix_index": 0,
                "would_queue": True,
                "warnings": warnings,
                "message": "",
            }
            if not details:
                return resolution
            if policy == "fail":
                resolution["would_queue"] = False
                resolution["message"] = (
                    f"同名 LoRA 已存在：{requested}；on_conflict=fail 拒绝入队")
                if raise_on_fail:
                    raise TrainingConflictError(resolution)
                return resolution
            if policy == "overwrite":
                resolution.update({
                    "overwrite": True,
                    "message": (
                        f"将覆盖同名 LoRA 输出：{requested}（仅同名文件；不删除其他文件）"),
                })
                return resolution

            # suffix: keep the requested stem, then append _2, _3, … until the
            # full test/formal output name is unused in both places.
            for index in range(2, 1000):
                suffix = f"_{index}"
                stem = target[:max(1, 80 - len(suffix))].rstrip(". _-")
                candidate = _safe_lora(f"{stem}{suffix}" if stem else suffix.lstrip("_"))
                output = f"{candidate}_test" if test else candidate
                if output in claims:
                    continue
                resolution.update({
                    "resolved_lora_name": output,
                    "resolved_target_lora": candidate,
                    "suffix_index": index,
                    "action": "suffix",
                    "message": (
                        f"同名 LoRA 已存在：{requested}；已自动改用 {output}"),
                })
                return resolution
            raise ValueError(f"无法为 {requested} 找到可用的后缀名称")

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
            if self._adopt_live_run_locked():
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

    def _upload(self, name: str, control_dataset: str = "") -> dict:
        """Upload a dataset, optionally naming its i2i control folder.

        Older callbacks accept only the dataset name; keep them working while
        the server callback accepts ``control_dataset`` explicitly.
        """
        if not control_dataset:
            return self._upload_dataset(name)
        try:
            return self._upload_dataset(name, control_dataset=control_dataset)
        except TypeError as exc:
            if "control_dataset" not in str(exc):
                raise
            return self._upload_dataset(name)

    def _dataset_cache_state(self, name: str, control_dataset: str = "", *,
                             upload: bool = True) -> dict:
        """Ask the server to verify/upload a dataset, without failing the queue.

        A cache miss uploads immediately so the enqueue/continue response can
        say whether the remote copy was reused.  If Fizgig is offline the job
        still queues; the worker retries the same check before it starts.
        """
        callback = self._ensure_dataset if upload else self._check_dataset
        if callback is None:
            return {}
        try:
            return callback(name, control_dataset)
        except Exception as exc:  # noqa: BLE001 - queueing must survive an offline Fizgig
            return {"dataset_cached": False, "dataset_uploaded": None,
                    "dataset_cache_error": str(exc)}

    @staticmethod
    def _dataset_cache_fields(state: dict | None) -> dict:
        state = state if isinstance(state, dict) else {}
        return {
            "dataset_cached": bool(state.get("dataset_cached")),
            "dataset_uploaded": state.get("dataset_uploaded"),
            "dataset_fingerprint": str(state.get("dataset_fingerprint") or ""),
            "dataset_remote": (state.get("dataset_remote")
                               if isinstance(state.get("dataset_remote"), dict) else {}),
            "control_dataset_cached": state.get("control_dataset_cached"),
            "control_dataset_fingerprint": str(
                state.get("control_dataset_fingerprint") or ""),
            "control_dataset_remote": (
                state.get("control_dataset_remote")
                if isinstance(state.get("control_dataset_remote"), dict) else {}),
            "dataset_cache_error": str(state.get("dataset_cache_error") or ""),
        }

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
        if run.get("history_id"):
            job["fizgig_run_id"] = str(run["history_id"])
        job["progress"] = run.get("progress")
        state = str(run.get("state") or "idle")
        if state in {"starting", "running"}:
            job["status"] = "running"
            job["error"] = ""
            job["started"] = job.get("started") or _now()
            if state == "running" and job.get("pending_sample_override"):
                try:
                    values = (run.get("values") or {})
                    options = {
                        "seed": values.get("SAMPLE_SEED"),
                        "width": values.get("SAMPLE_WIDTH"),
                        "height": values.get("SAMPLE_HEIGHT"),
                        "steps": values.get("SAMPLE_STEPS"),
                        "cfg": values.get("SAMPLE_CFG_SCALE"),
                    }
                    if str(values.get("FAMILY_TURBO_ON") or "").lower() in {"1", "true"}:
                        options["turbo"] = values.get("FAMILY_TURBO_STRENGTH")
                    result = self._client().set_sample_override(
                        job["pending_sample_override"],
                        **{key: value for key, value in options.items() if value not in (None, "")},
                    )
                    job["sample_override"] = result
                    job["pending_sample_override"] = None
                    job.pop("sample_override_error", None)
                except FizgigError as exc:
                    job["sample_override_error"] = str(exc)
            if state == "running":
                epoch = (run.get("progress") or {}).get("epoch")
                last_checked = float(job.get("samples_checked") or 0)
                due = (job.get("samples_epoch") != epoch
                       or (not job.get("samples") and _now() - last_checked >= 20))
                if due:
                    try:
                        job["samples"] = self._samples_locked(job)
                        job["samples_epoch"] = epoch
                    except Exception as exc:  # noqa: BLE001 - preview is best-effort
                        job["samples_error"] = str(exc)
                    job["samples_checked"] = _now()
        elif state == "completed":
            job["status"] = "waiting_approval" if job.get("strategy") == "test" else "completed"
            job["ended"] = _now()
            job["error"] = ""
            job["samples"] = self._samples_locked(job)
            job["samples_epoch"] = (run.get("progress") or {}).get("epoch")
            job["samples_checked"] = _now()
            if self._on_completed:
                try:
                    self._on_completed(job)
                except Exception:  # noqa: BLE001 - a hook must never break the queue
                    pass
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

    def note_backup(self, job: dict) -> None:
        """Persist a finished background hook's state (the HF backup result)."""
        with self._lock:
            self._ensure_loaded()
            target = self._find(str(job.get("id") or ""))
            if target is not None and isinstance(job.get("backup"), dict):
                target["backup"] = copy.deepcopy(job["backup"])
            self._save_locked()

    def _samples_locked(self, job: dict) -> list[dict]:
        run = job.get("run") or {}
        output_dir = str(run.get("output_dir") or "")
        lora = str(run.get("lora") or job.get("lora_name") or "")
        exact = job.get("sample_prompts_exact")
        prompts = ([str(prompt) for prompt in exact] if isinstance(exact, list)
                   else normalise_prompts(job.get("sample_prompts") or job.get("sample_prompt")))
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
                name = str(item.get("name") or Path(path).name)
                items.append({
                    "name": name,
                    "path": path,
                    "epoch": item.get("epoch"),
                    "time": item.get("time"),
                    "prompt": str(item.get("prompt") or "").strip()
                    or prompt_for_sample(name, prompts),
                })
        scoped = [item for item in items if self._sample_in_scope(job, item)]
        return self._cache_samples_locked(job, scoped[:32])

    @staticmethod
    def _sample_in_scope(job: dict, sample: dict) -> bool:
        """Reject samples from a later continuation of the same Fizgig run.

        Fizgig keeps one run id while a run is continued.  An older queue job
        therefore shares ``history_id`` and output directory with its child,
        but must not start showing the child's newer samples.
        """
        try:
            target = int(job.get("epochs") or 0)
        except (TypeError, ValueError):
            target = 0
        try:
            epoch = int(sample.get("epoch"))
        except (TypeError, ValueError):
            return True
        return not target or epoch <= target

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
            if job.get("strategy") == "continue":
                self._start_continue_locked(job, client)
                return
            # Re-check the output name at the start boundary as well.  A name
            # can become occupied between enqueue and the worker tick; the
            # explicit policy must still decide instead of falling through to
            # Fizgig's generic "already has files" block.
            resolution = self.resolve_lora_name(
                str(job.get("target_lora") or job.get("lora_name") or job.get("name") or ""),
                test=job.get("strategy") == "test",
                on_conflict=str(job.get("on_conflict") or "fail"),
                exclude_job_id=str(job.get("id") or ""),
                raise_on_fail=False,
            )
            job["lora_resolution"] = resolution
            job["conflict_details"] = resolution["conflict_details"]
            job["requested_lora_name"] = resolution["requested_lora_name"]
            if resolution["conflict"] and resolution["action"] == "fail":
                job["status"] = "blocked"
                job["error"] = resolution["message"]
                job["problems"] = resolution["conflict_details"]
                self._save_locked()
                return
            if resolution["action"] == "suffix":
                job["target_lora"] = resolution["resolved_target_lora"]
                job["lora_name"] = resolution["resolved_lora_name"]
            if resolution["overwrite"] or str(job.get("on_conflict") or "") == "overwrite":
                job["force"] = True
            try:
                current = client.run()
            except FizgigError:
                # The app may simply be stopped: the preflight below is allowed
                # to bring it up on the GPU this job needs.
                current = None
            if current is not None and str(current.get("state") or "idle") in {
                    "starting", "running", "paused"}:
                job["status"] = "queued"
                job["error"] = "Fizgig 当前有外部 run 占用 GPU，队列会自动等待"
                self._save_locked()
                return
            if self._preflight is not None:
                # Sizing runs before anything is uploaded: the container may have
                # to be redeployed on another GPU, and a half-uploaded job would
                # then start on the old card.
                try:
                    ok, detail = self._preflight(job)
                except Exception as exc:  # noqa: BLE001 - park, never crash the worker
                    ok, detail = False, f"资源预检失败：{exc}"
                if not ok:
                    job["status"] = "queued"
                    job["error"] = detail or "资源预检未通过，任务会继续排队"
                    job["waiting_for_runtime"] = True
                    self._save_locked()
                    return
            requested_control = (str(job.get("control_dataset") or "").strip()
                                 if job.get("train_mode") == "i2i" else "")
            control_name = requested_control
            uploaded = None
            remote = None
            control = None
            if self._ensure_dataset is not None:
                state = self._dataset_cache_state(
                    job["name"], requested_control)
                job.update(self._dataset_cache_fields(state))
                if state.get("dataset_cache_error"):
                    raise FizgigError(
                        f"数据集缓存校验失败：{state['dataset_cache_error']}")
                remote = state.get("dataset_remote") or None
                control = state.get("control_dataset_remote") or None
                if job.get("train_mode") == "i2i":
                    control_name = str((control or {}).get("name") or requested_control)
                    if control_name:
                        job["control_dataset"] = control_name
            else:
                control_name = ""
                if job.get("train_mode") == "i2i":
                    control_name = requested_control or f"{job['name']}_start"
                remote = next((item for item in client.datasets().get("datasets", [])
                               if item.get("name") == job["name"]), None)
                if remote is None:
                    uploaded = self._upload(job["name"], control_name)
                    remote = uploaded.get("dataset")
                if job.get("train_mode") == "i2i":
                    control = (uploaded or {}).get("control_dataset")
                    if control:
                        control_name = str(control.get("name") or control_name)
                    if not control and control_name:
                        control = next((item for item in client.datasets().get("datasets", [])
                                        if item.get("name") == control_name), None)
                    if not control and control_name:
                        uploaded = self._upload(job["name"], control_name)
                        remote = uploaded.get("dataset") or remote
                        control = uploaded.get("control_dataset")
                        control_name = str((control or {}).get("name") or control_name)
                    job["control_dataset"] = control_name
            if not remote or not remote.get("path"):
                raise FizgigError("Fizgig 上找不到这个训练文件夹")
            if job.get("train_mode") == "i2i" and (
                    not control or not control.get("path")):
                raise FizgigError(
                    f"Fizgig 上找不到 i2i 控制集：{control_name or job['name']}")
            schema = client.schema()
            family, values = build_train_values(
                schema, job["family"], lora_name=job["lora_name"],
                epochs=int(job.get("epochs") or 1),
                megapixels=str(job.get("megapixels") or ""),
                preset=str(job.get("preset") or ""),
                sample_prompt=(job.get("sample_prompts")
                               or job.get("sample_prompt") or ""),
                train_mode=str(job.get("train_mode") or "t2i"),
                edit_instruction=str(job.get("edit_instruction") or ""),
                edit_dir=str(control.get("path")) if control else "",
                overrides=job.get("overrides") or {},
            )
            if job.get("sample_refs_remote_dir"):
                values["SAMPLE_REFERENCE_DIR"] = str(job["sample_refs_remote_dir"])
                values["SAMPLE_PAIRING"] = str(job.get("sample_pairing") or "one_to_one")
                values["SAMPLE_MAX_OUTPUTS"] = str(job.get("sample_max_outputs") or 12)
                remote_refs = [str(item.get("remote") or "")
                               for item in job.get("resolved_sample_references") or []
                               if item.get("remote")]
                if remote_refs:
                    values["SAMPLE_REFERENCE"] = remote_refs[0]
            if job.get("sample_every_n_epochs"):
                values["SAMPLE_EVERY_N_EPOCHS"] = int(job["sample_every_n_epochs"])
            if job.get("sample_prompts_exact") is not None:
                values["SAMPLE_PROMPT"] = "\n".join(
                    str(prompt) for prompt in job["sample_prompts_exact"])
            plan = client.plan(job["family"], values, str(remote["path"]))
            if plan_train_cmd(plan) and not plan.get("train_cmd"):
                plan = {**plan, "train_cmd": plan_train_cmd(plan)}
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
            try:
                run = client.run()
                job["run"] = run
                if run.get("history_id"):
                    job["fizgig_run_id"] = str(run["history_id"])
            except FizgigError:
                pass
        except Exception as exc:  # noqa: BLE001 - surfaced on the queue card
            job["status"] = "failed"
            job["error"] = str(exc)
            job["ended"] = _now()
        self._save_locked()

    def _fizgig_run_id(self, job: dict, client, current: dict | None = None) -> str:
        """Find the Fizgig history id for a continue job's parent."""
        parent = self._find(str(job.get("parent_job") or "")) if job.get("parent_job") else None
        for source in (job, parent):
            if not source:
                continue
            run_id = source.get("fizgig_run_id") or (source.get("run") or {}).get("history_id")
            if run_id:
                return str(run_id)
        current = current or {}
        if current.get("history_id") and str(current.get("state") or "") != "idle":
            return str(current["history_id"])
        # Older queue records may not have captured history_id.  Resolve it
        # from Fizgig's history by the parent's LoRA name/output folder.
        parent = parent or job
        lora = str(parent.get("lora_name") or parent.get("target_lora") or "")
        output_dir = str((parent.get("run") or {}).get("output_dir") or "")
        try:
            runs = client.runs().get("runs") or []
        except FizgigError:
            runs = []
        candidates = [item for item in runs
                      if isinstance(item, dict) and item.get("id")
                      and (not lora or str(item.get("lora") or "") == lora)]
        exact = [item for item in candidates
                 if output_dir and str(item.get("output_dir") or "") == output_dir]
        for item in exact or candidates:
            if item.get("continue") or item.get("result") in {"finished", "stopped", "paused"}:
                return str(item["id"])
        return ""

    @staticmethod
    def _run_matches(job: dict, run: dict | None) -> bool:
        """Does this Fizgig run belong to the queue job?"""
        if not run:
            return False
        run_id = job.get("fizgig_run_id") or (job.get("run") or {}).get("history_id") or ""
        if run_id and run.get("history_id"):
            return str(run_id) == str(run["history_id"])
        lora = str(job.get("lora_name") or job.get("target_lora") or "")
        return bool(lora and str(run.get("lora") or "") == lora)

    def _adopt_live_run_locked(self) -> bool:
        """Reattach a queue job after a Studio restart while Fizgig kept training."""
        candidates = [job for job in self._jobs
                      if job.get("status") in {"interrupted", "starting", "uploading"}]
        if not candidates:
            return False
        try:
            run = self._client().run()
        except FizgigError:
            return False
        state = str(run.get("state") or "idle")
        if state not in {"starting", "running", "paused", "completed", "failed", "stopped"}:
            return False
        match = next((job for job in reversed(candidates) if self._run_matches(job, run)), None)
        if match is None:
            return False
        match["run"] = run
        if state == "completed":
            match["status"] = "waiting_approval" if match.get("strategy") == "test" else "completed"
            match["ended"] = match.get("ended") or _now()
            match["samples"] = self._samples_locked(match)
        elif state == "failed":
            match["status"] = "failed"
            match["ended"] = match.get("ended") or _now()
            match["error"] = str(run.get("error") or "Fizgig 训练失败")
        elif state == "stopped":
            match["status"] = "stopped"
            match["ended"] = match.get("ended") or _now()
        elif state == "paused":
            match["status"] = "paused"
        else:
            match["status"] = "running"
        match["progress"] = run.get("progress")
        match["fizgig_run_id"] = str(run.get("history_id") or match.get("fizgig_run_id") or "")
        if state in {"starting", "running", "paused", "completed"}:
            match["error"] = ""
        match["waiting_for_runtime"] = False
        if state in {"starting", "running", "paused"}:
            match["ended"] = None
        match["started"] = match.get("started") or _now()
        self._save_locked()
        if state == "completed" and self._on_completed:
            try:
                self._on_completed(match)
            except Exception:  # noqa: BLE001 - a hook must never break the queue
                pass
        return True

    def _start_continue_locked(self, job: dict, client) -> None:
        """Continue a finished/stopped run through Fizgig's own Continue API."""
        try:
            current = client.run()
            if str(current.get("state") or "idle") in {"starting", "running"}:
                job["status"] = "queued"
                job["error"] = "Fizgig 当前有 run 占用 GPU，续训会自动等待"
                self._save_locked()
                return
            run_id = self._fizgig_run_id(job, client, current)
            if not run_id:
                job["status"] = "blocked"
                job["error"] = "找不到原训练的 Fizgig run；无法从 checkpoint 续训"
                self._save_locked()
                return
            try:
                records = client.runs().get("runs") or []
            except FizgigError:
                records = []
            record = next((item for item in records
                           if isinstance(item, dict) and str(item.get("id") or "") == run_id), None)
            if record is not None and not record.get("continue"):
                result_state = str(record.get("result") or "")
                if result_state in {"finished", "stopped", "failed", "paused"}:
                    job["status"] = "blocked"
                    job["error"] = "Fizgig 没有找到可续训的 checkpoint（可能已关闭 Save state）"
                    self._save_locked()
                    return
                # A stop request just landed: the trainer still has to exit
                # and write its final state.  Keep the job queued and retry.
                if not job.get("continue_wait_since"):
                    job["continue_wait_since"] = _now()
                elif _now() - float(job["continue_wait_since"]) > 180:
                    job["status"] = "blocked"
                    job["error"] = "等待 Fizgig 写出 checkpoint 超时；请稍后重试续训"
                    self._save_locked()
                    return
                job["status"] = "queued"
                job["error"] = "等待 Fizgig 完成当前 run 并写出最新 checkpoint…"
                self._save_locked()
                return
            if self._ensure_dataset is not None:
                control_name = (str(job.get("control_dataset") or "").strip()
                                if job.get("train_mode") == "i2i" else "")
                state = self._dataset_cache_state(job["name"], control_name)
                job.update(self._dataset_cache_fields(state))
                if state.get("dataset_cache_error"):
                    job["status"] = "blocked"
                    job["error"] = f"续训前数据集缓存校验失败：{state['dataset_cache_error']}"
                    self._save_locked()
                    return
                self._save_locked()
            target = int(job.get("target_epochs") or job.get("epochs") or 0)
            result = client.continue_run(run_id, more_epochs=target)
            if result.get("error") or result.get("problems"):
                job["status"] = "blocked"
                job["error"] = str(result.get("error") or "; ".join(result.get("problems") or []))
                self._save_locked()
                return
            job["continue_result"] = result
            job["continue_wait_since"] = None
            job["fizgig_run_id"] = run_id
            job["started"] = _now()
            job["status"] = "running"
            job["error"] = str(result.get("note") or "")
            exact = job.get("sample_prompts_exact")
            prompts = ([str(prompt) for prompt in exact] if isinstance(exact, list)
                       else normalise_prompts(job.get("sample_prompts") or job.get("sample_prompt") or ""))
            if prompts:
                job["pending_sample_override"] = prompts
            try:
                run = client.run()
                job["run"] = run
                job["progress"] = run.get("progress")
                if run.get("history_id"):
                    job["fizgig_run_id"] = str(run["history_id"])
            except FizgigError:
                pass
        except FizgigError as exc:
            job["status"] = "blocked"
            job["error"] = str(exc)
        self._save_locked()

    # -- public mutations -------------------------------------------------
    def enqueue(self, body: dict) -> dict:
        name = str(body.get("name") or "").strip()
        if not name or not self._dataset_check(name):
            raise ValueError("数据集还没有组装完成")
        strategy = str(body.get("strategy") or "test")
        if strategy not in {"test", "formal"}:
            raise ValueError("strategy 只能是 test 或 formal")
        test = strategy == "test"
        on_conflict = _normalise_on_conflict(body.get("on_conflict"))
        requested_target = _safe_lora(str(body.get("lora_name") or name))
        formal_epochs = int(body.get("formal_epochs") or body.get("epochs") or 12)
        formal_megapixels = str(body.get("formal_megapixels") or body.get("megapixels") or "1.0")
        epochs = int(body.get("test_epochs") or (2 if test else body.get("epochs") or 12))
        megapixels = str(body.get("test_megapixels") or ("0.25" if test else body.get("megapixels") or "1.0"))
        raw_prompts = body.get("sample_prompts")
        if raw_prompts is None:
            raw_prompts = body.get("sample_prompt")
        exact_prompts = body.get("sample_prompts_exact")
        prompts = ([str(prompt) for prompt in exact_prompts]
                   if isinstance(exact_prompts, list) else normalise_prompts(raw_prompts))
        train_mode = str(body.get("train_mode") or "t2i").strip().lower()
        if train_mode == "auto":
            raise ValueError("train_mode=auto 需要先由 HTTP 入队接口解析")
        if train_mode not in {"t2i", "i2i"}:
            raise ValueError("train_mode 只能是 t2i 或 i2i")
        control_dataset = (str(body.get("control_dataset") or "").strip()
                           if train_mode == "i2i" else "")
        cache_state = (self._dataset_cache_state(name, control_dataset)
                       if self._ensure_dataset is not None else {})
        with self._lock:
            self._ensure_loaded()
            resolution = self.resolve_lora_name(
                requested_target, test=test, on_conflict=on_conflict,
                raise_on_fail=True,
            )
            target = resolution["resolved_target_lora"]
            lora_name = resolution["resolved_lora_name"]
            job = {
                "id": f"tq_{uuid.uuid4().hex[:10]}",
                "name": name,
                "strategy": strategy,
                "status": "queued",
                "family": str(body.get("family") or "krea2"),
                "target_lora": target,
                "lora_name": lora_name,
                "requested_lora_name": resolution["requested_lora_name"],
                "on_conflict": on_conflict,
                "conflict_details": resolution["conflict_details"],
                "lora_resolution": resolution,
                "overwrite": resolution["overwrite"],
                "epochs": epochs,
                "megapixels": megapixels,
                "formal_epochs": formal_epochs,
                "formal_megapixels": formal_megapixels,
                "preset": str(body.get("preset") or ""),
                "train_mode": train_mode,
                "edit_instruction": str(body.get("edit_instruction") or ""),
                "control_dataset": control_dataset,
                **self._dataset_cache_fields(cache_state),
                "sample_reference_dataset": str(body.get("sample_reference_dataset") or ""),
                "sample_reference_dir": str(body.get("sample_reference_dir") or ""),
                "sample_references": list(body.get("sample_references") or []),
                "sample_pairing": str(body.get("sample_pairing") or "first_only"),
                "sample_use_ref_captions": bool(body.get("sample_use_ref_captions")),
                "sample_max_outputs": int(body.get("sample_max_outputs") or 12),
                "sample_every_n_epochs": int(body.get("sample_every_n_epochs") or 0),
                "sample_outputs_per_epoch": int(body.get("sample_outputs_per_epoch") or 0),
                "resolved_sample_references": list(body.get("resolved_sample_references") or []),
                "sample_warnings": list(body.get("sample_warnings") or []),
                "sample_refs_uploaded": int(body.get("sample_refs_uploaded") or 0),
                "sample_refs_bytes": int(body.get("sample_refs_bytes") or 0),
                "sample_refs_cached": bool(body.get("sample_refs_cached")),
                "sample_refs_remote_dir": str(body.get("sample_refs_remote_dir") or ""),
                "sample_prompt": "\n".join(prompts),
                "sample_prompts": prompts,
                "sample_prompts_exact": (prompts if isinstance(exact_prompts, list) else None),
                "force": bool(body.get("force")) or on_conflict == "overwrite",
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
            self._jobs.append(job)
            self._save_locked()
            self.ensure_worker()
            return copy.deepcopy(job)

    def annotate(self, job_id: str, **fields: Any) -> dict:
        """Persist pre-queue facts (resolved overrides, estimate) on one job."""
        with self._lock:
            self._ensure_loaded()
            job = self._find(job_id)
            if job is None:
                raise KeyError(job_id)
            for key, value in fields.items():
                # The worker's preflight owns resource_plan once it has run;
                # the enqueue-time estimate must not overwrite the real GPU.
                if key == "resource_plan" and job.get(key):
                    continue
                job[key] = value
            self._save_locked()
            return copy.deepcopy(job)

    def continue_job(self, job_id: str, *, target_epochs: int,
                     mode: str = "after_current",
                     confirm_stop: bool = False,
                     sample: dict[str, Any] | None = None) -> dict:
        """Queue a continuation from a run's newest checkpoint.

        ``target_epochs`` is the new total, never an increment.  The source
        job is not edited: a new ``continue`` job waits for it (or stops it
        first with explicit confirmation) and resumes through Fizgig's own
        ``/api/runs/continue`` endpoint.  ``sample`` is a fully resolved
        sampling override from the HTTP layer; without it the parent's
        sampling plan is inherited verbatim.
        """
        with self._lock:
            self._ensure_loaded()
            parent = self._find(job_id)
            if parent is None:
                raise KeyError(job_id)
            if parent.get("strategy") == "test":
                raise ValueError("测试任务不能续训；请先通过测试并排正式训练")
            mode = str(mode or "after_current")
            if mode not in {"after_current", "now"}:
                raise ValueError("mode 只能是 after_current 或 now")
            target = int(target_epochs)
            if target < 1:
                raise ValueError("target_epochs 必须大于 0")
            base = int(parent.get("epochs") or 0)
            status = str(parent.get("status") or "queued")
            if target < base:
                raise ValueError(f"续训目标是总 epochs，不能小于当前计划 {base}")
            if target == base and status not in {
                "stopped", "failed", "paused", "interrupted", "blocked",
            }:
                raise ValueError(f"当前任务已经按 {base} epochs 安排；续训目标必须更大")
            if mode == "now":
                live_active = False
                try:
                    live = self._client().run()
                except FizgigError:
                    live = {}
                if str(live.get("state") or "") in ACTIVE and self._run_matches(parent, live):
                    live_active = True
                    if live.get("history_id"):
                        parent["fizgig_run_id"] = str(live["history_id"])
                if status in {"queued", "uploading", "starting"} and not live_active:
                    raise ValueError("任务还没有产生可续训的 checkpoint；等第一个 epoch 保存后再试")
                if status in ACTIVE or live_active:
                    if not confirm_stop:
                        raise ValueError("立即续训会停止当前 run；用户明确确认后传 confirm_stop=true")
                    try:
                        self._client().stop()
                    except FizgigError:
                        pass
                    parent["status"] = "stopped"
                    parent["ended"] = _now()
            sample_fields = inherited_sample_fields(parent)
            if sample is not None:
                sample_fields.update({
                    key: copy.deepcopy(sample[key]) for key in SAMPLE_JOB_FIELDS
                    if key in sample
                })
            cache_state: dict = {}
            cache_name = str(parent.get("name") or "")
            cache_control = (str(parent.get("control_dataset") or "")
                             if str(parent.get("train_mode") or "t2i") == "i2i" else "")
            if status not in ACTIVE and status != "queued":
                cache_state = self._dataset_cache_state(
                    cache_name, cache_control, upload=True)
            elif self._check_dataset is not None:
                cache_state = self._dataset_cache_state(
                    cache_name, cache_control, upload=False)
            job = {
                "id": f"tq_{uuid.uuid4().hex[:10]}",
                "name": parent.get("name") or "",
                "strategy": "continue",
                "status": "queued",
                "family": parent.get("family") or "krea2",
                "target_lora": parent.get("target_lora") or parent.get("lora_name") or "",
                "lora_name": parent.get("lora_name") or parent.get("name") or "",
                "epochs": target,
                "megapixels": parent.get("megapixels") or "1.0",
                "formal_epochs": target,
                "formal_megapixels": parent.get("formal_megapixels") or "1.0",
                "preset": parent.get("preset") or "",
                "train_mode": parent.get("train_mode") or "t2i",
                "edit_instruction": parent.get("edit_instruction") or "",
                "control_dataset": parent.get("control_dataset") or "",
                **self._dataset_cache_fields(cache_state),
                **sample_fields,
                "parent_job": parent.get("id"),
                "parent_test": None,
                "target_epochs": target,
                "continue_mode": mode,
                "fizgig_run_id": parent.get("fizgig_run_id")
                or (parent.get("run") or {}).get("history_id") or "",
                "force": False,
                "overrides": {},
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
            }
            self._jobs.append(job)
            self._save_locked()
            self.ensure_worker()
            return copy.deepcopy(job)

    def approve(self, job_id: str, *, epochs: int | None = None,
                megapixels: str = "", on_conflict: str = "fail") -> dict:
        with self._lock:
            self._ensure_loaded()
            test = self._find(job_id)
            if test is None:
                raise KeyError(job_id)
            if test.get("strategy") != "test" or test.get("status") != "waiting_approval":
                raise ValueError("这个测试还不能通过（需要先完成测试训练）")
            if any(job.get("parent_test") == job_id for job in self._jobs):
                raise ValueError("这个测试已经安排过正式训练")
            policy = _normalise_on_conflict(on_conflict)
            target = str(test.get("target_lora") or test.get("name") or "")
            resolution = self.resolve_lora_name(
                target, test=False, on_conflict=policy,
                exclude_job_id=job_id, raise_on_fail=True,
            )
            formal = {
                **{key: test.get(key) for key in (
                    "name", "family", "target_lora", "preset", "sample_prompt",
                    "sample_prompts", "sample_prompts_exact", "train_mode", "edit_instruction",
                    "control_dataset",
                    "sample_reference_dataset", "sample_reference_dir",
                    "sample_references", "sample_pairing", "sample_use_ref_captions",
                    "sample_max_outputs", "sample_every_n_epochs",
                    "sample_outputs_per_epoch", "resolved_sample_references",
                    "sample_warnings", "sample_refs_uploaded", "sample_refs_bytes",
                    "sample_refs_cached", "sample_refs_remote_dir",
                    "dataset_cached", "dataset_uploaded", "dataset_fingerprint",
                    "dataset_remote", "control_dataset_cached",
                    "control_dataset_fingerprint", "control_dataset_remote",
                    "dataset_cache_error",
                    "force", "overrides")},
                "id": f"tq_{uuid.uuid4().hex[:10]}",
                "strategy": "formal",
                "status": "queued",
                "target_lora": resolution["resolved_target_lora"],
                "lora_name": resolution["resolved_lora_name"],
                "requested_lora_name": resolution["requested_lora_name"],
                "on_conflict": policy,
                "conflict_details": resolution["conflict_details"],
                "lora_resolution": resolution,
                "overwrite": resolution["overwrite"],
                "force": bool(test.get("force")) or policy == "overwrite",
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
            formal["train_mode"] = str(test.get("train_mode") or "t2i")
            formal["control_dataset"] = (
                str(test.get("control_dataset") or "")
                if formal["train_mode"] == "i2i" else "")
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
            samples = copy.deepcopy(job.get("samples") or [])
            terminal = job.get("status") in {"waiting_approval", "completed", "approved"}
            # A completed continuation may share its run with a newer child.
            # Repair a list that was polluted before the scope check existed by
            # refreshing this job once through its epoch boundary.
            stale = terminal and any(not self._sample_in_scope(job, item) for item in samples)
            if terminal and (not samples or stale):
                samples = [item for item in self._samples_locked(job)
                           if self._sample_in_scope(job, item)]
            if samples != job.get("samples"):
                job["samples"] = samples
                self._save_locked()
            return {
                "job_id": job_id,
                "items": copy.deepcopy(samples),
                "error": job.get("samples_error") or "",
            }

    def apply_recovery(self, job_id: str, *, samples: list[dict] | None = None,
                       artifacts: list[dict] | None = None) -> dict:
        """Persist artifacts recovered from the Modal volume after stop."""
        with self._lock:
            self._ensure_loaded()
            job = self._find(job_id)
            if job is None:
                raise KeyError(job_id)
            if samples is not None:
                job["samples"] = copy.deepcopy(samples)
            if artifacts is not None:
                job["artifacts"] = copy.deepcopy(artifacts)
            self._save_locked()
            return copy.deepcopy(job)

    def rename_dataset(self, old: str, new: str, *, old_trigger: str = "",
                       new_trigger: str = "") -> int:
        """Keep queue history attached after a dataset rename/trigger change."""
        changed = 0
        with self._lock:
            self._ensure_loaded()
            for job in self._jobs:
                touched = False
                if job.get("name") == old:
                    job["name"] = new
                    touched = True
                exact = job.get("sample_prompts_exact")
                if isinstance(exact, list):
                    prompts = [retarget_trigger(prompt, old_trigger, new_trigger)
                               for prompt in exact]
                else:
                    raw = job.get("sample_prompts")
                    if raw is None:
                        raw = job.get("sample_prompt") or ""
                    prompts = [retarget_trigger(prompt, old_trigger, new_trigger)
                               for prompt in normalise_prompts(raw)]
                if prompts and prompts != (job.get("sample_prompts") or []):
                    job["sample_prompts"] = prompts
                    if isinstance(exact, list):
                        job["sample_prompts_exact"] = prompts
                    job["sample_prompt"] = "\n".join(prompts)
                    touched = True
                if touched:
                    changed += 1
            if changed:
                self._save_locked()
        return changed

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
