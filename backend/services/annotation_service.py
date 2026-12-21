"""Annotation datasets backed by annotation files and linked source assets.

The implementation lives in focused sibling modules (``annotation_store``,
``annotation_records``, ``annotation_migration`` and ``annotation_export``).
This module keeps the CRUD/list surface and re-exports moved symbols; a
live-view module class routes attribute reads/writes to the owning module so
existing call sites and tests that monkeypatch ``annotation_service.<attr>``
keep working without any call-site changes.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sqlite3
from typing import Any
import uuid

from ..db import (
    get_conn,
    serialize_collection,
    touch_collections_updated_at,
)
from ..events import event_bus
from ..schemas import (
    AnnotationCreateIn,
    AnnotationDatasetCreateIn,
    AnnotationPatchIn,
)
from .annotation_store import (
    ANNOTATION_FILE_SCHEMA,
    COORDINATE_SPACE,
    COORDINATE_SPACE_ID,
    STORAGE_LEGACY,
    STORAGE_LINKED,
    _annotation_doc,
    _annotation_filename,
    _annotation_files_dir,
    _annotation_revision_from_name,
    _ascii_slug,
    _dataset_dir,
    _dataset_document,
    _json_bytes,
    _next_annotation_revision,
    _now_ms,
    _publish_dataset_dir,
    _publish_new_file,
    _read_json_file,
    _safe_component,
    _sha256_bytes,
    _sha256_file,
    _sync_dataset_from_files,
    _write_annotation_revision,
    _write_dataset_files_staging,
    annotations_dir,
)
from .annotation_migration import migrate_legacy_annotation_datasets
from .annotation_export import (
    _unique_annotation_export_path,
    _write_archive_entry,
    export_annotation_collection_zip,
)
from .annotation_records import (
    AnnotationConflictError,
    _clean_confidence,
    _clean_geometry,
    _clean_label,
    _dataset_meta,
    _dataset_storage_mode,
    _ensure_source_available,
    _fetch_annotation_rows,
    _fetch_link_rows,
    _find_link,
    _get_annotation_collection,
    _legacy_asset_map,
    _parse_dimensions,
    _resolve_link,
    _serialize_annotation,
    _serialize_dataset,
    _table_exists,
    _unavailable_asset_placeholder,
)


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


import sys as _sys
import types as _types


class _AnnotationServiceModule(_types.ModuleType):
    """Module class that routes attribute access to the owning split module."""

    def __getattr__(self, name: str) -> Any:
        mod = _OWNERSHIP.get(name)
        if mod is None:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        return getattr(mod, name)

    def __setattr__(self, name: str, value: Any) -> None:
        mod = _OWNERSHIP.get(name)
        if mod is None or mod is self:
            super().__setattr__(name, value)
            mod = self
        else:
            setattr(mod, name, value)
            if name in self.__dict__:
                super().__setattr__(name, value)
        for ref_mod in _REFERENCED_BY.get(name, ()):
            if ref_mod is not mod and ref_mod is not self:
                setattr(ref_mod, name, value)

    def __dir__(self) -> list[str]:
        names: set[str] = set(super().__dir__())
        for mod in _MODULES:
            names.update(dir(mod))
        return sorted(names)


from . import annotation_export as _annotation_export
from . import annotation_migration as _annotation_migration
from . import annotation_records as _annotation_records
from . import annotation_store as _annotation_store

_MODULES: tuple[_types.ModuleType, ...] = (
    _annotation_store,
    _annotation_records,
    _annotation_migration,
    _annotation_export,
    _sys.modules[__name__],
)

_OWNERSHIP: dict[str, _types.ModuleType] = {}
for _mod in _MODULES[:-1]:
    for _name in dir(_mod):
        _OWNERSHIP.setdefault(_name, _mod)
for _name in dir(_sys.modules[__name__]):
    _OWNERSHIP.setdefault(_name, _sys.modules[__name__])


def _scan_references() -> dict[str, tuple[_types.ModuleType, ...]]:
    """Map a module-global name to every split module whose code loads it."""
    import ast
    import inspect
    import textwrap

    refs: dict[str, list[_types.ModuleType]] = {}
    for mod in _MODULES:
        try:
            source = textwrap.dedent(inspect.getsource(mod))
        except (OSError, TypeError):
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                refs.setdefault(node.id, []).append(mod)
    return {name: tuple(mods) for name, mods in refs.items()}


_REFERENCED_BY: dict[str, tuple[_types.ModuleType, ...]] = _scan_references()

# Re-class this module object so __setattr__/__getattr__/__dir__ above take
# effect for ``import backend.services.annotation_service`` consumers.
_sys.modules[__name__].__class__ = _AnnotationServiceModule
