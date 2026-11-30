"""The training queue lives in SQLite and writes one row at a time."""

import json
import sqlite3

from ldp.train_store import TrainingStore
from ldp.trainqueue import TrainingQueue


def make_store(path):
    return TrainingStore(lambda: path)


def job(job_id, status="queued", created=1.0):
    return {"id": job_id, "name": job_id, "status": status, "created": created}


def rows(path):
    with sqlite3.connect(path) as conn:
        return [row[0] for row in conn.execute("SELECT id FROM jobs ORDER BY created, id")]


def test_rows_are_written_one_at_a_time_and_never_replace_the_queue(tmp_path):
    path = tmp_path / "train_queue.sqlite3"
    first = make_store(path)
    first.record(job("tq_a"))

    # A second writer (another Studio process, or the MCP client) adds its row…
    second = make_store(path)
    second.record(job("tq_b", created=2.0))
    assert rows(path) == ["tq_a", "tq_b"]

    # …and the first one flushing its older view must not delete it.
    first.record(job("tq_a", status="running"))
    first.flush([job("tq_a", status="running")])
    assert rows(path) == ["tq_a", "tq_b"]

    first.forget("tq_a")
    assert rows(path) == ["tq_b"]


def test_a_legacy_json_queue_is_imported_once(tmp_path):
    db = tmp_path / "train_queue.sqlite3"
    legacy = tmp_path / "train_queue.json"
    legacy.write_text(json.dumps({"jobs": [job("tq_old")]}))

    store = make_store(db)
    assert [item["id"] for item in store.list()] == ["tq_old"]
    assert not legacy.exists()
    assert list(tmp_path.glob("train_queue.json.imported-*"))
    assert rows(db) == ["tq_old"]


def test_an_unreadable_legacy_file_is_kept_and_the_database_starts_empty(tmp_path):
    db = tmp_path / "train_queue.sqlite3"
    legacy = tmp_path / "train_queue.json"
    legacy.write_text("not json")

    store = make_store(db)
    assert store.list() == []
    assert legacy.read_text() == "not json"
    assert list(tmp_path.glob("train_queue.json.corrupt-*"))


def test_a_restart_marks_running_jobs_interrupted(tmp_path):
    path = tmp_path / "train_queue.sqlite3"
    make_store(path).record(job("tq_run", status="running"))

    queue = TrainingQueue(
        lambda: path,
        client_factory=lambda: None,
        dataset_check=lambda name: True,
        upload_dataset=lambda name: {},
        interval=0.01,
        autostart=False,
    )
    assert queue.list()[0]["status"] == "interrupted"
    assert rows(path) == ["tq_run"]
