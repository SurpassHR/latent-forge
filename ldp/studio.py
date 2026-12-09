"""HTTP client for a running Latent Forge backend.

The MCP server uses this to drive the same review-gated pipeline the web UI
does: create a job, watch it, approve/refetch at the gate, re-run one stage.
Every method maps onto an existing endpoint in ``server.py``; no policy is
added here (the crop gate, the refetch loop and the stage guards all stay
server-side, so an agent cannot get further than the UI could).

The MCP layer exposes review reads, batch reject/restore, refetch, i2i pairing /
finalize / caption / build, and training orchestration.  ``submit_review(approve)``
and ``mark_crop_done`` remain HTTP client methods for compatibility, but they are
not registered as agent tools: the final review confirmation belongs to the human
in the browser.
"""

from __future__ import annotations

import requests
from pathlib import Path

DEFAULT_STUDIO_URL = "http://127.0.0.1:8000"
START_HINT = (".venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8000")


class StudioError(RuntimeError):
    """A studio call that did not come back 2xx (the message is readable)."""


def _error_message(resp: requests.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        body = None
    if isinstance(body, dict) and body.get("error"):
        return f"HTTP {resp.status_code}: {body['error']}"
    if isinstance(body, dict) and body.get("detail"):
        return f"HTTP {resp.status_code}: {body['detail']}"
    text = (resp.text or "").strip().replace("\n", " ")
    return f"HTTP {resp.status_code}: {text[:400]}"


class StudioClient:
    def __init__(self, base_url: str = DEFAULT_STUDIO_URL, *, timeout: float = 30.0):
        self.base_url = (base_url or DEFAULT_STUDIO_URL).rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()

    # -- transport -------------------------------------------------------
    def request(self, method: str, path: str, *, json_body=None, params=None,
                timeout: float | None = None) -> dict:
        try:
            resp = self.session.request(method, f"{self.base_url}{path}",
                                        json=json_body, params=params,
                                        timeout=timeout or self.timeout)
        except requests.RequestException as exc:
            raise StudioError(
                f"连不上 Studio（{self.base_url}）：{exc}。启动后重试：{START_HINT}"
            ) from exc
        if resp.status_code >= 400:
            raise StudioError(_error_message(resp))
        if not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError as exc:
            raise StudioError(
                f"Studio 返回的不是 JSON（HTTP {resp.status_code}）") from exc

    def reachable(self, *, timeout: float = 1.5) -> tuple[bool, str]:
        """Is the web backend up? Returns (ok, human-readable detail)."""
        try:
            info = self.request("GET", "/api/version", timeout=timeout)
        except StudioError as exc:
            return False, str(exc)
        return True, f"studio v{info.get('version', '?')} @ {self.base_url}"

    # -- reads -----------------------------------------------------------
    def version(self) -> dict:
        return self.request("GET", "/api/version")

    def server_status(self) -> dict:
        return self.request("GET", "/api/server")

    def list_datasets(self) -> list[dict]:
        return self.request("GET", "/api/datasets")

    def dataset(self, name: str) -> dict:
        return self.request("GET", f"/api/datasets/{name}")

    def i2i_state(self, name: str) -> dict:
        return self.request("GET", f"/api/datasets/{name}/i2i")

    def create_i2i_from_collections(self, body: dict) -> dict:
        return self.request("POST", "/api/datasets/i2i/from-collections",
                            json_body=body)

    def add_i2i_collections(self, name: str, body: dict) -> dict:
        return self.request("POST", f"/api/datasets/{name}/i2i/from-collections",
                            json_body=body)

    def finalize_i2i(self, name: str) -> dict:
        return self.request("POST", f"/api/datasets/{name}/i2i/finalize")

    def add_i2i_pair(self, name: str, start: str, end: str) -> dict:
        return self.request("POST", f"/api/datasets/{name}/i2i/pairs",
                            json_body={"start": start, "end": end})

    def remove_i2i_pair(self, name: str, pair_id: str) -> dict:
        return self.request("DELETE", f"/api/datasets/{name}/i2i/pairs/{pair_id}")

    def remove_i2i_inbox(self, name: str, side: str, filename: str) -> dict:
        return self.request("DELETE",
                            f"/api/datasets/{name}/i2i/inbox/{side}/{filename}")

    def caption_i2i(self, name: str, body: dict) -> dict:
        return self.request("POST", f"/api/datasets/{name}/i2i/caption",
                            json_body=body)

    def build_i2i(self, name: str) -> dict:
        return self.request("POST", f"/api/datasets/{name}/i2i/build")

    def list_jobs(self) -> list[dict]:
        return self.request("GET", "/api/jobs")

    def job(self, job_id: str, since: int = 0) -> dict:
        return self.request("GET", f"/api/jobs/{job_id}", params={"since": since})

    def presets(self) -> dict:
        return self.request("GET", "/api/presets")

    def comfyui_status(self, url: str = "") -> dict:
        return self.request("GET", "/api/comfyui/status",
                            params={"url": url} if url else None)

    # -- writes ----------------------------------------------------------
    def create_job(self, cfg: dict) -> dict:
        return self.request("POST", "/api/jobs", json_body=cfg)

    def review(self, job_id: str) -> dict:
        return self.request("GET", f"/api/jobs/{job_id}/review")

    def submit_review(self, job_id: str, *, action: str = "approve",
                      rejected: list[str] | None = None) -> dict:
        return self.request("POST", f"/api/jobs/{job_id}/review",
                            json_body={"rejected": rejected or [], "action": action})

    def mark_crop_done(self, job_id: str) -> dict:
        return self.request("POST", f"/api/jobs/{job_id}/crop-done")

    def reject_review(self, job_id: str, files: list[str]) -> dict:
        return self.request("POST", f"/api/jobs/{job_id}/review/reject",
                            json_body={"files": files})

    def restore_review(self, job_id: str, files: list[str] | None = None) -> dict:
        return self.request("POST", f"/api/jobs/{job_id}/review/restore",
                            json_body={"files": files or []})

    def park(self, job_id: str) -> dict:
        return self.request("POST", f"/api/jobs/{job_id}/park")

    def cancel(self, job_id: str) -> dict:
        return self.request("POST", f"/api/jobs/{job_id}/cancel")

    def stage(self, name: str, stage: str, body: dict | None = None) -> dict:
        return self.request("POST", f"/api/datasets/{name}/stages/{stage}",
                            json_body=body or {})

    def rebuild(self, name: str, body: dict | None = None) -> dict:
        return self.request("POST", f"/api/datasets/{name}/rebuild",
                            json_body=body or {})

    def download_dataset_export(self, name: str, trigger: str,
                                destination: Path) -> Path:
        params = {"trigger": trigger} if trigger.strip() else None
        try:
            response = self.session.get(
                f"{self.base_url}/api/datasets/{name}/export",
                params=params, timeout=max(self.timeout, 600.0), stream=True,
            )
        except requests.RequestException as exc:
            raise StudioError(f"下载数据集导出失败：{exc}") from exc
        if response.status_code >= 400:
            error = _error_message(response)
            response.close()
            raise StudioError(error)
        destination.parent.mkdir(parents=True, exist_ok=True)
        part = destination.with_suffix(destination.suffix + ".part")
        try:
            with part.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=1 << 20):
                    if chunk:
                        handle.write(chunk)
            part.replace(destination)
        finally:
            response.close()
            part.unlink(missing_ok=True)
        return destination

    # -- workflow orchestration -----------------------------------------
    def list_workflows(self) -> list[dict]:
        return self.request("GET", "/api/workflows")

    def workflow(self, workflow_id: str) -> dict:
        return self.request("GET", f"/api/workflows/{workflow_id}")

    def create_workflow(self, body: dict) -> dict:
        return self.request("POST", "/api/workflows", json_body=body)

    def create_workflow_plan(self, body: dict) -> dict:
        return self.request("POST", "/api/workflows/plan", json_body=body)

    def resume_workflow(self, workflow_id: str, *, confirm_spend: bool = False) -> dict:
        return self.request("POST", f"/api/workflows/{workflow_id}/resume",
                            json_body={"confirm_spend": confirm_spend})

    def approve_workflow_test(self, workflow_id: str, body: dict | None = None) -> dict:
        return self.request("POST", f"/api/workflows/{workflow_id}/approve-test",
                            json_body=body or {})

    def cancel_workflow(self, workflow_id: str) -> dict:
        return self.request("POST", f"/api/workflows/{workflow_id}/cancel",
                            json_body={})

    def retry_workflow(self, workflow_id: str) -> dict:
        return self.request("POST", f"/api/workflows/{workflow_id}/retry",
                            json_body={})

    def release_workflow_gate(self, workflow_id: str, node_id: str,
                              decision: str = "approve") -> dict:
        return self.request(
            "POST", f"/api/workflows/{workflow_id}/nodes/{node_id}/gate",
            json_body={"decision": decision})

    def retry_workflow_node(self, workflow_id: str, node_id: str) -> dict:
        return self.request(
            "POST", f"/api/workflows/{workflow_id}/nodes/{node_id}/retry",
            json_body={})

    # -- Modal lifecycle -------------------------------------------------
    def modal_status(self) -> dict:
        return self.request("GET", "/api/modal")

    def update_modal_config(self, body: dict) -> dict:
        return self.request("POST", "/api/modal/config", json_body=body)

    def start_modal(self) -> dict:
        return self.request("POST", "/api/modal/start", json_body={})

    def stop_modal(self) -> dict:
        return self.request("POST", "/api/modal/stop", json_body={})

    # -- Modal Fizgig training -------------------------------------------
    def fizgig(self) -> dict:
        return self.request("GET", "/api/fizgig")

    def fizgig_instances(self) -> dict:
        return self.request("GET", "/api/fizgig/instances")

    def test_fizgig_instance(self, instance_id: str, *, timeout: float = 15.0) -> dict:
        return self.request(
            "POST", f"/api/fizgig/instances/{instance_id}/test",
            params={"timeout": timeout}, json_body={}, timeout=max(30.0, timeout + 15.0))

    def select_fizgig_instance(self, instance_id: str) -> dict:
        return self.request("POST", f"/api/fizgig/instances/{instance_id}/select",
                            json_body={})

    def update_fizgig_instance(self, instance_id: str, body: dict) -> dict:
        return self.request("PATCH", f"/api/fizgig/instances/{instance_id}",
                            json_body=body)

    def save_fizgig(self, body: dict) -> dict:
        return self.request("PUT", "/api/fizgig", json_body=body)

    def upload_fizgig_dataset(self, name: str) -> dict:
        return self.request("POST", "/api/fizgig/upload",
                            json_body={"name": name}, timeout=1800)

    def start_fizgig_training(self, body: dict) -> dict:
        return self.request("POST", "/api/fizgig/train", json_body=body,
                            timeout=1800)

    def fizgig_run(self, since: int = 0) -> dict:
        return self.request("GET", "/api/fizgig/run", params={"since": since},
                            timeout=15)

    def stop_fizgig(self) -> dict:
        return self.request("POST", "/api/fizgig/stop", json_body={})

    def fizgig_outputs(self) -> dict:
        return self.request("GET", "/api/fizgig/outputs")

    # -- global training queue -------------------------------------------
    def train_queue(self) -> dict:
        return self.request("GET", "/api/train/queue")

    def enqueue_training(self, body: dict) -> dict:
        return self.request("POST", "/api/train/queue", json_body=body,
                            timeout=1800)

    def generate_sample_prompts(self, body: dict) -> dict:
        return self.request("POST", "/api/train/sample-prompts",
                            json_body=body, timeout=90)

    def approve_training(self, job_id: str, body: dict | None = None) -> dict:
        return self.request("POST", f"/api/train/queue/{job_id}/approve",
                            json_body=body or {})

    def continue_training(self, job_id: str, body: dict) -> dict:
        return self.request("POST", f"/api/train/queue/{job_id}/continue",
                            json_body=body, timeout=1800)

    def stop_training(self, job_id: str) -> dict:
        return self.request("POST", f"/api/train/queue/{job_id}/stop",
                            json_body={})

    def retry_training(self, job_id: str) -> dict:
        return self.request("POST", f"/api/train/queue/{job_id}/retry",
                            json_body={})

    def remove_training(self, job_id: str) -> dict:
        return self.request("DELETE", f"/api/train/queue/{job_id}")

    def training_samples(self, job_id: str) -> dict:
        return self.request("GET", f"/api/train/queue/{job_id}/samples")

    def download_training_outputs(self, job_id: str) -> dict:
        return self.request("POST", f"/api/train/queue/{job_id}/download-outputs",
                            json_body={}, timeout=1800)
