"""Annotation dataset CRUD and AGENTS.md-compliant ZIP export."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any
import uuid
import zipfile

from ..config import exports_dir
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


def _serialize_annotation(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    r = dict(row)
    try:
        geometry = json.loads(r.get("geometry_json") or "{}")
    except (TypeError, ValueError):
        geometry = {}
    return {
        "id": r["id"],
        "collectionId": r["collection_id"],
        "assetId": r["asset_id"],
        "sourceAssetId": r.get("source_asset_id") or "",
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
            JOIN assets a ON a.id = n.asset_id
            WHERE n.collection_id = ? AND n.asset_id = ? AND a.trashed = 0
            ORDER BY n.created_at ASC, n.id ASC
            """,
            (collection_id, asset_id),
        ).fetchall()
    return conn.execute(
        """
        SELECT n.* FROM annotations n
        JOIN assets a ON a.id = n.asset_id
        WHERE n.collection_id = ? AND a.trashed = 0
        ORDER BY n.created_at ASC, n.id ASC
        """,
        (collection_id,),
    ).fetchall()


def _serialize_dataset(
    conn: sqlite3.Connection,
    col_row: sqlite3.Row | dict[str, Any],
    *,
    include_details: bool = True,
) -> dict[str, Any]:
    col = dict(col_row)
    collection_id = str(col["id"])
    meta_row = conn.execute(
        "SELECT * FROM annotation_datasets WHERE collection_id = ?",
        (collection_id,),
    ).fetchone()
    meta = dict(meta_row) if meta_row else {}

    asset_rows = conn.execute(
        """
        SELECT a.*,
               aa.source_asset_id AS _source_asset_id,
               aa.source_collection_id AS _source_collection_id,
               aa.source_sha256 AS _source_sha256,
               aa.image_path AS _image_path,
               aa.width AS _width,
               aa.height AS _height,
               aa.created_at AS _ref_created_at
        FROM annotation_assets aa
        JOIN assets a ON a.id = aa.asset_id
        WHERE aa.collection_id = ? AND a.trashed = 0
        ORDER BY aa.created_at ASC, a.id ASC
        """,
        (collection_id,),
    ).fetchall()
    annotation_rows = _fetch_annotation_rows(conn, collection_id)
    annotations = [_serialize_annotation(r) for r in annotation_rows]
    by_asset: dict[str, list[dict[str, Any]]] = {}
    for ann in annotations:
        by_asset.setdefault(str(ann["assetId"]), []).append(ann)

    created_at = int(meta.get("created_at") or col["created_at"])
    updated_at = int(
        meta.get("updated_at")
        or col.get("updated_at")
        or created_at
    )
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
        "createdAt": created_at,
        "updatedAt": updated_at,
        "trashed": bool(col.get("trashed")),
        "assetCount": len(asset_rows),
        "annotationCount": len(annotations),
        "reviewedCount": sum(1 for ann in annotations if ann["reviewed"]),
    }
    if not include_details:
        return summary

    assets_out: list[dict[str, Any]] = []
    for row in asset_rows:
        r = dict(row)
        serialized = serialize_asset(r)
        asset_annotations = by_asset.get(str(r["id"]), [])
        assets_out.append(
            {
                **serialized,
                "assetId": str(r["id"]),
                "sourceAssetId": r.get("_source_asset_id") or "",
                "sourceCollectionId": r.get("_source_collection_id") or "",
                "sourceSha256": r.get("_source_sha256") or "",
                "width": r.get("_width"),
                "height": r.get("_height"),
                "annotations": asset_annotations,
                "annotationCount": len(asset_annotations),
                "reviewedCount": sum(1 for ann in asset_annotations if ann["reviewed"]),
            }
        )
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
        return [_serialize_dataset(conn, r, include_details=False) for r in rows]


def get_annotation_dataset(collection_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = _get_annotation_collection(conn, collection_id)
        return _serialize_dataset(conn, row, include_details=True)


def _create_annotation_asset_row(
    conn: sqlite3.Connection,
    source_asset: sqlite3.Row,
    collection_id: str,
    *,
    now_ms: int,
) -> tuple[str, dict[str, Any]]:
    src = dict(source_asset)
    if src.get("trashed"):
        raise ValueError(f"源图已在回收站：{src['id']}")
    if src.get("kind") != "image":
        raise ValueError(f"标注数据集只支持图片，不支持：{src['id']}（{src.get('kind')}）")
    image_path = Path(str(src.get("current_path") or src.get("orig_path") or ""))
    if not image_path.exists():
        raise ValueError(f"源图文件缺失：{src['id']} ({image_path})")
    image_sha = _sha256_file(image_path)
    width, height = _parse_dimensions(src.get("dimensions"))

    new_asset_id = f"ast_{uuid.uuid4().hex[:12]}"
    conn.execute(
        """
        INSERT INTO assets (
            id, title, kind, origin, aspect_ratio, numeric_ratio, dimensions,
            duration_sec, resolution, model, thinking_level, prompt, ingredient_ids_json,
            orig_path, current_path, hr_path, thumb_path, sha256, favorite,
            collection_id, date_group, created_at, trashed, upscaled, upscale_scale,
            crop_box_json, crop_skipped, caption, caption_status, caption_model
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, '今天', ?, 0, ?, ?, ?, ?, '', 'none', NULL)
        """,
        (
            new_asset_id,
            src.get("title") or image_path.name,
            "image",
            src.get("origin") or "uploaded",
            src.get("aspect_ratio") or "1:1",
            src.get("numeric_ratio") or 1.0,
            src.get("dimensions"),
            src.get("duration_sec"),
            src.get("resolution"),
            src.get("model"),
            src.get("thinking_level"),
            src.get("prompt"),
            src.get("ingredient_ids_json"),
            src.get("orig_path") or str(image_path),
            str(image_path),
            src.get("hr_path"),
            src.get("thumb_path") or str(image_path),
            image_sha,
            collection_id,
            now_ms,
            int(bool(src.get("upscaled"))),
            src.get("upscale_scale"),
            src.get("crop_box_json"),
            int(bool(src.get("crop_skipped"))),
        ),
    )
    source_collection_id = str(src.get("collection_id") or "")
    conn.execute(
        """
        INSERT INTO annotation_assets (
            collection_id, asset_id, source_asset_id, source_collection_id,
            source_sha256, image_path, width, height, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            collection_id,
            new_asset_id,
            str(src["id"]),
            source_collection_id,
            image_sha,
            str(image_path),
            width,
            height,
            now_ms,
        ),
    )
    return new_asset_id, {
        "sourceAssetId": str(src["id"]),
        "sourceCollectionId": source_collection_id,
        "sourceSha256": image_sha,
        "imagePath": str(image_path),
        "width": width,
        "height": height,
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
        by_id = {str(r["id"]): dict(r) for r in src_rows}
        missing = [aid for aid in ordered_source_ids if aid not in by_id]
        if missing:
            raise ValueError(f"源图不存在：{', '.join(missing)}")

        conn.execute(
            """
            INSERT INTO collections (
                id, name, parent_id, favorite, date_group, created_at, updated_at, trashed,
                expanded, dataset_type, trigger_word, scheme, caption_mode
            ) VALUES (?, ?, ?, 0, '今天', ?, ?, 0, 1, 'annotation', '', 'style', 'long')
            """,
            (col_id, name, body.parentId, now_ms, now_ms),
        )
        first_source_collection = ""
        for src_id in ordered_source_ids:
            src_collection = str(by_id[src_id].get("collection_id") or "")
            if not first_source_collection and src_collection:
                first_source_collection = src_collection
        dataset_source_collection = body.sourceCollectionId or first_source_collection
        conn.execute(
            """
            INSERT INTO annotation_datasets (
                collection_id, source_collection_id, model, source_run,
                coordinate_space, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                col_id,
                dataset_source_collection,
                model,
                source_run,
                COORDINATE_SPACE_ID,
                now_ms,
                now_ms,
            ),
        )

        annotation_asset_map: dict[str, str] = {}
        for idx, src_id in enumerate(ordered_source_ids):
            new_asset_id, _ref = _create_annotation_asset_row(
                conn, by_id[src_id], col_id, now_ms=now_ms + idx
            )
            annotation_asset_map[src_id] = new_asset_id

        for idx, det in enumerate(body.detections):
            asset_id = det.assetId.strip()
            target_asset_id = annotation_asset_map.get(asset_id)
            if not target_asset_id:
                raise ValueError(f"检测结果引用了不存在的源图：{asset_id}")
            label = _clean_label(det.label)
            geometry = det.geometry.normalized()
            confidence = _clean_confidence(det.confidence)
            ann_id = f"ann_{uuid.uuid4().hex[:12]}"
            ts = now_ms + idx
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
                    col_id,
                    target_asset_id,
                    asset_id,
                    label,
                    geometry["kind"],
                    json.dumps(geometry, ensure_ascii=False),
                    confidence,
                    det.model.strip() or model,
                    det.sourceRun.strip() or source_run,
                    int(bool(det.reviewed)),
                    ts,
                    ts,
                ),
            )

        touch_collections_updated_at(conn, [col_id], ts_ms=now_ms)
        col_row = conn.execute(
            "SELECT * FROM collections WHERE id = ?", (col_id,)
        ).fetchone()
        result = _serialize_dataset(conn, col_row, include_details=True)

    event_bus.publish(
        "collection.updated",
        {"collection": serialize_collection(col_row)},
    )
    return result


def list_annotations(
    collection_id: str, *, asset_id: str | None = None
) -> list[dict[str, Any]]:
    with get_conn() as conn:
        _get_annotation_collection(conn, collection_id)
        rows = _fetch_annotation_rows(
            conn, collection_id, asset_id=asset_id.strip() if asset_id else None
        )
        return [_serialize_annotation(r) for r in rows]


def create_annotation(
    collection_id: str, body: AnnotationCreateIn | dict[str, Any]
) -> dict[str, Any]:
    if isinstance(body, dict):
        body = AnnotationCreateIn.model_validate(body)
    label = _clean_label(body.label)
    geometry = body.geometry.normalized()
    confidence = _clean_confidence(body.confidence)
    now_ms = _now_ms()
    ann_id = f"ann_{uuid.uuid4().hex[:12]}"
    with get_conn() as conn:
        _get_annotation_collection(conn, collection_id)
        ref = conn.execute(
            """
            SELECT source_asset_id FROM annotation_assets
            WHERE collection_id = ? AND asset_id = ?
            """,
            (collection_id, body.assetId.strip()),
        ).fetchone()
        if not ref:
            raise ValueError(f"图片 {body.assetId} 不属于该标注数据集")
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
                body.assetId.strip(),
                str(ref["source_asset_id"]),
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
        return _serialize_annotation(row)


def update_annotation(
    collection_id: str,
    annotation_id: str,
    body: AnnotationPatchIn | dict[str, Any],
) -> dict[str, Any]:
    if isinstance(body, dict):
        body = AnnotationPatchIn.model_validate(body)
    payload = body.model_dump(exclude_unset=True)
    now_ms = _now_ms()
    with get_conn() as conn:
        _get_annotation_collection(conn, collection_id)
        existing = conn.execute(
            "SELECT * FROM annotations WHERE id = ? AND collection_id = ?",
            (annotation_id, collection_id),
        ).fetchone()
        if not existing:
            raise KeyError(f"Annotation not found: {annotation_id}")

        sets: list[str] = []
        params: list[Any] = []
        if "label" in payload and payload["label"] is not None:
            sets.append("label = ?")
            params.append(_clean_label(payload["label"]))
        if "geometry" in payload and payload["geometry"] is not None:
            geometry = _clean_geometry(payload["geometry"])
            sets.append("geometry_kind = ?")
            params.append(geometry["kind"])
            sets.append("geometry_json = ?")
            params.append(json.dumps(geometry, ensure_ascii=False))
        if "confidence" in payload:
            sets.append("confidence = ?")
            params.append(_clean_confidence(payload["confidence"]))
        if "model" in payload and payload["model"] is not None:
            sets.append("model = ?")
            params.append(str(payload["model"]).strip())
        if "sourceRun" in payload and payload["sourceRun"] is not None:
            sets.append("source_run = ?")
            params.append(str(payload["sourceRun"]).strip())
        if "reviewed" in payload and payload["reviewed"] is not None:
            sets.append("reviewed = ?")
            params.append(int(bool(payload["reviewed"])))
        if not sets:
            raise ValueError("至少提供一个要更新的标注字段")
        sets.append("updated_at = ?")
        params.extend([now_ms, annotation_id, collection_id])
        conn.execute(
            f"UPDATE annotations SET {', '.join(sets)} WHERE id = ? AND collection_id = ?",
            params,
        )
        conn.execute(
            "UPDATE annotation_datasets SET updated_at = ? WHERE collection_id = ?",
            (now_ms, collection_id),
        )
        touch_collections_updated_at(conn, [collection_id], ts_ms=now_ms)
        row = conn.execute(
            "SELECT * FROM annotations WHERE id = ?", (annotation_id,)
        ).fetchone()
        return _serialize_annotation(row)


def delete_annotation(collection_id: str, annotation_id: str) -> dict[str, Any]:
    now_ms = _now_ms()
    with get_conn() as conn:
        _get_annotation_collection(conn, collection_id)
        existing = conn.execute(
            "SELECT * FROM annotations WHERE id = ? AND collection_id = ?",
            (annotation_id, collection_id),
        ).fetchone()
        if not existing:
            raise KeyError(f"Annotation not found: {annotation_id}")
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
            "assetId": str(existing["asset_id"]),
            "deleted": True,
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
    zf: zipfile.ZipFile, arc_path: str, payload: bytes, manifest_entries: list[dict[str, Any]]
) -> None:
    zf.writestr(arc_path, payload)
    manifest_entries.append(
        {
            "path": arc_path,
            "size": len(payload),
            "sha256": _sha256_bytes(payload),
        }
    )


def export_annotation_collection_zip(collection_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        col_row = _get_annotation_collection(conn, collection_id)
        col = dict(col_row)
        meta_row = conn.execute(
            "SELECT * FROM annotation_datasets WHERE collection_id = ?",
            (collection_id,),
        ).fetchone()
        meta = dict(meta_row) if meta_row else {}
        asset_rows = conn.execute(
            """
            SELECT a.id AS asset_id,
                   a.current_path AS current_path,
                   aa.source_asset_id AS source_asset_id,
                   aa.source_collection_id AS source_collection_id,
                   aa.source_sha256 AS source_sha256,
                   aa.image_path AS image_path,
                   aa.width AS width,
                   aa.height AS height,
                   aa.created_at AS ref_created_at
            FROM annotation_assets aa
            JOIN assets a ON a.id = aa.asset_id
            WHERE aa.collection_id = ? AND a.trashed = 0
            ORDER BY aa.created_at ASC, a.id ASC
            """,
            (collection_id,),
        ).fetchall()
        annotation_rows = _fetch_annotation_rows(conn, collection_id)
        annotations = [_serialize_annotation(r) for r in annotation_rows]

    if not asset_rows:
        raise ValueError("标注数据集还没有图片，无法导出")

    by_asset: dict[str, list[dict[str, Any]]] = {}
    for ann in annotations:
        by_asset.setdefault(str(ann["assetId"]), []).append(ann)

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

    try:
        with zipfile.ZipFile(part_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for idx, raw in enumerate(asset_rows):
                ref = dict(raw)
                image_path = Path(str(ref["image_path"] or ref["current_path"]))
                if not image_path.exists():
                    raise ValueError(
                        f"标注数据集源图缺失：{ref['source_asset_id']} ({image_path})"
                    )
                image_bytes = image_path.read_bytes()
                image_sha = _sha256_bytes(image_bytes)
                recorded_sha = str(ref.get("source_sha256") or "")
                if recorded_sha and recorded_sha != image_sha:
                    raise ValueError(
                        f"标注源图内容已变化，拒绝导出不稳定引用：{ref['source_asset_id']}"
                    )
                ext = image_path.suffix.lower() or ".png"
                stem = f"{idx:04d}"
                arc_image = f"images/{stem}{ext}"
                arc_annotation = f"annotations/{stem}.json"
                _write_archive_entry(zf, arc_image, image_bytes, manifest_entries)

                asset_annotations: list[dict[str, Any]] = []
                for ann in by_asset.get(str(ref["asset_id"]), []):
                    if ann["reviewed"]:
                        reviewed_count += 1
                    if ann["model"]:
                        models.add(str(ann["model"]))
                    asset_annotations.append(
                        {
                            "id": ann["id"],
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
                    "schema": 1,
                    "image": arc_image,
                    "imageSha256": image_sha,
                    "width": ref.get("width"),
                    "height": ref.get("height"),
                    "source": {
                        "assetId": ref.get("source_asset_id") or "",
                        "collectionId": ref.get("source_collection_id") or "",
                        "sha256": recorded_sha or image_sha,
                    },
                    "annotations": asset_annotations,
                }
                _write_archive_entry(
                    zf,
                    arc_annotation,
                    json.dumps(annotation_doc, ensure_ascii=False, indent=2).encode("utf-8"),
                    manifest_entries,
                )
                dataset_assets.append(
                    {
                        "index": idx,
                        "image": arc_image,
                        "annotationFile": arc_annotation,
                        "imageSha256": image_sha,
                        "sourceAssetId": ref.get("source_asset_id") or "",
                        "annotationCount": len(asset_annotations),
                    }
                )

            dataset_doc = {
                "schema": 1,
                "kind": "annotation-dataset",
                "created_at": now.isoformat(),
                "title": col["name"],
                "dataset": slug,
                "datasetType": "annotation",
                "sourceCollectionId": meta.get("source_collection_id") or "",
                "sourceRun": meta.get("source_run") or "",
                "model": meta.get("model") or "",
                "coordinateSpace": COORDINATE_SPACE,
                "assets": dataset_assets,
            }
            _write_archive_entry(
                zf,
                "dataset.json",
                json.dumps(dataset_doc, ensure_ascii=False, indent=2).encode("utf-8"),
                manifest_entries,
            )

        part_size = part_path.stat().st_size
        part_sha = _sha256_file(part_path)
        with zipfile.ZipFile(part_path) as check_zf:
            bad = check_zf.testzip()
            if bad is not None:
                raise RuntimeError(f"导出 ZIP 校验失败：{bad}")

        final_path = _unique_annotation_export_path(slug, ts)
        os.replace(part_path, final_path)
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

    manifest_path = Path(f"{zip_path}.manifest.json")
    manifest_doc = {
        "schema": 1,
        "kind": "annotation-export",
        "created_at": now.isoformat(),
        "title": col["name"],
        "dataset": slug,
        "datasetType": "annotation",
        "source": "annotation-dataset",
        "sourceCollectionId": meta.get("source_collection_id") or "",
        "sourceRun": meta.get("source_run") or "",
        "model": meta.get("model") or "",
        "models": sorted(models),
        "coordinateSpace": COORDINATE_SPACE,
        "imageCount": len(asset_rows),
        "annotationCount": len(annotations),
        "reviewedCount": reviewed_count,
        "archive": {
            "path": zip_path.name,
            "size": zip_size,
            "sha256": zip_sha,
        },
        "files": manifest_entries,
    }
    manifest_bytes = json.dumps(manifest_doc, ensure_ascii=False, indent=2).encode("utf-8")
    manifest_part = manifest_path.with_name(
        f".{manifest_path.name}.{os.getpid()}.{uuid.uuid4().hex}.part"
    )
    try:
        manifest_part.write_bytes(manifest_bytes)
        if (
            manifest_part.stat().st_size != len(manifest_bytes)
            or _sha256_file(manifest_part) != _sha256_bytes(manifest_bytes)
        ):
            raise RuntimeError("导出 manifest 写入校验失败")
        if manifest_path.exists():
            raise ValueError(f"导出 manifest 已存在，拒绝覆盖：{manifest_path.name}")
        os.replace(manifest_part, manifest_path)
    except BaseException:
        try:
            manifest_part.unlink(missing_ok=True)
        except OSError:
            pass
        try:
            zip_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    return {
        "filename": zip_path.name,
        "downloadUrl": f"/api/exports/{zip_path.name}",
        "manifestPath": str(manifest_path),
        "itemCount": len(asset_rows),
        "annotationCount": len(annotations),
        "layout": "images+annotations",
        "sizeBytes": zip_size,
        "sha256": zip_sha,
    }
