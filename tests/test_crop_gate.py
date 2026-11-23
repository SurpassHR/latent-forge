"""审核 → 放大 → 裁剪 → 打标 的门禁。

Approve no longer requires the crop mark: it starts the upscale pass and parks
the pipeline at the Crop stage.  Captioning is gated on the project crop state;
every fresh batch (refetch / 补抓) clears it again.
"""

import json
import time

import pytest

import server as server_mod
from tests.test_stages import (approve, client, mark_crop_done,  # noqa: F401
                               stub_caption, stub_fetch, stub_llama,
                               wait_review_round, wait_status, write_raw)


def park_at_review(client, tmp_path, name="gate_a", count=2):
    write_raw(tmp_path / "raw" / name, [f"danbooru_{i}.png" for i in range(1, count + 1)])
    r = client.post("/api/jobs", json={
        "name": name, "sources": [{"name": "danbooru", "tags": "miku"}],
        "limit": count})
    assert r.status_code == 200, r.text
    job = server_mod.manager.jobs[r.json()["id"]]
    wait_status(job, "review")
    return job


def wait_stage(job, stage, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if job.stage == stage and job.status == "review":
            return
        time.sleep(0.02)
    raise AssertionError(f"job did not park at {stage}: {job.status}/{job.stage}")


class TestCropGate:
    def test_approve_parks_at_crop_before_captioning(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert listing["crop_done"] is False

        r = client.post(f"/api/jobs/{job.id}/review",
                        json={"rejected": [], "action": "approve"})
        assert r.status_code == 200
        wait_stage(job, "crop")
        assert job.stage == "crop"
        assert job.crop_done is False
        assert not (tmp_path / "dataset" / "gate_a").exists()

    def test_crop_done_unlocks_approve(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        r = mark_crop_done(client, job)
        assert r.json() == {"ok": True, "crop_done": True, "round": 0}
        assert client.get(f"/api/jobs/{job.id}/review").json()["crop_done"] is True

        approve(client, job)
        wait_status(job, "done")
        items = json.loads((tmp_path / "dataset" / "gate_a" / "items.json").read_text())
        assert len(items) == 2

    def test_the_mark_lands_in_job_json_for_a_restart(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        mark_crop_done(client, job)
        saved = json.loads((tmp_path / "raw" / "gate_a" / "job.json").read_text())
        assert saved["crop_done"] is True

        # a restart restores the same round: the mark comes back with it
        server_mod.manager.jobs = {}
        server_mod.manager.load_orphans()
        restored = next(j for j in server_mod.manager.jobs.values()
                        if server_mod._job_name(j) == "gate_a")
        assert restored.crop_done is True
        client.get(f"/api/jobs/{restored.id}/review")     # resume (skip_fetch)
        wait_status(restored, "review")
        approve(client, restored)
        wait_status(restored, "done")

    def test_crop_done_survives_park_and_resume(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        mark_crop_done(client, job)
        assert client.post(f"/api/jobs/{job.id}/park").status_code == 200
        assert job.parked is True

        # the gallery's 继续审核 path: opening the listing resumes the round
        assert client.get(f"/api/jobs/{job.id}/review").json()["crop_done"] is True
        approve(client, job)
        wait_status(job, "done")

    def test_a_new_refetch_round_locks_it_again(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        mark_crop_done(client, job)
        # refetch: a replacement round arrives, the old mark must not carry over
        client.post(f"/api/jobs/{job.id}/review",
                    json={"rejected": ["danbooru_1.png"], "action": "refetch"})
        wait_review_round(job, 1)
        assert client.get(f"/api/jobs/{job.id}/review").json()["crop_done"] is False

        r = client.post(f"/api/jobs/{job.id}/review",
                        json={"rejected": [], "action": "approve"})
        assert r.status_code == 200
        wait_stage(job, "crop")
        assert job.stage == "crop"
        mark_crop_done(client, job)
        wait_status(job, "done")

    def test_refetch_itself_needs_no_crop_mark(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        """Only approve is gated: 补抓替换 must stay usable from a fresh round."""
        job = park_at_review(client, tmp_path)
        r = client.post(f"/api/jobs/{job.id}/review",
                        json={"rejected": ["danbooru_1.png"], "action": "refetch"})
        assert r.status_code == 200
        wait_review_round(job, 1)

    def test_marking_requires_the_review_gate(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        assert client.post("/api/jobs/ghost/crop-done").status_code == 404
        job = park_at_review(client, tmp_path)
        assert client.post(f"/api/jobs/{job.id}/review",
                           json={"rejected": [], "action": "approve"}).status_code == 200
        wait_stage(job, "crop")
        mark_crop_done(client, job)
        wait_status(job, "done")
        r = client.post(f"/api/jobs/{job.id}/crop-done")
        assert r.status_code == 400
        assert "不在审核阶段" in r.json()["error"]

    def test_marking_twice_is_idempotent(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        job = park_at_review(client, tmp_path)
        mark_crop_done(client, job)
        mark_crop_done(client, job)      # the button can be clicked again
        approve(client, job)
        wait_status(job, "done")
