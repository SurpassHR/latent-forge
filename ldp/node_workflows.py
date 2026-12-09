"""Experimental node-based workflows with one Pi subagent per work node.

This is deliberately separate from :mod:`ldp.workflows` while the node
experiment is evaluated.  The legacy workflow state remains untouched when
``LDS_WORKFLOW_AGENTS`` is disabled.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import threading
import time
import uuid

from pathlib import Path
from typing import Any, Callable

from . import pi_config
from .pi_runtime import (
    PiRuntimeError,
    PiRuntimeProcess,
    default_runtime_entry,
    redact,
    resolve_node,
)


STATE_FILE = "workflows_agents.json"
ACTIVE_STATUSES = {
    "running", "waiting_review", "waiting_spend", "waiting_test_approval",
    "waiting_release", "waiting_human",
}
HUMAN_STATUSES = {
    "waiting_review", "waiting_spend", "waiting_test_approval",
    "waiting_release", "waiting_human",
}
TERMINAL_STATUSES = {"completed", "failed", "canceled"}
NODE_STATUSES = {
    "pending", "ready", "running", "waiting", "done", "failed", "skipped",
    "canceled",
}
GATES = {
    "review": "waiting_review",
    "spend": "waiting_spend",
    "test_approval": "waiting_test_approval",
    "release": "waiting_release",
}
KEY_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")
NAME_RE = re.compile(r"[A-Za-z0-9_\-\u4e00-\u9fff]{1,64}")

_READ_TOOLS = [
    "ldp_list_datasets", "ldp_dataset_detail", "ldp_presets", "ldp_schemes",
    "ldp_caption_status", "ldp_comfyui_status", "ldp_contact_sheet",
    "studio_status", "studio_list_datasets", "studio_list_jobs",
    "studio_job_status",
]

# Role policies are server-owned.  A planner can choose a role, never an
# arbitrary tool list; this keeps child agents from widening their own scope.
ROLE_CATALOG: dict[str, dict[str, Any]] = {
    "inspect": {
        "title": "检查现状",
        "tools": _READ_TOOLS,
        "guidance": "只做只读检查，确认数据集、任务和训练队列的当前状态。",
    },
    "collect": {
        "title": "采集与补齐",
        "tools": _READ_TOOLS + [
            "studio_create_job", "studio_review", "studio_reject_review",
            "studio_restore_review", "studio_refetch_review",
        ],
        "guidance": "创建或补齐采集任务，停在人工审核门；不要替用户审核。",
    },
    "review": {
        "title": "审核准备",
        "tools": _READ_TOOLS + [
            "studio_review", "studio_reject_review", "studio_restore_review",
        ],
        "guidance": "整理审核清单并等待用户在浏览器完成审核。",
    },
    "caption": {
        "title": "打标",
        "tools": _READ_TOOLS + [
            "studio_rerun_stage", "studio_i2i_state", "studio_i2i_caption",
            "ldp_caption", "ldp_caption_status", "ldp_dataset_detail",
        ],
        "guidance": "补齐或重跑 caption，检查覆盖率；不要改训练配置。",
    },
    "upscale": {
        "title": "放大",
        "tools": _READ_TOOLS + ["studio_rerun_stage", "ldp_upscale"],
        "guidance": "只处理需要放大的图片，确认产物和失败项。",
    },
    "build": {
        "title": "整理与组装",
        "tools": _READ_TOOLS + [
            "ldp_normalize", "ldp_build", "ldp_pack", "ldp_upscale",
            "studio_dataset_rebuild", "studio_i2i_build", "studio_rerun_stage",
        ],
        "guidance": "整理、组装并生成训练配置；不要启动训练。",
    },
    "dataset": {
        "title": "数据准备",
        "tools": _READ_TOOLS + [
            "ldp_caption", "ldp_caption_status", "ldp_normalize", "ldp_build",
            "ldp_pack", "ldp_upscale", "studio_rerun_stage",
            "studio_dataset_rebuild", "studio_i2i_caption", "studio_i2i_build",
            "studio_i2i_state",
        ],
        "guidance": "完成该节点目标所需的数据准备；不要启动付费 GPU。",
    },
    "train": {
        "title": "训练准备",
        "tools": _READ_TOOLS + [
            "studio_train_queue", "studio_train_samples",
            "studio_train_download_outputs", "studio_fizgig_status",
            "studio_fizgig_outputs", "studio_modal_status",
            "studio_fizgig_instance_list", "studio_fizgig_instance_activate",
            "studio_fizgig_instance_update", "studio_modal_config_update",
        ],
        "guidance": "准备或检查训练队列；需要付费或测试确认时返回 waiting 门禁。",
    },
    "verify": {
        "title": "验证产物",
        "tools": _READ_TOOLS + [
            "studio_train_samples", "studio_train_download_outputs",
            "studio_fizgig_outputs",
        ],
        "guidance": "只做验证，报告可复现的检查结论和产物位置。",
    },
    "custom_readonly": {
        "title": "只读任务",
        "tools": _READ_TOOLS,
        "guidance": "执行通用只读分析；不要修改数据集、队列或运行时。",
    },
}

GATE_EXTRA_TOOLS = {
    "spend": ["studio_modal_start", "studio_train_enqueue"],
    "test_approval": ["studio_train_approve"],
    "release": ["studio_modal_stop"],
}


def _now() -> float:
    return round(time.time(), 3)


def _copy(value: Any) -> Any:
    return copy.deepcopy(value)


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _event(flow: dict, message: str, *, step: str = "", level: str = "info") -> None:
    flow.setdefault("events", []).append({
        "ts": _now(), "level": level, "message": message, "step": step,
    })
    flow["events"] = flow["events"][-100:]


class NodeWorkflowError(RuntimeError):
    """A workflow-plan or node operation that can be shown to the user."""


class _NodeRunner:
    """One independent Pi sidecar for one workflow node."""

    def __init__(
        self,
        *,
        workflow: dict,
        node: dict,
        prompt: str,
        allowed_tools: list[str],
        model: dict | None,
        root: Path,
        data_dir: Path,
        runtime_entry: Path,
        node_binary: str,
        studio_url: str,
        on_event: Callable[[dict], None],
        on_exit: Callable[[str], None],
    ):
        self.workflow = workflow
        self.node = node
        self.prompt_text = prompt
        self.allowed_tools = allowed_tools
        self.model = model
        self.root = Path(root)
        self.data_dir = Path(data_dir)
        self.runtime_entry = Path(runtime_entry)
        self.node_binary = node_binary
        self.studio_url = studio_url
        self.on_event = on_event
        self.on_exit = on_exit
        self.process: PiRuntimeProcess | None = None
        self.result: dict | None = None
        self._started = False
        self._finished = False
        self._lock = threading.Lock()

    @property
    def key(self) -> tuple[str, str]:
        return str(self.workflow["id"]), str(self.node["id"])

    def start(self) -> None:
        raw = f"wfn_{self.workflow['id']}_{self.node['id']}_a{self.node['attempts']}"
        digest = hashlib.sha256(raw.encode()).hexdigest()[:20]
        child_id = f"wfn_{digest}"
        workspace = self.data_dir / "agent" / "workspaces" / child_id
        workspace.mkdir(parents=True, exist_ok=True)
        state_file = self.data_dir / "agent" / "pi_sessions" / f"{child_id}.json"
        state_file.parent.mkdir(parents=True, exist_ok=True)
        agent_dir = pi_config.ensure_runtime_config(self.data_dir)
        self.process = PiRuntimeProcess(
            session_id=child_id,
            workspace=workspace,
            project_root=self.root,
            agent_dir=agent_dir,
            runtime_entry=self.runtime_entry,
            node=self.node_binary,
            system_prompt=_node_system_prompt(self.workflow, self.node),
            studio_url=self.studio_url,
            data_dir=self.data_dir,
            state_file=state_file,
            model=self.model,
            allowed_tools=self.allowed_tools,
            workflow_node={
                "workflow_id": self.workflow["id"],
                "node_id": self.node["id"],
                "role": self.node["role"],
                "attempt": self.node["attempts"],
            },
            on_event=self._on_process_event,
            on_exit=self._on_process_exit,
        )
        self.process.start()

    def _on_process_event(self, event: dict) -> None:
        kind = str(event.get("type") or "")
        if kind == "workflow_node_result":
            result = event.get("result") if isinstance(event.get("result"), dict) else {}
            with self._lock:
                self.result = _jsonable(result)
        if kind == "settled":
            self._finish("settled")
            return
        self.on_event(event)
        if kind == "ready" and not self._started:
            self._started = True
            try:
                self.process.prompt(f"node-{self.node['attempts']}", self.prompt_text)
            except Exception as exc:  # noqa: BLE001
                self.on_event({
                    "type": "error",
                    "message": f"子代理启动 prompt 失败：{redact(exc)}",
                })
                self._finish("error")
        elif kind == "settled":
            self._finish("settled")

    def _on_process_exit(self, reason: str) -> None:
        if not self._finished:
            self.on_event({"type": "error", "message": f"子代理进程退出：{reason}"})
            self._finish("exit")

    def _finish(self, reason: str) -> None:
        with self._lock:
            if self._finished:
                return
            self._finished = True
        self.on_event({"type": "runner_finished", "reason": reason,
                       "result": _copy(self.result) if self.result else None})
        threading.Thread(target=self._shutdown, daemon=True).start()

    def _shutdown(self) -> None:
        if self.process is not None:
            try:
                self.process.shutdown(timeout=0.8)
            except Exception:
                try:
                    self.process.terminate()
                except Exception:
                    pass

    def abort(self) -> None:
        with self._lock:
            self._finished = True
        if self.process is not None:
            try:
                self.process.abort()
                self.process.shutdown(timeout=0.8)
            except Exception:
                try:
                    self.process.terminate()
                except Exception:
                    pass


class NodeWorkflowManager:
    """Persist and execute a node DAG; one child Pi session per node."""

    def __init__(
        self,
        state_path: Callable[[], Path],
        *,
        root: Path,
        data_dir: Callable[[], Path],
        studio_url: str = "http://127.0.0.1:8000",
        model_provider: Callable[[], dict | None] | None = None,
        runner_factory: Callable[..., _NodeRunner] | None = None,
        max_concurrency: int = 2,
        autostart: bool = True,
        interval: float = 1.0,
    ):
        self._state_path = state_path
        self.root = Path(root).resolve()
        self._data_dir = data_dir
        self.studio_url = studio_url
        self._model_provider = model_provider or (lambda: None)
        self._runner_factory = runner_factory or _NodeRunner
        self._max_concurrency = max(1, int(max_concurrency))
        self._interval = max(0.2, float(interval))
        self._autostart = autostart
        self._lock = threading.RLock()
        self._workflows: list[dict] = []
        self._runners: dict[tuple[str, str], Any] = {}
        self._starting: set[tuple[str, str]] = set()
        self._loaded_path = ""
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # -- storage ---------------------------------------------------------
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
        rows = data.get("workflows") if isinstance(data, dict) else None
        self._workflows = rows if isinstance(rows, list) else []
        for flow in self._workflows:
            self._normalise_flow(flow)
            self._refresh(flow, save=False)

    def _normalise_flow(self, flow: dict) -> None:
        flow.setdefault("nodes", [])
        flow.setdefault("events", [])
        flow.setdefault("artifacts", [])
        flow.setdefault("links", {})
        flow.setdefault("config", {})
        flow.setdefault("queue", {})
        flow.setdefault("current_nodes", [])
        for node in flow["nodes"]:
            node.setdefault("status", "pending")
            node.setdefault("gate", "")
            node.setdefault("gate_approved", "")
            node.setdefault("result", {})
            node.setdefault("agent_messages", [])
            node.setdefault("agent", {})
            node.setdefault("input", {})
            node.setdefault("output", {})
            node.setdefault("attempts", 0)
            node.setdefault("error", "")
            node.setdefault("depends_on", [])
            node.setdefault("policy", {})
            node["agent"].setdefault("status", "idle")
            if node.get("status") == "running":
                node["status"] = "failed"
                node["agent"]["status"] = "failed"
                node["error"] = "服务重启，节点子代理已中断"

    def _save_locked(self) -> None:
        path = self._path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps({"schema": 1, "workflows": self._workflows},
                                   ensure_ascii=False, indent=1) + "\n")
        temp.replace(path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _find(self, workflow_id: str) -> dict | None:
        return next((flow for flow in self._workflows
                     if flow.get("id") == workflow_id), None)

    def _find_node(self, flow: dict, node_id: str) -> dict | None:
        return next((node for node in flow.get("nodes", [])
                     if node.get("id") == node_id), None)

    # -- public reads ----------------------------------------------------
    def list(self) -> list[dict]:
        with self._lock:
            self._ensure_loaded()
            rows = [self._view(flow) for flow in sorted(
                self._workflows, key=lambda item: item.get("created", 0), reverse=True)]
            return rows

    def get(self, workflow_id: str) -> dict:
        with self._lock:
            self._ensure_loaded()
            flow = self._find(workflow_id)
            if flow is None:
                raise KeyError(workflow_id)
            return self._view(flow)

    def _view(self, flow: dict) -> dict:
        row = _copy(flow)
        row["steps"] = [{
            "key": node["key"],
            "label": node["title"],
            "status": _step_status(node["status"]),
            "detail": node.get("detail") or (
                node.get("result", {}).get("summary", "")
                if isinstance(node.get("result"), dict) else ""),
            "action": node.get("gate") or "",
            "started": node.get("agent", {}).get("started"),
            "ended": node.get("agent", {}).get("ended"),
        } for node in row.get("nodes", [])]
        row["current_step"] = _current_step(row)
        row["links"] = {**row.get("links", {}),
                        "workflow": f"#/workflows/{row['id']}"}
        row["queue"] = row.get("queue") or {}
        return row

    # -- plan creation ---------------------------------------------------
    def create_plan(self, body: dict) -> dict:
        plan = self._normalise_plan(body)
        with self._lock:
            self._ensure_loaded()
            active = next((flow for flow in self._workflows
                           if flow.get("name") == plan["name"]
                           and flow.get("status") in ACTIVE_STATUSES), None)
            if active:
                raise NodeWorkflowError(
                    f"数据集「{plan['name']}」已有活动工作流 {active['id']}")
            now = _now()
            flow = {
                "id": f"wfg_{uuid.uuid4().hex[:10]}",
                "schema": 2,
                "name": plan["name"],
                "goal": plan["goal"],
                "template": plan["template"],
                "mode": plan.get("mode") or "existing",
                "status": "running",
                "current_step": "",
                "current_nodes": [],
                "nodes": plan["nodes"],
                "config": plan["config"],
                "origin_session_id": plan.get("origin_session_id") or "",
                "created": now,
                "updated": now,
                "error": "",
                "events": [],
                "artifacts": [],
                "queue": {},
                "links": {"workflow": ""},
            }
            _event(flow, "节点工作流已创建")
            self._refresh(flow, save=False)
            self._workflows.append(flow)
            self._save_locked()
            self.ensure_worker()
        self.tick()
        return self.get(flow["id"])

    def _normalise_plan(self, body: dict) -> dict:
        goal = str(body.get("goal") or "").strip()
        name = str(body.get("name") or "").strip()
        if not name:
            name = "workflow"
        if not NAME_RE.fullmatch(name):
            raise NodeWorkflowError("工作流名称只允许字母、数字、下划线、连字符与中文")
        if not goal:
            raise NodeWorkflowError("工作流目标不能为空")
        template = str(body.get("template") or "custom").strip()
        raw_nodes = body.get("nodes")
        if not isinstance(raw_nodes, list) or not raw_nodes:
            if template != "dataset_pipeline":
                raise NodeWorkflowError("自定义工作流至少需要一个节点")
            raw_nodes = _dataset_template()
        nodes = []
        keys: set[str] = set()
        for index, raw in enumerate(raw_nodes[:16]):
            if not isinstance(raw, dict):
                raise NodeWorkflowError(f"节点 {index + 1} 格式无效")
            role = str(raw.get("role") or "").strip()
            if role not in ROLE_CATALOG:
                raise NodeWorkflowError(f"未知节点角色：{role or '(empty)'}")
            key = str(raw.get("key") or role).strip()
            if not KEY_RE.fullmatch(key):
                raise NodeWorkflowError(f"节点 key 无效：{key}")
            if key in keys:
                raise NodeWorkflowError(f"节点 key 重复：{key}")
            keys.add(key)
            gate = str(raw.get("gate") or "").strip()
            if gate and gate not in GATES:
                raise NodeWorkflowError(f"节点 {key} 的门禁无效：{gate}")
            policy = ROLE_CATALOG[role]
            nodes.append({
                "id": f"n_{uuid.uuid4().hex[:8]}",
                "key": key,
                "role": role,
                "title": str(raw.get("title") or policy["title"]).strip()[:120],
                "kind": "agent",
                "status": "pending",
                "depends_on": [str(item) for item in (raw.get("depends_on") or [])],
                "gate": gate,
                "gate_approved": "",
                "input": _jsonable(raw.get("input") or {}),
                "output": {},
                "result": {},
                "error": "",
                "attempts": 0,
                "agent_messages": [],
                "agent": {"status": "idle", "started": None, "ended": None},
                "policy": {
                    "allowed_tools": list(policy["tools"]),
                    "max_turns": 8,
                    "timeout_seconds": 1800,
                },
            })
        by_key = {node["key"]: node for node in nodes}
        for node in nodes:
            missing = [key for key in node["depends_on"] if key not in by_key]
            if missing:
                raise NodeWorkflowError(
                    f"节点 {node['key']} 依赖不存在的节点：{', '.join(missing)}")
            if node["key"] in node["depends_on"]:
                raise NodeWorkflowError(f"节点 {node['key']} 不能依赖自己")
        _assert_acyclic(nodes)
        config = _jsonable(body.get("config") or {})
        if template == "dataset_pipeline":
            config.setdefault("name", name)
        return {
            "name": name,
            "goal": goal[:4000],
            "template": template,
            "mode": str(body.get("mode") or "existing"),
            "nodes": nodes,
            "config": config,
            "origin_session_id": str(body.get("origin_session_id") or ""),
        }

    # -- gates / retry / cancel -----------------------------------------
    def release_gate(self, workflow_id: str, node_id: str,
                     *, decision: str = "approve") -> dict:
        with self._lock:
            self._ensure_loaded()
            flow = self._find(workflow_id)
            if flow is None:
                raise KeyError(workflow_id)
            node = self._find_node(flow, node_id)
            if node is None:
                raise KeyError(node_id)
            if node.get("status") != "waiting" or not node.get("gate"):
                raise NodeWorkflowError("该节点当前不在人工门禁")
            gate = node["gate"]
            if decision == "reject":
                node["status"] = "failed"
                node["error"] = f"用户拒绝了 {gate} 门禁"
                node["gate"] = ""
                flow["status"] = "failed"
                flow["error"] = node["error"]
                _event(flow, node["error"], step=node["key"], level="error")
            else:
                node["gate_approved"] = gate
                node["gate"] = ""
                node["status"] = "pending"
                node["error"] = ""
                node["agent"]["status"] = "idle"
                _event(flow, f"用户批准 {gate} 门禁", step=node["key"])
                flow["status"] = "running"
                flow["error"] = ""
            flow["updated"] = _now()
            self._refresh(flow, save=False)
            self._save_locked()
        self.tick()
        return self.get(workflow_id)

    def retry_node(self, workflow_id: str, node_id: str) -> dict:
        with self._lock:
            self._ensure_loaded()
            flow = self._find(workflow_id)
            if flow is None:
                raise KeyError(workflow_id)
            node = self._find_node(flow, node_id)
            if node is None:
                raise KeyError(node_id)
            if node.get("status") not in {"failed", "canceled"}:
                raise NodeWorkflowError("只有失败或取消的节点可以重试")
            node["status"] = "pending"
            node["error"] = ""
            node["result"] = {}
            node["agent"]["status"] = "idle"
            flow["status"] = "running"
            flow["error"] = ""
            _event(flow, "重试节点", step=node["key"])
            self._refresh(flow, save=False)
            self._save_locked()
        self.tick()
        return self.get(workflow_id)

    def cancel(self, workflow_id: str) -> dict:
        with self._lock:
            self._ensure_loaded()
            flow = self._find(workflow_id)
            if flow is None:
                raise KeyError(workflow_id)
            if flow.get("status") in TERMINAL_STATUSES:
                return self._view(flow)
            flow["status"] = "canceled"
            flow["updated"] = _now()
            for node in flow["nodes"]:
                if node["status"] in {"running", "waiting", "ready"}:
                    node["status"] = "canceled"
                    node["agent"]["status"] = "canceled"
            _event(flow, "工作流已取消", level="warning")
            runners = [runner for (wid, _nid), runner in self._runners.items()
                       if wid == workflow_id]
            for key in [key for key in self._runners if key[0] == workflow_id]:
                self._runners.pop(key, None)
            self._save_locked()
        for runner in runners:
            try:
                runner.abort()
            except Exception:
                pass
        return self.get(workflow_id)

    def retry_failed(self, workflow_id: str) -> dict:
        with self._lock:
            self._ensure_loaded()
            flow = self._find(workflow_id)
            if flow is None:
                raise KeyError(workflow_id)
            failed = next((node for node in flow["nodes"]
                           if node["status"] == "failed"), None)
            if failed is None:
                raise NodeWorkflowError("没有失败节点")
            node_id = failed["id"]
        return self.retry_node(workflow_id, node_id)

    def resume(self, workflow_id: str, *, confirm_spend: bool = False) -> dict:
        with self._lock:
            self._ensure_loaded()
            flow = self._find(workflow_id)
            if flow is None:
                raise KeyError(workflow_id)
            node = next((item for item in flow["nodes"]
                         if item.get("status") == "waiting" and item.get("gate")), None)
        if node is None:
            return self.get(workflow_id)
        if node["gate"] == "spend" and not confirm_spend:
            raise NodeWorkflowError("启动付费 GPU 需要 confirm_spend=true")
        return self.release_gate(workflow_id, node["id"])

    # -- scheduler -------------------------------------------------------
    def ensure_worker(self) -> None:
        if not self._autostart:
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="lds-node-workflows", daemon=True)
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
        with self._lock:
            self._ensure_loaded()
            for flow in self._workflows:
                if flow.get("status") not in {"running"}:
                    continue
                self._expire_nodes(flow)
                ready = self._ready_nodes(flow)
                for node in ready:
                    if len(self._runners) + len(self._starting) >= self._max_concurrency:
                        break
                    key = (flow["id"], node["id"])
                    if key in self._runners or key in self._starting:
                        continue
                    self._start_node(flow, node)
            if self._runners or self._starting:
                self._save_locked()

    def _expire_nodes(self, flow: dict) -> None:
        now = _now()
        for node in flow["nodes"]:
            if node.get("status") != "running":
                continue
            started = float(node.get("agent", {}).get("started") or 0)
            timeout = float((node.get("policy") or {}).get("timeout_seconds") or 1800)
            if not started or now - started <= timeout:
                continue
            key = (flow["id"], node["id"])
            runner = self._runners.pop(key, None)
            if runner is not None:
                try:
                    runner.abort()
                except Exception:
                    pass
            node["status"] = "failed"
            node["agent"]["status"] = "failed"
            node["agent"]["ended"] = now
            node["error"] = f"节点超时（{int(timeout)} 秒）"
            _event(flow, node["error"], step=node["key"], level="error")
            self._refresh(flow, save=False)

    def _ready_nodes(self, flow: dict) -> list[dict]:
        done = {
            node["key"] for node in flow["nodes"]
            if node["status"] in {"done", "skipped"}
        }
        return [
            node for node in flow["nodes"]
            if node["status"] == "pending"
            and all(key in done for key in node.get("depends_on", []))
        ]

    def _start_node(self, flow: dict, node: dict) -> None:
        key = (flow["id"], node["id"])
        self._starting.add(key)
        node["attempts"] = int(node.get("attempts") or 0) + 1
        node["status"] = "running"
        node["agent"]["status"] = "starting"
        node["agent"]["started"] = _now()
        node["agent"]["ended"] = None
        node["agent_messages"] = []
        _event(flow, f"启动子代理 {node['title']}", step=node["key"])
        allowed = _allowed_tools(node)
        prompt = _node_prompt(flow, node, allowed)
        model = self._model_provider()
        try:
            runner = self._runner_factory(
                workflow=flow,
                node=node,
                prompt=prompt,
                allowed_tools=allowed,
                model=model,
                root=self.root,
                data_dir=self._data_dir(),
                runtime_entry=default_runtime_entry(self.root),
                node_binary=resolve_node() or "",
                studio_url=self.studio_url,
                on_event=lambda event: self._runner_event(key, event),
                on_exit=lambda reason: self._runner_event(
                    key, {"type": "runner_exit", "reason": reason}),
            )
            self._runners[key] = runner
            runner.start()
        except Exception as exc:  # noqa: BLE001
            self._runners.pop(key, None)
            node["status"] = "failed"
            node["error"] = redact(exc)
            node["agent"]["status"] = "failed"
            node["agent"]["ended"] = _now()
            _event(flow, f"子代理启动失败：{redact(exc)}",
                   step=node["key"], level="error")
            self._refresh(flow, save=False)
        finally:
            self._starting.discard(key)

    def _runner_event(self, key: tuple[str, str], event: dict) -> None:
        kind = str(event.get("type") or "")
        with self._lock:
            flow = self._find(key[0])
            if flow is None:
                return
            node = self._find_node(flow, key[1])
            if node is None:
                return
            if kind == "ready":
                node["agent"]["status"] = "running"
                node["agent"]["started"] = node["agent"].get("started") or _now()
                _event(flow, "子代理已就绪", step=node["key"])
            elif kind in {"assistant_message", "thinking", "tool_start", "tool_end"}:
                _append_agent_message(node, event)
            elif kind == "workflow_node_result":
                result = event.get("result") if isinstance(event.get("result"), dict) else {}
                node["result"] = _jsonable(result)
            elif kind == "error":
                _append_agent_message(node, event)
                node["error"] = str(event.get("message") or "子代理执行失败")
            elif kind in {"settled", "runner_finished", "runner_exit"}:
                if node.get("status") != "running":
                    self._runners.pop(key, None)
                    return
                result = node.get("result") if isinstance(node.get("result"), dict) else {}
                if kind == "runner_finished" and event.get("result") and not result:
                    result = event["result"]
                    node["result"] = _jsonable(result)
                self._finalize_node(flow, node, result, kind, event)
                self._runners.pop(key, None)
            self._refresh(flow, save=False)
            self._save_locked()

    def _finalize_node(self, flow: dict, node: dict, result: dict,
                       kind: str, event: dict) -> None:
        node["agent"]["ended"] = _now()
        if not result:
            node["status"] = "failed"
            node["error"] = (
                str(event.get("message") or "子代理未提交 workflow_node_result")
                if kind == "error" else "子代理未提交结构化结果")
            node["agent"]["status"] = "failed"
            _event(flow, f"节点失败：{node['error']}", step=node["key"],
                   level="error")
            self._refresh(flow, save=False)
            return
        status = str(result.get("status") or "failed")
        summary = str(result.get("summary") or "").strip()
        node["result"] = _jsonable(result)
        node["output"] = _jsonable(result.get("artifacts") or [])
        node["detail"] = summary[:1000]
        if status == "done":
            node["status"] = "done"
            node["error"] = ""
            node["agent"]["status"] = "done"
            _event(flow, f"节点完成：{summary or node['title']}", step=node["key"])
        elif status == "waiting":
            gate = str(result.get("gate") or node.get("gate") or "").strip()
            if not gate:
                node["status"] = "failed"
                node["error"] = "子代理返回 waiting，但没有指定人工门禁"
                node["agent"]["status"] = "failed"
                _event(flow, node["error"], step=node["key"], level="error")
                return
            node["status"] = "waiting"
            node["gate"] = gate
            node["agent"]["status"] = "waiting"
            _event(flow, f"节点等待人工门禁：{node['gate'] or '继续'}",
                   step=node["key"], level="warning")
        else:
            node["status"] = "failed"
            node["error"] = summary or str(result.get("error") or "节点执行失败")
            node["agent"]["status"] = "failed"
            _event(flow, f"节点失败：{node['error']}", step=node["key"],
                   level="error")
        self._refresh(flow, save=False)

    def _refresh(self, flow: dict, *, save: bool = True) -> None:
        waiting = [node for node in flow["nodes"]
                   if node["status"] == "waiting" and node.get("gate")]
        failed = [node for node in flow["nodes"] if node["status"] == "failed"]
        running = [node for node in flow["nodes"] if node["status"] == "running"]
        if waiting:
            gate = waiting[0].get("gate")
            flow["status"] = GATES.get(gate, "waiting_human")
        elif failed:
            flow["status"] = "failed"
            flow["error"] = failed[0].get("error") or "节点执行失败"
        elif running:
            flow["status"] = "running"
        elif all(node["status"] in {"done", "skipped"} for node in flow["nodes"]):
            flow["status"] = "completed"
        else:
            flow["status"] = "running"
        current = [node["key"] for node in flow["nodes"]
                   if node["status"] in {"running", "waiting"}]
        flow["current_nodes"] = current
        if current:
            flow["current_step"] = current[0]
        elif flow["status"] == "completed":
            flow["current_step"] = "done"
        else:
            flow["current_step"] = next(
                (node["key"] for node in flow["nodes"] if node["status"] == "pending"),
                "done")
        artifacts = []
        for node in flow["nodes"]:
            for art in node.get("output") or []:
                if isinstance(art, dict) and art not in artifacts:
                    artifacts.append(art)
        flow["artifacts"] = artifacts
        flow["updated"] = _now()
        if save:
            self._save_locked()

    def close_all(self) -> None:
        with self._lock:
            runners = list(self._runners.values())
            self._runners.clear()
        for runner in runners:
            try:
                runner.abort()
            except Exception:
                pass


def _assert_acyclic(nodes: list[dict]) -> None:
    by_key = {node["key"]: node for node in nodes}
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(key: str):
        if key in done:
            return
        if key in visiting:
            raise NodeWorkflowError(f"工作流存在循环依赖：{key}")
        visiting.add(key)
        for dep in by_key[key].get("depends_on", []):
            visit(dep)
        visiting.remove(key)
        done.add(key)

    for key in by_key:
        visit(key)


def _dataset_template() -> list[dict]:
    return [
        {"key": "inspect", "role": "inspect", "title": "检查现状"},
        {"key": "collect", "role": "collect", "title": "采集与补齐",
         "depends_on": ["inspect"], "gate": "review"},
        {"key": "dataset", "role": "dataset", "title": "数据准备",
         "depends_on": ["collect"]},
        {"key": "train", "role": "train", "title": "训练准备",
         "depends_on": ["dataset"], "gate": "test_approval"},
        {"key": "verify", "role": "verify", "title": "验证产物",
         "depends_on": ["train"]},
    ]


def _allowed_tools(node: dict) -> list[str]:
    tools = list((node.get("policy") or {}).get("allowed_tools") or [])
    approved = str(node.get("gate_approved") or "")
    for extra in GATE_EXTRA_TOOLS.get(approved, []):
        if extra not in tools:
            tools.append(extra)
    return tools


def _step_status(status: str) -> str:
    return {
        "pending": "pending", "ready": "pending", "running": "running",
        "waiting": "waiting", "done": "done", "skipped": "skipped",
        "failed": "failed", "canceled": "failed",
    }.get(status, "pending")


def _current_step(flow: dict) -> str:
    current = flow.get("current_nodes") or []
    if current:
        return str(current[0])
    if all(node["status"] in {"done", "skipped"} for node in flow.get("nodes", [])):
        return "done"
    return next((node["key"] for node in flow.get("nodes", [])
                 if node["status"] in {"pending", "failed"}), "done")


def _append_agent_message(node: dict, event: dict) -> None:
    kind = str(event.get("type") or "")
    message: dict[str, Any] = {"ts": _now()}
    if kind == "assistant_message":
        message.update({"role": "assistant", "text": str(event.get("text") or "")})
    elif kind == "thinking":
        message.update({"role": "thinking", "text": str(event.get("text") or "")})
    elif kind == "tool_start":
        message.update({
            "role": "tool", "tool": str(event.get("tool") or ""),
            "status": "in_progress", "arguments": _jsonable(event.get("arguments") or {}),
        })
    elif kind == "tool_end":
        message.update({
            "role": "tool", "tool": str(event.get("tool") or ""),
            "status": "failed" if event.get("is_error") else "completed",
            "preview": str(event.get("preview") or ""),
        })
    elif kind == "error":
        message.update({"role": "error", "text": str(event.get("message") or "")})
    else:
        return
    if not message.get("text") and not message.get("tool"):
        return
    node.setdefault("agent_messages", []).append(message)
    node["agent_messages"] = node["agent_messages"][-80:]


def _node_system_prompt(flow: dict, node: dict) -> str:
    role = node["role"]
    policy = ROLE_CATALOG[role]
    approved = str(node.get("gate_approved") or "")
    return f"""你是 Latent Forge 的工作流节点子代理。

工作流：{flow['id']}（{flow['name']}）
节点：{node['id']} / {node['key']} · {node['title']}
角色：{role}

节点目标：
{policy['guidance']}

约束：
- 你只负责这一个节点，不负责全局规划，也不能创建工作流或再委派子代理。
- 只能调用当前允许的 MCP 工具；不要尝试审批人工门禁、启动未授权的付费 GPU、
  停止资源或修改工作流状态。
- 允许的人工门禁：{node.get('gate') or '无'}。
- 当前门禁批准状态：{approved or '未批准'}。
- 需要人工决定时，不要假装完成；提交 status="waiting" 并设置 gate。
- 完成、等待或失败时，必须调用 workflow_node_result 恰好一次。
- 结果要简洁、可验证；不要输出密钥、令牌或大段无关日志。
- 用中文简要汇报。
""".strip()


def _node_prompt(flow: dict, node: dict, allowed_tools: list[str]) -> str:
    upstream = [
        {
            "key": other["key"],
            "title": other["title"],
            "result": other.get("result") or {},
        }
        for other in flow["nodes"]
        if other["key"] in node.get("depends_on", [])
    ]
    payload = {
        "workflow_goal": flow.get("goal", ""),
        "workflow_name": flow.get("name", ""),
        "node": {
            "key": node["key"],
            "title": node["title"],
            "role": node["role"],
            "gate": node.get("gate", ""),
            "gate_approved": node.get("gate_approved", ""),
            "input": node.get("input", {}),
        },
        "upstream": upstream,
        "allowed_tools": allowed_tools,
        "previous_result": node.get("result") or {},
    }
    return (
        "执行这个工作流节点。完成时调用 workflow_node_result。\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )
