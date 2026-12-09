"""Agent workflow orchestration: human gates, Modal spend and artifacts."""

from __future__ import annotations

import json

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from ldp.workflows import WorkflowManager


class FakeDeps:
    def __init__(self):
        self.calls: list[tuple[str, object]] = []
        self.job = None
        self.dataset = {"name": "demo", "built": True, "images": 3, "captioned": 3}
        self.modal = {"phase": "stopped", "configured": True, "auto_stop": True,
                      "owned": False, "detail": "stopped"}
        self.queue: list[dict] = []
        self.artifacts = [{"name": "demo.safetensors", "path": "train_outputs/wf/demo.safetensors",
                           "size": 12, "url": "/data/train_outputs/wf/demo.safetensors"}]
        self.approve_effect = True

    def create_job(self, config):
        self.calls.append(("create_job", config))
        self.job = {"id": "job1", "status": "running", "stage": "fetch"}
        return self.job

    def job_status(self, job_id, since=0):
        self.calls.append(("job_status", job_id))
        return self.job or {"status": "error"}

    def find_job(self, name):
        self.calls.append(("find_job", name))
        return self.job

    def dataset_state(self, name):
        self.calls.append(("dataset_state", name))
        return dict(self.dataset)

    def stage(self, name, stage, body):
        self.calls.append(("stage", (name, stage, body)))
        if stage == "caption":
            self.job = {"id": "cap1", "status": "running", "stage": "caption"}
            return {"job_id": "cap1"}
        return {"ok": True}

    def rebuild(self, name, body):
        self.calls.append(("rebuild", (name, body)))
        return {"ok": True}

    def modal_status(self):
        self.calls.append(("modal_status", None))
        return dict(self.modal)

    def modal_start(self):
        self.calls.append(("modal_start", None))
        self.modal.update({"phase": "deploying", "owned": True})
        return dict(self.modal)

    def modal_stop(self):
        self.calls.append(("modal_stop", None))
        self.modal.update({"phase": "stopped", "owned": False})
        return dict(self.modal)

    def hold(self, workflow_id, reason):
        self.calls.append(("hold", (workflow_id, reason)))

    def release(self, workflow_id):
        self.calls.append(("release", workflow_id))

    def enqueue(self, body):
        self.calls.append(("enqueue", body))
        job = {
            "id": "tq_test" if body["strategy"] == "test" else "tq_formal",
            "name": body["name"], "strategy": body["strategy"], "status": "queued",
            "parent_test": None, "samples": [], "formal_epochs": body.get("formal_epochs"),
            "formal_megapixels": body.get("formal_megapixels"),
        }
        self.queue.append(job)
        return job

    def approve_training(self, job_id, body):
        self.calls.append(("approve_training", (job_id, body)))
        test = next(j for j in self.queue if j["id"] == job_id)
        test["status"] = "approved"
        test["approved_job"] = "tq_formal"
        self.queue.append({
            "id": "tq_formal", "name": test["name"], "strategy": "formal",
            "status": "queued", "parent_test": test["id"], "samples": [],
        })
        return {"jobs": self.queue}

    def retry_training(self, job_id):
        self.calls.append(("retry_training", job_id))
        for job in self.queue:
            if job["id"] == job_id:
                job["status"] = "queued"
        return {"jobs": self.queue}

    def stop_training(self, job_id):
        self.calls.append(("stop_training", job_id))
        for job in self.queue:
            if job["id"] == job_id:
                job["status"] = "stopped"

    def queue_summary(self):
        return {"jobs": self.queue}

    def download_outputs(self, workflow):
        self.calls.append(("download_outputs", workflow["id"]))
        return list(self.artifacts)


@pytest.fixture()
def deps():
    return FakeDeps()


@pytest.fixture()
def manager(tmp_path, deps):
    return WorkflowManager(
        lambda: tmp_path / "workflows.json",
        create_job=deps.create_job,
        job_status=deps.job_status,
        find_job=deps.find_job,
        dataset_state=deps.dataset_state,
        stage=deps.stage,
        rebuild=deps.rebuild,
        modal_status=deps.modal_status,
        modal_start=deps.modal_start,
        modal_stop=deps.modal_stop,
        hold_runtime=deps.hold,
        release_runtime=deps.release,
        enqueue_training=deps.enqueue,
        approve_training=deps.approve_training,
        retry_training=deps.retry_training,
        stop_training=deps.stop_training,
        queue_summary=deps.queue_summary,
        download_outputs=deps.download_outputs,
        autostart=False,
    )


def existing_body(**overrides):
    return {
        "name": "demo", "mode": "existing", "preset": "krea2",
        "family": "krea2", "lora_name": "demo_lora",
        "formal_epochs": 8, "formal_megapixels": "1.0",
        **overrides,
    }


def test_existing_dataset_waits_for_spend_confirmation(manager, deps):
    flow = manager.create(existing_body())
    assert flow["steps"][0]["status"] == "skipped"  # collect
    manager.tick()
    status = manager.get(flow["id"])
    assert status["status"] == "waiting_spend"
    assert status["current_step"] == "modal"
    assert not any(call[0] == "modal_start" for call in deps.calls)

    manager.resume(flow["id"], confirm_spend=True)
    assert any(call[0] == "modal_start" for call in deps.calls)


def test_workflow_persists_multiple_sample_prompts(manager):
    flow = manager.create(existing_body(sample_prompts=[
        "demo_lora, portrait", "demo_lora, night street", "demo_lora, portrait",
    ]))
    assert flow["config"]["sample_prompts"] == [
        "demo_lora, portrait", "demo_lora, night street",
    ]
    assert flow["config"]["sample_prompt"] == (
        "demo_lora, portrait\ndemo_lora, night street"
    )


def test_full_existing_dataset_flow_preserves_test_approval(manager, deps):
    flow = manager.create(existing_body(confirm_spend=True))
    manager.tick()
    assert manager.get(flow["id"])["status"] == "running"
    deps.modal.update({"phase": "ready", "owned": True, "auto_stop": True})
    manager.tick()
    assert any(call[0] == "hold" for call in deps.calls)
    assert any(call[0] == "enqueue" and call[1]["strategy"] == "test" for call in deps.calls)

    deps.queue[0]["status"] = "waiting_approval"
    manager.tick()
    status = manager.get(flow["id"])
    assert status["status"] == "waiting_test_approval"
    assert status["queue"]["test"] == "tq_test"
    assert not any(call[0] == "approve_training" for call in deps.calls)

    manager.approve_test(flow["id"])
    manager.tick()
    status = manager.get(flow["id"])
    assert status["queue"]["formal"] == "tq_formal"
    assert status["current_step"] == "formal_train"

    next(j for j in deps.queue if j["id"] == "tq_formal")["status"] = "completed"
    manager.tick()
    status = manager.get(flow["id"])
    assert status["status"] == "completed"
    assert status["artifacts"][0]["name"] == "demo.safetensors"
    assert any(call[0] == "release" for call in deps.calls)
    assert any(call[0] == "modal_stop" for call in deps.calls)


def test_new_collection_pauses_at_human_review_then_continues(manager, deps):
    flow = manager.create({
        "name": "demo", "mode": "collect",
        "sources": [{"name": "danbooru", "tags": "demo"}], "limit": 5,
        "preset": "krea2", "confirm_spend": False,
    })
    manager.tick()
    assert any(call[0] == "create_job" for call in deps.calls)
    deps.job = {"id": "job1", "status": "review", "stage": "fetch", "crop_done": False}
    manager.tick()
    status = manager.get(flow["id"])
    assert status["status"] == "waiting_review"
    assert status["current_step"] == "review"
    assert status["links"]["review"].endswith("/curate")

    deps.job = {"id": "job1", "status": "done", "stage": "build"}
    manager.tick()
    status = manager.get(flow["id"])
    assert status["status"] == "waiting_spend"
    assert status["current_step"] == "modal"


def test_failed_test_can_be_retried_without_enqueueing_duplicate(manager, deps):
    flow = manager.create(existing_body(confirm_spend=True))
    manager.tick()
    deps.modal.update({"phase": "ready", "owned": True, "auto_stop": True})
    manager.tick()
    deps.queue[0]["status"] = "failed"
    manager.tick()
    assert manager.get(flow["id"])["status"] == "failed"

    manager.retry(flow["id"])
    assert any(call[0] == "retry_training" for call in deps.calls)
    assert sum(1 for call in deps.calls if call[0] == "enqueue") == 1


def test_cancel_stops_active_training_and_releases_runtime(manager, deps):
    flow = manager.create(existing_body(confirm_spend=True))
    manager.tick()
    deps.modal.update({"phase": "ready", "owned": True, "auto_stop": True})
    manager.tick()
    deps.queue[0]["status"] = "running"
    manager.tick()
    manager.cancel(flow["id"])
    status = manager.get(flow["id"])
    assert status["status"] == "canceled"
    assert any(call[0] == "stop_training" for call in deps.calls)
    assert any(call[0] == "release" for call in deps.calls)


def test_workflow_state_is_persisted_and_only_one_active_per_dataset(manager, deps, tmp_path):
    flow = manager.create(existing_body())
    assert json.loads((tmp_path / "workflows.json").read_text())["workflows"][0]["id"] == flow["id"]
    reloaded = WorkflowManager(
        lambda: tmp_path / "workflows.json",
        create_job=deps.create_job, job_status=deps.job_status, find_job=deps.find_job,
        dataset_state=deps.dataset_state, stage=deps.stage, rebuild=deps.rebuild,
        modal_status=deps.modal_status, modal_start=deps.modal_start, modal_stop=deps.modal_stop,
        hold_runtime=deps.hold, release_runtime=deps.release,
        enqueue_training=deps.enqueue, approve_training=deps.approve_training,
        retry_training=deps.retry_training, stop_training=deps.stop_training,
        queue_summary=deps.queue_summary, download_outputs=deps.download_outputs,
        autostart=False,
    )
    assert reloaded.get(flow["id"])["name"] == "demo"
    with pytest.raises(ValueError, match="已有活动工作流"):
        manager.create(existing_body())


class FakeWorkflowApi:
    def __init__(self):
        self.calls = []
        self.flow = {
            "id": "wf_api", "name": "demo", "status": "waiting_spend",
            "current_step": "modal", "steps": [],
        }

    def list(self):
        return [self.flow]

    def create(self, body):
        self.calls.append(("create", body))
        return self.flow

    def get(self, workflow_id):
        if workflow_id != "wf_api":
            raise KeyError(workflow_id)
        return self.flow

    def resume(self, workflow_id, confirm_spend=False):
        self.calls.append(("resume", (workflow_id, confirm_spend)))
        return {**self.flow, "status": "running"}

    def approve_test(self, workflow_id, epochs=None, megapixels="", on_conflict="fail"):
        self.calls.append(("approve", (workflow_id, epochs, megapixels, on_conflict)))
        return {**self.flow, "status": "running"}

    def cancel(self, workflow_id):
        self.calls.append(("cancel", workflow_id))
        return {**self.flow, "status": "canceled"}

    def retry(self, workflow_id):
        self.calls.append(("retry", workflow_id))
        return {**self.flow, "status": "running"}


def test_workflow_http_api_contract(monkeypatch):
    fake = FakeWorkflowApi()
    monkeypatch.setattr(server_mod, "workflow_manager", fake)
    client = TestClient(server_mod.app)
    assert client.get("/api/workflows").json()[0]["id"] == "wf_api"
    created = client.post("/api/workflows", json={
        "name": "demo", "mode": "existing", "confirm_spend": False,
    }).json()
    assert created["id"] == "wf_api"
    assert client.get("/api/workflows/wf_api").json()["name"] == "demo"
    assert client.get("/api/workflows/missing").status_code == 404
    assert client.post("/api/workflows/wf_api/resume", json={"confirm_spend": True}).json()["status"] == "running"
    assert client.post("/api/workflows/wf_api/approve-test", json={"epochs": 8}).json()["status"] == "running"
    assert client.post("/api/workflows/wf_api/cancel").json()["status"] == "canceled"
    assert client.post("/api/workflows/wf_api/retry").json()["status"] == "running"
    assert ("resume", ("wf_api", True)) in fake.calls
    assert ("approve", ("wf_api", 8, "", "fail")) in fake.calls


class FakeDownload:
    def __init__(self, payload=b"lora-bytes"):
        self.payload = payload

    def iter_content(self, chunk_size=1):
        yield self.payload

    def close(self):
        pass


class FakeOutputClient:
    def outputs(self):
        return {"runs": [{"name": "demo", "folder": "/out/demo", "files": [
            {"name": "demo.safetensors", "path": "/out/demo/demo.safetensors", "size": 10},
            {"name": "optimizer.pt", "path": "/out/demo/optimizer.pt", "size": 20},
        ]}]}

    def open_download(self, path):
        assert path.endswith(".safetensors")
        return FakeDownload()


def test_artifact_archive_only_keeps_safetensors(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(server_mod, "_fizgig_client", lambda: FakeOutputClient())
    job = {"id": "tq_formal", "status": "completed", "lora_name": "demo",
           "run": {"output_dir": "/out/demo", "lora": "demo"}}
    artifacts = server_mod._archive_job_outputs(job, tmp_path / "train_outputs" / "wf1")
    assert [item["name"] for item in artifacts] == ["demo.safetensors"]
    saved = tmp_path / "train_outputs" / "wf1" / "demo.safetensors"
    assert saved.read_bytes() == b"lora-bytes"
    assert not (saved.parent / "optimizer.pt").exists()
