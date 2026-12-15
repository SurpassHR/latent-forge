"""Shared JSON reading and atomic file-write behaviour."""

from __future__ import annotations

import json
import stat
import threading

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from ldp import atomicio


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_read_json_falls_back_for_missing_corrupt_wrong_type_and_bad_utf8(tmp_path):
    fallback = {"safe": True}
    assert atomicio.read_json(tmp_path / "missing.json", fallback,
                              expected_type=dict) == fallback

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not valid json", encoding="utf-8")
    assert atomicio.read_json(corrupt, fallback, expected_type=dict) == fallback

    wrong_type = tmp_path / "list.json"
    wrong_type.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    assert atomicio.read_json(wrong_type, fallback, expected_type=dict) == fallback
    # Omitting expected_type preserves the caller's Any semantics.
    assert atomicio.read_json(wrong_type, []) == [1, 2, 3]

    bad_utf8 = tmp_path / "bad-utf8.json"
    bad_utf8.write_bytes(b'{"caption": "\xff"}')
    assert atomicio.read_json(bad_utf8, fallback, expected_type=dict) == fallback

    valid = tmp_path / "valid.json"
    valid.write_text(json.dumps({"caption": "中文", "items": [1]},
                                ensure_ascii=False), encoding="utf-8")
    assert atomicio.read_json(valid, {}, expected_type=dict) == {
        "caption": "中文",
        "items": [1],
    }


def test_atomic_write_text_and_json_replace_completely(tmp_path):
    target = tmp_path / "nested" / "state.txt"
    atomicio.atomic_write_text(target, "first\n")
    assert target.read_text(encoding="utf-8") == "first\n"

    atomicio.atomic_write_text(target, "second 中文\n")
    assert target.read_text(encoding="utf-8") == "second 中文\n"

    json_target = tmp_path / "nested" / "state.json"
    atomicio.atomic_write_json(json_target, {"caption": "中文", "items": [1]})
    assert json_target.read_text(encoding="utf-8") == (
        '{\n  "caption": "中文",\n  "items": [\n    1\n  ]\n}\n'
    )
    atomicio.atomic_write_json(json_target, {"a": 1}, indent=None,
                               trailing_newline=False)
    assert json_target.read_text(encoding="utf-8") == '{"a": 1}'
    assert not list((tmp_path / "nested").glob(".*.part"))


def test_atomic_write_failure_cleans_only_its_own_temp(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    target.write_text('{"old": true}\n', encoding="utf-8")
    foreign = tmp_path / ".foreign.part"
    foreign.write_text("keep me", encoding="utf-8")

    real_fsync = atomicio.os.fsync

    def fail_fsync(_fd):
        raise OSError("disk full")

    monkeypatch.setattr(atomicio.os, "fsync", fail_fsync)
    with pytest.raises(OSError, match="disk full"):
        atomicio.atomic_write_json(target, {"new": True})
    assert target.read_text(encoding="utf-8") == '{"old": true}\n'
    assert sorted(path.name for path in tmp_path.glob(".*.part")) == [foreign.name]
    assert foreign.read_text(encoding="utf-8") == "keep me"

    monkeypatch.setattr(atomicio.os, "fsync", real_fsync)
    real_replace = atomicio.os.replace

    def fail_replace(_source, _target):
        raise OSError("replace failed")

    monkeypatch.setattr(atomicio.os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        atomicio.atomic_write_text(target, "new value\n")
    assert target.read_text(encoding="utf-8") == '{"old": true}\n'
    assert sorted(path.name for path in tmp_path.glob(".*.part")) == [foreign.name]


def test_concurrent_writes_use_unique_exclusive_temp_names(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    count = 8
    barrier = threading.Barrier(count)
    seen: list[Path] = []
    seen_lock = threading.Lock()
    real_replace = atomicio.os.replace

    def synchronized_replace(source, destination):
        source_path = Path(source)
        assert source_path.exists()
        with seen_lock:
            seen.append(source_path)
        # All writers must have created distinct temp files simultaneously.
        barrier.wait(timeout=5)
        real_replace(source, destination)

    monkeypatch.setattr(atomicio.os, "replace", synchronized_replace)

    def write(index: int) -> None:
        atomicio.atomic_write_text(target, f"payload {index}\n")

    with ThreadPoolExecutor(max_workers=count) as pool:
        list(pool.map(write, range(count)))

    assert len(seen) == count
    assert len(set(seen)) == count
    assert all(path.parent == tmp_path and path.name.endswith(".part")
               for path in seen)
    assert not any(path.exists() for path in seen)
    assert target.read_text(encoding="utf-8") in {
        f"payload {index}\n" for index in range(count)
    }
    assert not list(tmp_path.glob(".*.part"))


def test_private_json_sets_0600_before_fsync_and_replace(tmp_path, monkeypatch):
    target = tmp_path / "auth.json"
    target.write_text('{"old": true}\n', encoding="utf-8")
    target.chmod(0o644)
    events: list[tuple[str, object]] = []
    real_chmod = atomicio.os.chmod
    real_fsync = atomicio.os.fsync
    real_replace = atomicio.os.replace

    def recording_chmod(path, mode):
        events.append(("chmod", stat.S_IMODE(mode)))
        real_chmod(path, mode)

    def recording_fsync(fd):
        events.append(("fsync", None))
        real_fsync(fd)

    def recording_replace(source, destination):
        events.append(("replace", _mode(Path(source))))
        real_replace(source, destination)

    monkeypatch.setattr(atomicio.os, "chmod", recording_chmod)
    monkeypatch.setattr(atomicio.os, "fsync", recording_fsync)
    monkeypatch.setattr(atomicio.os, "replace", recording_replace)

    atomicio.write_private_json(target, {"token": "secret"})

    assert events == [("chmod", 0o600), ("fsync", None), ("replace", 0o600)]
    assert _mode(target) == 0o600
    assert json.loads(target.read_text(encoding="utf-8")) == {"token": "secret"}
    assert target.read_text(encoding="utf-8").endswith("\n")
    assert not list(tmp_path.glob(".*.part"))


def test_atomic_write_secure_writes_text_or_bytes_privately(tmp_path, monkeypatch):
    observed: list[int] = []
    real_replace = atomicio.os.replace

    def inspect_replace(source, destination):
        observed.append(_mode(Path(source)))
        real_replace(source, destination)

    monkeypatch.setattr(atomicio.os, "replace", inspect_replace)

    text_path = tmp_path / "secret.txt"
    atomicio.atomic_write_secure(text_path, "token=secret\n")
    assert text_path.read_text(encoding="utf-8") == "token=secret\n"
    assert _mode(text_path) == 0o600

    bytes_path = tmp_path / "secret.bin"
    atomicio.atomic_write_secure(bytes_path, b"\x00secret\xff")
    assert bytes_path.read_bytes() == b"\x00secret\xff"
    assert _mode(bytes_path) == 0o600
    assert observed == [0o600, 0o600]
