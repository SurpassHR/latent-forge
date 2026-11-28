"""Parking a job at the review gate: shelve the round, keep every file, come back.

The collect form stays locked while a job is connected, so before parking the
only way out of an unfinished review was 放弃任务 — which reads as losing the
batch. These tests cover the transition (nothing on disk touched, status stays
"review", parked lands in job.json), the resume path the gallery card uses, the
stale-decision trap that parking turns into a normal path, and the gallery
visibility that makes a kept batch look lost.
"""

import json
import time

import pytest

import server as server_mod
from tests.test_stages import (approve, client,  # noqa: F401  (fixture reuse)
                               raw_for_dataset, stub_caption, stub_fetch,
                               stub_llama, wait_status, write_raw)


def start_job(client, name, limit=3):
    r = client.post("/api/jobs", json={
        "name": name, "sources": [{"name": "danbooru", "tags": "miku"}],
        "limit": limit})
    assert "id" in r.json(), r.json()
    return server_mod.manager.jobs[r.json()["id"]]


def wait_parked(job, timeout=10):
    """The gate thread wakes asynchronously and marks the job dormant."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if job.parked and job.dormant:
            return
        time.sleep(0.02)
    raise AssertionError(f"timeout waiting for park: status={job.status}, "
                         f"parked={job.parked}, events={job.events}")


class TestParkGuards:
    def test_unknown_job_404(self, client):
        assert client.post("/api/jobs/nope/park").status_code == 404

    def test_only_at_the_review_gate(self, client, stub_fetch, stub_caption,
                                     stub_llama):
        job = start_job(client, "park_guard", limit=1)
        wait_status(job, "review")
        approve(client, job.id)
        wait_status(job, "done")
        r = client.post(f"/api/jobs/{job.id}/park")
        assert r.status_code == 400 and "审核阶段" in r.json()["error"]


class TestParkKeepsEverything:
    def test_files_and_review_state_survive_and_resume_continues(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = start_job(client, "park_a", limit=3)
        wait_status(job, "review")
        raw = tmp_path / "raw" / "park_a"
        before_files = sorted(p.name for p in raw.iterdir())
        before_meta = (raw / "meta.jsonl").read_bytes()

        assert client.post(f"/api/jobs/{job.id}/park").json() == {"ok": True}
        wait_parked(job)
        # the gate thread is gone, but the round is intact and still "review"
        assert job.status == "review" and not job.review_event.is_set()
        assert sorted(p.name for p in raw.iterdir()) == before_files
        assert (raw / "meta.jsonl").read_bytes() == before_meta
        # ... and the park decision is on disk, so a restart honours it
        record = json.loads((raw / "job.json").read_text())
        assert record["status"] == "review" and record["parked"] is True

        # /api/jobs and the gallery card both say "parked"
        listed = next(j for j in client.get("/api/jobs").json() if j["id"] == job.id)
        assert listed["parked"] is True
        card = next(c for c in client.get("/api/datasets").json()
                    if c["name"] == "park_a")
        assert card["live"] is True and card["parked"] is True
        assert card["stage_status"] == "review"

        # the gallery's 继续审核 opens GET /review, which resumes in place
        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert len(listing["items"]) == 3 and listing["can_refetch"] is True
        assert job.dormant is False and job.parked is False
        # and the pipeline still finishes from where it was left
        approve(client, job.id)
        wait_status(job, "done")
        items = json.loads((tmp_path / "dataset" / "park_a" / "items.json").read_text())
        assert len(items) == 3

    def test_park_is_idempotent(self, client, stub_fetch, stub_caption, stub_llama):
        job = start_job(client, "park_twice", limit=1)
        wait_status(job, "review")
        client.post(f"/api/jobs/{job.id}/park")
        wait_parked(job)
        assert client.post(f"/api/jobs/{job.id}/park").json() == {"ok": True}
        assert job.parked and job.status == "review"


class TestDormantDecision:
    """A parked job has no thread at the gate: a decision has to re-arm it, or
    the event stays set and the next resume auto-approves with a stale choice."""

    def test_approve_on_a_parked_job_is_consumed_by_a_live_gate(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = start_job(client, "park_submit", limit=2)
        wait_status(job, "review")
        client.post(f"/api/jobs/{job.id}/park")
        wait_parked(job)

        r = approve(client, job.id)
        assert r.json() == {"ok": True}
        assert job.dormant is False and job.parked is False
        wait_status(job, "done")
        items = json.loads((tmp_path / "dataset" / "park_submit" / "items.json").read_text())
        assert len(items) == 2


class TestRestartAndGallery:
    def test_load_orphans_restores_the_parked_flag(self, client, stub_fetch,
                                                   stub_caption, stub_llama):
        job = start_job(client, "park_restart", limit=1)
        wait_status(job, "review")
        client.post(f"/api/jobs/{job.id}/park")
        wait_parked(job)

        server_mod.manager.jobs = {}
        server_mod.manager.load_orphans()
        restored = next(j for j in server_mod.manager.jobs.values()
                        if server_mod._job_name(j) == "park_restart")
        assert restored.dormant is True and restored.parked is True
        assert restored.status == "review"
        # and the gallery still knows it is a shelved one, not an interrupted one
        card = next(c for c in client.get("/api/datasets").json()
                    if c["name"] == "park_restart")
        assert card["parked"] is True

    def test_a_restart_does_not_turn_a_caption_run_into_a_review_gate(self, client, tmp_path):
        raw = tmp_path / "raw" / "caption_cut"
        raw.mkdir(parents=True)
        (raw / "0001.jpg").write_bytes(b"x")
        (raw / "job.json").write_text(json.dumps({
            "name": "caption_cut", "kind": "caption", "status": "queued", "stage": "fetch",
        }))

        server_mod.manager.jobs = {}
        server_mod.manager.load_orphans()

        assert not [j for j in server_mod.manager.jobs.values()
                    if server_mod._job_name(j) == "caption_cut"]
        assert json.loads((raw / "job.json").read_text())["status"] == "interrupted"

    def test_canceled_collection_is_visible_without_a_restart(self, client, tmp_path,
                                                              stub_fetch, stub_caption,
                                                              stub_llama):
        # 放弃任务 keeps the raw dir; the gallery must show it right away as a
        # recoverable record instead of hiding it until the next restart
        job = start_job(client, "park_abandoned", limit=2)
        wait_status(job, "review")
        client.post(f"/api/jobs/{job.id}/cancel")
        wait_status(job, "canceled")
        assert job.id in server_mod.manager.jobs  # the job object stays around

        card = next(c for c in client.get("/api/datasets").json()
                    if c["name"] == "park_abandoned")
        assert card["orphan"] is True and card["note"] == "已放弃"
        assert card["images"] == 2

    def test_parked_name_is_taken_but_other_names_are_free(self, client, stub_fetch,
                                                           stub_caption, stub_llama):
        job = start_job(client, "park_name", limit=1)
        wait_status(job, "review")
        client.post(f"/api/jobs/{job.id}/park")
        wait_parked(job)

        same = client.post("/api/jobs", json={
            "name": "park_name", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 1})
        assert same.status_code == 400 and "已暂存" in same.json()["error"]

        # a different name is exactly the point: start the next collection
        other = client.post("/api/jobs", json={
            "name": "park_next", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 1})
        assert other.status_code == 200
        nxt = server_mod.manager.jobs[other.json()["id"]]
        wait_status(nxt, "review")
        assert nxt.parked is False and job.parked is True
