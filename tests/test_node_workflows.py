"""Experimental DAG workflows backed by per-node child agents."""

import json

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.node_workflows import NodeWorkflowError, NodeWorkflowManager


class FakeRunner:
    starts: list[tuple[str, str, list[str]]] = []
    results: dict[str, list[dict]] = {}

    def __init__(self, **kwargs):
        self.workflow = kwargs["workflow"]
        self.node = kwargs["node"]
        self.allowed_tools = kwargs["allowed_tools"]
        self.on_event = kwargs["on_event"]
        self.aborted = False

    def start(self):
        self.__class__.starts.append((self.workflow["id"], self.node["key"],
                                      list(self.allowed_tools)))
        answers = self.__class__.results.get(self.node["key"], [])
        index = min(self.node["attempts"] - 1, max(0, len(answers) - 1))
        answer = answers[index] if answers else {"status": "done", "summary": "ok"}
        self.on_event({"type": "ready"})
        self.on_event({
            "type": "workflow_node_result",
            "result": answer,
        })
        self.on_event({
            "type": "runner_finished",
            "reason": "fake",
            "result": answer,
        })

    def abort(self):
        self.aborted = True


@pytest.fixture(autouse=True)
def reset_fake_runner():
    FakeRunner.starts = []
    FakeRunner.results = {}
    yield


@pytest.fixture()
def manager(tmp_path):
    return NodeWorkflowManager(
        lambda: tmp_path / "workflows_agents.json",
        root=tmp_path,
        data_dir=lambda: tmp_path,
        runner_factory=FakeRunner,
        max_concurrency=1,
        autostart=False,
    )


def plan_body(**overrides):
    body = {
        "goal": "检查并整理数据",
        "name": "demo",
        "template": "custom",
        "nodes": [
            {"key": "inspect", "role": "inspect", "title": "检查"},
            {"key": "verify", "role": "verify", "title": "验证",
             "depends_on": ["inspect"]},
        ],
    }
    body.update(overrides)
    return body


def drain(manager, rounds=8):
    for _ in range(rounds):
        manager.tick()


def test_plan_runs_nodes_in_dependency_order(manager):
    flow = manager.create_plan(plan_body())
    drain(manager)

    current = manager.get(flow["id"])
    assert current["status"] == "completed"
    assert [node["status"] for node in current["nodes"]] == ["done", "done"]
    assert [item[1] for item in FakeRunner.starts] == ["inspect", "verify"]
    assert current["current_step"] == "done"
    assert current["steps"][0]["key"] == "inspect"


def test_human_gate_blocks_dependents_until_released(manager):
    FakeRunner.results = {
        "collect": [
            {"status": "waiting", "gate": "review", "summary": "请审核"},
            {"status": "done", "summary": "审核完成"},
        ],
        "verify": [{"status": "done", "summary": "已验证"}],
    }
    body = plan_body(nodes=[
        {"key": "collect", "role": "collect", "title": "采集", "gate": "review"},
        {"key": "verify", "role": "verify", "title": "验证",
         "depends_on": ["collect"]},
    ])
    flow = manager.create_plan(body)
    drain(manager, rounds=2)
    waiting = manager.get(flow["id"])
    assert waiting["status"] == "waiting_review"
    assert waiting["nodes"][0]["gate"] == "review"
    assert waiting["nodes"][1]["status"] == "pending"

    approved = manager.release_gate(flow["id"], waiting["nodes"][0]["id"])
    drain(manager)
    finished = manager.get(flow["id"])
    assert approved["status"] in {"running", "completed"}
    assert finished["status"] == "completed"
    assert finished["nodes"][0]["gate_approved"] == "review"


def test_failed_node_can_be_retried(manager):
    FakeRunner.results = {
        "inspect": [
            {"status": "failed", "summary": "暂时不可用"},
            {"status": "done", "summary": "已恢复"},
        ],
        "verify": [{"status": "done", "summary": "已验证"}],
    }
    flow = manager.create_plan(plan_body())
    drain(manager, rounds=2)
    failed = manager.get(flow["id"])
    assert failed["status"] == "failed"
    assert failed["nodes"][0]["status"] == "failed"

    manager.retry_node(flow["id"], failed["nodes"][0]["id"])
    drain(manager)
    assert manager.get(flow["id"])["status"] == "completed"


def test_plan_validation_rejects_cycle_and_unknown_tool_role(manager):
    cycle = plan_body(nodes=[
        {"key": "a", "role": "inspect", "depends_on": ["b"]},
        {"key": "b", "role": "inspect", "depends_on": ["a"]},
    ])
    with pytest.raises(NodeWorkflowError, match="循环"):
        manager.create_plan(cycle)
    with pytest.raises(NodeWorkflowError, match="未知节点角色"):
        manager.create_plan(plan_body(nodes=[{"key": "x", "role": "shell"}]))


def test_custom_readonly_policy_excludes_mutating_tools(manager):
    flow = manager.create_plan(plan_body(nodes=[
        {"key": "inspect", "role": "custom_readonly", "title": "只读检查"},
    ]))
    drain(manager)
    assert flow["nodes"][0]["policy"]["allowed_tools"]
    assert "studio_create_job" not in flow["nodes"][0]["policy"]["allowed_tools"]
    assert "studio_train_approve" not in flow["nodes"][0]["policy"]["allowed_tools"]


def test_default_runner_passes_node_policy_to_the_pi_sidecar(monkeypatch, tmp_path):
    import ldp.node_workflows as node_mod

    seen = {}

    class FakeProcess:
        def __init__(self, **kwargs):
            seen.update(kwargs)
            self.on_event = kwargs["on_event"]

        def start(self):
            self.on_event({"type": "ready"})

        def prompt(self, run_id, text):
            seen["prompt"] = text
            seen["run_id"] = run_id
            self.on_event({
                "type": "workflow_node_result",
                "result": {"status": "done", "summary": "检查完成"},
            })
            self.on_event({"type": "settled"})

        def shutdown(self, timeout=0):
            return None

        def terminate(self):
            return None

    monkeypatch.setattr(node_mod, "PiRuntimeProcess", FakeProcess)
    manager = NodeWorkflowManager(
        lambda: tmp_path / "workflows_agents.json",
        root=tmp_path, data_dir=lambda: tmp_path, autostart=False,
    )
    flow = manager.create_plan(plan_body(nodes=[
        {"key": "inspect", "role": "custom_readonly", "title": "只读检查"},
    ]))
    assert manager.get(flow["id"])["nodes"][0]["status"] == "done"
    assert seen["workflow_node"]["workflow_id"] == flow["id"]
    assert seen["allowed_tools"]
    assert "studio_create_job" not in seen["allowed_tools"]
    assert "workflow_node_result" not in seen["allowed_tools"]
    assert "workflow_node_result" in seen["prompt"] or "workflow_node_result" in seen["system_prompt"]


def test_plan_api_is_feature_flagged(monkeypatch, tmp_path):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(server_mod, "WORKFLOW_AGENTS_ENABLED", False)
    client = TestClient(server_mod.app)
    blocked = client.post("/api/workflows/plan", json={
        "goal": "检查", "name": "demo", "template": "custom",
        "nodes": [{"key": "inspect", "role": "inspect"}],
    })
    assert blocked.status_code == 409

    monkeypatch.setattr(server_mod, "WORKFLOW_AGENTS_ENABLED", True)
    monkeypatch.setattr(server_mod, "node_workflow_manager", NodeWorkflowManager(
        lambda: tmp_path / "workflows_agents.json",
        root=tmp_path, data_dir=lambda: tmp_path,
        runner_factory=FakeRunner, autostart=False,
    ))
    client = TestClient(server_mod.app)
    created = client.post("/api/workflows/plan", json={
        "goal": "检查", "name": "demo", "template": "custom",
        "nodes": [{"key": "inspect", "role": "inspect"}],
    })
    assert created.status_code == 200, created.text
    flow = created.json()
    assert flow["id"].startswith("wfg_")
    assert flow["nodes"][0]["agent"]["status"] == "done"
    assert client.get(f"/api/workflows/{flow['id']}").json()["status"] == "completed"


def test_orphaned_running_node_is_marked_interrupted_on_reload(tmp_path):
    path = tmp_path / "workflows_agents.json"
    state = {
        "schema": 1,
        "workflows": [{
            "id": "wfg_old", "name": "old", "goal": "old",
            "status": "running", "nodes": [{
                "id": "n_1", "key": "inspect", "role": "inspect",
                "title": "检查", "status": "running",
                "depends_on": [], "gate": "", "gate_approved": "",
                "agent": {"status": "running"}, "policy": {},
            }],
            "created": 1, "updated": 1,
        }],
    }
    path.write_text(json.dumps(state))
    manager = NodeWorkflowManager(
        lambda: path, root=tmp_path, data_dir=lambda: tmp_path,
        runner_factory=FakeRunner, autostart=False,
    )
    loaded = manager.get("wfg_old")
    assert loaded["nodes"][0]["status"] == "failed"
    assert loaded["status"] == "failed"
    assert "服务重启" in loaded["nodes"][0]["error"]
