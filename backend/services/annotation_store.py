"""Persistent file storage and versioned publishing for annotation datasets.

Extracted from ``annotation_service.py`` without behavior changes. Symbols keep
their original names; ``annotation_service`` re-exports them so existing call
sites and tests keep working.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time
from typing import Any
import uuid

from ..config import get_data_dir


COORDINATE_SPACE_ID = "normalized-v1"
COORDINATE_SPACE: dict[str, Any] = {
    "id": COORDINATE_SPACE_ID,
    "space": "normalized",
    "range": [0, 1],
    "origin": "top-left",
    "axes": "x-right, y-down",
    "bbox": "x, y, w, h (top-left origin, normalized extents)",
    "seg": "polygon points [[x, y], ...] (normalized, at least 3 points)",
}

STORAGE_LINKED = "linked"
STORAGE_LEGACY = "legacy-cloned"
ANNOTATION_FILE_SCHEMA = 1


def _now_ms() -> int:
    return int(time.time() * 1000)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _ascii_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "_", (name or "annotation").strip().lower()).strip("._-")
    return slug or "annotation"


def _safe_component(value: str, label: str) -> str:
    text = str(value or "").strip()
    if (
        not text
        or text in {".", ".."}
        or not re.fullmatch(r"[A-Za-z0-9._-]+", text)
    ):
        raise ValueError(f"{label} 必须是 ASCII 安全路径组件：{value!r}")
    return text


def annotations_dir() -> Path:
    """Runtime directory for annotation datasets (not an archive snapshot)."""
    return get_data_dir() / "annotations"


def _dataset_dir(collection_id: str) -> Path:
    return annotations_dir() / _safe_component(collection_id, "collection_id")


def _annotation_files_dir(collection_id: str) -> Path:
    return _dataset_dir(collection_id) / "annotations"


def _json_bytes(payload: Any) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _read_json_file(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _publish_new_file(target: Path, payload: bytes) -> Path:
    """Write a new file atomically without ever replacing an existing path."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(
        f".{target.name}.{os.getpid()}.{uuid.uuid4().hex}.part"
    )
    try:
        with open(part, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        if (
            part.stat().st_size != len(payload)
            or _sha256_file(part) != _sha256_bytes(payload)
        ):
            raise RuntimeError(f"标注文件写入校验失败：{target.name}")
        try:
            os.link(part, target)
        except FileExistsError as exc:
            raise ValueError(f"标注文件已存在，拒绝覆盖：{target}") from exc
        except OSError as exc:
            if exc.errno not in (
                errno.EPERM,
                errno.EACCES,
                errno.ENOTSUP,
                errno.EOPNOTSUPP,
            ):
                raise
            try:
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            except FileExistsError as exists_exc:
                raise ValueError(f"标注文件已存在，拒绝覆盖：{target}") from exists_exc
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(payload)
                    fh.flush()
                    os.fsync(fh.fileno())
            except BaseException:
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
        return target
    finally:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass


def _annotation_filename(annotation_id: str, revision: int) -> str:
    safe_id = _safe_component(annotation_id, "annotation_id")
    if revision <= 1:
        return f"{safe_id}.json"
    return f"{safe_id}.r{revision}.{uuid.uuid4().hex[:8]}.json"


def _annotation_revision_from_name(annotation_id: str, filename: str) -> int:
    if filename == f"{annotation_id}.json":
        return 1
    match = re.fullmatch(
        rf"{re.escape(annotation_id)}\.r(\d+)\.[0-9a-f]+\.json", filename
    )
    return int(match.group(1)) if match else 0


def _next_annotation_revision(collection_id: str, annotation_id: str) -> int:
    directory = _annotation_files_dir(collection_id)
    if not directory.exists():
        return 1
    highest = 0
    for path in directory.iterdir():
        if not path.is_file() or path.name.startswith("."):
            continue
        highest = max(
            highest, _annotation_revision_from_name(annotation_id, path.name)
        )
    return highest + 1


def _annotation_doc(
    *,
    annotation_id: str,
    collection_id: str,
    revision: int,
    deleted: bool,
    asset_id: str,
    source_asset_id: str,
    source_collection_id: str,
    image_sha256: str,
    label: str,
    geometry: dict[str, Any],
    confidence: float | None,
    model: str,
    source_run: str,
    reviewed: bool,
    created_at: int,
    updated_at: int,
) -> dict[str, Any]:
    return {
        "schema": ANNOTATION_FILE_SCHEMA,
        "kind": "annotation",
        "id": annotation_id,
        "collectionId": collection_id,
        "revision": int(revision),
        "deleted": bool(deleted),
        "assetId": asset_id,
        "sourceAssetId": source_asset_id,
        "sourceCollectionId": source_collection_id,
        "imageSha256": image_sha256,
        "coordinateSpace": COORDINATE_SPACE,
        "coordinateSpaceId": COORDINATE_SPACE_ID,
        "label": label,
        "geometry": geometry,
        "confidence": confidence,
        "model": model,
        "sourceRun": source_run,
        "reviewed": bool(reviewed),
        "createdAt": int(created_at),
        "updatedAt": int(updated_at),
    }


def _write_annotation_revision(
    collection_id: str, doc: dict[str, Any]
) -> Path:
    annotation_id = str(doc.get("id") or "")
    revision = int(doc.get("revision") or 1)
    target = (
        _annotation_files_dir(collection_id)
        / _annotation_filename(annotation_id, revision)
    )
    return _publish_new_file(target, _json_bytes(doc))


def _write_dataset_files_staging(
    collection_id: str,
    dataset_doc: dict[str, Any],
    annotation_docs: list[dict[str, Any]],
) -> Path:
    root = annotations_dir()
    root.mkdir(parents=True, exist_ok=True)
    staging = root / f".{_safe_component(collection_id, 'collection_id')}.{uuid.uuid4().hex}.part"
    try:
        staging.mkdir()
        _publish_new_file(staging / "dataset.json", _json_bytes(dataset_doc))
        annotation_dir = staging / "annotations"
        annotation_dir.mkdir()
        for doc in annotation_docs:
            filename = _annotation_filename(
                str(doc["id"]), int(doc.get("revision") or 1)
            )
            _publish_new_file(annotation_dir / filename, _json_bytes(doc))
        return staging
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _publish_dataset_dir(staging: Path, collection_id: str) -> Path:
    final_dir = _dataset_dir(collection_id)
    if final_dir.exists():
        raise ValueError(f"标注数据集目录已存在，拒绝覆盖：{final_dir}")
    final_dir.parent.mkdir(parents=True, exist_ok=True)
    os.rename(staging, final_dir)
    return final_dir


def _sync_dataset_from_files(conn: sqlite3.Connection, collection_id: str) -> None:
    """Reconcile DB index rows with the persistent annotation files."""
    ds_dir = _dataset_dir(collection_id)
    if not ds_dir.is_dir():
        return

    dataset_doc = _read_json_file(ds_dir / "dataset.json")
    if isinstance(dataset_doc, dict) and str(
        dataset_doc.get("collectionId") or ""
    ) == collection_id:
        images = dataset_doc.get("images")
        if isinstance(images, list):
            for image in images:
                if not isinstance(image, dict):
                    continue
                source_id = str(image.get("sourceAssetId") or "").strip()
                if not source_id:
                    continue
                source_collection_id = str(image.get("sourceCollectionId") or "")
                image_sha = str(image.get("imageSha256") or "")
                width = image.get("width")
                height = image.get("height")
                created_at = int(image.get("createdAt") or 0)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO annotation_assets (
                        collection_id, source_asset_id, source_collection_id,
                        source_sha256, width, height, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        collection_id,
                        source_id,
                        source_collection_id,
                        image_sha,
                        width,
                        height,
                        created_at,
                    ),
                )
                conn.execute(
                    """
                    UPDATE annotation_assets
                    SET source_collection_id = CASE
                            WHEN source_collection_id IS NULL OR source_collection_id = ''
                            THEN ? ELSE source_collection_id END,
                        source_sha256 = CASE
                            WHEN source_sha256 IS NULL OR source_sha256 = ''
                            THEN ? ELSE source_sha256 END,
                        width = COALESCE(width, ?),
                        height = COALESCE(height, ?)
                    WHERE collection_id = ? AND source_asset_id = ?
                    """,
                    (
                        source_collection_id,
                        image_sha,
                        width,
                        height,
                        collection_id,
                        source_id,
                    ),
                )

    annotation_dir = _annotation_files_dir(collection_id)
    if not annotation_dir.is_dir():
        return

    latest: dict[str, tuple[tuple[int, int, str], dict[str, Any]]] = {}
    for path in sorted(annotation_dir.glob("*.json")):
        if not path.is_file() or path.name.startswith("."):
            continue
        doc = _read_json_file(path)
        if not isinstance(doc, dict):
            continue
        if str(doc.get("collectionId") or "") != collection_id:
            continue
        annotation_id = str(doc.get("id") or "").strip()
        if not annotation_id:
            continue
        revision = int(doc.get("revision") or 1)
        updated_at = int(doc.get("updatedAt") or doc.get("createdAt") or 0)
        rank = (revision, updated_at, path.name)
        current = latest.get(annotation_id)
        if current is None or rank > current[0]:
            latest[annotation_id] = (rank, doc)

    for annotation_id, (_, doc) in latest.items():
        source_id = str(
            doc.get("sourceAssetId") or doc.get("assetId") or ""
        ).strip()
        if source_id:
            conn.execute(
                """
                INSERT OR IGNORE INTO annotation_assets (
                    collection_id, source_asset_id, source_collection_id,
                    source_sha256, width, height, created_at
                ) VALUES (?, ?, ?, ?, NULL, NULL, ?)
                """,
                (
                    collection_id,
                    source_id,
                    str(doc.get("sourceCollectionId") or ""),
                    str(doc.get("imageSha256") or ""),
                    int(doc.get("createdAt") or doc.get("updatedAt") or 0),
                ),
            )
        if bool(doc.get("deleted")):
            conn.execute(
                "DELETE FROM annotations WHERE id = ? AND collection_id = ?",
                (annotation_id, collection_id),
            )
            continue
        geometry = doc.get("geometry")
        if not isinstance(geometry, dict):
            continue
        kind = str(geometry.get("kind") or "")
        if kind not in {"bbox", "seg"}:
            continue
        label = str(doc.get("label") or "").strip()
        if not label:
            continue
        asset_id = str(doc.get("assetId") or source_id)
        created_at = int(doc.get("createdAt") or doc.get("updatedAt") or 0)
        updated_at = int(doc.get("updatedAt") or created_at)
        conn.execute(
            """
            INSERT INTO annotations (
                id, collection_id, asset_id, source_asset_id, label,
                geometry_kind, geometry_json, confidence, model, source_run,
                reviewed, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                collection_id = excluded.collection_id,
                asset_id = excluded.asset_id,
                source_asset_id = excluded.source_asset_id,
                label = excluded.label,
                geometry_kind = excluded.geometry_kind,
                geometry_json = excluded.geometry_json,
                confidence = excluded.confidence,
                model = excluded.model,
                source_run = excluded.source_run,
                reviewed = excluded.reviewed,
                updated_at = excluded.updated_at
            """,
            (
                annotation_id,
                collection_id,
                asset_id,
                source_id,
                label,
                kind,
                json.dumps(geometry, ensure_ascii=False),
                doc.get("confidence"),
                str(doc.get("model") or ""),
                str(doc.get("sourceRun") or ""),
                int(bool(doc.get("reviewed"))),
                created_at,
                updated_at,
            ),
        )


def _dataset_document(
    *,
    collection_id: str,
    name: str,
    source_collection_id: str,
    model: str,
    source_run: str,
    storage_mode: str,
    created_at: int,
    updated_at: int,
    images: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema": ANNOTATION_FILE_SCHEMA,
        "kind": "annotation-dataset",
        "collectionId": collection_id,
        "name": name,
        "sourceCollectionId": source_collection_id,
        "model": model,
        "sourceRun": source_run,
        "coordinateSpace": COORDINATE_SPACE,
        "coordinateSpaceId": COORDINATE_SPACE_ID,
        "storageMode": storage_mode,
        "createdAt": created_at,
        "updatedAt": updated_at,
        "images": images,
    }

