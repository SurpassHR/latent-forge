"""Stable content fingerprints and remote-upload receipts for datasets.

Fizgig keeps uploaded datasets under a name, so the same remote path can stay
visible after a local rebuild.  A path alone is therefore not evidence that
the remote copy is current.  This module records what was actually uploaded:
a deterministic fingerprint over the files Fizgig receives (relative path,
size and SHA-256 of the bytes, including every ``.txt`` caption), plus the
remote folder and upload size.

The receipt file is ordinary runtime state under ``data/``.  It is keyed by
remote dataset name, so a Studio restart can compare the next enqueue/continue
against the previous upload without trusting mtimes or the remote path alone.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile

from pathlib import Path
from typing import Any

from .fizgig import DATASET_SUFFIXES


CACHE_FILE = "dataset_uploads.json"
SCHEMA = 1
ALGORITHM = "sha256-tree-v1"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint_dataset(directory: Path) -> dict[str, Any]:
    """Return a stable fingerprint for the files Fizgig will upload.

    The digest covers every direct child image/.txt file in sorted relative
    path order.  Each entry contributes ``relative_path\\0size\\0sha256``.
    The image bytes are hashed too, so replacing a picture with one of the
    same byte length is still detected.  Timestamps are never read.

    ``files`` counts images (not captions); ``total_files`` counts both.  The
    name ``files`` is what the enqueue API exposes as the number of pictures
    re-uploaded (for example 37).
    """
    root = Path(directory)
    if not root.is_dir():
        raise FileNotFoundError(f"数据集目录不存在：{root}")
    paths = sorted(
        (path for path in root.iterdir()
         if path.is_file() and path.suffix.lower() in DATASET_SUFFIXES),
        key=lambda path: path.name,
    )
    if not paths:
        raise ValueError("数据集里没有可上传的图片或 caption")

    digest = hashlib.sha256()
    images = 0
    captions = 0
    total_bytes = 0
    for path in paths:
        relative = path.relative_to(root).as_posix()
        size = path.stat().st_size
        content_hash = sha256_file(path)
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(size).encode("ascii"))
        digest.update(b"\0")
        digest.update(content_hash.encode("ascii"))
        digest.update(b"\n")
        total_bytes += size
        if path.suffix.lower() == ".txt":
            captions += 1
        else:
            images += 1
    return {
        "algorithm": ALGORITHM,
        "fingerprint": digest.hexdigest(),
        "files": images,
        "images": images,
        "captions": captions,
        "total_files": len(paths),
        "bytes": total_bytes,
    }


def _cache_path(data_dir: Path) -> Path:
    return Path(data_dir) / CACHE_FILE


def load_records(data_dir: Path) -> dict[str, Any]:
    try:
        data = json.loads(_cache_path(data_dir).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    records = data.get("datasets")
    return records if isinstance(records, dict) else {}


def get_record(data_dir: Path, name: str) -> dict[str, Any]:
    record = load_records(data_dir).get(str(name))
    return record if isinstance(record, dict) else {}


def record_matches(record: dict[str, Any], fingerprint: dict[str, Any], *,
                   remote_name: str = "", remote_path: str = "") -> bool:
    if not record or not fingerprint:
        return False
    if record.get("schema") != SCHEMA:
        return False
    if record.get("algorithm") != ALGORITHM:
        return False
    if str(record.get("fingerprint") or "") != str(fingerprint.get("fingerprint") or ""):
        return False
    if remote_name and str(record.get("remote_name") or "") != str(remote_name):
        return False
    if remote_path and str(record.get("remote_path") or "") != str(remote_path):
        return False
    return True


def record_upload(data_dir: Path, name: str, fingerprint: dict[str, Any], *,
                  remote_name: str, remote_path: str, upload_bytes: int,
                  uploaded_at: str, source: str = "fizgig") -> dict[str, Any]:
    """Persist the receipt for one successful remote upload."""
    records = load_records(data_dir)
    record = {
        "schema": SCHEMA,
        "algorithm": ALGORITHM,
        "fingerprint": str(fingerprint.get("fingerprint") or ""),
        "files": int(fingerprint.get("files") or 0),
        "images": int(fingerprint.get("images") or 0),
        "captions": int(fingerprint.get("captions") or 0),
        "total_files": int(fingerprint.get("total_files") or 0),
        "content_bytes": int(fingerprint.get("bytes") or 0),
        "upload_bytes": int(upload_bytes or 0),
        "remote_name": str(remote_name),
        "remote_path": str(remote_path),
        "uploaded_at": str(uploaded_at),
        "source": str(source),
    }
    records[str(name)] = record
    path = _cache_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"schema": SCHEMA, "datasets": records},
                         ensure_ascii=False, indent=2) + "\n"
    handle = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", prefix=f".{path.name}.", suffix=".part",
        dir=path.parent, delete=False,
    )
    temp_path = Path(handle.name)
    try:
        with handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)
    return record
