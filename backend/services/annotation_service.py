"""Annotation datasets backed by annotation files and linked source assets."""

from __future__ import annotations

from datetime import datetime, timezone
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import time
from typing import Any
import uuid
import zipfile

from ..config import exports_dir, get_data_dir
from ..db import (
    get_conn,
    serialize_asset,
    serialize_collection,
    touch_collections_updated_at,
)
from ..events import event_bus
from ..schemas import (
    AnnotationCreateIn,
    AnnotationDatasetCreateIn,
    AnnotationGeometryIn,
    AnnotationPatchIn,
)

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


class AnnotationConflictError(ValueError):
    """Raised when an annotation edit conflicts with current state."""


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


def _clean_label(label: str) -> str:
    text = str(label or "").strip()
    if not text:
        raise ValueError("标注 label 不能为空")
    return text


def _clean_geometry(geometry: dict[str, Any] | AnnotationGeometryIn) -> dict[str, Any]:
    if isinstance(geometry, AnnotationGeometryIn):
        model = geometry
    else:
        model = AnnotationGeometryIn.model_validate(geometry)
    eps = 1e-6

    def _finite(value: Any, label: str) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} 必须是数字") from exc
        if not math.isfinite(number):
            raise ValueError(f"{label} 必须是有限数字")
        return number

    if model.kind == "bbox":
        if model.points is not None:
            raise ValueError("bbox 不能包含 points")
        x = _finite(model.x, "bbox.x")
        y = _finite(model.y, "bbox.y")
        w = _finite(model.w, "bbox.w")
        h = _finite(model.h, "bbox.h")
        if x < -eps or y < -eps or w <= 0 or h <= 0:
            raise ValueError("bbox 的 x/y/w/h 必须有效且 w/h > 0")
        if x + w > 1 + eps or y + h > 1 + eps:
            raise ValueError("bbox 必须位于归一化坐标 [0,1] 内")
        return model.normalized()
    if model.kind != "seg":
        raise ValueError(f"不支持的标注 geometry kind：{model.kind!r}")
    if any(value is not None for value in (model.x, model.y, model.w, model.h)):
        raise ValueError("seg 不能包含 bbox 字段")
    points = model.points or []
    if len(points) < 3:
        raise ValueError("seg 至少需要 3 个归一化坐标点")
    for idx, point in enumerate(points):
        if len(point) != 2:
            raise ValueError("seg 每个点必须是 [x, y]")
        px = _finite(point[0], f"seg.points[{idx}].x")
        py = _finite(point[1], f"seg.points[{idx}].y")
        if not (-eps <= px <= 1 + eps) or not (-eps <= py <= 1 + eps):
            raise ValueError("seg 坐标必须在 [0,1] 内")
    return model.normalized()


def _clean_confidence(confidence: float | None) -> float | None:
    if confidence is None:
        return None
    value = float(confidence)
    if not 0 <= value <= 1:
        raise ValueError("confidence 必须在 0..1 之间")
    return value


def _parse_dimensions(dimensions: str | None) -> tuple[int | None, int | None]:
    match = re.fullmatch(r"\s*(\d+)\s*[xX]\s*(\d+)\s*", str(dimensions or ""))
    if not match:
        return None, None
    return int(match.group(1)), int(match.group(2))


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (name,),
    ).fetchone()
    return row is not None


def _legacy_asset_map(conn: sqlite3.Connection, collection_id: str) -> dict[str, str]:
    if not _table_exists(conn, "annotation_assets_legacy"):
        return {}
    rows = conn.execute(
        """
        SELECT source_asset_id, asset_id
        FROM annotation_assets_legacy
        WHERE collection_id = ?
        """,
        (collection_id,),
    ).fetchall()
    out: dict[str, str] = {}
    for row in rows:
        source_id = str(row["source_asset_id"] or "").strip()
        asset_id = str(row["asset_id"] or "").strip()
        if source_id and asset_id:
            out[source_id] = asset_id
    return out


def _dataset_meta(conn: sqlite3.Connection, collection_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM annotation_datasets WHERE collection_id = ?",
        (collection_id,),
    ).fetchone()
    return dict(row) if row else {}


def _dataset_storage_mode(
    conn: sqlite3.Connection, collection_id: str, meta: dict[str, Any] | None = None
) -> str:
    info = meta if meta is not None else _dataset_meta(conn, collection_id)
    stored = str(info.get("storage_mode") or "").strip()
    if stored in {STORAGE_LINKED, STORAGE_LEGACY}:
        return stored
    if _legacy_asset_map(conn, collection_id):
        return STORAGE_LEGACY
    cloned = conn.execute(
        "SELECT 1 FROM assets WHERE collection_id = ? LIMIT 1",
        (collection_id,),
    ).fetchone()
    return STORAGE_LEGACY if cloned else STORAGE_LINKED


def _fetch_link_rows(
    conn: sqlite3.Connection, collection_id: str
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT collection_id, source_asset_id, source_collection_id,
               source_sha256, width, height, created_at
        FROM annotation_assets
        WHERE collection_id = ?
        ORDER BY created_at ASC, source_asset_id ASC
        """,
        (collection_id,),
    ).fetchall()
    legacy_map = _legacy_asset_map(conn, collection_id)
    links = [dict(row) for row in rows]
    for link in links:
        link["legacy_asset_id"] = legacy_map.get(
            str(link.get("source_asset_id") or ""), ""
        )
    return links


def _find_link(
    conn: sqlite3.Connection, collection_id: str, source_asset_id: str
) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT collection_id, source_asset_id, source_collection_id,
               source_sha256, width, height, created_at
        FROM annotation_assets
        WHERE collection_id = ? AND source_asset_id = ?
        """,
        (collection_id, source_asset_id),
    ).fetchone()
    if not row:
        return None
    link = dict(row)
    link["legacy_asset_id"] = _legacy_asset_map(conn, collection_id).get(
        source_asset_id, ""
    )
    return link


def _resolve_link(
    conn: sqlite3.Connection, link: dict[str, Any]
) -> dict[str, Any]:
    source_id = str(link.get("source_asset_id") or "")
    source_row = conn.execute(
        "SELECT * FROM assets WHERE id = ?", (source_id,)
    ).fetchone()
    source = dict(source_row) if source_row else None
    image_path: Path | None = None
    availability = "available"
    unavailable_reason = ""
    if source:
        raw_path = str(source.get("current_path") or source.get("orig_path") or "")
        if raw_path:
            image_path = Path(raw_path)
        if source.get("trashed"):
            availability = "trashed"
            unavailable_reason = "source_asset_trashed"
        elif image_path is None or not image_path.exists():
            availability = "missing"
            unavailable_reason = "source_file_missing"
    else:
        availability = "deleted"
        unavailable_reason = "source_asset_deleted"

    legacy_asset_id = str(link.get("legacy_asset_id") or "")
    legacy_row: dict[str, Any] | None = None
    if legacy_asset_id:
        legacy_raw = conn.execute(
            "SELECT * FROM assets WHERE id = ?", (legacy_asset_id,)
        ).fetchone()
        if legacy_raw:
            candidate = dict(legacy_raw)
            candidate_path = str(
                candidate.get("current_path") or candidate.get("orig_path") or ""
            )
            if (
                not candidate.get("trashed")
                and candidate_path
                and Path(candidate_path).exists()
            ):
                legacy_row = candidate

    width = link.get("width")
    height = link.get("height")
    if (width is None or height is None) and source:
        sw, sh = _parse_dimensions(source.get("dimensions"))
        width = width if width is not None else sw
        height = height if height is not None else sh
    sha = str(
        link.get("source_sha256")
        or (source.get("sha256") if source else "")
        or ""
    )
    source_collection_id = str(
        link.get("source_collection_id")
        or (source.get("collection_id") if source else "")
        or ""
    )
    return {
        "source": source,
        "legacy_clone": legacy_row,
        "image_path": image_path,
        "availability": availability,
        "unavailable_reason": unavailable_reason,
        "source_collection_id": source_collection_id,
        "source_sha256": sha,
        "width": width,
        "height": height,
    }


def _ensure_source_available(
    conn: sqlite3.Connection, link: dict[str, Any]
) -> None:
    resolved = _resolve_link(conn, link)
    availability = str(resolved.get("availability") or "")
    if availability == "available":
        return
    reason = str(resolved.get("unavailable_reason") or "")
    if availability == "trashed" or reason == "source_asset_trashed":
        detail = "源图已被移入回收站"
    elif availability == "missing" or reason == "source_file_missing":
        detail = "源图文件缺失"
    elif availability == "deleted" or reason == "source_asset_deleted":
        detail = "源资产已被删除"
    else:
        detail = "源图当前不可用"
    raise AnnotationConflictError(f"{detail}，标注当前为只读，无法保存修改")


def _serialize_annotation(
    row: sqlite3.Row | dict[str, Any],
    *,
    link: dict[str, Any] | None = None,
) -> dict[str, Any]:
    r = dict(row)
    geometry_raw = r.get("geometry_json")
    if isinstance(geometry_raw, str):
        try:
            geometry = json.loads(geometry_raw or "{}")
        except (TypeError, ValueError):
            geometry = {}
    elif isinstance(geometry_raw, dict):
        geometry = geometry_raw
    else:
        geometry = {}
    source_id = str(r.get("source_asset_id") or r.get("asset_id") or "")
    asset_id = str(r.get("asset_id") or source_id)
    return {
        "id": r["id"],
        "collectionId": r["collection_id"],
        "assetId": asset_id,
        "sourceAssetId": source_id,
        "sourceCollectionId": (
            str(link.get("source_collection_id") or "") if link else ""
        ),
        "imageSha256": (
            str(link.get("source_sha256") or "") if link else ""
        ),
        "coordinateSpaceId": COORDINATE_SPACE_ID,
        "label": r["label"],
        "geometry": geometry,
        "confidence": r.get("confidence"),
        "model": r.get("model") or "",
        "sourceRun": r.get("source_run") or "",
        "reviewed": bool(r.get("reviewed")),
        "createdAt": int(r["created_at"]),
        "updatedAt": int(r.get("updated_at") or r["created_at"]),
    }


def _fetch_annotation_rows(
    conn: sqlite3.Connection, collection_id: str, *, asset_id: str | None = None
) -> list[sqlite3.Row]:
    if asset_id:
        return conn.execute(
            """
            SELECT n.* FROM annotations n
            WHERE n.collection_id = ?
              AND (n.source_asset_id = ? OR n.asset_id = ?)
            ORDER BY n.created_at ASC, n.id ASC
            """,
            (collection_id, asset_id, asset_id),
        ).fetchall()
    return conn.execute(
        """
        SELECT n.* FROM annotations n
        WHERE n.collection_id = ?
        ORDER BY n.created_at ASC, n.id ASC
        """,
        (collection_id,),
    ).fetchall()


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


def _unavailable_asset_placeholder(
    source_id: str,
    link: dict[str, Any],
    resolved: dict[str, Any],
) -> dict[str, Any]:
    source = resolved.get("source") or {}
    width = resolved.get("width")
    height = resolved.get("height")
    dimensions = (
        f"{width}x{height}" if width is not None and height is not None else None
    )
    return {
        "id": source_id,
        "title": str(source.get("title") or "源图不可用"),
        "kind": "image",
        "origin": str(source.get("origin") or "linked"),
        "aspectRatio": str(source.get("aspect_ratio") or "1:1"),
        "numericRatio": float(source.get("numeric_ratio") or 1.0),
        "dimensions": source.get("dimensions") or dimensions,
        "durationSec": source.get("duration_sec"),
        "resolution": source.get("resolution"),
        "model": source.get("model"),
        "thinkingLevel": source.get("thinking_level"),
        "prompt": source.get("prompt"),
        "ingredientIds": None,
        "thumbnailUrl": None,
        "originalThumbnailUrl": None,
        "sha256": resolved.get("source_sha256") or "",
        "favorite": False,
        "collectionId": resolved.get("source_collection_id") or "",
        "dateGroup": "",
        "createdAt": int(link.get("created_at") or 0),
        "trashed": resolved.get("availability") == "trashed",
        "trashedAt": None,
        "upscaled": False,
        "upscaleScale": None,
        "cropBox": None,
        "cropSkipped": False,
        "caption": "",
        "captionStatus": "none",
        "captionModel": None,
    }


def _serialize_dataset(
    conn: sqlite3.Connection,
    col_row: sqlite3.Row | dict[str, Any],
    *,
    include_details: bool = True,
) -> dict[str, Any]:
    col = dict(col_row)
    collection_id = str(col["id"])
    _sync_dataset_from_files(conn, collection_id)
    meta = _dataset_meta(conn, collection_id)
    storage_mode = _dataset_storage_mode(conn, collection_id, meta)
    legacy = storage_mode == STORAGE_LEGACY

    links = _fetch_link_rows(conn, collection_id)
    links_by_source = {
        str(link["source_asset_id"]): link for link in links
    }
    annotation_rows = _fetch_annotation_rows(conn, collection_id)
    annotations: list[dict[str, Any]] = []
    by_source: dict[str, list[dict[str, Any]]] = {}
    by_asset: dict[str, list[dict[str, Any]]] = {}
    for row in annotation_rows:
        source_id = str(row["source_asset_id"] or row["asset_id"] or "")
        link = links_by_source.get(source_id)
        ann = _serialize_annotation(row, link=link)
        annotations.append(ann)
        by_source.setdefault(ann["sourceAssetId"], []).append(ann)
        by_asset.setdefault(ann["assetId"], []).append(ann)

    created_at = int(meta.get("created_at") or col["created_at"])
    updated_at = int(meta.get("updated_at") or col.get("updated_at") or created_at)
    available_count = 0
    unavailable_count = 0
    assets_out: list[dict[str, Any]] = []
    for link in links:
        resolved = _resolve_link(conn, link)
        availability = str(resolved["availability"])
        if availability == "available":
            available_count += 1
        else:
            unavailable_count += 1
        if not include_details:
            continue
        source_id = str(link["source_asset_id"])
        legacy_asset_id = str(link.get("legacy_asset_id") or "")
        source = resolved.get("source")
        if source:
            base = serialize_asset(source)
        else:
            base = _unavailable_asset_placeholder(source_id, link, resolved)
        asset_id_field = (
            legacy_asset_id if legacy and legacy_asset_id else source_id
        )
        base["id"] = source_id
        base["assetId"] = asset_id_field
        base["sourceAssetId"] = source_id
        base["sourceCollectionId"] = resolved["source_collection_id"]
        base["sourceSha256"] = resolved["source_sha256"]
        base["sourceImagePath"] = (
            str(resolved["image_path"])
            if resolved.get("image_path") is not None
            else None
        )
        base["linked"] = True
        base["availability"] = availability
        base["unavailable"] = availability != "available"
        base["unavailableReason"] = resolved["unavailable_reason"]
        base["width"] = resolved.get("width")
        base["height"] = resolved.get("height")
        base["linkedAt"] = int(link.get("created_at") or 0)
        base["legacyAssetId"] = legacy_asset_id
        legacy_clone = resolved.get("legacy_clone")
        base["legacyFallback"] = bool(
            legacy_clone and availability != "available"
        )
        base["source"] = {
            "assetId": source_id,
            "collectionId": resolved["source_collection_id"],
            "sha256": resolved["source_sha256"],
            "imagePath": base["sourceImagePath"],
            "width": resolved.get("width"),
            "height": resolved.get("height"),
            "availability": availability,
        }
        if availability != "available":
            base["thumbnailUrl"] = None
            base["originalThumbnailUrl"] = None
        if legacy_clone and availability != "available":
            base["legacyClone"] = serialize_asset(legacy_clone)
        asset_annotations = (
            by_source.get(source_id)
            or by_asset.get(asset_id_field)
            or []
        )
        base["annotations"] = asset_annotations
        base["annotationCount"] = len(asset_annotations)
        base["reviewedCount"] = sum(
            1 for ann in asset_annotations if ann["reviewed"]
        )
        assets_out.append(base)

    summary: dict[str, Any] = {
        "id": collection_id,
        "collectionId": collection_id,
        "name": col["name"],
        "parentId": col.get("parent_id"),
        "datasetType": "annotation",
        "sourceCollectionId": meta.get("source_collection_id") or "",
        "model": meta.get("model") or "",
        "sourceRun": meta.get("source_run") or "",
        "coordinateSpace": COORDINATE_SPACE,
        "storageMode": storage_mode,
        "legacy": legacy,
        "writable": not legacy,
        "linked": True,
        "createdAt": created_at,
        "updatedAt": updated_at,
        "trashed": bool(col.get("trashed")),
        "assetCount": len(links),
        "availableAssetCount": available_count,
        "unavailableAssetCount": unavailable_count,
        "annotationCount": len(annotations),
        "reviewedCount": sum(1 for ann in annotations if ann["reviewed"]),
    }
    if not include_details:
        return summary
    return {
        **summary,
        "assets": assets_out,
        "annotations": annotations,
    }


def _get_annotation_collection(
    conn: sqlite3.Connection, collection_id: str, *, allow_trashed: bool = False
) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM collections WHERE id = ?", (collection_id,)
    ).fetchone()
    if not row:
        raise KeyError(f"Annotation dataset not found: {collection_id}")
    if (row["dataset_type"] or "") != "annotation":
        raise ValueError(f"集合 {collection_id} 不是标注数据集")
    if not allow_trashed and row["trashed"]:
        raise KeyError(f"Annotation dataset not found: {collection_id}")
    return row


def list_annotation_datasets(*, include_trashed: bool = False) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM collections
            WHERE dataset_type = 'annotation'
              AND (? = 1 OR trashed = 0)
            ORDER BY created_at ASC, id ASC
            """,
            (1 if include_trashed else 0,),
        ).fetchall()
        return [
            _serialize_dataset(conn, row, include_details=False)
            for row in rows
        ]


def get_annotation_dataset(collection_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = _get_annotation_collection(conn, collection_id)
        return _serialize_dataset(conn, row, include_details=True)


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


def create_annotation_dataset(
    body: AnnotationDatasetCreateIn | dict[str, Any],
) -> dict[str, Any]:
    if isinstance(body, dict):
        body = AnnotationDatasetCreateIn.model_validate(body)
    name = body.name.strip() or "标注数据集"
    model = body.model.strip()
    source_run = body.sourceRun.strip()

    ordered_source_ids: list[str] = []
    seen: set[str] = set()
    for det in body.detections:
        asset_id = det.assetId.strip()
        if asset_id and asset_id not in seen:
            seen.add(asset_id)
            ordered_source_ids.append(asset_id)
    for raw_id in body.assetIds:
        asset_id = str(raw_id or "").strip()
        if asset_id and asset_id not in seen:
            seen.add(asset_id)
            ordered_source_ids.append(asset_id)
    if not ordered_source_ids:
        raise ValueError("请提供至少一张源图（detections 或 assetIds）")

    now_ms = _now_ms()
    col_id = f"col-{uuid.uuid4().hex[:10]}"
    with get_conn() as conn:
        if body.sourceCollectionId:
            src_col = conn.execute(
                "SELECT id FROM collections WHERE id = ? AND trashed = 0",
                (body.sourceCollectionId,),
            ).fetchone()
            if not src_col:
                raise ValueError(f"源集合不存在或已删除：{body.sourceCollectionId}")
        placeholders = ",".join("?" for _ in ordered_source_ids)
        src_rows = conn.execute(
            f"SELECT * FROM assets WHERE id IN ({placeholders})",
            ordered_source_ids,
        ).fetchall()
        by_id = {str(row["id"]): dict(row) for row in src_rows}
        missing = [aid for aid in ordered_source_ids if aid not in by_id]
        if missing:
            raise ValueError(f"源图不存在：{', '.join(missing)}")

        link_rows: list[dict[str, Any]] = []
        for idx, source_id in enumerate(ordered_source_ids):
            src = by_id[source_id]
            if src.get("trashed"):
                raise ValueError(f"源图已在回收站：{source_id}")
            if src.get("kind") != "image":
                raise ValueError(
                    f"标注数据集只支持图片，不支持：{source_id}（{src.get('kind')}）"
                )
            image_path = Path(
                str(src.get("current_path") or src.get("orig_path") or "")
            )
            if not str(src.get("current_path") or src.get("orig_path") or "") or not image_path.exists():
                raise ValueError(f"源图文件缺失：{source_id} ({image_path})")
            image_sha = _sha256_file(image_path)
            width, height = _parse_dimensions(src.get("dimensions"))
            link_rows.append(
                {
                    "source_asset_id": source_id,
                    "source_collection_id": str(src.get("collection_id") or ""),
                    "source_sha256": image_sha,
                    "width": width,
                    "height": height,
                    "created_at": now_ms + idx,
                }
            )
        links_by_source = {
            str(row["source_asset_id"]): row for row in link_rows
        }
        first_source_collection = next(
            (
                str(row["source_collection_id"])
                for row in link_rows
                if row["source_collection_id"]
            ),
            "",
        )
        dataset_source_collection = (
            body.sourceCollectionId or first_source_collection
        )

        annotation_docs: list[dict[str, Any]] = []
        for idx, det in enumerate(body.detections):
            source_id = det.assetId.strip()
            link = links_by_source.get(source_id)
            if not link:
                raise ValueError(f"检测结果引用了不存在的源图：{source_id}")
            label = _clean_label(det.label)
            geometry = det.geometry.normalized()
            confidence = _clean_confidence(det.confidence)
            ann_id = f"ann_{uuid.uuid4().hex[:12]}"
            ts = now_ms + idx
            annotation_docs.append(
                _annotation_doc(
                    annotation_id=ann_id,
                    collection_id=col_id,
                    revision=1,
                    deleted=False,
                    asset_id=source_id,
                    source_asset_id=source_id,
                    source_collection_id=str(link["source_collection_id"]),
                    image_sha256=str(link["source_sha256"]),
                    label=label,
                    geometry=geometry,
                    confidence=confidence,
                    model=det.model.strip() or model,
                    source_run=det.sourceRun.strip() or source_run,
                    reviewed=bool(det.reviewed),
                    created_at=ts,
                    updated_at=ts,
                )
            )

        dataset_doc = _dataset_document(
            collection_id=col_id,
            name=name,
            source_collection_id=dataset_source_collection,
            model=model,
            source_run=source_run,
            storage_mode=STORAGE_LINKED,
            created_at=now_ms,
            updated_at=now_ms,
            images=[
                {
                    "sourceAssetId": row["source_asset_id"],
                    "sourceCollectionId": row["source_collection_id"],
                    "imageSha256": row["source_sha256"],
                    "width": row["width"],
                    "height": row["height"],
                    "createdAt": row["created_at"],
                }
                for row in link_rows
            ],
        )

        staging = _write_dataset_files_staging(
            col_id, dataset_doc, annotation_docs
        )
        published = False
        try:
            conn.execute(
                """
                INSERT INTO collections (
                    id, name, parent_id, favorite, date_group, created_at, updated_at, trashed,
                    expanded, dataset_type, trigger_word, scheme, caption_mode
                ) VALUES (?, ?, ?, 0, '今天', ?, ?, 0, 1, 'annotation', '', 'style', 'long')
                """,
                (col_id, name, body.parentId, now_ms, now_ms),
            )
            conn.execute(
                """
                INSERT INTO annotation_datasets (
                    collection_id, source_collection_id, model, source_run,
                    coordinate_space, storage_mode, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    col_id,
                    dataset_source_collection,
                    model,
                    source_run,
                    COORDINATE_SPACE_ID,
                    STORAGE_LINKED,
                    now_ms,
                    now_ms,
                ),
            )
            for link in link_rows:
                conn.execute(
                    """
                    INSERT INTO annotation_assets (
                        collection_id, source_asset_id, source_collection_id,
                        source_sha256, width, height, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        col_id,
                        link["source_asset_id"],
                        link["source_collection_id"],
                        link["source_sha256"],
                        link["width"],
                        link["height"],
                        link["created_at"],
                    ),
                )
            for doc in annotation_docs:
                conn.execute(
                    """
                    INSERT INTO annotations (
                        id, collection_id, asset_id, source_asset_id, label,
                        geometry_kind, geometry_json, confidence, model, source_run,
                        reviewed, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        doc["id"],
                        col_id,
                        doc["assetId"],
                        doc["sourceAssetId"],
                        doc["label"],
                        doc["geometry"]["kind"],
                        json.dumps(doc["geometry"], ensure_ascii=False),
                        doc["confidence"],
                        doc["model"],
                        doc["sourceRun"],
                        int(bool(doc["reviewed"])),
                        doc["createdAt"],
                        doc["updatedAt"],
                    ),
                )
            touch_collections_updated_at(conn, [col_id], ts_ms=now_ms)
            _publish_dataset_dir(staging, col_id)
            published = True
            col_row = conn.execute(
                "SELECT * FROM collections WHERE id = ?", (col_id,)
            ).fetchone()
            result = _serialize_dataset(conn, col_row, include_details=True)
            col_snapshot = dict(col_row)
        except BaseException:
            if published:
                shutil.rmtree(_dataset_dir(col_id), ignore_errors=True)
            shutil.rmtree(staging, ignore_errors=True)
            raise

    event_bus.publish(
        "collection.updated",
        {"collection": serialize_collection(col_snapshot)},
    )
    return result


def list_annotations(
    collection_id: str, *, asset_id: str | None = None
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        _get_annotation_collection(conn, collection_id)
        _sync_dataset_from_files(conn, collection_id)
        rows = _fetch_annotation_rows(
            conn, collection_id, asset_id=asset_id.strip() if asset_id else None
        )
        links = {
            str(link["source_asset_id"]): link
            for link in _fetch_link_rows(conn, collection_id)
        }
        out: list[dict[str, Any]] = []
        for row in rows:
            source_id = str(row["source_asset_id"] or row["asset_id"] or "")
            out.append(
                _serialize_annotation(row, link=links.get(source_id))
            )
        return out


def _ensure_writable_dataset(
    conn: sqlite3.Connection, collection_id: str
) -> dict[str, Any]:
    meta = _dataset_meta(conn, collection_id)
    if _dataset_storage_mode(conn, collection_id, meta) == STORAGE_LEGACY:
        raise ValueError(
            "旧版克隆资产的标注数据集当前为只读兼容；请先执行 dry-run 迁移"
        )
    return meta


def _doc_from_existing_row(
    row: sqlite3.Row | dict[str, Any],
    link: dict[str, Any],
    *,
    revision: int,
    deleted: bool,
    updated_at: int,
) -> dict[str, Any]:
    r = dict(row)
    geometry = _serialize_annotation(r)["geometry"]
    source_id = str(r.get("source_asset_id") or r.get("asset_id") or "")
    asset_id = str(r.get("asset_id") or source_id)
    return _annotation_doc(
        annotation_id=str(r["id"]),
        collection_id=str(r["collection_id"]),
        revision=revision,
        deleted=deleted,
        asset_id=asset_id,
        source_asset_id=source_id,
        source_collection_id=str(link.get("source_collection_id") or ""),
        image_sha256=str(link.get("source_sha256") or ""),
        label=str(r["label"]),
        geometry=geometry,
        confidence=r.get("confidence"),
        model=str(r.get("model") or ""),
        source_run=str(r.get("source_run") or ""),
        reviewed=bool(r.get("reviewed")),
        created_at=int(r["created_at"]),
        updated_at=updated_at,
    )


def create_annotation(
    collection_id: str, body: AnnotationCreateIn | dict[str, Any]
) -> dict[str, Any]:
    if isinstance(body, dict):
        body = AnnotationCreateIn.model_validate(body)
    label = _clean_label(body.label)
    geometry = _clean_geometry(body.geometry)
    confidence = _clean_confidence(body.confidence)
    now_ms = _now_ms()
    ann_id = f"ann_{uuid.uuid4().hex[:12]}"
    with get_conn() as conn:
        _get_annotation_collection(conn, collection_id)
        _sync_dataset_from_files(conn, collection_id)
        _ensure_writable_dataset(conn, collection_id)
        source_id = body.assetId.strip()
        link = _find_link(conn, collection_id, source_id)
        if not link:
            raise ValueError(f"图片 {body.assetId} 不属于该标注数据集")
        _ensure_source_available(conn, link)
        if _next_annotation_revision(collection_id, ann_id) != 1:
            raise ValueError(f"标注文件已存在，拒绝覆盖：{ann_id}")
        doc = _annotation_doc(
            annotation_id=ann_id,
            collection_id=collection_id,
            revision=1,
            deleted=False,
            asset_id=source_id,
            source_asset_id=source_id,
            source_collection_id=str(link.get("source_collection_id") or ""),
            image_sha256=str(link.get("source_sha256") or ""),
            label=label,
            geometry=geometry,
            confidence=confidence,
            model=body.model.strip(),
            source_run=body.sourceRun.strip(),
            reviewed=bool(body.reviewed),
            created_at=now_ms,
            updated_at=now_ms,
        )
        _write_annotation_revision(collection_id, doc)
        conn.execute(
            """
            INSERT INTO annotations (
                id, collection_id, asset_id, source_asset_id, label,
                geometry_kind, geometry_json, confidence, model, source_run,
                reviewed, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ann_id,
                collection_id,
                source_id,
                source_id,
                label,
                geometry["kind"],
                json.dumps(geometry, ensure_ascii=False),
                confidence,
                body.model.strip(),
                body.sourceRun.strip(),
                int(bool(body.reviewed)),
                now_ms,
                now_ms,
            ),
        )
        conn.execute(
            "UPDATE annotation_datasets SET updated_at = ? WHERE collection_id = ?",
            (now_ms, collection_id),
        )
        touch_collections_updated_at(conn, [collection_id], ts_ms=now_ms)
        row = conn.execute(
            "SELECT * FROM annotations WHERE id = ?", (ann_id,)
        ).fetchone()
        return _serialize_annotation(row, link=link)


def update_annotation(
    collection_id: str,
    annotation_id: str,
    body: AnnotationPatchIn | dict[str, Any],
    *,
    expected_updated_at: int | None = None,
) -> dict[str, Any]:
    if isinstance(body, dict):
        body = AnnotationPatchIn.model_validate(body)
    payload = body.model_dump(exclude_unset=True)
    now_ms = _now_ms()
    with get_conn() as conn:
        _get_annotation_collection(conn, collection_id)
        _sync_dataset_from_files(conn, collection_id)
        _ensure_writable_dataset(conn, collection_id)
        existing = conn.execute(
            "SELECT * FROM annotations WHERE id = ? AND collection_id = ?",
            (annotation_id, collection_id),
        ).fetchone()
        if not existing:
            raise KeyError(f"Annotation not found: {annotation_id}")
        now_ms = max(now_ms, int(existing["updated_at"]) + 1)
        if (
            expected_updated_at is not None
            and int(existing["updated_at"]) != int(expected_updated_at)
        ):
            raise AnnotationConflictError("标注已被其他操作更新，请刷新后重试")
        link = _find_link(
            conn,
            collection_id,
            str(existing["source_asset_id"] or existing["asset_id"] or ""),
        )
        if not link:
            raise ValueError(f"标注链接不存在：{annotation_id}")

        label = str(existing["label"])
        geometry = _serialize_annotation(existing)["geometry"]
        confidence = existing["confidence"]
        model = str(existing["model"] or "")
        source_run = str(existing["source_run"] or "")
        reviewed = bool(existing["reviewed"])
        changed = False
        if "label" in payload and payload["label"] is not None:
            label = _clean_label(payload["label"])
            changed = True
        if "geometry" in payload and payload["geometry"] is not None:
            geometry = _clean_geometry(payload["geometry"])
            changed = True
        if "confidence" in payload:
            confidence = _clean_confidence(payload["confidence"])
            changed = True
        if "model" in payload and payload["model"] is not None:
            model = str(payload["model"]).strip()
            changed = True
        if "sourceRun" in payload and payload["sourceRun"] is not None:
            source_run = str(payload["sourceRun"]).strip()
            changed = True
        if "reviewed" in payload and payload["reviewed"] is not None:
            reviewed = bool(payload["reviewed"])
            changed = True
        if not changed:
            raise ValueError("至少提供一个要更新的标注字段")
        _ensure_source_available(conn, link)

        revision = _next_annotation_revision(collection_id, annotation_id)
        doc = _annotation_doc(
            annotation_id=annotation_id,
            collection_id=collection_id,
            revision=revision,
            deleted=False,
            asset_id=str(existing["asset_id"] or existing["source_asset_id"] or ""),
            source_asset_id=str(
                existing["source_asset_id"] or existing["asset_id"] or ""
            ),
            source_collection_id=str(link.get("source_collection_id") or ""),
            image_sha256=str(link.get("source_sha256") or ""),
            label=label,
            geometry=geometry,
            confidence=confidence,
            model=model,
            source_run=source_run,
            reviewed=reviewed,
            created_at=int(existing["created_at"]),
            updated_at=now_ms,
        )
        _write_annotation_revision(collection_id, doc)
        conn.execute(
            """
            UPDATE annotations
            SET label = ?, geometry_kind = ?, geometry_json = ?,
                confidence = ?, model = ?, source_run = ?, reviewed = ?,
                updated_at = ?
            WHERE id = ? AND collection_id = ?
            """,
            (
                label,
                geometry["kind"],
                json.dumps(geometry, ensure_ascii=False),
                confidence,
                model,
                source_run,
                int(reviewed),
                now_ms,
                annotation_id,
                collection_id,
            ),
        )
        conn.execute(
            "UPDATE annotation_datasets SET updated_at = ? WHERE collection_id = ?",
            (now_ms, collection_id),
        )
        touch_collections_updated_at(conn, [collection_id], ts_ms=now_ms)
        row = conn.execute(
            "SELECT * FROM annotations WHERE id = ?", (annotation_id,)
        ).fetchone()
        return _serialize_annotation(row, link=link)


def delete_annotation(collection_id: str, annotation_id: str) -> dict[str, Any]:
    now_ms = _now_ms()
    with get_conn() as conn:
        _get_annotation_collection(conn, collection_id)
        _sync_dataset_from_files(conn, collection_id)
        _ensure_writable_dataset(conn, collection_id)
        existing = conn.execute(
            "SELECT * FROM annotations WHERE id = ? AND collection_id = ?",
            (annotation_id, collection_id),
        ).fetchone()
        if not existing:
            raise KeyError(f"Annotation not found: {annotation_id}")
        link = _find_link(
            conn,
            collection_id,
            str(existing["source_asset_id"] or existing["asset_id"] or ""),
        )
        if not link:
            raise ValueError(f"标注链接不存在：{annotation_id}")
        revision = _next_annotation_revision(collection_id, annotation_id)
        doc = _doc_from_existing_row(
            existing,
            link,
            revision=revision,
            deleted=True,
            updated_at=now_ms,
        )
        _write_annotation_revision(collection_id, doc)
        conn.execute(
            "DELETE FROM annotations WHERE id = ? AND collection_id = ?",
            (annotation_id, collection_id),
        )
        conn.execute(
            "UPDATE annotation_datasets SET updated_at = ? WHERE collection_id = ?",
            (now_ms, collection_id),
        )
        touch_collections_updated_at(conn, [collection_id], ts_ms=now_ms)
        return {
            "deletedId": annotation_id,
            "collectionId": collection_id,
            "assetId": str(existing["asset_id"] or ""),
            "sourceAssetId": str(existing["source_asset_id"] or ""),
            "deleted": True,
        }


def migrate_legacy_annotation_datasets(*, dry_run: bool = True) -> dict[str, Any]:
    """Migrate legacy cloned-asset annotation datasets to file-backed links.

    The operation never overwrites existing annotation files and never deletes
    source assets or legacy clone assets. Run with ``dry_run=True`` first to
    inspect the plan.
    """
    now_ms = _now_ms()
    plans: list[dict[str, Any]] = []
    migrated_count = 0
    conflict_count = 0
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM collections
            WHERE dataset_type = 'annotation'
            ORDER BY created_at ASC, id ASC
            """
        ).fetchall()
        for col_row in rows:
            col = dict(col_row)
            collection_id = str(col["id"])
            meta = _dataset_meta(conn, collection_id)
            mode = _dataset_storage_mode(conn, collection_id, meta)
            if mode != STORAGE_LEGACY:
                continue
            links = _fetch_link_rows(conn, collection_id)
            annotation_rows = _fetch_annotation_rows(conn, collection_id)
            links_by_source = {
                str(link["source_asset_id"]): link for link in links
            }
            legacy_map = _legacy_asset_map(conn, collection_id)
            target_dir = _dataset_dir(collection_id)
            annotation_docs: list[dict[str, Any]] = []
            for row in annotation_rows:
                source_id = str(
                    row["source_asset_id"] or row["asset_id"] or ""
                )
                link = links_by_source.get(source_id) or {}
                annotation_docs.append(
                    _annotation_doc(
                        annotation_id=str(row["id"]),
                        collection_id=collection_id,
                        revision=1,
                        deleted=False,
                        asset_id=source_id,
                        source_asset_id=source_id,
                        source_collection_id=str(
                            link.get("source_collection_id") or ""
                        ),
                        image_sha256=str(link.get("source_sha256") or ""),
                        label=str(row["label"]),
                        geometry=_serialize_annotation(row)["geometry"],
                        confidence=row["confidence"],
                        model=str(row["model"] or ""),
                        source_run=str(row["source_run"] or ""),
                        reviewed=bool(row["reviewed"]),
                        created_at=int(row["created_at"]),
                        updated_at=int(row["updated_at"] or row["created_at"]),
                    )
                )
            dataset_doc = _dataset_document(
                collection_id=collection_id,
                name=str(col["name"]),
                source_collection_id=str(meta.get("source_collection_id") or ""),
                model=str(meta.get("model") or ""),
                source_run=str(meta.get("source_run") or ""),
                storage_mode=STORAGE_LINKED,
                created_at=int(meta.get("created_at") or col["created_at"]),
                updated_at=int(
                    meta.get("updated_at") or col.get("updated_at") or col["created_at"]
                ),
                images=[
                    {
                        "sourceAssetId": link["source_asset_id"],
                        "sourceCollectionId": link.get("source_collection_id") or "",
                        "imageSha256": link.get("source_sha256") or "",
                        "width": link.get("width"),
                        "height": link.get("height"),
                        "createdAt": link.get("created_at") or 0,
                    }
                    for link in links
                ],
            )
            target_files = ["dataset.json"] + [
                f"annotations/{_annotation_filename(str(doc['id']), 1)}"
                for doc in annotation_docs
            ]
            conflicts: list[str] = []
            if target_dir.exists():
                for rel in target_files:
                    if (target_dir / rel).exists():
                        conflicts.append(str(target_dir / rel))
                if any(target_dir.iterdir()):
                    if not conflicts:
                        conflicts.append(str(target_dir))
            plan: dict[str, Any] = {
                "collectionId": collection_id,
                "name": str(col["name"]),
                "storageMode": mode,
                "annotationCount": len(annotation_docs),
                "sourceAssetIds": [str(link["source_asset_id"]) for link in links],
                "clonedAssetIds": sorted(set(legacy_map.values())),
                "targetDir": str(target_dir),
                "targetFiles": target_files,
                "conflicts": conflicts,
            }
            if conflicts:
                conflict_count += 1
                plan["status"] = "conflict"
                plans.append(plan)
                continue
            if dry_run:
                plan["status"] = "would-migrate"
                plans.append(plan)
                continue
            if target_dir.exists():
                target_dir.rmdir()
            staging = _write_dataset_files_staging(
                collection_id, dataset_doc, annotation_docs
            )
            try:
                _publish_dataset_dir(staging, collection_id)
            except BaseException:
                shutil.rmtree(staging, ignore_errors=True)
                raise
            conn.execute(
                """
                UPDATE annotation_datasets
                SET storage_mode = ?, updated_at = ?
                WHERE collection_id = ?
                """,
                (STORAGE_LINKED, now_ms, collection_id),
            )
            conn.execute(
                """
                UPDATE annotations
                SET asset_id = source_asset_id
                WHERE collection_id = ?
                """,
                (collection_id,),
            )
            migrated_count += 1
            plan["status"] = "migrated"
            plan["preservedClonedAssetIds"] = sorted(set(legacy_map.values()))
            plans.append(plan)

    return {
        "dryRun": bool(dry_run),
        "datasets": plans,
        "migratedCount": migrated_count,
        "conflictCount": conflict_count,
    }


def _unique_annotation_export_path(slug: str, ts: str) -> Path:
    base_dir = exports_dir()
    base_dir.mkdir(parents=True, exist_ok=True)
    idx = 1
    while True:
        suffix = "" if idx == 1 else f"-{idx:02d}"
        candidate = base_dir / f"{slug}_annotation_{ts}{suffix}.zip"
        if not candidate.exists() and not Path(f"{candidate}.manifest.json").exists():
            return candidate
        idx += 1


def _write_archive_entry(
    zf: zipfile.ZipFile,
    arc_path: str,
    payload: bytes,
    manifest_entries: list[dict[str, Any]],
) -> None:
    zf.writestr(arc_path, payload)
    manifest_entries.append(
        {
            "path": arc_path,
            "size": len(payload),
            "sha256": _sha256_bytes(payload),
        }
    )


def export_annotation_collection_zip(
    collection_id: str, *, include_images: bool = False
) -> dict[str, Any]:
    with get_conn() as conn:
        col_row = _get_annotation_collection(conn, collection_id)
        col = dict(col_row)
        _sync_dataset_from_files(conn, collection_id)
        meta = _dataset_meta(conn, collection_id)
        storage_mode = _dataset_storage_mode(conn, collection_id, meta)
        links = _fetch_link_rows(conn, collection_id)
        links_by_source = {
            str(link["source_asset_id"]): link for link in links
        }
        annotation_rows = _fetch_annotation_rows(conn, collection_id)
        annotations = [
            _serialize_annotation(
                row,
                link=links_by_source.get(
                    str(row["source_asset_id"] or row["asset_id"] or "")
                ),
            )
            for row in annotation_rows
        ]
        export_items: list[dict[str, Any]] = []
        for link in links:
            resolved = _resolve_link(conn, link)
            export_items.append(
                {
                    "link": link,
                    "resolved": resolved,
                    "annotations": [
                        ann
                        for ann in annotations
                        if ann["sourceAssetId"]
                        == str(link["source_asset_id"])
                    ],
                }
            )

    if not export_items:
        raise ValueError("标注数据集还没有图片，无法导出")

    now = datetime.now(timezone.utc).astimezone()
    ts = now.strftime("%Y%m%d-%H%M%S")
    slug = _ascii_slug(col["name"])
    zip_path = _unique_annotation_export_path(slug, ts)
    part_path = zip_path.with_name(
        f".{zip_path.name}.{os.getpid()}.{uuid.uuid4().hex}.part"
    )

    manifest_entries: list[dict[str, Any]] = []
    dataset_assets: list[dict[str, Any]] = []
    models: set[str] = set()
    reviewed_count = 0
    embedded_image_count = 0

    try:
        with zipfile.ZipFile(part_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for idx, item in enumerate(export_items):
                link = item["link"]
                resolved = item["resolved"]
                source_id = str(link["source_asset_id"])
                source_collection_id = str(
                    resolved.get("source_collection_id") or ""
                )
                availability = str(resolved["availability"])
                unavailable_reason = str(resolved["unavailable_reason"])
                recorded_sha = str(resolved.get("source_sha256") or "")
                arc_image: str | None = None
                if include_images:
                    if availability != "available":
                        raise ValueError(
                            f"无法携带源图：{source_id} 不可用（{availability}）"
                        )
                    image_path = resolved.get("image_path")
                    if image_path is None or not Path(image_path).exists():
                        raise ValueError(f"标注数据集源图缺失：{source_id}")
                    image_bytes = Path(image_path).read_bytes()
                    image_sha = _sha256_bytes(image_bytes)
                    if recorded_sha and recorded_sha != image_sha:
                        raise ValueError(
                            f"标注源图内容已变化，拒绝导出不稳定引用：{source_id}"
                        )
                    if not recorded_sha:
                        recorded_sha = image_sha
                    ext = Path(image_path).suffix.lower() or ".png"
                    arc_image = f"images/{idx:04d}{ext}"
                    _write_archive_entry(
                        zf, arc_image, image_bytes, manifest_entries
                    )
                    embedded_image_count += 1

                asset_annotations: list[dict[str, Any]] = []
                for ann in item["annotations"]:
                    if ann["reviewed"]:
                        reviewed_count += 1
                    if ann["model"]:
                        models.add(str(ann["model"]))
                    asset_annotations.append(
                        {
                            "id": ann["id"],
                            "assetId": ann["assetId"],
                            "sourceAssetId": ann["sourceAssetId"],
                            "sourceCollectionId": ann["sourceCollectionId"],
                            "imageSha256": ann["imageSha256"],
                            "coordinateSpace": COORDINATE_SPACE,
                            "coordinateSpaceId": COORDINATE_SPACE_ID,
                            "label": ann["label"],
                            "geometry": ann["geometry"],
                            "confidence": ann["confidence"],
                            "model": ann["model"],
                            "sourceRun": ann["sourceRun"],
                            "reviewed": ann["reviewed"],
                            "createdAt": ann["createdAt"],
                            "updatedAt": ann["updatedAt"],
                        }
                    )
                annotation_doc = {
                    "schema": ANNOTATION_FILE_SCHEMA,
                    "kind": "annotation-file",
                    "coordinateSpace": COORDINATE_SPACE,
                    "coordinateSpaceId": COORDINATE_SPACE_ID,
                    "sourceAssetId": source_id,
                    "sourceCollectionId": source_collection_id,
                    "imageSha256": recorded_sha,
                    "image": arc_image,
                    "width": resolved.get("width"),
                    "height": resolved.get("height"),
                    "availability": availability,
                    "unavailableReason": unavailable_reason,
                    "source": {
                        "assetId": source_id,
                        "collectionId": source_collection_id,
                        "sha256": recorded_sha,
                    },
                    "annotations": asset_annotations,
                }
                arc_annotation = f"annotations/{idx:04d}.json"
                _write_archive_entry(
                    zf,
                    arc_annotation,
                    _json_bytes(annotation_doc),
                    manifest_entries,
                )
                dataset_assets.append(
                    {
                        "index": idx,
                        "annotationFile": arc_annotation,
                        "image": arc_image,
                        "sourceAssetId": source_id,
                        "sourceCollectionId": source_collection_id,
                        "imageSha256": recorded_sha,
                        "width": resolved.get("width"),
                        "height": resolved.get("height"),
                        "availability": availability,
                        "unavailableReason": unavailable_reason,
                        "annotationCount": len(asset_annotations),
                    }
                )

            dataset_doc = {
                "schema": ANNOTATION_FILE_SCHEMA,
                "kind": "annotation-dataset",
                "created_at": now.isoformat(),
                "title": col["name"],
                "dataset": slug,
                "datasetType": "annotation",
                "storageMode": storage_mode,
                "includeImages": bool(include_images),
                "sourceCollectionId": meta.get("source_collection_id") or "",
                "sourceRun": meta.get("source_run") or "",
                "model": meta.get("model") or "",
                "coordinateSpace": COORDINATE_SPACE,
                "coordinateSpaceId": COORDINATE_SPACE_ID,
                "assets": dataset_assets,
            }
            _write_archive_entry(
                zf,
                "dataset.json",
                _json_bytes(dataset_doc),
                manifest_entries,
            )

        part_size = part_path.stat().st_size
        part_sha = _sha256_file(part_path)
        with zipfile.ZipFile(part_path) as check_zf:
            bad = check_zf.testzip()
            if bad is not None:
                raise RuntimeError(f"导出 ZIP 校验失败：{bad}")

        final_path = _unique_annotation_export_path(slug, ts)
        if final_path.exists() or Path(f"{final_path}.manifest.json").exists():
            raise ValueError(f"导出目标已存在，拒绝覆盖：{final_path.name}")
        try:
            os.link(part_path, final_path)
        except FileExistsError as exc:
            raise ValueError(f"导出目标已存在，拒绝覆盖：{final_path.name}") from exc
        part_path.unlink(missing_ok=True)
        zip_path = final_path
    except BaseException:
        try:
            part_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    zip_size = zip_path.stat().st_size
    zip_sha = _sha256_file(zip_path)
    if zip_size != part_size or zip_sha != part_sha:
        try:
            zip_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise RuntimeError("导出 ZIP 写入后大小或哈希校验失败")

    layout = "annotations+images" if include_images else "annotations-only"
    available_image_count = sum(
        1 for asset in dataset_assets if asset["availability"] == "available"
    )
    unavailable_image_count = len(dataset_assets) - available_image_count
    source_images = [
        {
            "sourceAssetId": asset["sourceAssetId"],
            "sourceCollectionId": asset["sourceCollectionId"],
            "imageSha256": asset["imageSha256"],
            "width": asset["width"],
            "height": asset["height"],
            "availability": asset["availability"],
            "unavailableReason": asset["unavailableReason"],
            "annotationFile": asset["annotationFile"],
            "embeddedImage": asset["image"],
        }
        for asset in dataset_assets
    ]
    manifest_path = Path(f"{zip_path}.manifest.json")
    manifest_doc = {
        "schema": 1,
        "kind": "annotation-export",
        "created_at": now.isoformat(),
        "title": col["name"],
        "dataset": slug,
        "datasetType": "annotation",
        "source": "annotation-dataset",
        "storageMode": storage_mode,
        "sourceCollectionId": meta.get("source_collection_id") or "",
        "sourceRun": meta.get("source_run") or "",
        "model": meta.get("model") or "",
        "models": sorted(models),
        "coordinateSpace": COORDINATE_SPACE,
        "includeImages": bool(include_images),
        "layout": layout,
        "imageCount": len(export_items),
        "linkedImageCount": len(export_items),
        "embeddedImageCount": embedded_image_count,
        "availableImageCount": available_image_count,
        "unavailableImageCount": unavailable_image_count,
        "sourceImages": source_images,
        "annotationCount": len(annotations),
        "reviewedCount": reviewed_count,
        "archive": {
            "path": zip_path.name,
            "size": zip_size,
            "sha256": zip_sha,
        },
        "files": manifest_entries,
    }
    manifest_bytes = _json_bytes(manifest_doc)
    try:
        _publish_new_file(manifest_path, manifest_bytes)
    except BaseException:
        try:
            zip_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return {
        "filename": zip_path.name,
        "downloadUrl": f"/api/exports/{zip_path.name}",
        "manifestPath": str(manifest_path),
        "itemCount": len(export_items),
        "annotationCount": len(annotations),
        "layout": layout,
        "includeImages": bool(include_images),
        "embeddedImageCount": embedded_image_count,
        "sizeBytes": zip_size,
        "sha256": zip_sha,
    }
