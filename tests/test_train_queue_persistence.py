"""The training queue file must survive a stale writer and a corrupt read."""

import json

import pytest

from ldp.trainqueue import TrainingQueue


def make_queue(path):
    return TrainingQueue(
        lambda: path,
        client_factory=lambda: None,
        dataset_check=lambda name: True,
        upload_dataset=lambda name: {},
        interval=0.01,
        autostart=False,
    )


def write_jobs(path, status="failed"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"jobs": [{"id": "tq_1", "name": "demo",
                                          "status": status, "created": 1.0}]}))


def test_a_corrupt_queue_file_is_kept_and_restored_from_the_backup(tmp_path):
    path = tmp_path / "train_queue.json"
    write_jobs(path)
    queue = make_queue(path)
    assert [job["id"] for job in queue.list()] == ["tq_1"]

    # Every save keeps the previous readable file as .bak.
    queue.remove("tq_1")
    assert json.loads((tmp_path / "train_queue.json.bak").read_text())["jobs"]
    assert queue.list() == []

    # A half-written file used to mean "empty queue, and the next save wipes it".
    path.write_text('{"jobs": [{"id": "tq_1"')
    recovered = make_queue(path).list()
    assert [job["id"] for job in recovered] == ["tq_1"]
    assert list(tmp_path.glob("train_queue.json.corrupt-*"))


def test_an_unreadable_file_without_a_backup_is_not_overwritten(tmp_path):
    path = tmp_path / "train_queue.json"
    path.write_text("not json")

    with pytest.raises(RuntimeError, match="没有覆盖"):
        make_queue(path).list()
    assert path.read_text() == "not json"
