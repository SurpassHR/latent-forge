"""Batch review exclusion and restore at the human review gate."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server as server_mod
from tests.test_filters import make_png
from tests.test_stages import (stub_caption, stub_fetch, stub_llama,  # noqa: F401
                               wait_status)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def start_review_job(client, name, count=3):
    r = client.post("/api/jobs", json={
        "name": name, "sources": [{"name": "danbooru", "tags": "miku"}],
        "limit": count})
    assert r.status_code == 200, r.text
    job = server_mod.manager.jobs[r.json()["id"]]
    wait_status(job, "review")
    raw = Path(server_mod.DATA_DIR) / "raw" / name
    names = sorted(p.name for p in raw.iterdir()
                   if p.is_file() and p.suffix.lower() in server_mod.fetch.MEDIA_EXTS)
    assert len(names) == count
    return job, raw, names


def test_review_listing_includes_sorted_rejected(client, stub_fetch, stub_caption,
                                                 stub_llama):  # noqa: F811
    job, _, names = start_review_job(client, "batch_listing")
    chosen = [names[2], names[0]]

    r = client.post(f"/api/jobs/{job.id}/review/reject", json={"files": chosen})
    assert r.status_code == 200, r.text

    listing = client.get(f"/api/jobs/{job.id}/review").json()
    assert listing["rejected"] == sorted(chosen)
    assert {item["file"] for item in listing["items"]} == {names[1]}
    # the listing's existing contract is still present
    assert set(listing) >= {"job_id", "status", "round", "can_refetch", "items",
                            "crop_done", "preset", "upscale"}


def test_batch_reject_validates_every_name_before_moving(client, stub_fetch,
                                                         stub_caption,
                                                         stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "batch_validate")
    victim = names[0]

    for bad in ("missing.png", "../job.json"):
        r = client.post(f"/api/jobs/{job.id}/review/reject",
                        json={"files": [victim, bad]})
        assert r.status_code == 404, r.text
        assert (raw / victim).is_file()
        assert not (raw / "_rejected").exists()
        assert job.deleted == []

    # review_files is a snapshot hint, not an image-CRUD gate: every active raw
    # file shown in the review gallery stays movable.
    job.review_files = names[1:]
    r = client.post(f"/api/jobs/{job.id}/review/reject",
                    json={"files": [names[1], names[0]]})
    assert r.status_code == 200, r.text
    assert set(r.json()["changed"]) == {names[0], names[1]}
    assert (raw / names[2]).is_file()
    assert all((raw / "_rejected" / name).is_file() for name in names[:2])
    assert set(job.deleted) == {names[0], names[1]}


def test_batch_reject_is_deduplicated_and_idempotent(client, stub_fetch,
                                                     stub_caption,
                                                     stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "batch_reject")
    job.review_files = list(names)
    before = len(job.events)

    r = client.post(f"/api/jobs/{job.id}/review/reject",
                    json={"files": [names[0], names[0], names[1]]})
    assert r.status_code == 200, r.text
    assert job.deleted == names[:2]
    assert job.review_files == names[2:]
    assert (raw / "_rejected" / names[0]).is_file()
    assert (raw / "_rejected" / names[1]).is_file()
    logs = [e for e in job.events[before:] if e.get("type") == "log"]
    assert len(logs) == 1

    before = len(job.events)
    r = client.post(f"/api/jobs/{job.id}/review/reject",
                    json={"files": [names[0], names[1]]})
    assert r.status_code == 200, r.text
    assert job.deleted == names[:2]
    assert job.review_files == names[2:]
    logs = [e for e in job.events[before:] if e.get("type") == "log"]
    assert len(logs) == 1


def test_batch_restore_respects_job_state_and_is_idempotent(client, stub_fetch,
                                                            stub_caption,
                                                            stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "batch_restore")
    job.review_files = list(names)
    original = {name: (raw / name).read_bytes() for name in names}
    r = client.post(f"/api/jobs/{job.id}/review/reject",
                    json={"files": names[:2]})
    assert r.status_code == 200, r.text

    r = client.post(f"/api/jobs/{job.id}/review/restore",
                    json={"files": [names[0]]})
    assert r.status_code == 200, r.text
    assert (raw / names[0]).read_bytes() == original[names[0]]
    assert not (raw / "_rejected" / names[0]).exists()
    assert job.deleted == [names[1]]
    assert names[0] in job.review_files

    before = len(job.events)
    r = client.post(f"/api/jobs/{job.id}/review/restore",
                    json={"files": [names[0], names[0]]})
    assert r.status_code == 200, r.text
    assert job.deleted == [names[1]]
    assert job.review_files.count(names[0]) == 1
    logs = [e for e in job.events[before:] if e.get("type") == "log"]
    assert len(logs) == 1


def test_batch_restore_validates_before_moving_and_only_this_jobs_rejects(
        client, stub_fetch, stub_caption, stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "batch_restore_validate")
    r = client.post(f"/api/jobs/{job.id}/review/reject",
                    json={"files": names[:2]})
    assert r.status_code == 200, r.text

    for bad in ("missing.png", "../job.json"):
        r = client.post(f"/api/jobs/{job.id}/review/restore",
                        json={"files": [names[0], bad]})
        assert r.status_code == 404, r.text
        assert (raw / "_rejected" / names[0]).is_file()
        assert job.deleted == names[:2]

    # a file parked by some other round/job is not restorable by this one
    stray = raw / "_rejected" / "stray.png"
    stray.write_bytes(make_png())
    r = client.post(f"/api/jobs/{job.id}/review/restore",
                    json={"files": ["stray.png"]})
    assert r.status_code == 404, r.text
    assert stray.is_file()
    assert not (raw / "stray.png").exists()


def test_batch_restore_never_overwrites_an_active_file(client, stub_fetch,
                                                       stub_caption,
                                                       stub_llama):  # noqa: F811
    job, raw, names = start_review_job(client, "batch_no_overwrite")
    victim = names[0]
    r = client.post(f"/api/jobs/{job.id}/review/reject",
                    json={"files": [victim]})
    assert r.status_code == 200, r.text
    parked = (raw / "_rejected" / victim).read_bytes()

    active = make_png(color=(255, 10, 10))
    (raw / victim).write_bytes(active)
    r = client.post(f"/api/jobs/{job.id}/review/restore",
                    json={"files": [victim]})
    assert r.status_code == 409, r.text
    assert (raw / victim).read_bytes() == active
    assert (raw / "_rejected" / victim).read_bytes() == parked
    assert job.deleted == [victim]
