"""Persisted, human-gated workflows for Agent-driven dataset production.

The workflow manager is deliberately boring: it owns a durable step machine,
observes the existing Studio APIs through callbacks, and never bypasses the
review or test-approval gates.  It is shared by the HTTP API and the MCP
server so a workflow can be inspected and resumed from either surface.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
import uuid

from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from .sample_prompts import normalise_prompts, retarget_trigger


ACTIVE_STATUSES = {
    "running", "waiting_review", "waiting_spend", "waiting_test_approval",
    "waiting_release",
}
HUMAN_STATUSES = {
    "waiting_review", "waiting_spend", "waiting_test_approval", "waiting_release",
}
TERMINAL_STATUSES = {"completed", "failed", "canceled"}
STEP_DEFS = (
    ("collect", "采集"),
    ("review", "人工审核"),
    ("dataset", "数据准备"),
    ("modal", "Modal / Fizgig"),
    ("test_train", "测试训练"),
    ("test_approval", "人工确认"),
    ("formal_train", "正式训练"),
    ("artifacts", "产物归档"),
    ("release", "资源释放"),
)
STEP_KEYS = {key for key, _label in STEP_DEFS}
NAME_RE = re.compile(r"[\w\-\u4e00-\u9fff]{1,64}")


def _now() -> float:
    return round(time.time(), 3)


def _copy(value: Any) -> Any:
    return copy.deepcopy(value)


class WorkflowManager:
    """Durable workflow state with a background reconciliation worker."""

    def __init__(
        self,
        state_path: Callable[[], Path],
        *,
        create_job: Callable[[dict], dict],
        job_status: Callable[[str, int], dict],
        find_job: Callable[[str], dict | None],
        dataset_state: Callable[[str], dict | None],
        stage: Callable[[str, str, dict], dict],
        rebuild: Callable[[str, dict], dict],
        modal_status: Callable[[], dict],
        modal_start: Callable[[], dict],
        modal_stop: Callable[[], dict],
        hold_runtime: Callable[[str, str], None],
        release_runtime: Callable[[str], None],
        enqueue_training: Callable[[dict], dict],
        approve_training: Callable[[str, dict], dict],
        retry_training: Callable[[str], dict],
        stop_training: Callable[[str], None],
        queue_summary: Callable[[], dict],
        download_outputs: Callable[[dict], list[dict]],
        interval: float = 3.0,
        autostart: bool = True,
        clock: Callable[[], float] = time.time,
    ):
        self._state_path = state_path
        self._create_job = create_job
        self._job_status = job_status
        self._find_job = find_job
        self._dataset_state = dataset_state
        self._stage = stage
        self._rebuild = rebuild
        self._modal_status = modal_status
        self._modal_start = modal_start
        self._modal_stop = modal_stop
        self._hold_runtime = hold_runtime
        self._release_runtime = release_runtime
        self._enqueue_training = enqueue_training
        self._approve_training = approve_training
        self._retry_training = retry_training
        self._stop_training = stop_training
        self._queue_summary = queue_summary
        self._download_outputs = download_outputs
        self._interval = max(0.1, float(interval))
        self._autostart = autostart
        self._clock = clock
        self._lock = threading.RLock()
        self._workflows: list[dict] = []
        self._loaded_path = ""
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # -- persistence ----------------------------------------------------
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
        workflows = data.get("workflows") if isinstance(data, dict) else None
        self._workflows = workflows if isinstance(workflows, list) else []
        for flow in self._workflows:
            self._normalise_loaded(flow)
        self.ensure_worker()

    def _normalise_loaded(self, flow: dict) -> None:
        flow.setdefault("config", {})
        flow.setdefault("events", [])
        flow.setdefault("artifacts", [])
        flow.setdefault("links", {})
        flow.setdefault("queue", {})
        flow.setdefault("runtime_held", False)
        flow.setdefault("started_modal", False)
        flow.setdefault("modal_start_requested", False)
        flow.setdefault("release_requested", False)
        existing = {step.get("key"): step for step in flow.setdefault("steps", [])}
        flow["steps"] = [
            existing.get(key) or self._new_step(key, label)
            for key, label in STEP_DEFS
        ]
        for step in flow["steps"]:
            step.setdefault("detail", "")
            step.setdefault("action", "")
            step.setdefault("started", None)
            step.setdefault("ended", None)

    def _save_locked(self) -> None:
        path = self._path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps({"workflows": self._workflows},
                                   ensure_ascii=False, indent=1) + "\n")
        temp.replace(path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    @staticmethod
    def _new_step(key: str, label: str) -> dict:
        return {
            "key": key, "label": label, "status": "pending", "detail": "",
            "action": "", "started": None, "ended": None,
        }

    def _find(self, workflow_id: str) -> dict | None:
        return next((flow for flow in self._workflows if flow.get("id") == workflow_id), None)

    # -- worker ---------------------------------------------------------
    def ensure_worker(self) -> None:
        if not self._autostart:
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="lds-workflows", daemon=True)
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

    def restore_holds(self) -> None:
        """Re-register Modal holds after a Studio restart."""
        with self._lock:
            self._ensure_loaded()
            for flow in self._workflows:
                if flow.get("runtime_held") and flow.get("status") not in TERMINAL_STATUSES:
                    try:
                        self._hold_runtime(flow["id"], f"workflow {flow['name']}")
                    except Exception:
                        pass

    # -- public reads ---------------------------------------------------
    def list(self) -> list[dict]:
        with self._lock:
            self._ensure_loaded()
            rows = []
            for flow in sorted(self._workflows, key=lambda item: item.get("created", 0), reverse=True):
                row = _copy(flow)
                row["events"] = row.get("events", [])[-12:]
                rows.append(row)
            return rows

    def get(self, workflow_id: str) -> dict:
        with self._lock:
            self._ensure_loaded()
            flow = self._find(workflow_id)
            if flow is None:
                raise KeyError(workflow_id)
            return _copy(flow)

    def dataset_active(self, name: str) -> bool:
        with self._lock:
            self._ensure_loaded()
            return any(flow.get("name") == name and flow.get("status") in ACTIVE_STATUSES
                       for flow in self._workflows)

    def rename_dataset(self, old: str, new: str, *, old_trigger: str = "",
                       new_trigger: str = "") -> bool:
        with self._lock:
            self._ensure_loaded()
            changed = False
            for flow in self._workflows:
                if flow.get("name") != old:
                    continue
                flow["name"] = new
                config = flow.get("config")
                if isinstance(config, dict) and config.get("name") == old:
                    config["name"] = new
                if isinstance(config, dict) and (old_trigger or new_trigger):
                    raw = config.get("sample_prompts")
                    if raw is None:
                        raw = config.get("sample_prompt") or ""
                    prompts = [retarget_trigger(prompt, old_trigger, new_trigger)
                               for prompt in normalise_prompts(raw)]
                    if prompts:
                        config["sample_prompts"] = prompts
                        config["sample_prompt"] = "\n".join(prompts)
                changed = True
            if changed:
                self._save_locked()
            return changed

    # -- mutations ------------------------------------------------------
    def create(self, body: dict) -> dict:
        config = self._normalise_create(body)
        name = config["name"]
        with self._lock:
            self._ensure_loaded()
            active = next((flow for flow in self._workflows
                           if flow.get("name") == name and flow.get("status") in ACTIVE_STATUSES), None)
            if active:
                raise ValueError(f"数据集「{name}」已有活动工作流 {active['id']}")
            now = self._clock()
            flow = {
                "id": f"wf_{uuid.uuid4().hex[:10]}",
                "name": name,
                "mode": config["mode"],
                "status": "running",
                "current_step": "collect" if config["mode"] == "collect" else "review",
                "steps": [self._new_step(key, label) for key, label in STEP_DEFS],
                "config": config,
                "created": now,
                "updated": now,
                "error": "",
                "job_id": None,
                "dataset_job_id": None,
                "queue": {"test": None, "formal": None},
                "runtime_held": False,
                "started_modal": False,
                "modal_start_requested": False,
                "release_requested": False,
                "artifacts": [],
                "events": [],
                "flags": {
                    "caption_started": False, "normalized": False,
                    "upscaled": False, "needs_rebuild": False, "packed": False,
                },
                "links": self._links(name, flow_id=""),
            }
            flow["links"]["workflow"] = f"#/workflows/{flow['id']}"
            self._set_step(flow, "collect", "skipped", "使用已有数据集") \
                if config["mode"] == "existing" else None
            self._event(flow, "工作流已创建", step="collect")
            self._workflows.append(flow)
            self._save_locked()
            self.ensure_worker()
            return _copy(flow)

    def _normalise_create(self, body: dict) -> dict:
        name = str(body.get("name") or "").strip()
        if not name or not NAME_RE.fullmatch(name):
            raise ValueError("数据集名只允许字母、数字、下划线、连字符与中文")
        mode = str(body.get("mode") or "existing").strip()
        if mode not in {"existing", "collect"}:
            raise ValueError("mode 只能是 existing 或 collect")
        sources = body.get("sources") or []
        if isinstance(sources, str):
            sources = [{"name": item.strip(), "tags": body.get("tags", "")}
                       for item in sources.split(",") if item.strip()]
        normalised_sources = []
        for source in sources:
            if isinstance(source, str):
                source = {"name": source, "tags": body.get("tags", "")}
            if not isinstance(source, dict):
                continue
            source_name = str(source.get("name") or "").strip()
            tags = str(source.get("tags") or body.get("tags") or "").strip()
            if source_name and tags:
                normalised_sources.append({"name": source_name, "tags": tags})
        if mode == "collect" and not normalised_sources:
            raise ValueError("采集工作流至少需要一个数据源与标签")
        raw_prompts = body.get("sample_prompts")
        if raw_prompts is None:
            raw_prompts = body.get("sample_prompt")
        prompts = normalise_prompts(raw_prompts)
        return {
            "name": name,
            "mode": mode,
            "sources": normalised_sources,
            "limit": max(1, min(500, int(body.get("limit") or 30))),
            "ratings": str(body.get("ratings") or "g,s"),
            "min_size": max(1, int(body.get("min_size") or 512)),
            "caption_mode": str(body.get("caption_mode") or "long"),
            "trigger": str(body.get("trigger") or ""),
            "scheme": str(body.get("scheme") or ""),
            "preset": str(body.get("preset") or ""),
            "normalize": bool(body.get("normalize")),
            "upscale": bool(body.get("upscale")),
            "family": str(body.get("family") or "krea2"),
            "lora_name": str(body.get("lora_name") or name),
            "sample_prompt": "\n".join(prompts),
            "sample_prompts": prompts,
            "test_epochs": max(1, int(body.get("test_epochs") or 2)),
            "test_megapixels": str(body.get("test_megapixels") or "0.25"),
            "formal_epochs": max(1, int(body.get("formal_epochs") or 12)),
            "formal_megapixels": str(body.get("formal_megapixels") or "1.0"),
            "on_conflict": str(body.get("on_conflict") or "fail"),
            "repeats": max(1, int(body.get("repeats") or 10)),
            "batch_size": max(1, int(body.get("batch_size") or 1)),
            "tag_dropout": max(0.0, min(1.0, float(body.get("tag_dropout") or 0.0))),
            "no_shuffle": bool(body.get("no_shuffle")),
            "download_artifacts": body.get("download_artifacts") is not False,
            "confirm_spend": bool(body.get("confirm_spend")),
        }

    def resume(self, workflow_id: str, *, confirm_spend: bool = False) -> dict:
        with self._lock:
            self._ensure_loaded()
            flow = self._find(workflow_id)
            if flow is None:
                raise KeyError(workflow_id)
            if flow.get("status") in {"completed", "canceled"}:
                return _copy(flow)
            if confirm_spend:
                flow["config"]["confirm_spend"] = True
                self._event(flow, "已确认启动付费 GPU", step="modal")
            if flow.get("status") == "failed":
                raise ValueError("失败的工作流需要先 retry")
            flow["status"] = "running"
            self._save_locked()
        self.tick()
        return self.get(workflow_id)

    def approve_test(self, workflow_id: str, *, epochs: int | None = None,
                     megapixels: str = "", on_conflict: str = "fail") -> dict:
        with self._lock:
            self._ensure_loaded()
            flow = self._find(workflow_id)
            if flow is None:
                raise KeyError(workflow_id)
            if flow.get("status") != "waiting_test_approval":
                raise ValueError("工作流当前不在测试确认阶段")
            job_id = flow.get("queue", {}).get("test")
            if not job_id:
                raise ValueError("工作流没有测试训练任务")
            self._event(flow, "用户确认测试通过，安排正式训练", step="test_approval")
            self._approve_training(job_id, {
                "epochs": epochs, "megapixels": megapixels,
                "on_conflict": on_conflict,
            })
            self._save_locked()
        self.tick()
        return self.get(workflow_id)

    def cancel(self, workflow_id: str) -> dict:
        with self._lock:
            self._ensure_loaded()
            flow = self._find(workflow_id)
            if flow is None:
                raise KeyError(workflow_id)
            if flow.get("status") in {"completed", "canceled"}:
                return _copy(flow)
            for queue_id in (flow.get("queue", {}).get("test"),
                             flow.get("queue", {}).get("formal")):
                if queue_id:
                    try:
                        self._stop_training(queue_id)
                    except Exception:
                        pass
            self._release_hold(flow)
            if flow.get("started_modal"):
                try:
                    self._modal_stop()
                except Exception:
                    pass
            flow["status"] = "canceled"
            flow["updated"] = self._clock()
            self._event(flow, "工作流已取消", level="warning", step=flow.get("current_step"))
            self._save_locked()
            return _copy(flow)

    def retry(self, workflow_id: str) -> dict:
        with self._lock:
            self._ensure_loaded()
            flow = self._find(workflow_id)
            if flow is None:
                raise KeyError(workflow_id)
            if flow.get("status") != "failed":
                raise ValueError("只有失败的工作流可以重试")
            step = self._current_step(flow)
            if step is None:
                raise ValueError("工作流没有失败步骤")
            key = step["key"]
            test_id = flow.get("queue", {}).get("test")
            formal_id = flow.get("queue", {}).get("formal")
            if key == "test_train" and test_id:
                self._retry_training(test_id)
            elif key == "formal_train" and formal_id:
                self._retry_training(formal_id)
            elif key == "modal":
                flow["modal_start_requested"] = False
            elif key == "artifacts":
                flow["artifacts"] = []
                flow["artifact_attempts"] = 0
                flow["artifact_retry_at"] = 0
                try:
                    if self._modal_status().get("phase") != "ready":
                        self._step(flow, "modal").update({
                            "status": "pending", "detail": "", "action": "", "ended": None,
                        })
                        flow["modal_start_requested"] = False
                    elif not flow.get("runtime_held"):
                        self._hold_runtime(flow["id"], f"workflow {flow['name']}")
                        flow["runtime_held"] = True
                except Exception:
                    pass
            elif key == "dataset":
                flow["dataset_job_id"] = None
                flow["flags"].update({
                    "caption_started": False, "normalized": False,
                    "upscaled": False, "needs_rebuild": False, "packed": False,
                })
            elif key == "review" and flow["mode"] == "collect":
                flow["job_id"] = None
                self._step(flow, "collect").update({
                    "status": "pending", "detail": "", "action": "", "ended": None,
                })
            elif key == "release":
                flow["release_requested"] = False
            step.update({"status": "pending", "detail": "", "action": ""})
            flow["status"] = "running"
            flow["error"] = ""
            flow["updated"] = self._clock()
            self._event(flow, "重试失败步骤", step=key)
            self._save_locked()
        self.tick()
        return self.get(workflow_id)

    # -- reconciliation -------------------------------------------------
    def tick(self) -> None:
        with self._lock:
            self._ensure_loaded()
            changed = False
            for flow in self._workflows:
                if flow.get("status") not in ACTIVE_STATUSES:
                    continue
                try:
                    if self._advance(flow):
                        changed = True
                except Exception as exc:  # noqa: BLE001 - persisted for the UI
                    self._fail(flow, str(exc))
                    changed = True
            if changed:
                self._save_locked()

    def _advance(self, flow: dict) -> bool:
        changed = False
        for _ in range(20):
            step = self._current_step(flow)
            if step is None:
                flow["status"] = "completed"
                flow["_completed_at"] = self._clock()
                flow["current_step"] = "done"
                flow["updated"] = self._clock()
                self._event(flow, "工作流完成", step="release")
                return True
            if flow.get("status") in HUMAN_STATUSES:
                flow["status"] = "running"
            key = step["key"]
            before = (step["status"], step.get("detail"), flow["status"])
            if step["status"] == "pending":
                step["status"] = "running"
                step["started"] = step.get("started") or self._clock()
            self._dispatch(flow, key)
            self._refresh_current(flow)
            after = (step["status"], step.get("detail"), flow["status"])
            if before != after:
                changed = True
            if flow.get("status") in HUMAN_STATUSES or flow.get("status") in TERMINAL_STATUSES:
                break
            if step["status"] in {"running", "waiting", "failed"}:
                break
        flow["updated"] = self._clock()
        return changed

    def _dispatch(self, flow: dict, key: str) -> None:
        if key == "collect":
            self._advance_collect(flow)
        elif key == "review":
            self._advance_review(flow)
        elif key == "dataset":
            self._advance_dataset(flow)
        elif key == "modal":
            self._advance_modal(flow)
        elif key == "test_train":
            self._advance_test_train(flow)
        elif key == "test_approval":
            self._advance_test_approval(flow)
        elif key == "formal_train":
            self._advance_formal_train(flow)
        elif key == "artifacts":
            self._advance_artifacts(flow)
        elif key == "release":
            self._advance_release(flow)
        else:
            raise ValueError(f"未知工作流步骤 {key}")

    def _advance_collect(self, flow: dict) -> None:
        if flow["mode"] == "existing":
            self._set_step(flow, "collect", "skipped", "使用已有数据集")
            return
        if not flow.get("job_id"):
            config = flow["config"]
            job = self._create_job({
                "name": flow["name"],
                "sources": _copy(config["sources"]),
                "limit": config["limit"], "ratings": config["ratings"],
                "min_size": config["min_size"], "mode": config["caption_mode"],
                "trigger": config["trigger"], "scheme": config.get("scheme", ""),
                "preset": config["preset"],
                "safe": "strict", "upscale": config["upscale"],
            })
            flow["job_id"] = job.get("id")
            self._event(flow, f"采集任务已创建：{flow['job_id']}", step="collect")
        self._set_step(flow, "collect", "done", f"job {flow['job_id']}")

    def _advance_review(self, flow: dict) -> None:
        if flow["mode"] == "existing":
            state = self._dataset_state(flow["name"])
            if state and state.get("built") and int(state.get("images") or 0) > 0:
                self._set_step(flow, "review", "skipped", "已有已组装数据集")
                return
            if not flow.get("job_id"):
                job = self._find_job(flow["name"])
                if job:
                    flow["job_id"] = job.get("id")
            if not flow.get("job_id"):
                raise ValueError("数据集尚未组装，也没有可恢复的审核任务；请先在 Studio 完成审核")
        snapshot = {}
        if flow.get("job_id"):
            try:
                snapshot = self._job_status(flow["job_id"], 0)
            except KeyError:
                replacement = self._find_job(flow["name"])
                if replacement:
                    flow["job_id"] = replacement.get("id")
                    snapshot = replacement
        status = str(snapshot.get("status") or "")
        if status == "review":
            self._wait(flow, "review", "等待人工审核、裁剪与确认", "review")
            flow["status"] = "waiting_review"
        elif status == "done":
            self._set_step(flow, "review", "done", "人工审核已完成")
            if flow["mode"] == "collect":
                flow["flags"]["normalized"] = True
                flow["flags"]["upscaled"] = True
        elif status in {"queued", "running"}:
            self._set_step(flow, "review", "running", f"采集/审核流程 {status}")
        elif status == "error":
            raise ValueError(snapshot.get("error") or "采集任务失败")
        elif status == "canceled":
            raise ValueError("采集任务已取消")
        else:
            raise ValueError(f"未知采集任务状态：{status or 'missing'}")

    def _advance_dataset(self, flow: dict) -> None:
        if flow.get("dataset_job_id"):
            snapshot = self._job_status(flow["dataset_job_id"], 0)
            status = str(snapshot.get("status") or "")
            if status in {"queued", "running"}:
                self._set_step(flow, "dataset", "running", "数据阶段运行中")
                return
            if status == "error":
                raise ValueError(snapshot.get("error") or "数据阶段失败")
            if status != "done":
                raise ValueError(f"数据阶段状态异常：{status or 'missing'}")
            flow["dataset_job_id"] = None
            self._event(flow, "数据阶段完成", step="dataset")

        state = self._dataset_state(flow["name"])
        if not state or not state.get("built"):
            if flow["mode"] == "collect" and flow.get("job_id"):
                snap = self._job_status(flow["job_id"], 0)
                if snap.get("status") != "done":
                    self._set_step(flow, "dataset", "running", "等待流水线完成组装")
                    return
            raise ValueError("数据集尚未组装")
        images = int(state.get("images") or 0)
        captioned = int(state.get("captioned") or 0)
        if images <= 0:
            raise ValueError("数据集没有图片")
        if captioned < images:
            if flow["flags"]["caption_started"]:
                raise ValueError(f"打标仍未完成：{captioned}/{images}")
            result = self._stage(flow["name"], "caption",
                                 {"mode": flow["config"]["caption_mode"], "force": False})
            flow["flags"]["caption_started"] = True
            if result.get("job_id"):
                flow["dataset_job_id"] = result["job_id"]
                self._set_step(flow, "dataset", "running", "正在补齐 caption")
                return
        if flow["config"]["normalize"] and not flow["flags"]["normalized"]:
            self._stage(flow["name"], "normalize",
                        {"preset": flow["config"]["preset"], "force": False})
            flow["flags"]["normalized"] = True
            flow["flags"]["needs_rebuild"] = True
        if flow["config"]["upscale"] and not flow["flags"]["upscaled"]:
            result = self._stage(flow["name"], "upscale",
                                 {"preset": flow["config"]["preset"], "force": False})
            flow["flags"]["upscaled"] = True
            if result.get("job_id"):
                flow["dataset_job_id"] = result["job_id"]
                flow["flags"]["needs_rebuild"] = True
                self._set_step(flow, "dataset", "running", "正在放大图片")
                return
            flow["flags"]["needs_rebuild"] = result.get("needed", 0) > 0
        if flow["flags"]["needs_rebuild"]:
            self._rebuild(flow["name"], {"trigger": flow["config"]["trigger"]})
            flow["flags"]["needs_rebuild"] = False
            flow["flags"]["packed"] = False
        if not flow["flags"]["packed"]:
            self._stage(flow["name"], "pack", {
                "preset": flow["config"]["preset"],
                "repeats": flow["config"]["repeats"],
                "batch_size": flow["config"]["batch_size"],
                "tag_dropout": flow["config"]["tag_dropout"],
                "no_shuffle": flow["config"]["no_shuffle"],
            })
            flow["flags"]["packed"] = True
        self._set_step(flow, "dataset", "done",
                       f"{images} 张 · caption {captioned}/{images}")

    def _advance_modal(self, flow: dict) -> None:
        status = self._modal_status()
        phase = str(status.get("phase") or "unconfigured")
        if phase == "ready":
            if not flow.get("runtime_held"):
                self._hold_runtime(flow["id"], f"workflow {flow['name']}")
                flow["runtime_held"] = True
            self._set_step(flow, "modal", "done", status.get("detail") or "Fizgig 已就绪")
            return
        if phase in {"preparing", "deploying", "starting_fizgig", "stopping"}:
            self._set_step(flow, "modal", "running", status.get("detail") or "Modal 启动中")
            return
        if not status.get("configured"):
            raise ValueError("Modal 启动配置不完整，请先在训练队列完成启动配置")
        if phase == "error":
            raise ValueError(status.get("error") or status.get("detail") or "Modal 启动失败")
        if phase == "stopped" and flow.get("modal_start_requested"):
            raise ValueError(status.get("error") or "Modal 启动流程已停止")
        if not flow["config"].get("confirm_spend"):
            self._wait(flow, "modal", "启动 Fizgig 会占用付费 GPU，需要确认", "spend")
            flow["status"] = "waiting_spend"
            return
        if not flow.get("modal_start_requested"):
            self._modal_start()
            flow["modal_start_requested"] = True
            flow["started_modal"] = True
            self._event(flow, "已请求启动 Modal + Fizgig", step="modal")
            self._set_step(flow, "modal", "running", "正在部署 Modal 并启动 Fizgig")
            return
        self._set_step(flow, "modal", "running", status.get("detail") or "Modal 启动中")

    def _advance_test_train(self, flow: dict) -> None:
        if not flow.get("queue", {}).get("test"):
            config = flow["config"]
            job = self._enqueue_training({
                "name": flow["name"], "strategy": "test",
                "family": config["family"], "lora_name": config["lora_name"],
                "epochs": config["formal_epochs"],
                "megapixels": config["formal_megapixels"],
                "formal_epochs": config["formal_epochs"],
                "formal_megapixels": config["formal_megapixels"],
                "on_conflict": config.get("on_conflict") or "fail",
                "preset": config["preset"],
                "sample_prompt": config["sample_prompt"],
                "sample_prompts": config.get("sample_prompts") or [],
            })
            flow["queue"]["test"] = job.get("id")
            self._event(flow, f"测试训练已入队：{flow['queue']['test']}", step="test_train")
        job = self._queue_job(flow["queue"]["test"])
        status = str(job.get("status") or "missing")
        if status in {"queued", "uploading", "starting", "running"}:
            detail = "等待 Modal/Fizgig 就绪" if job.get("waiting_for_runtime") else "低分辨率测试训练中"
            self._set_step(flow, "test_train", "running", detail)
        elif status == "waiting_approval":
            self._set_step(flow, "test_train", "done", "测试训练完成")
        elif status in {"failed", "blocked", "stopped", "interrupted", "paused"}:
            raise ValueError(job.get("error") or f"测试训练状态：{status}")
        elif status in {"completed", "approved"}:
            self._set_step(flow, "test_train", "done", "测试训练完成")
        else:
            raise ValueError(f"测试训练状态异常：{status}")

    def _advance_test_approval(self, flow: dict) -> None:
        test_id = flow.get("queue", {}).get("test")
        test = self._queue_job(test_id)
        status = str(test.get("status") or "missing")
        if status == "waiting_approval":
            self._wait(flow, "test_approval", "查看测试样例，确认后才排正式训练", "test_approval")
            flow["status"] = "waiting_test_approval"
            return
        if status in {"approved", "completed"}:
            formal_id = test.get("approved_job")
            if not formal_id:
                formal = next((job for job in self._queue_jobs()
                               if job.get("parent_test") == test_id), None)
                formal_id = formal.get("id") if formal else None
            if not formal_id:
                raise ValueError("测试已通过，但正式训练没有进入队列")
            flow["queue"]["formal"] = formal_id
            self._set_step(flow, "test_approval", "done", "测试已通过")
            return
        if status in {"stopped", "failed", "blocked", "interrupted", "paused"}:
            raise ValueError(test.get("error") or f"测试状态：{status}")
        self._set_step(flow, "test_approval", "running", "等待测试完成")

    def _advance_formal_train(self, flow: dict) -> None:
        formal_id = flow.get("queue", {}).get("formal")
        if not formal_id:
            raise ValueError("正式训练任务不存在")
        job = self._queue_job(formal_id)
        status = str(job.get("status") or "missing")
        if status in {"queued", "uploading", "starting", "running"}:
            self._set_step(flow, "formal_train", "running", "正式高分辨率训练中")
        elif status == "completed":
            self._set_step(flow, "formal_train", "done", "正式训练完成")
        elif status in {"failed", "blocked", "stopped", "interrupted", "paused"}:
            raise ValueError(job.get("error") or f"正式训练状态：{status}")
        else:
            raise ValueError(f"正式训练状态异常：{status}")

    def _advance_artifacts(self, flow: dict) -> None:
        if not flow["config"].get("download_artifacts", True):
            self._set_step(flow, "artifacts", "skipped", "自动拉取已关闭")
            return
        if flow.get("artifacts"):
            self._set_step(flow, "artifacts", "done", f"{len(flow['artifacts'])} 个文件")
            return
        attempts = int(flow.get("artifact_attempts") or 0)
        retry_at = float(flow.get("artifact_retry_at") or 0)
        if retry_at and self._clock() < retry_at:
            self._set_step(flow, "artifacts", "running", "等待 Fizgig 输出文件落盘")
            return
        try:
            artifacts = self._download_outputs(flow)
        except Exception as exc:
            attempts += 1
            flow["artifact_attempts"] = attempts
            flow["artifact_retry_at"] = self._clock() + 5
            if attempts < 12:
                self._set_step(flow, "artifacts", "running",
                               f"等待训练输出（{attempts}/12）：{exc}")
                self._event(flow, f"产物暂不可用，稍后重试：{exc}",
                            level="warning", step="artifacts")
                return
            raise
        if not artifacts:
            raise ValueError("没有找到可下载的 .safetensors 产物")
        flow["artifacts"] = artifacts
        flow["artifact_attempts"] = 0
        flow["artifact_retry_at"] = 0
        self._set_step(flow, "artifacts", "done", f"已拉回 {len(artifacts)} 个文件")
        self._event(flow, f"LoRA 产物已归档到 data/train_outputs/{flow['id']}", step="artifacts")

    def _advance_release(self, flow: dict) -> None:
        if flow.get("runtime_held"):
            self._release_hold(flow)
        if not flow.get("started_modal"):
            self._set_step(flow, "release", "skipped", "使用已有 Modal，未由流程释放")
            return
        auto_stop = bool(self._modal_status().get("auto_stop", True))
        if not auto_stop:
            self._wait(flow, "release", "自动释放已关闭，需要手动停止 Modal", "release")
            flow["status"] = "waiting_release"
            return
        if not flow.get("release_requested"):
            self._modal_stop()
            flow["release_requested"] = True
            self._event(flow, "已请求停止 Modal，释放 GPU", step="release")
        status = self._modal_status()
        if status.get("phase") == "stopped":
            self._set_step(flow, "release", "done", "Modal 已停止，GPU 已释放")
        elif status.get("phase") == "error":
            raise ValueError(status.get("error") or "Modal 停止失败")
        else:
            self._set_step(flow, "release", "running", "正在停止 Modal")

    # -- helpers --------------------------------------------------------
    def _public(self, flow: dict) -> dict:
        return _copy(flow)

    @staticmethod
    def _links(name: str, flow_id: str) -> dict:
        project = quote(name, safe="")
        return {
            "project": f"#/project/{project}/curate",
            "review": f"#/project/{project}/curate",
            "train": f"#/project/{project}/train",
            "queue": "#/train",
            "workflow": f"#/workflows/{flow_id}" if flow_id else "",
        }

    def _event(self, flow: dict, message: str, *, level: str = "info",
               step: str | None = None) -> None:
        flow.setdefault("events", []).append({
            "ts": self._clock(), "level": level, "message": message,
            "step": step or flow.get("current_step") or "",
        })
        flow["events"] = flow["events"][-200:]

    def _set_step(self, flow: dict, key: str, status: str,
                  detail: str = "", action: str = "") -> None:
        step = self._step(flow, key)
        changed = step.get("status") != status
        step["status"] = status
        step["detail"] = detail
        step["action"] = action
        if status == "running" and not step.get("started"):
            step["started"] = self._clock()
        if status in {"done", "skipped", "failed"} and not step.get("ended"):
            step["ended"] = self._clock()
        if changed:
            self._event(flow, f"{step['label']}：{status}" + (f" · {detail}" if detail else ""),
                        step=key)

    def _wait(self, flow: dict, key: str, detail: str, action: str) -> None:
        self._set_step(flow, key, "waiting", detail, action)

    @staticmethod
    def _step(flow: dict, key: str) -> dict:
        step = next((item for item in flow.get("steps", []) if item.get("key") == key), None)
        if step is None:
            label = dict(STEP_DEFS).get(key, key)
            step = WorkflowManager._new_step(key, label)
            flow.setdefault("steps", []).append(step)
        return step

    def _current_step(self, flow: dict) -> dict | None:
        for step in flow.get("steps", []):
            if step.get("status") not in {"done", "skipped"}:
                return step
        return None

    def _refresh_current(self, flow: dict) -> None:
        step = self._current_step(flow)
        flow["current_step"] = step["key"] if step else "done"
        if step and step.get("status") == "failed":
            flow["status"] = "failed"
            flow["error"] = step.get("detail") or flow.get("error", "")

    def _fail(self, flow: dict, message: str) -> None:
        step = self._current_step(flow)
        if step:
            step.update({"status": "failed", "detail": message,
                         "action": "retry", "ended": self._clock()})
            flow["current_step"] = step["key"]
        flow["status"] = "failed"
        flow["error"] = message
        flow["updated"] = self._clock()
        self._event(flow, message, level="error", step=flow.get("current_step"))
        self._release_hold(flow)

    def _release_hold(self, flow: dict) -> None:
        if flow.get("runtime_held"):
            try:
                self._release_runtime(flow["id"])
            except Exception:
                pass
            flow["runtime_held"] = False

    @staticmethod
    def _queue_jobs_from(summary: dict | list) -> list[dict]:
        if isinstance(summary, dict):
            return list(summary.get("jobs") or [])
        return list(summary or [])

    def _queue_jobs(self) -> list[dict]:
        return self._queue_jobs_from(self._queue_summary())

    def _queue_job(self, job_id: str | None) -> dict:
        job = next((item for item in self._queue_jobs() if item.get("id") == job_id), None)
        if job is None:
            raise ValueError(f"训练队列项不存在：{job_id}")
        return job
