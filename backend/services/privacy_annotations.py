"""Save reviewed privacy detections into annotation datasets.

Extracted from ``privacy_detection_service.py`` without behavior changes.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Iterable

from ..db import get_conn, serialize_collection, touch_collections_updated_at
from ..events import event_bus
from ..schemas import (
    AnnotationDatasetCreateIn,
    AnnotationGeometryIn,
    DetectionAnnotationIn,
)
from . import annotation_service
from .privacy_common import PrivacyDetectionNameConflict, _now_ms


def _normalize_save_geometry(raw: Any) -> dict[str, Any]:
    if isinstance(raw, AnnotationGeometryIn):
        return raw.normalized()
    if not isinstance(raw, dict):
        raise ValueError("标注 geometry 无效：需要归一化 bbox 或 seg")
    payload = dict(raw)
    kind = str(payload.get("kind") or "").strip().lower()
    if kind == "bbox":
        if "w" not in payload and "width" in payload:
            payload["w"] = payload.get("width")
        if "h" not in payload and "height" in payload:
            payload["h"] = payload.get("height")
        payload.pop("width", None)
        payload.pop("height", None)
    try:
        model = AnnotationGeometryIn.model_validate(payload)
    except Exception as exc:
        raise ValueError("标注 geometry 无效：需要归一化 bbox(x,y,w,h) 或 seg(points)") from exc
    return model.normalized()


def _normalize_save_detections(detections: Iterable[Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for raw in detections or []:
        if hasattr(raw, "model_dump"):
            item = raw.model_dump()
        elif isinstance(raw, dict):
            item = dict(raw)
        else:
            raise ValueError("标注条目格式无效")
        asset_id = str(item.get("assetId") or item.get("asset_id") or "").strip()
        if not asset_id:
            raise ValueError("标注缺少源图 assetId")
        label = str(item.get("label") or "").strip()
        if not label:
            raise ValueError("标注 label 不能为空")
        geometry = _normalize_save_geometry(item.get("geometry"))
        confidence_raw = item.get("confidence")
        confidence: float | None = None
        if confidence_raw is not None:
            try:
                confidence = float(confidence_raw)
            except (TypeError, ValueError) as exc:
                raise ValueError("confidence 必须在 0..1 之间") from exc
            if not 0.0 <= confidence <= 1.0:
                raise ValueError("confidence 必须在 0..1 之间")
        normalized.append(
            {
                "assetId": asset_id,
                "label": label,
                "geometry": geometry,
                "confidence": confidence,
                "model": str(item.get("model") or "").strip(),
                "sourceRun": str(
                    item.get("sourceRun") or item.get("source_run") or ""
                ).strip(),
                "reviewed": bool(item.get("reviewed")),
            }
        )
    return normalized


def _normalize_save_asset_ids(asset_ids: Iterable[Any]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in asset_ids or []:
        asset_id = str(raw or "").strip()
        if not asset_id or asset_id in seen:
            continue
        seen.add(asset_id)
        normalized.append(asset_id)
    return normalized


def _annotation_name_exists(conn: Any, name: str) -> bool:
    row = conn.execute(
        """
        SELECT id FROM collections
        WHERE trashed = 0 AND lower(trim(name)) = lower(trim(?))
        LIMIT 1
        """,
        (name,),
    ).fetchone()
    return row is not None


def _append_to_annotation_dataset(
    *,
    dataset_id: str,
    detections: list[dict[str, Any]],
    asset_ids: list[str],
    model: str,
    source_run: str,
) -> dict[str, Any]:
    now_ms = _now_ms()
    with get_conn() as conn:
        col_row = annotation_service._get_annotation_collection(conn, dataset_id)
        annotation_service._sync_dataset_from_files(conn, dataset_id)
        annotation_service._ensure_writable_dataset(conn, dataset_id)

        source_ids: list[str] = []
        seen_sources: set[str] = set()
        for item in detections:
            source_id = str(item["assetId"])
            if source_id not in seen_sources:
                seen_sources.add(source_id)
                source_ids.append(source_id)
        for asset_id in asset_ids:
            source_id = str(asset_id)
            if source_id not in seen_sources:
                seen_sources.add(source_id)
                source_ids.append(source_id)
        if not source_ids:
            raise ValueError("没有可保存的标注或源图")

        placeholders = ",".join("?" for _ in source_ids)
        rows = conn.execute(
            f"SELECT * FROM assets WHERE id IN ({placeholders})", source_ids
        ).fetchall()
        by_id = {str(row["id"]): row for row in rows}
        if any(source_id not in by_id for source_id in source_ids):
            raise ValueError("部分源图不存在，无法保存到标注数据集")
        for source_id in source_ids:
            source_row = by_id[source_id]
            if source_row["trashed"] or source_row["kind"] != "image":
                raise ValueError("目标标注数据集只支持未回收的图片源素材")
            raw_path = str(
                source_row["current_path"] or source_row["orig_path"] or ""
            )
            if not raw_path or not Path(raw_path).exists():
                raise ValueError("源图文件不可用，无法保存到标注数据集")

        existing_links = {
            str(link["source_asset_id"]): link
            for link in annotation_service._fetch_link_rows(conn, dataset_id)
        }
        added_assets = 0
        link_by_source: dict[str, dict[str, Any]] = {}
        for index, source_id in enumerate(source_ids):
            existing = existing_links.get(source_id)
            if existing:
                link_by_source[source_id] = existing
                continue
            source_row = by_id[source_id]
            image_path = Path(
                str(source_row["current_path"] or source_row["orig_path"])
            )
            image_sha = annotation_service._sha256_file(image_path)
            width, height = annotation_service._parse_dimensions(
                source_row["dimensions"]
            )
            source_collection_id = str(source_row["collection_id"] or "")
            created_at = now_ms + index
            conn.execute(
                """
                INSERT OR IGNORE INTO annotation_assets (
                    collection_id, source_asset_id, source_collection_id,
                    source_sha256, width, height, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dataset_id,
                    source_id,
                    source_collection_id,
                    image_sha,
                    width,
                    height,
                    created_at,
                ),
            )
            link_by_source[source_id] = {
                "source_asset_id": source_id,
                "source_collection_id": source_collection_id,
                "source_sha256": image_sha,
                "width": width,
                "height": height,
                "created_at": created_at,
            }
            added_assets += 1

        added_annotations = 0
        for index, item in enumerate(detections):
            source_id = str(item["assetId"])
            link = link_by_source.get(source_id)
            if not link:
                raise ValueError("源图未能加入目标标注数据集")
            ann_id = f"ann_{uuid.uuid4().hex[:12]}"
            timestamp = now_ms + added_assets + index
            geometry = item["geometry"]
            doc = annotation_service._annotation_doc(
                annotation_id=ann_id,
                collection_id=dataset_id,
                revision=1,
                deleted=False,
                asset_id=source_id,
                source_asset_id=source_id,
                source_collection_id=str(link.get("source_collection_id") or ""),
                image_sha256=str(link.get("source_sha256") or ""),
                label=item["label"],
                geometry=geometry,
                confidence=item["confidence"],
                model=item["model"] or model,
                source_run=item["sourceRun"] or source_run,
                reviewed=bool(item["reviewed"]),
                created_at=timestamp,
                updated_at=timestamp,
            )
            annotation_service._write_annotation_revision(dataset_id, doc)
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
                    dataset_id,
                    source_id,
                    source_id,
                    item["label"],
                    geometry["kind"],
                    json.dumps(geometry, ensure_ascii=False),
                    item["confidence"],
                    item["model"] or model,
                    item["sourceRun"] or source_run,
                    int(bool(item["reviewed"])),
                    timestamp,
                    timestamp,
                ),
            )
            added_annotations += 1

        if model or source_run:
            conn.execute(
                """
                UPDATE annotation_datasets
                SET model = CASE WHEN model = '' THEN ? ELSE model END,
                    source_run = CASE WHEN source_run = '' THEN ? ELSE source_run END
                WHERE collection_id = ?
                """,
                (model, source_run, dataset_id),
            )
        conn.execute(
            "UPDATE annotation_datasets SET updated_at = ? WHERE collection_id = ?",
            (now_ms, dataset_id),
        )
        touch_collections_updated_at(conn, [dataset_id], ts_ms=now_ms)
        updated_col = conn.execute(
            "SELECT * FROM collections WHERE id = ?", (dataset_id,)
        ).fetchone()
        dataset = annotation_service._serialize_dataset(
            conn, updated_col, include_details=True
        )
        collection_payload = serialize_collection(updated_col)

    event_bus.publish("collection.updated", {"collection": collection_payload})
    return {
        "dataset": dataset,
        "target": {
            "collectionId": dataset_id,
            "name": str(updated_col["name"]),
        },
        "addedAssets": added_assets,
        "addedAnnotations": added_annotations,
        "totalAssets": int(dataset.get("assetCount") or 0),
        "totalAnnotations": int(dataset.get("annotationCount") or 0),
    }


def save_detections(
    *,
    detections: Iterable[Any],
    asset_ids: Iterable[Any] = (),
    name: str = "",
    dataset_id: str | None = None,
    parent_id: str | None = None,
    source_collection_id: str | None = None,
    model: str = "",
    source_run: str = "",
    job_id: str = "",
) -> dict[str, Any]:
    """Save reviewed detections into a new or existing annotation dataset."""
    normalized = _normalize_save_detections(detections)
    normalized_asset_ids = _normalize_save_asset_ids(asset_ids)
    if not normalized and not normalized_asset_ids:
        raise ValueError("没有可保存的标注或源图")
    effective_run = (source_run or job_id or "").strip()
    effective_model = (model or "").strip()
    target_dataset_id = (dataset_id or "").strip()

    if target_dataset_id:
        return _append_to_annotation_dataset(
            dataset_id=target_dataset_id,
            detections=normalized,
            asset_ids=normalized_asset_ids,
            model=effective_model,
            source_run=effective_run,
        )

    dataset_name = (name or "").strip()
    if not dataset_name:
        raise ValueError("请输入新标注数据集名称")
    with get_conn() as conn:
        if _annotation_name_exists(conn, dataset_name):
            raise PrivacyDetectionNameConflict(
                f"已存在同名集合或数据集“{dataset_name}”，请换一个名称（不会覆盖现有内容）"
            )

    payload = AnnotationDatasetCreateIn(
        name=dataset_name,
        parentId=parent_id,
        sourceCollectionId=source_collection_id or None,
        model=effective_model,
        sourceRun=effective_run,
        detections=[
            DetectionAnnotationIn(
                assetId=item["assetId"],
                label=item["label"],
                geometry=AnnotationGeometryIn.model_validate(item["geometry"]),
                confidence=item["confidence"],
                model=item["model"] or effective_model,
                sourceRun=item["sourceRun"] or effective_run,
                reviewed=item["reviewed"],
            )
            for item in normalized
        ],
        assetIds=normalized_asset_ids,
    )
    dataset = annotation_service.create_annotation_dataset(payload)
    total_assets = int(dataset.get("assetCount") or 0)
    return {
        "dataset": dataset,
        "target": {
            "collectionId": dataset["collectionId"],
            "name": dataset["name"],
        },
        "addedAssets": total_assets,
        "addedAnnotations": len(normalized),
        "totalAssets": total_assets,
        "totalAnnotations": int(dataset.get("annotationCount") or len(normalized)),
    }
