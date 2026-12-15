from __future__ import annotations

import json
import os

from ldp import dataset_cache
from tests.test_filters import make_png


def _dataset(tmp_path):
    root = tmp_path / "dataset"
    root.mkdir()
    for index in range(3):
        (root / f"{index:04d}.png").write_bytes(make_png(size=(24, 24)))
        (root / f"{index:04d}.txt").write_text(f"caption {index}\n")
    return root


def test_fingerprint_covers_paths_sizes_and_caption_contents(tmp_path):
    root = _dataset(tmp_path)
    before = dataset_cache.fingerprint_dataset(root)
    assert before["files"] == 3
    assert before["captions"] == 3
    assert before["bytes"] > 0

    stamp = 1_700_000_000
    for path in root.iterdir():
        os.utime(path, (stamp, stamp))
    after_mtime = dataset_cache.fingerprint_dataset(root)
    assert after_mtime["fingerprint"] == before["fingerprint"]

    (root / "0001.txt").write_text("caption 1, corrected\n")
    changed = dataset_cache.fingerprint_dataset(root)
    assert changed["fingerprint"] != before["fingerprint"]
    assert changed["files"] == before["files"]


def test_upload_receipt_roundtrip_and_remote_matching(tmp_path):
    root = _dataset(tmp_path)
    fingerprint = dataset_cache.fingerprint_dataset(root)
    dataset_cache.record_upload(
        tmp_path, "demo", fingerprint,
        remote_name="demo", remote_path="/uploads/demo", upload_bytes=123,
        uploaded_at="2026-12-09T23:00:00+00:00",
    )
    record = dataset_cache.get_record(tmp_path, "demo")
    assert record["fingerprint"] == fingerprint["fingerprint"]
    assert record["remote_path"] == "/uploads/demo"
    assert record["files"] == 3
    assert record["upload_bytes"] == 123
    assert dataset_cache.record_matches(
        record, fingerprint, remote_name="demo", remote_path="/uploads/demo")
    assert not dataset_cache.record_matches(
        record, fingerprint, remote_name="demo", remote_path="/uploads/other")

    saved = json.loads((tmp_path / dataset_cache.CACHE_FILE).read_text())
    assert saved["schema"] == dataset_cache.SCHEMA
    assert "demo" in saved["datasets"]
    raw = (tmp_path / dataset_cache.CACHE_FILE).read_text(encoding="utf-8")
    assert raw.startswith('{\n  "schema": 1,\n  "datasets": {')
    assert raw.endswith("\n")
    assert not list(tmp_path.glob(".*.part"))


def test_cache_read_falls_back_for_invalid_utf8(tmp_path):
    (tmp_path / dataset_cache.CACHE_FILE).write_bytes(b"\xff\xfe")
    assert dataset_cache.load_records(tmp_path) == {}
