"""Validation, DB lookups and serialization for annotation datasets.

Extracted from ``annotation_service.py`` without behavior changes. Symbols keep
their original names; ``annotation_service`` re-exports them so existing call
sites and tests keep working.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any

from ..db import serialize_asset
from ..schemas import AnnotationGeometryIn
from .annotation_store import (
    COORDINATE_SPACE,
    COORDINATE_SPACE_ID,
    STORAGE_LEGACY,
    STORAGE_LINKED,
    _sync_dataset_from_files,
)


class AnnotationConflictError(ValueError):
    """Raised when an annotation edit conflicts with current state."""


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
