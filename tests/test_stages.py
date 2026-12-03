"""Stage lifecycle tests: review refetch loop, stage re-runs, gallery at any stage.

Jobs run in background threads, so tests poll job status with a deadline; the
fetch/caption/llama-server layers are stubbed to keep everything offline.
"""

import base64
import io
import json
import shutil
import threading
import time

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import server as server_mod
from ldp.filters import Deduper
from tests.test_upscale import stub_comfy  # noqa: F401  (fixture reuse)
from tests.test_filters import make_png, spaced_hash


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


@pytest.fixture
def stub_llama(monkeypatch):
    monkeypatch.setattr(server_mod.manager, "ensure_server", lambda emit=None: "stub")
    monkeypatch.setattr(server_mod.manager, "release_server", lambda: None)


def wait_status(job, *statuses, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if job.status in statuses:
            return
        time.sleep(0.02)
    raise AssertionError(f"timeout: status={job.status!r}, wanted {statuses}, "
                         f"events={job.events}")


def wait_review_round(job, round_no, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if job.status == "review" and job.round >= round_no:
            return
        time.sleep(0.02)
    raise AssertionError(f"timeout: status={job.status}, round={job.round}, "
                         f"events={job.events}")


def write_raw(out_dir, names, tags=("1girl",)):
    """Fake fetch results: png files + meta.jsonl rows with unique hashes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "meta.jsonl").open("a") as fh:
        for i, name in enumerate(names):
            (out_dir / name).write_bytes(make_png(color=(i * 37 % 255, 90, 30)))
            fh.write(json.dumps({
                "post_id": f"danbooru:{name}", "file": name, "url": "",
                "tags": list(tags), "rating": "g", "md5": f"m_{name}",
                "dhash": spaced_hash(abs(hash(name)) % 32), "width": 640,
                "height": 600, "source": "danbooru",
            }) + "\n")


def mark_crop_done(client, job):
    """通过审核门禁的裁剪步：打标前必须先在「裁剪」页标记本轮完成。"""
    job_id = job if isinstance(job, str) else job.id
    r = client.post(f"/api/jobs/{job_id}/crop-done")
    assert r.status_code == 200, r.text
    return r


def approve(client, job, rejected=None):
    """标记裁剪完成后提交 approve（审核页「确认，开始打标」的服务端等价物）。"""
    job_id = job if isinstance(job, str) else job.id
    mark_crop_done(client, job_id)
    return client.post(f"/api/jobs/{job_id}/review",
                       json={"rejected": rejected or [], "action": "approve"})


@pytest.fixture
def stub_fetch(monkeypatch):
    """fetch_multi that writes `limit` fresh pngs per call and records calls."""
    calls = []
    counter = {"n": 0}

    def fake_fetch_multi(source_names, tags, limit, out_dir, progress=None,
                         tags_map=None, deduper=None, **kw):
        calls.append({"sources": list(source_names), "limit": limit,
                      "deduper": deduper})
        names = []
        for _ in range(limit):
            counter["n"] += 1
            names.append(f"danbooru_{counter['n']}.png")
        write_raw(out_dir, names)
        if progress:
            progress({"type": "fetch_all_done", "total": len(names), "target": limit})
        return out_dir

    monkeypatch.setattr(server_mod.fetch, "fetch_multi", fake_fetch_multi)
    return calls


@pytest.fixture
def stub_caption(monkeypatch):
    """caption_dir that fills captions.json for every raw image."""
    calls = []

    def fake_caption_dir(raw_dir, base_url, mode="long", overwrite=False, progress=None):
        calls.append({"mode": mode, "overwrite": overwrite})
        caps = {}
        caps_path = raw_dir / "captions.json"
        if caps_path.exists() and not overwrite:
            caps = json.loads(caps_path.read_text())
        for p in sorted(raw_dir.iterdir()):
            if p.suffix.lower() in server_mod.fetch.IMAGE_EXTS:
                caps[p.name] = {"caption": f"caption for {p.name}", "mode": mode}
        caps_path.write_text(json.dumps(caps))
        if progress:
            progress({"type": "caption_done", "ok": len(caps), "failed": 0,
                      "total_captions": len(caps)})
        return caps_path

    monkeypatch.setattr(server_mod, "caption_dir", fake_caption_dir)
    return calls


@pytest.fixture
def raw_for_dataset(tmp_path):
    """Raw dir backing the `dataset` fixture (src names danbooru_1.jpg/bing_2.png)."""
    raw = tmp_path / "raw_demo"
    raw.mkdir()
    (raw / "danbooru_1.jpg").write_bytes(make_png())
    (raw / "bing_2.png").write_bytes(make_png(color=(1, 2, 3)))
    return raw


class TestRefetchLoop:
    def test_rejected_image_is_replaced_by_refetch(self, client, tmp_path, stub_fetch,
                                                   stub_caption, stub_llama):
        r = client.post("/api/jobs", json={
            "name": "refetch_a", "sources": [{"name": "danbooru", "tags": "hatsune_miku"}],
            "limit": 4})
        assert r.status_code == 200
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")

        # the gate message shows the per-source yield so a silent zero-yield
        # source can't go unnoticed
        needed = next(e for e in job.events if e["type"] == "review_needed")
        assert "danbooru 4" in needed["message"]

        # round 1: 4 images fetched; reject one and ask for a replacement
        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert len(listing["items"]) == 4
        victim = listing["items"][0]["file"]
        r = client.post(f"/api/jobs/{job.id}/review",
                        json={"rejected": [victim], "action": "refetch"})
        assert r.status_code == 200

        wait_review_round(job, 1)
        assert len(stub_fetch) == 2
        assert stub_fetch[1]["limit"] == 1  # exactly the rejected count is replaced
        assert not (tmp_path / "raw" / "refetch_a" / victim).exists()
        assert (tmp_path / "raw" / "refetch_a" / "_rejected" / victim).exists()

        # round 2: 4 raw images again (3 kept + 1 replacement); approve
        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert len(listing["items"]) == 4
        assert listing["round"] == 1
        approve(client, job.id)
        wait_status(job, "done")

        items = json.loads((tmp_path / "dataset" / "refetch_a" / "items.json").read_text())
        assert len(items) == 4
        assert all(i["captioned"] for i in items)
        # the fetch config is recorded so the stage can be re-run later
        info = json.loads((tmp_path / "dataset" / "refetch_a" / "dataset_info.json").read_text())
        assert info["cfg"]["limit"] == 4

    def test_refetch_tops_up_a_shortfall_without_rejections(self, client, tmp_path,
                                                            stub_caption, stub_llama,
                                                            monkeypatch):
        calls = []

        def flaky_fetch(sources, tags, limit, out_dir, **kw):
            calls.append(limit)
            # the first round delivers only half the target
            n = limit if len(calls) > 1 else max(limit // 2, 1)
            write_raw(out_dir, [f"danbooru_s{len(calls)}_{i}.png" for i in range(n)])
            return out_dir

        monkeypatch.setattr(server_mod.fetch, "fetch_multi", flaky_fetch)
        r = client.post("/api/jobs", json={
            "name": "short_a", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 4})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        assert len(client.get(f"/api/jobs/{job.id}/review").json()["items"]) == 2

        client.post(f"/api/jobs/{job.id}/review",
                    json={"rejected": [], "action": "refetch"})
        wait_review_round(job, 1)
        assert calls == [4, 2]  # second round targets exactly the shortfall
        approve(client, job.id)
        wait_status(job, "done")

        items = json.loads((tmp_path / "dataset" / "short_a" / "items.json").read_text())
        assert len(items) == 4

    def test_deduper_is_seeded_from_meta_on_refetch(self, client, stub_fetch, stub_caption,
                                                    stub_llama):
        r = client.post("/api/jobs", json={
            "name": "seed_a", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 2})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        client.post(f"/api/jobs/{job.id}/review",
                    json={"rejected": ["danbooru_1.png"], "action": "refetch"})
        wait_review_round(job, 1)
        approve(client, job.id)
        wait_status(job, "done")
        # the replacement round got a deduper pre-seeded with round 1's hashes,
        # so it cannot re-download near-duplicates of the surviving images
        second = stub_fetch[1]["deduper"]
        assert isinstance(second, Deduper)
        assert len(second.md5s) == 2

    def test_refetch_honored_even_when_raw_exceeds_target(self, client, tmp_path,
                                                          stub_fetch, stub_caption,
                                                          stub_llama):
        # re-running a task over a raw dir that already holds images: baseline 3
        # + target 2 puts raw above target — a refetch must still replace the
        # exclusion instead of silently degrading into "approve and caption"
        write_raw(tmp_path / "raw" / "over_a",
                  ["danbooru_old_1.png", "danbooru_old_2.png", "danbooru_old_3.png"])
        r = client.post("/api/jobs", json={
            "name": "over_a", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 2})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert len(listing["items"]) == 5  # 3 old + 2 fetched

        victim = listing["items"][0]["file"]
        client.post(f"/api/jobs/{job.id}/review",
                    json={"rejected": [victim], "action": "refetch"})
        wait_review_round(job, 1)
        assert stub_fetch[1]["limit"] == 1  # exactly the excluded count
        approve(client, job.id)
        wait_status(job, "done")
        items = json.loads((tmp_path / "dataset" / "over_a" / "items.json").read_text())
        assert len(items) == 5  # 4 kept + 1 replacement

    def test_refetch_without_rejections_at_target_stays_in_review(self, client, stub_fetch,
                                                                  stub_caption, stub_llama):
        r = client.post("/api/jobs", json={
            "name": "noop_a", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 2})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        client.post(f"/api/jobs/{job.id}/review",
                    json={"rejected": [], "action": "refetch"})
        # the gate re-opens without fetching anything: refetching is never
        # allowed to slip into captioning on its own
        deadline = time.time() + 5
        while time.time() < deadline:
            if sum(1 for e in job.events if e.get("type") == "review_needed") >= 2:
                break
            time.sleep(0.05)
        assert len(stub_fetch) == 1
        assert job.status == "review"
        approve(client, job.id)
        wait_status(job, "done")
        assert not (server_mod.DATA_DIR / "dataset" / "noop_a" / "0002.txt").exists()

    def test_cancel_still_works_from_review(self, client, stub_fetch, stub_caption,
                                            stub_llama):
        r = client.post("/api/jobs", json={
            "name": "cancel_a", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 1})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        client.post(f"/api/jobs/{job.id}/cancel")
        wait_status(job, "canceled")
        assert not (server_mod.DATA_DIR / "dataset" / "cancel_a").exists()


class TestDeleteReviewItem:
    """The ✕ on a review card deletes that media on the spot (DELETE …/review/{file})."""

    def test_delete_removes_item_and_counts_for_refetch(self, client, tmp_path,
                                                       stub_fetch, stub_caption,
                                                       stub_llama):
        r = client.post("/api/jobs", json={
            "name": "delete_a", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 4})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        raw = tmp_path / "raw" / "delete_a"

        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert len(listing["items"]) == 4
        gone = [i["file"] for i in listing["items"][:2]]

        for name in gone:
            r = client.delete(f"/api/jobs/{job.id}/review/{name}")
            assert r.status_code == 200
            assert r.json()["deleted"] == name
            assert not (raw / name).exists()
            assert (raw / "_rejected" / name).exists()

        # the listing and the job record both see them as excluded right away
        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert len(listing["items"]) == 2
        assert not set(gone) & {i["file"] for i in listing["items"]}
        assert job.deleted == gone

        # refetch replaces exactly the two deleted items
        client.post(f"/api/jobs/{job.id}/review", json={"action": "refetch"})
        wait_review_round(job, 1)
        assert len(stub_fetch) == 2
        assert stub_fetch[1]["limit"] == 2
        assert client.get(f"/api/jobs/{job.id}/review").json()["round"] == 1

        approve(client, job.id)
        wait_status(job, "done")
        items = json.loads((tmp_path / "dataset" / "delete_a" / "items.json").read_text())
        assert len(items) == 4  # 2 kept + 2 replacements, none of the deleted ones

    def test_delete_guards(self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        r = client.post("/api/jobs", json={
            "name": "delete_guard", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 2})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        raw = tmp_path / "raw" / "delete_guard"

        # a name that is not in the review set, a traversal attempt and a
        # missing job are all refused
        assert client.delete(f"/api/jobs/{job.id}/review/nope.png").status_code == 404
        # an encoded traversal is refused by the router and, if it ever reached
        # the endpoint, by the "bare file name only" guard
        assert client.delete(
            f"/api/jobs/{job.id}/review/..%2Fjob.json").status_code in (404, 405)
        assert server_mod.delete_review_item(job.id, "../job.json").status_code == 404
        assert server_mod.delete_review_item(job.id, "sub/nope.png").status_code == 404
        assert client.delete("/api/jobs/nosuchjob/review/x.png").status_code == 404
        # nothing was parked by the refused calls
        assert not (raw / "_rejected").exists()

        # a job outside the review gate cannot drop media
        approve(client, job.id)
        wait_status(job, "done")
        assert client.delete(f"/api/jobs/{job.id}/review/x.png").status_code == 400


class TestGeometryAndPackStages:
    """The preset-driven tail of the pipeline: geometry pass + training pack."""

    def test_normalize_stage_writes_derivatives_without_touching_the_dataset(
            self, client, tmp_path, dataset):
        raw = tmp_path / "raw" / "demo"
        raw.mkdir(parents=True)
        img = Image.new("RGB", (400, 300), (255, 255, 255))
        img.paste(Image.new("RGB", (380, 280), (30, 90, 200)), (10, 10))
        img.save(raw / "bing_2.png")
        before = (dataset / "items.json").read_text()

        r = client.post("/api/datasets/demo/stages/normalize", json={"preset": "sd15"})
        assert r.status_code == 200
        body = r.json()
        assert body["normalized"] == 1 and body["failed"] == 0
        assert body["long_edge_cap"] == 1024
        assert (raw / "_norm" / "bing_2.png").is_file()
        # the shipped dataset is left alone: rebuilding renumbers items and
        # would throw away manual caption edits
        assert (dataset / "items.json").read_text() == before

    def test_pack_stage_writes_toml_and_preflight(self, client, dataset):
        r = client.post("/api/datasets/demo/stages/pack",
                        json={"preset": "sdxl", "repeats": 4, "batch_size": 2})
        assert r.status_code == 200
        body = r.json()
        assert body["train_config"] == "train_network.toml"
        assert body["status"] in {"ok", "warn", "fail"}
        assert (dataset / "train_network.toml").is_file()
        assert (dataset / "preflight.md").is_file()
        assert "resolution = 1024" in (dataset / "train_network.toml").read_text()
        report = json.loads((dataset / "preflight.json").read_text())
        assert report["preset"]["id"] == "sdxl"

    def test_pipeline_with_preset_runs_geometry_and_pack(
            self, client, tmp_path, stub_fetch, stub_caption, stub_llama):
        r = client.post("/api/jobs", json={
            "name": "preset_run", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 3, "trigger": "miku", "preset": "sd15"})
        assert r.status_code == 200
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        approve(client, job.id)
        wait_status(job, "done")

        raw = tmp_path / "raw" / "preset_run"
        ds = tmp_path / "dataset" / "preset_run"
        assert (raw / "normalize.json").is_file()
        assert (ds / "train_network.toml").is_file()
        assert (ds / "preflight.md").is_file()
        assert json.loads((ds / "dataset_info.json").read_text())["cfg"]["preset"] == "sd15"
        # the geometry stage is announced in the job log
        assert any("几何整理" in e.get("message", "") for e in job.events)


class TestGalleryAnyStage:
    def test_inflight_job_shows_as_live_card(self, client, tmp_path, stub_caption,
                                             stub_llama, monkeypatch):
        unblock = threading.Event()

        def blocking_fetch(sources, tags, limit, out_dir, **kw):
            unblock.wait(timeout=5)
            write_raw(out_dir, [f"danbooru_live_{i}.png" for i in range(limit)])
            return out_dir

        monkeypatch.setattr(server_mod.fetch, "fetch_multi", blocking_fetch)
        r = client.post("/api/jobs", json={
            "name": "live_a", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 2, "trigger": "miku"})
        job_id = r.json()["id"]

        cards = client.get("/api/datasets").json()
        card = next(c for c in cards if c["name"] == "live_a")
        assert card["live"] is True
        assert card["stage"] == "fetch"
        assert card["kind"] == "pipeline"

        unblock.set()
        job = server_mod.manager.jobs[job_id]
        wait_status(job, "review")

        # mid-flight detail: raw-stage view of the not-yet-built dataset
        detail = client.get("/api/datasets/live_a").json()
        assert detail["built"] is False
        assert len(detail["items"]) == 2
        assert all(i["captioned"] is False for i in detail["items"])
        assert detail["items"][0]["url"].startswith("/data/raw/live_a/")

        approve(client, job_id)
        wait_status(job, "done")

        cards = client.get("/api/datasets").json()
        card = next(c for c in cards if c["name"] == "live_a")
        assert "live" not in card  # finished: plain disk card again
        assert card["images"] == 2

    def test_topup_review_lists_only_new_files_and_appends(self, client, tmp_path, dataset,
                                                           raw_for_dataset, stub_fetch,
                                                           stub_caption, stub_llama):
        r = client.post("/api/datasets/demo/stages/fetch", json={"count": 2})
        assert r.status_code == 200
        job = server_mod.manager.jobs[r.json()["job_id"]]
        wait_status(job, "review")
        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert {i["file"] for i in listing["items"]} == {
            "danbooru_1.png", "danbooru_2.png"}  # only the new batch

        approve(client, job.id)
        wait_status(job, "done")

        items = json.loads((dataset / "items.json").read_text())
        assert len(items) == 4  # 2 original + 2 appended
        assert items[0]["caption"] == "A teal haired girl."  # manual edits intact
        assert items[2]["file"] == "0002.png" and items[2]["captioned"]
        info = json.loads((dataset / "dataset_info.json").read_text())
        assert info["images"] == 4

    def test_topup_rejects_new_batch_then_replaces(self, client, tmp_path, dataset,
                                                   raw_for_dataset, stub_fetch,
                                                   stub_caption, stub_llama):
        r = client.post("/api/datasets/demo/stages/fetch", json={"count": 2})
        job = server_mod.manager.jobs[r.json()["job_id"]]
        wait_status(job, "review")
        client.post(f"/api/jobs/{job.id}/review",
                    json={"rejected": ["danbooru_1.png"], "action": "refetch"})
        wait_review_round(job, 1)
        assert stub_fetch[1]["limit"] == 1  # replacement for the rejected newcomer
        approve(client, job.id)
        wait_status(job, "done")

        items = json.loads((dataset / "items.json").read_text())
        assert len(items) == 4  # 2 original + 2 replacements (1 rejected + 1 new)
        assert not (tmp_path / "raw_demo" / "danbooru_1.png").exists()

    def test_topup_without_dataset_dir_404(self, client, tmp_path, stub_fetch,
                                           stub_caption, stub_llama):
        write_raw(tmp_path / "raw" / "ghost", ["danbooru_9.png"])
        # not assembled yet: the raw view answers instead
        assert client.get("/api/datasets/ghost").status_code == 200
        assert client.post("/api/datasets/ghost/stages/fetch",
                           json={"count": 1}).status_code == 404

        # a full pipeline job over the same name assembles it (review sees all)
        r = client.post("/api/jobs", json={
            "name": "ghost", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 2})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        assert len(client.get(f"/api/jobs/{job.id}/review").json()["items"]) == 3
        approve(client, job.id)
        wait_status(job, "done")
        items = json.loads((tmp_path / "dataset" / "ghost" / "items.json").read_text())
        assert len(items) == 3  # 1 pre-existing + 2 fetched


class TestRestartRecovery:
    def test_job_record_persists_and_resumes_after_restart(self, client, tmp_path,
                                                           stub_fetch, stub_caption,
                                                           stub_llama):
        r = client.post("/api/jobs", json={
            "name": "resume_a", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 3})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        # the lifecycle state is on disk, not just in memory
        record = json.loads((tmp_path / "raw" / "resume_a" / "job.json").read_text())
        assert record["status"] == "review" and record["cfg"]["limit"] == 3

        # simulate a server restart: drop the in-memory jobs, reload from disk
        server_mod.manager.jobs = {}
        server_mod.manager.load_orphans()
        restored = next(j for j in server_mod.manager.jobs.values()
                        if server_mod._job_name(j) == "resume_a")
        assert restored.dormant and restored.status == "review"

        # opening the review page resumes the job; approving finishes it
        listing = client.get(f"/api/jobs/{restored.id}/review").json()
        assert listing["can_refetch"] is True and len(listing["items"]) == 3
        approve(client, restored)
        wait_status(restored, "done")
        items = json.loads((tmp_path / "dataset" / "resume_a" / "items.json").read_text())
        assert len(items) == 3

    def test_orphan_raw_dir_is_a_record_and_recovers(self, client, tmp_path,
                                                     stub_fetch, stub_caption,
                                                     stub_llama):
        # fetched images with no surviving job record (older version or a
        # killed process) still show up in the gallery and can be recovered
        write_raw(tmp_path / "raw" / "orphan_a",
                  ["danbooru_o1.png", "danbooru_o2.png", "danbooru_o3.png"])
        cards = client.get("/api/datasets").json()
        card = next(c for c in cards if c["name"] == "orphan_a")
        assert card["orphan"] is True and card["images"] == 3
        assert card["note"] == "未登记"
        assert card["has_raw"] is True
        assert card["reviewed"] is False

        detail = client.get("/api/datasets/orphan_a").json()
        assert detail["recoverable"] is True and detail["built"] is False
        # the caption page uses this to offer 「返回人工审核」 before assembly
        assert detail["has_raw"] is True

        r = client.post("/api/datasets/orphan_a/recover", json={"trigger": "miku"})
        assert r.status_code == 200
        job = server_mod.manager.jobs[r.json()["job_id"]]
        wait_status(job, "review")
        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert listing["can_refetch"] is False and len(listing["items"]) == 3
        approve(client, job.id)
        wait_status(job, "done")
        assert not (tmp_path / "dataset" / "orphan_a").exists()
        r = client.post("/api/datasets/orphan_a/stages/caption",
                        json={"mode": "long", "force": False})
        assert r.status_code == 200, r.text
        caption_job = server_mod.manager.jobs[r.json()["job_id"]]
        wait_status(caption_job, "done")
        items = json.loads((tmp_path / "dataset" / "orphan_a" / "items.json").read_text())
        assert len(items) == 3 and all(i["captioned"] for i in items)
        txt = (tmp_path / "dataset" / "orphan_a" / "0000.txt").read_text()
        assert txt.startswith("miku, caption for")  # trigger + description only

        # once assembled there is nothing left to recover
        assert client.post("/api/datasets/orphan_a/recover", json={}).status_code == 400

    def test_recover_review_waits_for_the_crop_stage(self, client, tmp_path,
                                                      stub_fetch, stub_caption,
                                                      stub_llama):
        write_raw(tmp_path / "raw" / "crop_gate",
                  ["danbooru_c1.png", "danbooru_c2.png"])
        r = client.post("/api/datasets/crop_gate/recover", json={"trigger": "miku"})
        assert r.status_code == 200
        job = server_mod.manager.jobs[r.json()["job_id"]]
        wait_status(job, "review")
        # Approve directly, without the test helper that pre-marks crop done.
        assert client.post(f"/api/jobs/{job.id}/review",
                           json={"action": "approve"}).status_code == 200
        wait_status(job, "done")
        card = next(c for c in client.get("/api/datasets").json()
                    if c["name"] == "crop_gate")
        assert card["reviewed"] is True and card["orphan"] is False
        assert card["note"] == "已审核"
        assert not (tmp_path / "dataset" / "crop_gate").exists()
        blocked = client.post("/api/datasets/crop_gate/stages/caption",
                              json={"mode": "long", "force": False})
        assert blocked.status_code == 409
        assert blocked.json()["code"] == "crop_required"
        assert client.post("/api/datasets/crop_gate/crop-done", json={}).status_code == 200
        r = client.post("/api/datasets/crop_gate/stages/caption",
                        json={"mode": "long", "force": False})
        assert r.status_code == 200, r.text
        caption_job = server_mod.manager.jobs[r.json()["job_id"]]
        wait_status(caption_job, "done")
        assert (tmp_path / "dataset" / "crop_gate" / "items.json").is_file()


class TestVideoReview:
    def _add_video(self, raw: Path, name: str):
        (raw / name).write_bytes(b"\x00" * 4096)
        with (raw / "meta.jsonl").open("a") as fh:
            fh.write(json.dumps(
                {"post_id": f"danbooru:{name}", "file": name, "url": "",
                 "tags": ["3d"], "rating": "g", "md5": f"m_{name}", "dhash": "",
                 "width": 640, "height": 480, "source": "danbooru",
                 "media": "video"}) + "\n")

    def _frame_data_url(self):
        buf = io.BytesIO()
        Image.effect_noise((320, 240), 64).convert("RGB").save(buf, "PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()

    def test_video_review_frame_extraction_and_sweep(self, client, tmp_path, stub_fetch,
                                                     stub_caption, stub_llama):
        r = client.post("/api/jobs", json={
            "name": "vid_a", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 1})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        raw = tmp_path / "raw" / "vid_a"
        self._add_video(raw, "danbooru_9.webm")

        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert {i["media"] for i in listing["items"]} == {"image", "video"}
        video_item = next(i for i in listing["items"] if i["media"] == "video")

        data_url = self._frame_data_url()
        r = client.post(f"/api/jobs/{job.id}/review/{video_item['file']}/frames",
                        json={"frames": [data_url, data_url]})
        assert r.status_code == 200
        assert r.json()["frames"] == ["danbooru_9_f0.png", "danbooru_9_f1.png"]
        assert (raw / "danbooru_9_f0.png").exists()
        assert not (raw / "danbooru_9.webm").exists()
        assert (raw / "_rejected" / "danbooru_9.webm").exists()

        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert all(i["media"] == "image" for i in listing["items"])
        assert len(listing["items"]) == 3  # 1 fetched image + 2 frames

        approve(client, job.id)
        wait_status(job, "done")
        items = json.loads((tmp_path / "dataset" / "vid_a" / "items.json").read_text())
        assert len(items) == 3

    def test_unextracted_videos_parked_on_approve(self, client, tmp_path, stub_fetch,
                                                  stub_caption, stub_llama):
        r = client.post("/api/jobs", json={
            "name": "vid_b", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 1})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        raw = tmp_path / "raw" / "vid_b"
        self._add_video(raw, "danbooru_9.webm")
        approve(client, job.id)
        wait_status(job, "done")
        assert not (raw / "danbooru_9.webm").exists()
        assert (raw / "_rejected" / "danbooru_9.webm").exists()

    def test_frames_endpoint_guards(self, client, tmp_path, stub_fetch, stub_caption,
                                    stub_llama):
        r = client.post("/api/jobs", json={
            "name": "vid_c", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 1})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        raw = tmp_path / "raw" / "vid_c"
        self._add_video(raw, "danbooru_9.webm")
        data_url = self._frame_data_url()

        # unknown video / unknown job
        assert client.post(f"/api/jobs/{job.id}/review/nope.webm/frames",
                           json={"frames": [data_url]}).status_code == 404
        assert client.post("/api/jobs/zzz/review/danbooru_9.webm/frames",
                           json={"frames": [data_url]}).status_code == 404

        # leaving the review gate closes the frames window
        approve(client, job.id)
        wait_status(job, "done")
        r = client.post(f"/api/jobs/{job.id}/review/danbooru_9.webm/frames",
                        json={"frames": [data_url]})
        assert r.status_code == 400
        assert "不在审核阶段" in r.json()["error"]


    def test_even_frames_server_side(self, client, tmp_path, stub_fetch, stub_caption,
                                     stub_llama):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            pytest.skip("ffmpeg not installed")
        import subprocess
        r = client.post("/api/jobs", json={
            "name": "vid_d", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 1})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        raw = tmp_path / "raw" / "vid_d"
        # meta row + placeholder first, then a real 3s mp4 (moov at end like
        # danbooru originals) overwrites the placeholder bytes
        self._add_video(raw, "danbooru_9.mp4")
        subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error",
             "-f", "lavfi", "-i", "testsrc=duration=3:size=320x240:rate=10",
             "-pix_fmt", "yuv420p", str(raw / "danbooru_9.mp4")],
            check=True, capture_output=True)

        r = client.post(f"/api/jobs/{job.id}/review/danbooru_9.mp4/frames/even",
                        json={"count": 3})
        assert r.status_code == 200
        assert len(r.json()["frames"]) == 3
        frames = sorted(p for p in raw.iterdir() if p.name.startswith("danbooru_9_f"))
        assert len(frames) == 3
        assert (raw / "_rejected" / "danbooru_9.mp4").exists()

        listing = client.get(f"/api/jobs/{job.id}/review").json()
        assert all(i["media"] == "image" for i in listing["items"])
        assert len(listing["items"]) == 4  # 1 fetched image + 3 sampled frames
        approve(client, job.id)
        wait_status(job, "done")


class TestCaptionStageRerun:
    def test_fills_uncaptioned_items_and_updates_txt(self, client, dataset, raw_for_dataset,
                                                     stub_caption, stub_llama):
        r = client.post("/api/datasets/demo/stages/caption", json={})
        assert r.status_code == 200
        job = server_mod.manager.jobs[r.json()["job_id"]]
        wait_status(job, "done")
        assert stub_caption == [{"mode": "long", "overwrite": False}]

        items = json.loads((dataset / "items.json").read_text())
        assert [i["captioned"] for i in items] == [True, True]
        assert "caption for bing_2.png" in (dataset / "0001.txt").read_text()
        info = json.loads((dataset / "dataset_info.json").read_text())
        assert info["uncaptioned"] == 0

    def test_force_overwrites_existing_captions(self, client, dataset, raw_for_dataset,
                                                stub_caption, stub_llama):
        r = client.post("/api/datasets/demo/stages/caption",
                        json={"force": True, "mode": "casual"})
        assert r.status_code == 200
        job = server_mod.manager.jobs[r.json()["job_id"]]
        wait_status(job, "done")
        assert stub_caption == [{"mode": "casual", "overwrite": True}]
        items = json.loads((dataset / "items.json").read_text())
        assert items[0]["caption"] == "caption for danbooru_1.jpg"

    def test_upload_only_dataset_captions_in_place(self, client, dataset, stub_llama,
                                                   monkeypatch):
        info = json.loads((dataset / "dataset_info.json").read_text())
        info["from"] = "/nonexistent-raw"
        (dataset / "dataset_info.json").write_text(json.dumps(info))

        class FakeClient:
            def __init__(self, url, mode="long", **kwargs):
                self.mode = mode

            def check_server(self):
                return "fake"

            def caption_image(self, path):
                return f"inplace {path.name}"

        monkeypatch.setattr(server_mod, "CaptionClient", FakeClient)
        r = client.post("/api/datasets/demo/stages/caption", json={})
        job = server_mod.manager.jobs[r.json()["job_id"]]
        wait_status(job, "done")
        items = json.loads((dataset / "items.json").read_text())
        assert items[1]["caption"] == "inplace 0001.png"
        assert "inplace 0001.png" in (dataset / "0001.txt").read_text()


class TestStageGuards:
    def test_fetch_stage_without_cfg_400(self, client, dataset):
        (dataset / "dataset_info.json").write_text(json.dumps({"trigger": "miku"}))
        r = client.post("/api/datasets/demo/stages/fetch", json={"count": 1})
        assert r.status_code == 400
        assert "采集配置" in r.json()["error"]

    def test_unknown_stage_400(self, client, dataset):
        assert client.post("/api/datasets/demo/stages/build", json={}).status_code == 400

    def test_unknown_dataset_404(self, client):
        assert client.post("/api/datasets/nope/stages/fetch", json={}).status_code == 404

    def test_caption_stage_explains_an_unassembled_collection(self, client, tmp_path):
        write_raw(tmp_path / "raw" / "raw_only", ["danbooru_1.png"])
        r = client.post("/api/datasets/raw_only/stages/caption", json={})
        assert r.status_code == 409
        assert "裁剪" in r.json()["error"]

    def test_second_job_with_same_name_blocked(self, client, stub_fetch, stub_caption,
                                               stub_llama):
        r = client.post("/api/jobs", json={
            "name": "dupe_a", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 1})
        wait_status(server_mod.manager.jobs[r.json()["id"]], "review")
        r2 = client.post("/api/jobs", json={
            "name": "dupe_a", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 1})
        assert r2.status_code == 400
        assert "进行中" in r2.json()["error"]

    def test_review_action_validated(self, client, stub_fetch, stub_caption, stub_llama):
        r = client.post("/api/jobs", json={
            "name": "act_a", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 1})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        r = client.post(f"/api/jobs/{job.id}/review",
                        json={"rejected": [], "action": "bogus"})
        assert r.status_code == 400


class TestDatasetDeleteGuards:
    def test_delete_refused_while_a_job_is_active(self, client, tmp_path, dataset,
                                                  stub_fetch, stub_caption, stub_llama):
        # an existing dataset (fixture) plus a live job with the same name: the
        # delete must not pull the directory out from under the running thread
        r = client.post("/api/jobs", json={
            "name": "demo", "sources": [{"name": "danbooru", "tags": "miku"}],
            "limit": 2})
        job = server_mod.manager.jobs[r.json()["id"]]
        wait_status(job, "review")
        blocked = client.delete("/api/datasets/demo?raw=1")
        assert blocked.status_code == 400
        assert "进行中" in blocked.json()["error"]
        assert dataset.is_dir()

        client.post(f"/api/jobs/{job.id}/cancel")
        wait_status(job, "canceled")
        assert client.delete("/api/datasets/demo").status_code == 200
        assert not dataset.is_dir()


class TestPresetBookkeeping:
    """The dataset remembers which base it was prepared for, without inventing a
    half-filled fetch config that would later fail validation."""

    def test_upscale_stage_keeps_the_preset_out_of_a_missing_cfg(self, client, tmp_path,
                                                                 stub_comfy):
        url, _state = stub_comfy
        # a dataset with no recorded fetch config at all
        ds = tmp_path / "dataset" / "noconfig"
        ds.mkdir(parents=True)
        raw = tmp_path / "raw" / "noconfig"
        raw.mkdir(parents=True)
        (raw / "a.jpg").write_bytes(make_png(size=(400, 300)))
        (ds / "dataset_info.json").write_text(json.dumps({"images": 0}))

        r = client.post("/api/datasets/noconfig/stages/upscale",
                        json={"preset": "sd15", "base_url": url})
        assert r.status_code == 200
        job = server_mod.manager.jobs[r.json()["job_id"]]
        for _ in range(100):
            if job.status in {"done", "error"}:
                break
            time.sleep(0.05)
        assert job.status == "done", job.events
        info = json.loads((ds / "dataset_info.json").read_text())
        assert info["preset"] == "sd15"
        assert info["hr_variants"] == 1
        assert "cfg" not in info  # never fabricate a partial fetch config

    def test_pack_stage_uses_the_recorded_top_level_preset(self, client, dataset):
        info_path = dataset / "dataset_info.json"
        info = json.loads(info_path.read_text())
        info.pop("cfg", None)
        info["preset"] = "sd15"
        info_path.write_text(json.dumps(info))
        r = client.post("/api/datasets/demo/stages/pack", json={})
        assert r.status_code == 200
        assert r.json()["preset"] == "sd15"
        assert "resolution = 512" in (dataset / "train_network.toml").read_text()


class TestCancelDormantJob:
    """A job restored after a restart waits at the gate with no thread; cancelling
    it must take effect immediately, otherwise it stays "review" forever and every
    delete / discard keeps answering 400."""

    def _dormant_job(self, tmp_path, name="dorm_a"):
        raw = tmp_path / "raw" / name
        raw.mkdir(parents=True)
        (raw / "danbooru_1.jpg").write_bytes(make_png())
        (raw / "meta.jsonl").write_text(json.dumps(
            {"file": "danbooru_1.jpg", "tags": ["1girl"], "source": "danbooru"}) + "\n")
        job = server_mod.Job("jobid123456", None, kind="pipeline",
                             params={"name": name, "count": 1})
        job.status = "review"
        job.dormant = True
        server_mod.manager.jobs[job.id] = job
        return job, raw

    def test_cancel_dormant_job_clears_it(self, client, tmp_path):
        job, raw = self._dormant_job(tmp_path)
        assert server_mod._active_job_for("dorm_a") is job
        r = client.post(f"/api/jobs/{job.id}/cancel")
        assert r.status_code == 200
        assert job.status == "canceled" and job.dormant is False
        assert server_mod._active_job_for("dorm_a") is None
        # ... and the collection can now be discarded in one go
        assert client.delete("/api/raw/dorm_a").status_code == 200
        assert not raw.is_dir()

    def test_cancel_dormant_job_shows_up_in_the_log(self, client, tmp_path):
        job, _raw = self._dormant_job(tmp_path, name="dorm_b")
        client.post(f"/api/jobs/{job.id}/cancel")
        assert any(e.get("type") == "canceled" for e in job.events)
        assert client.get(f"/api/jobs/{job.id}").json()["status"] == "canceled"


class TestCaptionProgressEvents:
    """The caption page paints the aurora on the file being captioned."""

    def test_every_image_announces_itself_before_and_after(self, tmp_path, monkeypatch):
        from ldp import caption as caption_mod

        raw = tmp_path / "raw"
        raw.mkdir()
        for name in ("a.jpg", "b.jpg"):
            Image.new("RGB", (64, 64), (12, 30, 48)).save(raw / name)

        class FakeClient:
            def __init__(self, url, model="", mode="long", max_tokens=512, max_edge=768,
                         **kwargs):
                self.mode = mode

            def check_server(self):
                return "fake"

            def caption_image(self, path):
                return f"cap {path.name}"

        monkeypatch.setattr(caption_mod, "CaptionClient", FakeClient)
        events = []
        caption_mod.caption_dir(raw, "http://127.0.0.1:1", mode="casual",
                                progress=events.append)

        begins = [event for event in events if event["type"] == "caption_begin"]
        assert [event["file"] for event in begins] == ["a.jpg", "b.jpg"]
        assert [event["index"] for event in begins] == [1, 2]
        done = [event for event in events if event["type"] == "caption_image"]
        assert [event["file"] for event in done] == ["a.jpg", "b.jpg"]
        # the text rides along so the UI can fill the tile without refetching
        assert [event["caption"] for event in done] == ["cap a.jpg", "cap b.jpg"]
