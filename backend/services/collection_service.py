"""Collection duplication helpers (in-place copy/paste of collections)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sqlite3
import time
from typing import Any
import uuid

from ..config import blobs_dir
from ..db import (
    assert_not_merged_collection,
    get_conn,
    serialize_asset,
    serialize_collection,
)
from ..events import event_bus
from . import pairing_service
from .annotation_store import (
    COORDINATE_SPACE_ID,
    STORAGE_LINKED,
    _annotation_doc,
    _dataset_document,
    _publish_dataset_dir,
    _sync_dataset_from_files,
    _write_dataset_files_staging,
)
from .media_service import generate_thumbnail, resolve_asset_file

_UNSET: Any = object()


def _unique_copy_name(
    conn: sqlite3.Connection,
    source_name: str,
    target_parent_id: str | None,
) -> str:
    base_name = (source_name or "未命名的集合").strip() or "未命名的集合"
    if target_parent_id is None:
        rows = conn.execute(
            "SELECT name FROM collections WHERE parent_id IS NULL"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT name FROM collections WHERE parent_id = ?",
            (target_parent_id,),
        ).fetchall()
    existing = {str(r["name"]) for r in rows if r["name"] is not None}
    candidate = f"{base_name} 副本"
    if candidate not in existing:
        return candidate
    index = 2
    while True:
        candidate = f"{base_name} 副本 {index}"
        if candidate not in existing:
            return candidate
        index += 1


def _collect_subtree(
    conn: sqlite3.Connection,
    root_id: str,
    *,
    include_subcollections: bool,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM collections
        WHERE trashed = 0
        ORDER BY created_at ASC, id ASC
        """
    ).fetchall()
    by_id = {str(r["id"]): dict(r) for r in rows}
    if not include_subcollections:
        return [by_id[root_id]] if root_id in by_id else []
    children_map: dict[str, list[str]] = {}
    for r in rows:
        pid = r["parent_id"]
        if pid:
            children_map.setdefault(str(pid), []).append(str(r["id"]))
    ordered: list[dict[str, Any]] = []
    queue = [root_id]
    seen: set[str] = set()
    while queue:
        cid = queue.pop(0)
        if cid in seen:
            continue
        seen.add(cid)
        row = by_id.get(cid)
        if not row:
            continue
        ordered.append(row)
        for child_id in children_map.get(cid, []):
            if child_id not in seen:
                queue.append(child_id)
    return ordered


def _prepare_asset_row(
    row: dict[str, Any],
    *,
    new_id: str,
    target_collection_id: str | None,
    created_at: int,
) -> tuple[dict[str, Any], Path, Path | None]:
    """Copy asset files/thumbnail outside the DB lock and build a new row dict."""
    new_dir = blobs_dir() / new_id
    new_dir.mkdir(parents=True, exist_ok=True)
    try:
        orig_src = resolve_asset_file(row.get("orig_path"))
        cur_src = resolve_asset_file(row.get("current_path")) or orig_src

        if orig_src is not None:
            new_orig = new_dir / orig_src.name
            if orig_src.exists():
                shutil.copy2(orig_src, new_orig)
        else:
            new_orig = new_dir / "orig.png"

        if cur_src is None:
            new_cur = new_orig
        elif orig_src is not None and cur_src == orig_src:
            new_cur = new_orig
        else:
            cur_name = cur_src.name
            if orig_src is not None and cur_name == orig_src.name:
                cur_name = f"cur_{cur_name}"
            new_cur = new_dir / cur_name
            if cur_src.exists():
                shutil.copy2(cur_src, new_cur)

        new_hr: str | None = None
        hr_src = resolve_asset_file(row.get("hr_path"))
        if hr_src is not None:
            candidate_hr = new_dir / hr_src.name
            if hr_src.exists():
                shutil.copy2(hr_src, candidate_hr)
                new_hr = str(candidate_hr)

        new_mask_base: str | None = None
        mb_src = resolve_asset_file(row.get("mask_base_path"))
        if mb_src is not None:
            candidate_mb = new_dir / mb_src.name
            if mb_src.exists():
                shutil.copy2(mb_src, candidate_mb)
                new_mask_base = str(candidate_mb)

        new_thumb = (
            generate_thumbnail(new_cur, new_id, "copy") if new_cur.exists() else None
        )
        thumb_path = str(new_thumb) if new_thumb else str(new_cur)
        extra_thumb = (
            new_thumb if new_thumb is not None and new_thumb != new_cur else None
        )

        prepared: dict[str, Any] = {
            "id": new_id,
            "title": row["title"],
            "kind": row["kind"],
            "origin": row["origin"],
            "aspect_ratio": row["aspect_ratio"],
            "numeric_ratio": row["numeric_ratio"],
            "dimensions": row.get("dimensions"),
            "duration_sec": row.get("duration_sec"),
            "resolution": row.get("resolution"),
            "model": row.get("model"),
            "thinking_level": row.get("thinking_level"),
            "prompt": row.get("prompt"),
            "ingredient_ids_json": row.get("ingredient_ids_json"),
            "orig_path": str(new_orig),
            "current_path": str(new_cur),
            "hr_path": new_hr,
            "thumb_path": thumb_path,
            "sha256": row.get("sha256"),
            "favorite": 0,
            "collection_id": target_collection_id,
            "date_group": "今天",
            "created_at": created_at,
            "trashed": 0,
            "trashed_at": None,
            "upscaled": int(bool(row.get("upscaled"))),
            "upscale_scale": row.get("upscale_scale"),
            "crop_box_json": row.get("crop_box_json"),
            "crop_skipped": int(bool(row.get("crop_skipped"))),
            "caption": row.get("caption") or "",
            "caption_status": row.get("caption_status") or "none",
            "caption_model": row.get("caption_model"),
            "description": row.get("description") or "",
            "mask_data_json": row.get("mask_data_json") or "[]",
            "mask_base_path": new_mask_base,
        }
        return prepared, new_dir, extra_thumb
    except BaseException:
        shutil.rmtree(new_dir, ignore_errors=True)
        raise


def _insert_prepared_asset(
    conn: sqlite3.Connection, row: dict[str, Any]
) -> None:
    conn.execute(
        """
        INSERT INTO assets (
            id, title, kind, origin, aspect_ratio, numeric_ratio, dimensions,
            duration_sec, resolution, model, thinking_level, prompt, ingredient_ids_json,
            orig_path, current_path, hr_path, thumb_path, sha256,
            favorite, collection_id, date_group, created_at, trashed, trashed_at,
            upscaled, upscale_scale, crop_box_json, crop_skipped,
            caption, caption_status, caption_model, description,
            mask_data_json, mask_base_path
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?
        )
        """,
        (
            row["id"],
            row["title"],
            row["kind"],
            row["origin"],
            row["aspect_ratio"],
            row["numeric_ratio"],
            row.get("dimensions"),
            row.get("duration_sec"),
            row.get("resolution"),
            row.get("model"),
            row.get("thinking_level"),
            row.get("prompt"),
            row.get("ingredient_ids_json"),
            row["orig_path"],
            row["current_path"],
            row.get("hr_path"),
            row["thumb_path"],
            row.get("sha256"),
            row.get("favorite", 0),
            row.get("collection_id"),
            row.get("date_group") or "今天",
            row["created_at"],
            row.get("trashed", 0),
            row.get("trashed_at"),
            row.get("upscaled", 0),
            row.get("upscale_scale"),
            row.get("crop_box_json"),
            row.get("crop_skipped", 0),
            row.get("caption") or "",
            row.get("caption_status") or "none",
            row.get("caption_model"),
            row.get("description") or "",
            row.get("mask_data_json") or "[]",
            row.get("mask_base_path"),
        ),
    )


def _insert_annotation_dataset(
    conn: sqlite3.Connection,
    *,
    new_col_id: str,
    new_name: str,
    now_ms: int,
    payload: dict[str, Any],
) -> Path:
    source_collection_id = str(payload.get("source_collection_id") or "")
    model = str(payload.get("model") or "")
    source_run = str(payload.get("source_run") or "")
    coordinate_space = str(payload.get("coordinate_space") or COORDINATE_SPACE_ID)
    links: list[dict[str, Any]] = payload["links"]
    annotations: list[dict[str, Any]] = payload["annotations"]

    annotation_docs: list[dict[str, Any]] = []
    for ann in annotations:
        geometry = ann["geometry"]
        annotation_docs.append(
            _annotation_doc(
                annotation_id=ann["id"],
                collection_id=new_col_id,
                revision=1,
                deleted=False,
                asset_id=ann["asset_id"],
                source_asset_id=ann["source_asset_id"],
                source_collection_id=ann["source_collection_id"],
                image_sha256=ann["image_sha256"],
                label=ann["label"],
                geometry=geometry,
                confidence=ann["confidence"],
                model=ann["model"],
                source_run=ann["source_run"],
                reviewed=ann["reviewed"],
                created_at=ann["created_at"],
                updated_at=ann["updated_at"],
            )
        )

    dataset_doc = _dataset_document(
        collection_id=new_col_id,
        name=new_name,
        source_collection_id=source_collection_id,
        model=model,
        source_run=source_run,
        storage_mode=STORAGE_LINKED,
        created_at=now_ms,
        updated_at=now_ms,
        images=[
            {
                "sourceAssetId": link["source_asset_id"],
                "sourceCollectionId": link["source_collection_id"],
                "imageSha256": link["source_sha256"],
                "width": link["width"],
                "height": link["height"],
                "createdAt": link["created_at"],
            }
            for link in links
        ],
    )

    staging = _write_dataset_files_staging(new_col_id, dataset_doc, annotation_docs)
    published_dir: Path | None = None
    try:
        conn.execute(
            """
            INSERT INTO annotation_datasets (
                collection_id, source_collection_id, model, source_run,
                coordinate_space, storage_mode, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_col_id,
                source_collection_id,
                model,
                source_run,
                coordinate_space,
                STORAGE_LINKED,
                now_ms,
                now_ms,
            ),
        )
        for link in links:
            conn.execute(
                """
                INSERT INTO annotation_assets (
                    collection_id, source_asset_id, source_collection_id,
                    source_sha256, width, height, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_col_id,
                    link["source_asset_id"],
                    link["source_collection_id"],
                    link["source_sha256"],
                    link["width"],
                    link["height"],
                    link["created_at"],
                ),
            )
        for ann in annotations:
            conn.execute(
                """
                INSERT INTO annotations (
                    id, collection_id, asset_id, source_asset_id, label,
                    geometry_kind, geometry_json, confidence, model, source_run,
                    reviewed, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ann["id"],
                    new_col_id,
                    ann["asset_id"],
                    ann["source_asset_id"],
                    ann["label"],
                    ann["geometry_kind"],
                    ann["geometry_json"],
                    ann["confidence"],
                    ann["model"],
                    ann["source_run"],
                    int(bool(ann["reviewed"])),
                    ann["created_at"],
                    ann["updated_at"],
                ),
            )
        published_dir = _publish_dataset_dir(staging, new_col_id)
        return published_dir
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        if published_dir is not None:
            shutil.rmtree(published_dir, ignore_errors=True)
        raise


def _read_annotation_payload(
    conn: sqlite3.Connection,
    src_col_id: str,
    now_ms: int,
) -> dict[str, Any]:
    _sync_dataset_from_files(conn, src_col_id)
    meta_row = conn.execute(
        "SELECT * FROM annotation_datasets WHERE collection_id = ?",
        (src_col_id,),
    ).fetchone()
    meta = dict(meta_row) if meta_row else {}
    link_rows = conn.execute(
        """
        SELECT source_asset_id, source_collection_id, source_sha256, width, height, created_at
        FROM annotation_assets
        WHERE collection_id = ?
        ORDER BY created_at ASC, source_asset_id ASC
        """,
        (src_col_id,),
    ).fetchall()
    ann_rows = conn.execute(
        """
        SELECT * FROM annotations
        WHERE collection_id = ?
        ORDER BY created_at ASC, id ASC
        """,
        (src_col_id,),
    ).fetchall()
    links_by_source = {str(r["source_asset_id"]): dict(r) for r in link_rows}

    links: list[dict[str, Any]] = []
    for idx, r in enumerate(link_rows):
        links.append(
            {
                "source_asset_id": str(r["source_asset_id"]),
                "source_collection_id": str(r["source_collection_id"] or ""),
                "source_sha256": str(r["source_sha256"] or ""),
                "width": r["width"],
                "height": r["height"],
                "created_at": now_ms + idx,
            }
        )

    annotations: list[dict[str, Any]] = []
    for idx, r in enumerate(ann_rows):
        source_id = str(r["source_asset_id"] or r["asset_id"] or "").strip()
        link = links_by_source.get(source_id) or {}
        try:
            geometry = json.loads(r["geometry_json"] or "{}")
        except (TypeError, ValueError):
            geometry = {}
        if not isinstance(geometry, dict):
            geometry = {}
        ts = now_ms + idx
        annotations.append(
            {
                "id": f"ann_{uuid.uuid4().hex[:12]}",
                "asset_id": source_id,
                "source_asset_id": source_id,
                "source_collection_id": str(link.get("source_collection_id") or ""),
                "image_sha256": str(link.get("source_sha256") or ""),
                "label": str(r["label"] or "").strip(),
                "geometry": geometry,
                "geometry_kind": str(
                    r["geometry_kind"] or geometry.get("kind") or "bbox"
                ),
                "geometry_json": r["geometry_json"]
                or json.dumps(geometry, ensure_ascii=False),
                "confidence": r["confidence"],
                "model": str(r["model"] or ""),
                "source_run": str(r["source_run"] or ""),
                "reviewed": bool(r["reviewed"]),
                "created_at": ts,
                "updated_at": ts,
            }
        )

    return {
        "source_collection_id": str(meta.get("source_collection_id") or ""),
        "model": str(meta.get("model") or ""),
        "source_run": str(meta.get("source_run") or ""),
        "coordinate_space": str(meta.get("coordinate_space") or COORDINATE_SPACE_ID),
        "links": links,
        "annotations": annotations,
    }


def _resolve_target_parent_id(
    conn: sqlite3.Connection,
    src: dict[str, Any],
    parent_id: Any,
) -> str | None:
    if parent_id is _UNSET:
        target_parent_id = src.get("parent_id")
        if target_parent_id:
            parent_row = conn.execute(
                "SELECT id, trashed FROM collections WHERE id = ?",
                (target_parent_id,),
            ).fetchone()
            if not parent_row or parent_row["trashed"]:
                target_parent_id = None
        return target_parent_id
    if parent_id is not None:
        parent_row = conn.execute(
            "SELECT id, trashed FROM collections WHERE id = ?",
            (parent_id,),
        ).fetchone()
        if not parent_row or parent_row["trashed"]:
            raise KeyError(f"Target parent collection not found: {parent_id}")
        assert_not_merged_collection(conn, parent_id)
    return parent_id


def duplicate_collection(
    collection_id: str,
    *,
    parent_id: Any = _UNSET,
    name: str | None = None,
    include_subcollections: bool = True,
) -> dict[str, Any]:
    """Duplicate a collection (and optionally its subtree) under a directory.

    When ``parent_id`` is omitted, the copy is placed in the source collection's
    own directory (in-place copy/paste). Pass ``parent_id=None`` explicitly to
    place the copy at the library root.
    """
    now_ms = int(time.time() * 1000)
    created_blob_dirs: list[Path] = []
    created_thumb_paths: list[Path] = []
    created_annotation_dirs: list[Path] = []

    try:
        # Phase 1: read source graph inside a short DB transaction.
        with get_conn() as conn:
            src_row = conn.execute(
                "SELECT * FROM collections WHERE id = ? AND trashed = 0",
                (collection_id,),
            ).fetchone()
            if not src_row:
                raise KeyError(f"Collection not found: {collection_id}")
            src = dict(src_row)
            if str(src.get("dataset_type") or "normal").strip() == "t2i_val":
                raise ValueError("旧版 t2i_val 数据集为只读兼容，无法复制")
            _resolve_target_parent_id(conn, src, parent_id)

            ordered_sources = _collect_subtree(
                conn,
                collection_id,
                include_subcollections=bool(include_subcollections),
            )
            if not ordered_sources:
                raise KeyError(f"Collection not found: {collection_id}")

            col_id_map: dict[str, str] = {}
            asset_id_map: dict[str, str] = {}
            col_specs: list[dict[str, Any]] = []
            asset_specs: list[tuple[str, str, dict[str, Any], int]] = []
            seq = 0

            for idx, src_col in enumerate(ordered_sources):
                old_id = str(src_col["id"])
                new_id = f"col-{uuid.uuid4().hex[:10]}"
                col_id_map[old_id] = new_id
                col_type = str(src_col.get("dataset_type") or "normal").strip()
                if col_type == "t2i_val":
                    raise ValueError("旧版 t2i_val 数据集为只读兼容，无法复制")

                src_source_rows = conn.execute(
                    """
                    SELECT source_collection_id, sort_order
                    FROM collection_sources
                    WHERE merged_collection_id = ?
                    ORDER BY sort_order ASC, added_at ASC
                    """,
                    (old_id,),
                ).fetchall()
                linked_sources = [
                    (str(sr["source_collection_id"]), int(sr["sort_order"]))
                    for sr in src_source_rows
                ]

                annotation_payload = (
                    _read_annotation_payload(conn, old_id, now_ms)
                    if col_type == "annotation"
                    else None
                )

                if col_type == "annotation":
                    asset_rows: list[sqlite3.Row] = []
                else:
                    asset_rows = conn.execute(
                        """
                        SELECT * FROM assets
                        WHERE collection_id = ? AND trashed = 0
                        ORDER BY created_at ASC, id ASC
                        """,
                        (old_id,),
                    ).fetchall()
                for arow in asset_rows:
                    row_dict = dict(arow)
                    new_aid = f"ast_{uuid.uuid4().hex[:12]}"
                    asset_id_map[str(row_dict["id"])] = new_aid
                    asset_specs.append(
                        (new_id, new_aid, row_dict, now_ms + seq)
                    )
                    seq += 1

                pool_rows = conn.execute(
                    """
                    SELECT side, asset_id, added_at
                    FROM i2i_pool_items
                    WHERE collection_id = ?
                    ORDER BY added_at ASC, id ASC
                    """,
                    (old_id,),
                ).fetchall()
                pair_rows = conn.execute(
                    """
                    SELECT pair_index, start_asset_id, end_asset_id, created_at
                    FROM i2i_pairs
                    WHERE collection_id = ?
                    ORDER BY pair_index ASC, created_at ASC
                    """,
                    (old_id,),
                ).fetchall()
                end_instruction_rows = conn.execute(
                    """
                    SELECT asset_id, instruction, updated_at
                    FROM i2i_end_instructions
                    WHERE collection_id = ?
                    ORDER BY asset_id ASC
                    """,
                    (old_id,),
                ).fetchall()
                col_specs.append(
                    {
                        "idx": idx,
                        "old_id": old_id,
                        "new_id": new_id,
                        "src_col": src_col,
                        "col_type": col_type,
                        "linked_sources": linked_sources,
                        "annotation": annotation_payload,
                        "pool_rows": [dict(r) for r in pool_rows],
                        "pair_rows": [dict(r) for r in pair_rows],
                        "end_instruction_rows": [dict(r) for r in end_instruction_rows],
                    }
                )

        # Phase 2: copy media files/thumbnails outside the DB lock.
        prepared_assets: list[dict[str, Any]] = []
        for new_col_id, new_aid, row_dict, created_at in asset_specs:
            prepared, new_dir, extra_thumb = _prepare_asset_row(
                row_dict,
                new_id=new_aid,
                target_collection_id=new_col_id,
                created_at=created_at,
            )
            created_blob_dirs.append(new_dir)
            if extra_thumb is not None:
                created_thumb_paths.append(extra_thumb)
            prepared_assets.append(prepared)

        if asset_id_map:
            for prepared in prepared_assets:
                raw_ing = prepared.get("ingredient_ids_json")
                if not raw_ing:
                    continue
                try:
                    parsed = json.loads(raw_ing)
                except (TypeError, ValueError):
                    continue
                if not isinstance(parsed, list) or not parsed:
                    continue
                remapped = [asset_id_map.get(str(item), item) for item in parsed]
                if remapped != parsed:
                    prepared["ingredient_ids_json"] = json.dumps(
                        remapped, ensure_ascii=False
                    )

        # Remap pool/pair references using the complete asset map for the subtree.
        prepared_pools: list[tuple[str, str, str, str, int]] = []
        prepared_pairs: list[tuple[str, str, int, str, str, int]] = []
        prepared_end_instructions: list[tuple[str, str, str, int]] = []
        pairing_candidate_ids: set[str] = set()
        for spec in col_specs:
            new_col_id = spec["new_id"]
            for p_idx, prow in enumerate(spec["pool_rows"]):
                mapped_aid = asset_id_map.get(
                    str(prow["asset_id"]), str(prow["asset_id"])
                )
                prepared_pools.append(
                    (
                        f"pool_{uuid.uuid4().hex[:10]}",
                        new_col_id,
                        str(prow["side"]),
                        mapped_aid,
                        now_ms + p_idx,
                    )
                )
            for pr_idx, pr in enumerate(spec["pair_rows"]):
                start_aid = asset_id_map.get(
                    str(pr["start_asset_id"]), str(pr["start_asset_id"])
                )
                end_aid = asset_id_map.get(
                    str(pr["end_asset_id"]), str(pr["end_asset_id"])
                )
                prepared_pairs.append(
                    (
                        f"pair_{uuid.uuid4().hex[:10]}",
                        new_col_id,
                        int(pr["pair_index"]),
                        start_aid,
                        end_aid,
                        now_ms + pr_idx,
                    )
                )
            for erow in spec["end_instruction_rows"]:
                mapped_aid = asset_id_map.get(
                    str(erow["asset_id"]), str(erow["asset_id"])
                )
                prepared_end_instructions.append(
                    (
                        new_col_id,
                        mapped_aid,
                        str(erow["instruction"] or ""),
                        int(erow["updated_at"] or now_ms),
                    )
                )
            if spec["col_type"] == "i2i" or spec["pool_rows"] or spec["pair_rows"]:
                pairing_candidate_ids.add(new_col_id)

        created_collection_snapshots: list[dict[str, Any]] = []
        created_asset_snapshots: list[dict[str, Any]] = []
        created_pair_snapshots: list[dict[str, Any]] = []
        pairing_events: list[tuple[str, list[dict[str, Any]]]] = []
        root_collection_snapshot: dict[str, Any] | None = None

        # Phase 3: persist everything in one atomic DB transaction.
        with get_conn() as conn:
            src_row = conn.execute(
                "SELECT * FROM collections WHERE id = ? AND trashed = 0",
                (collection_id,),
            ).fetchone()
            if not src_row:
                raise KeyError(f"Collection not found: {collection_id}")
            src = dict(src_row)
            target_parent_id = _resolve_target_parent_id(conn, src, parent_id)
            custom_name = (name or "").strip() if name is not None else ""
            root_name = custom_name or _unique_copy_name(
                conn, str(src.get("name") or ""), target_parent_id
            )

            for spec in col_specs:
                idx = spec["idx"]
                old_id = spec["old_id"]
                new_id = spec["new_id"]
                src_col = spec["src_col"]
                col_type = spec["col_type"]
                if idx == 0:
                    new_parent_id = target_parent_id
                    new_name = root_name
                else:
                    old_parent = src_col.get("parent_id")
                    new_parent_id = (
                        col_id_map.get(str(old_parent)) if old_parent else None
                    )
                    if new_parent_id is None:
                        new_parent_id = target_parent_id
                    new_name = str(src_col.get("name") or "未命名的集合")
                spec["new_name"] = new_name
                trigger_word = (
                    ""
                    if col_type == "annotation"
                    else str(src_col.get("trigger_word") or "")
                )
                ts = now_ms + idx
                conn.execute(
                    """
                    INSERT INTO collections (
                        id, name, parent_id, favorite, date_group, created_at, updated_at, trashed,
                        expanded, dataset_type, trigger_word, scheme, caption_mode
                    ) VALUES (?, ?, ?, 0, '今天', ?, ?, 0, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id,
                        new_name,
                        new_parent_id,
                        ts,
                        ts,
                        int(bool(src_col.get("expanded", 1))),
                        col_type,
                        trigger_word,
                        str(src_col.get("scheme") or "style"),
                        str(src_col.get("caption_mode") or "long"),
                    ),
                )
                for s_idx, (src_id, sort_order) in enumerate(spec["linked_sources"]):
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO collection_sources (
                            merged_collection_id, source_collection_id, sort_order, added_at
                        ) VALUES (?, ?, ?, ?)
                        """,
                        (new_id, src_id, sort_order, now_ms + s_idx),
                    )

            for asset in prepared_assets:
                _insert_prepared_asset(conn, asset)
            for pool_row in prepared_pools:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO i2i_pool_items (
                        id, collection_id, side, asset_id, added_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    pool_row,
                )
            for pair_row in prepared_pairs:
                conn.execute(
                    """
                    INSERT INTO i2i_pairs (
                        id, collection_id, pair_index, start_asset_id, end_asset_id,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    pair_row,
                )
            for instruction_row in prepared_end_instructions:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO i2i_end_instructions (
                        collection_id, asset_id, instruction, updated_at
                    ) VALUES (?, ?, ?, ?)
                    """,
                    instruction_row,
                )

            for spec in col_specs:
                if spec["annotation"] is None:
                    continue
                published_dir = _insert_annotation_dataset(
                    conn,
                    new_col_id=spec["new_id"],
                    new_name=spec["new_name"],
                    now_ms=now_ms,
                    payload=spec["annotation"],
                )
                created_annotation_dirs.append(published_dir)

            for spec in col_specs:
                created_row = conn.execute(
                    "SELECT * FROM collections WHERE id = ?", (spec["new_id"],)
                ).fetchone()
                if created_row is None:
                    continue
                snap = serialize_collection(
                    created_row,
                    source_ids=[sid for sid, _ in spec["linked_sources"]],
                )
                created_collection_snapshots.append(snap)
                if spec["idx"] == 0:
                    root_collection_snapshot = snap

            created_asset_snapshots = [
                serialize_asset(asset) for asset in prepared_assets
            ]
            for spec in col_specs:
                new_id = spec["new_id"]
                if new_id not in pairing_candidate_ids:
                    continue
                refs = pairing_service.list_pair_refs(conn, new_id)
                pairing_events.append((new_id, refs))
                created_pair_snapshots.extend(refs)
    except BaseException:
        for path in created_annotation_dirs:
            shutil.rmtree(path, ignore_errors=True)
        for path in created_blob_dirs:
            shutil.rmtree(path, ignore_errors=True)
        for path in created_thumb_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    for col_snap in created_collection_snapshots:
        event_bus.publish("collection.updated", {"collection": col_snap})
    for asset_snap in created_asset_snapshots:
        event_bus.publish("asset.created", {"asset": asset_snap})
    for new_col_id, refs in pairing_events:
        event_bus.publish(
            "pairing.updated", {"collectionId": new_col_id, "pairs": refs}
        )

    if root_collection_snapshot is None:
        raise RuntimeError("Failed to duplicate collection")
    return {
        "collection": root_collection_snapshot,
        "collections": created_collection_snapshots,
        "assets": created_asset_snapshots,
        "pairs": created_pair_snapshots,
    }
