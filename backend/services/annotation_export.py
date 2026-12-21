"""Zip export for annotation datasets.

Extracted from ``annotation_service.py`` without behavior changes. Symbols keep
their original names; ``annotation_service`` re-exports them so existing call
sites and tests keep working.
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any
import uuid
import zipfile

from ..config import exports_dir
from ..db import get_conn
from .annotation_store import (
    ANNOTATION_FILE_SCHEMA,
    COORDINATE_SPACE,
    COORDINATE_SPACE_ID,
    _ascii_slug,
    _json_bytes,
    _publish_new_file,
    _sha256_bytes,
    _sha256_file,
    _sync_dataset_from_files,
)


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
    from . import annotation_service

    with get_conn() as conn:
        col_row = annotation_service._get_annotation_collection(conn, collection_id)
        col = dict(col_row)
        _sync_dataset_from_files(conn, collection_id)
        meta = annotation_service._dataset_meta(conn, collection_id)
        storage_mode = annotation_service._dataset_storage_mode(conn, collection_id, meta)
        links = annotation_service._fetch_link_rows(conn, collection_id)
        links_by_source = {
            str(link["source_asset_id"]): link for link in links
        }
        annotation_rows = annotation_service._fetch_annotation_rows(conn, collection_id)
        annotations = [
            annotation_service._serialize_annotation(
                row,
                link=links_by_source.get(
                    str(row["source_asset_id"] or row["asset_id"] or "")
                ),
            )
            for row in annotation_rows
        ]
        export_items: list[dict[str, Any]] = []
        for link in links:
            resolved = annotation_service._resolve_link(conn, link)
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
