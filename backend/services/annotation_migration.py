"""Legacy annotation dataset migration.

Extracted from ``annotation_service.py`` without behavior changes. Symbols keep
their original names; ``annotation_service`` re-exports them so existing call
sites and tests keep working.
"""

from __future__ import annotations

import shutil
from typing import Any

from ..db import get_conn
from .annotation_store import (
    STORAGE_LEGACY,
    STORAGE_LINKED,
    _annotation_doc,
    _annotation_filename,
    _dataset_dir,
    _dataset_document,
    _now_ms,
    _publish_dataset_dir,
    _write_dataset_files_staging,
)


def migrate_legacy_annotation_datasets(*, dry_run: bool = True) -> dict[str, Any]:
    """Migrate legacy cloned-asset annotation datasets to file-backed links.

    The operation never overwrites existing annotation files and never deletes
    source assets or legacy clone assets. Run with ``dry_run=True`` first to
    inspect the plan.
    """
    from . import annotation_service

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
            meta = annotation_service._dataset_meta(conn, collection_id)
            mode = annotation_service._dataset_storage_mode(conn, collection_id, meta)
            if mode != STORAGE_LEGACY:
                continue
            links = annotation_service._fetch_link_rows(conn, collection_id)
            annotation_rows = annotation_service._fetch_annotation_rows(conn, collection_id)
            links_by_source = {
                str(link["source_asset_id"]): link for link in links
            }
            legacy_map = annotation_service._legacy_asset_map(conn, collection_id)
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
                        geometry=annotation_service._serialize_annotation(row)["geometry"],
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
