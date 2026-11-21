"""Single-step reject/restore helpers for raw datasets."""

import json
from pathlib import Path

import pytest

from ldp.restore import reject_files, restore_files
from tests.test_filters import make_png


def make_raw(tmp_path: Path) -> Path:
    raw = tmp_path / "raw" / "demo"
    raw.mkdir(parents=True)
    for name, color in (("a.jpg", 10), ("b.jpg", 60), ("c.jpg", 120)):
        (raw / name).write_bytes(make_png(color=(color, 20, 30)))
    (raw / "labels.json").write_text(json.dumps({
        "b.jpg": {"verdict": "reject", "note": "wrong"},
    }))
    return raw


def test_reject_and_restore_is_a_single_reversible_operation(tmp_path):
    raw = make_raw(tmp_path)
    rejected = reject_files(raw, ["b.jpg"])
    assert rejected["moved"] == ["b.jpg"]
    assert not (raw / "b.jpg").exists()
    assert (raw / "_rejected" / "b.jpg").is_file()

    restored = restore_files(raw, ["b.jpg"])
    assert restored["restored"] == ["b.jpg"]
    assert (raw / "b.jpg").is_file()
    assert not (raw / "_rejected" / "b.jpg").exists()
    labels = json.loads((raw / "labels.json").read_text())
    assert labels["b.jpg"]["verdict"] == "keep"
    assert labels["b.jpg"]["note"] == "wrong"


def test_restore_all_and_idempotence(tmp_path):
    raw = make_raw(tmp_path)
    reject_files(raw, ["a.jpg", "b.jpg"])
    restored = restore_files(raw)
    assert restored["restored"] == ["a.jpg", "b.jpg"]
    again = restore_files(raw, ["a.jpg"])
    assert again["restored"] == []
    assert again["skipped"] == [{"file": "a.jpg", "reason": "already_restored"}]


def test_restore_never_overwrites_an_active_file(tmp_path):
    raw = make_raw(tmp_path)
    reject_files(raw, ["b.jpg"])
    (raw / "b.jpg").write_bytes(make_png(color=(255, 0, 0)))
    active = (raw / "b.jpg").read_bytes()
    result = restore_files(raw, ["b.jpg"])
    assert result["restored"] == []
    assert result["skipped"] == [{"file": "b.jpg", "reason": "conflict"}]
    assert (raw / "b.jpg").read_bytes() == active
    assert (raw / "_rejected" / "b.jpg").is_file()


def test_restore_can_undo_reserve_and_rejects_unsafe_names(tmp_path):
    raw = make_raw(tmp_path)
    reserve = raw / "_reserve"
    reserve.mkdir()
    (reserve / "c.jpg").write_bytes((raw / "c.jpg").read_bytes())
    (raw / "c.jpg").unlink()
    result = restore_files(raw, source="reserve")
    assert result["restored"] == ["c.jpg"]
    assert (raw / "c.jpg").is_file()

    with pytest.raises(ValueError):
        reject_files(raw, ["../escape.jpg"])
    with pytest.raises(ValueError):
        restore_files(raw, ["../escape.jpg"])


def test_dry_run_does_not_touch_the_filesystem(tmp_path):
    raw = make_raw(tmp_path)
    reject_files(raw, ["b.jpg"])
    result = restore_files(raw, ["b.jpg"], dry_run=True)
    assert result["restored"] == ["b.jpg"]
    assert not (raw / "b.jpg").exists()
    assert (raw / "_rejected" / "b.jpg").is_file()
