"""Split the primary workspace into two dataset-scoped workspaces.

Historically every dataset lived in the single primary workspace
(``data/workspace/ws-default/``). This script moves one collection subtree per
run into its own workspace so that each dataset owns an isolated data domain
(own SQLite DB + own blobs/thumbs/exports).

The script is idempotent-ish: it refuses to run when the destination workspace
already holds data, writes ``manifest.json`` into every touched folder, and
leaves a rollback record in ``data/migrations/``.

Usage::

    python scripts/split_workspace_datasets.py --dry-run
    python scripts/split_workspace_datasets.py --execute
    python scripts/split_workspace_datasets.py --rollback <migration.json>
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend.config import get_data_dir  # noqa: E402
from backend.workspaces import (  # noqa: E402
    PRIMARY_WORKSPACE_ID,
    WORKSPACE_SUBDIRS,
    add_workspace,
    ensure_workspace_dirs,
    list_workspaces,
    remove_workspace,
    workspace_dir,
)

DATA_ROOT = get_data_dir()
SOURCE_WS = PRIMARY_WORKSPACE_ID

# (workspace name, root collection id) pairs to carve out of the primary ws.
SPLIT_PLAN: list[tuple[str, str]] = [
    ("decensor", "col-03a4ba75dd"),
    ("rick_morty", "col-3373d4cfa7"),
]

# Tables whose rows reference a collection id.
COLLECTION_TABLES = (
    "collections",
    "assets",
    "i2i_pairs",
    "i2i_pool_items",
    "annotations",
    "annotation_assets",
    "annotation_datasets",
)


def _now_stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _sha256_file(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _dir_size(path: Path) -> int:
    total = 0
    for child in path.rglob("*"):
        if child.is_file():
            try:
                total += child.stat().st_size
            except OSError:
                pass
    return total


def _file_record(path: Path, base: Path) -> dict[str, Any]:
    return {
        "path": str(path.relative_to(base)),
        "size": path.stat().st_size,
        "sha256": _sha256_file(path),
    }


def _write_manifest(base: Path, kind: str, title: str, files: list[dict[str, Any]]) -> Path:
    manifest = {
        "schema": 1,
        "kind": kind,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "title": title,
        "source": "split_workspace_datasets",
        "tool": "scripts/split_workspace_datasets.py",
        "files": files,
    }
    path = base / "manifest.json"
    tmp = path.with_suffix(".json.part")
    tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def _subtree_ids(conn: sqlite3.Connection, root_id: str) -> set[str]:
    ids: set[str] = set()
    frontier = [root_id]
    while frontier:
        current = frontier.pop()
        if current in ids:
            continue
        ids.add(current)
        rows = conn.execute(
            "SELECT id FROM collections WHERE parent_id = ?", (current,)
        ).fetchall()
        frontier.extend(r[0] for r in rows)
    return ids


def _plan(conn: sqlite3.Connection, root_id: str) -> dict[str, Any]:
    ids = _subtree_ids(conn, root_id)
    placeholders = ",".join("?" for _ in ids)
    id_list = sorted(ids)
    counts: dict[str, int] = {}
    for table in COLLECTION_TABLES:
        if table == "collections":
            counts[table] = len(ids)
        else:
            counts[table] = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE collection_id IN ({placeholders})",
                id_list,
            ).fetchone()[0]
    # training_jobs reference a dataset_id, which is usually a collection id but
    # sometimes a free-form name (legacy rows). Match on either.
    job_rows = conn.execute(
        "SELECT id, dataset_id FROM training_jobs"
    ).fetchall()
    job_ids = [r[0] for r in job_rows if r[1] in ids]
    counts["training_jobs"] = len(job_ids)
    asset_rows = conn.execute(
        f"SELECT id FROM assets WHERE collection_id IN ({placeholders})", id_list
    ).fetchall()
    asset_ids = sorted(r[0] for r in asset_rows)
    root = conn.execute(
        "SELECT id, name, parent_id FROM collections WHERE id = ?", (root_id,)
    ).fetchone()
    return {
        "rootCollectionId": root_id,
        "rootName": root[1] if root else None,
        "collectionIds": id_list,
        "assetIds": asset_ids,
        "trainingJobIds": job_ids,
        "counts": counts,
    }


def _ensure_target_schema(dst_db: Path) -> None:
    """Create the schema in a freshly registered workspace DB.

    ``add_workspace`` only creates folders; the table schema is normally created
    by the server's ``init_db()``. Reuse that so the new workspace matches the
    primary one exactly instead of hand-rolling DDL here.
    """
    from backend import db as db_module
    from backend import workspaces as ws_registry

    ws_id = dst_db.parent.name
    token = ws_registry.set_active_workspace(ws_id)
    try:
        db_module._INITIALIZED_PATH = None
        db_module.init_db(force=True)
    finally:
        db_module._INITIALIZED_PATH = None
        ws_registry.set_active_workspace(token)


def _copy_collection_subtree(src_db: Path, dst_db: Path, plan: dict[str, Any]) -> None:
    src = sqlite3.connect(src_db)
    dst = sqlite3.connect(dst_db)
    try:
        dst.execute("PRAGMA foreign_keys = OFF")
        id_list = plan["collectionIds"]
        placeholders = ",".join("?" for _ in id_list)

        # 1. Collections (parents first so parent_id stays resolvable).
        rows = src.execute(
            f"SELECT * FROM collections WHERE id IN ({placeholders}) "
            "ORDER BY COALESCE(parent_id, '') , created_at",
            id_list,
        ).fetchall()
        cols = [d[0] for d in src.execute("SELECT * FROM collections LIMIT 1").description]
        for row in rows:
            dst.execute(
                f"INSERT OR REPLACE INTO collections ({','.join(cols)}) "
                f"VALUES ({','.join('?' for _ in cols)})",
                row,
            )

        # 2. Asset-scoped tables.
        for table in ("assets", "i2i_pairs", "i2i_pool_items", "annotations",
                      "annotation_assets", "annotation_datasets"):
            dst_cols = [d[1] for d in dst.execute(f"PRAGMA table_info({table})")]
            src_cols = [d[1] for d in src.execute(f"PRAGMA table_info({table})")]
            shared = [c for c in src_cols if c in dst_cols]
            cursor = src.execute(
                f"SELECT {','.join(shared)} FROM {table} "
                f"WHERE collection_id IN ({placeholders})",
                id_list,
            )
            for row in cursor.fetchall():
                dst.execute(
                    f"INSERT OR REPLACE INTO {table} ({','.join(shared)}) "
                    f"VALUES ({','.join('?' for _ in shared)})",
                    row,
                )

        # 3. Training jobs pointing at one of these collections.
        job_ids = plan["trainingJobIds"]
        if job_ids:
            job_placeholders = ",".join("?" for _ in job_ids)
            dst_cols = [d[1] for d in dst.execute("PRAGMA table_info(training_jobs)")]
            src_cols = [d[1] for d in src.execute("PRAGMA table_info(training_jobs)")]
            shared = [c for c in src_cols if c in dst_cols]
            cursor = src.execute(
                f"SELECT {','.join(shared)} FROM training_jobs "
                f"WHERE id IN ({job_placeholders})",
                job_ids,
            )
            for row in cursor.fetchall():
                dst.execute(
                    f"INSERT OR REPLACE INTO training_jobs ({','.join(shared)}) "
                    f"VALUES ({','.join('?' for _ in shared)})",
                    row,
                )

        # 4. Telemetry kv rows for those jobs.
        for jid in job_ids:
            rows = src.execute(
                "SELECT value_json FROM kv_store WHERE key = ?",
                (f"train_telemetry_v1:{jid}",),
            ).fetchall()
            for row in rows:
                dst.execute(
                    "INSERT OR REPLACE INTO kv_store (key, value_json) VALUES (?, ?)",
                    (f"train_telemetry_v1:{jid}", row[0]),
                )
        dst.commit()
    finally:
        src.close()
        dst.close()


def _delete_collection_subtree(db_path: Path, plan: dict[str, Any]) -> None:
    conn = sqlite3.connect(db_path)
    try:
        id_list = plan["collectionIds"]
        placeholders = ",".join("?" for _ in id_list)
        for table in ("annotations", "annotation_assets", "annotation_datasets",
                      "i2i_pool_items", "i2i_pairs", "assets"):
            conn.execute(
                f"DELETE FROM {table} WHERE collection_id IN ({placeholders})", id_list
            )
        conn.execute(
            f"DELETE FROM collection_sources WHERE merged_collection_id IN ({placeholders}) "
            f"OR source_collection_id IN ({placeholders})",
            id_list + id_list,
        )
        job_placeholders = ",".join("?" for _ in plan["trainingJobIds"]) if plan["trainingJobIds"] else ""
        if job_placeholders:
            conn.execute(
                f"DELETE FROM training_jobs WHERE id IN ({job_placeholders})",
                plan["trainingJobIds"],
            )
            for jid in plan["trainingJobIds"]:
                conn.execute(
                    "DELETE FROM kv_store WHERE key = ?",
                    (f"train_telemetry_v1:{jid}",),
                )
        conn.execute(f"DELETE FROM collections WHERE id IN ({placeholders})", id_list)
        conn.commit()
    finally:
        conn.close()


def _move_asset_files(
    src_root: Path, dst_root: Path, asset_ids: list[str], collection_ids: set[str]
) -> dict[str, int]:
    moved = {"blobs": 0, "thumbs": 0, "annotations": 0, "exports": 0}
    src_blobs = src_root / "blobs"
    dst_blobs = dst_root / "blobs"
    dst_blobs.mkdir(parents=True, exist_ok=True)
    for aid in asset_ids:
        src_dir = src_blobs / aid
        if not src_dir.is_dir():
            continue
        shutil.move(str(src_dir), str(dst_blobs / aid))
        moved["blobs"] += 1

    src_thumbs = src_root / ".thumbs"
    dst_thumbs = dst_root / ".thumbs"
    if src_thumbs.is_dir():
        dst_thumbs.mkdir(parents=True, exist_ok=True)
        prefixes = tuple(f"{aid}_" for aid in asset_ids)
        for child in list(src_thumbs.iterdir()):
            if child.name.startswith(prefixes):
                shutil.move(str(child), str(dst_thumbs / child.name))
                moved["thumbs"] += 1

    # Annotation datasets are stored per collection id under annotations/.
    src_ann = src_root / "annotations"
    dst_ann = dst_root / "annotations"
    if src_ann.is_dir():
        dst_ann.mkdir(parents=True, exist_ok=True)
        for child in list(src_ann.iterdir()):
            if child.name in collection_ids:
                shutil.move(str(child), str(dst_ann / child.name))
                moved["annotations"] += 1

    moved.update(_move_export_files(src_root, dst_root, collection_ids))
    return moved


def _move_export_files(src_root: Path, dst_root: Path, collection_ids: set[str]) -> dict[str, int]:
    """Move dataset exports whose slug starts with a collection name."""
    src_exports = src_root / "exports"
    if not src_exports.is_dir():
        return {"exports": 0}
    conn = sqlite3.connect(src_root / "workspace.sqlite3")
    try:
        placeholders = ",".join("?" for _ in collection_ids)
        names = [
            r[0]
            for r in conn.execute(
                f"SELECT name FROM collections WHERE id IN ({placeholders})",
                sorted(collection_ids),
            )
        ]
    finally:
        conn.close()
    dst_exports = dst_root / "exports"
    dst_exports.mkdir(parents=True, exist_ok=True)
    moved = 0
    for child in list(src_exports.iterdir()):
        if child.name in (".gitkeep",):
            continue
        if any(child.name.startswith(f"{name}_") for name in names):
            shutil.move(str(child), str(dst_exports / child.name))
            moved += 1
    return {"exports": moved}


def _subtree_names(conn: sqlite3.Connection, root_id: str) -> list[str]:
    rows = conn.execute("SELECT name FROM collections").fetchall()
    ids = _subtree_ids(conn, root_id)
    return [r[0] for r in rows if r[0] in ids]


def _workspace_collection_names(conn: sqlite3.Connection, root_id: str) -> list[str]:
    """Names of a collection subtree, resolved in the given connection.

    After a split the root collection no longer lives in the source workspace, so
    the subtree must be resolved in the destination workspace instead.
    """
    rows = conn.execute("SELECT id, name, parent_id FROM collections").fetchall()
    by_parent: dict[str | None, list[str]] = {}
    name_by_id: dict[str, str] = {}
    for cid, name, parent in rows:
        by_parent.setdefault(parent, []).append(cid)
        name_by_id[cid] = name
    names: list[str] = []
    frontier = [root_id] if root_id in name_by_id else []
    seen: set[str] = set()
    while frontier:
        current = frontier.pop()
        if current in seen:
            continue
        seen.add(current)
        names.append(name_by_id[current])
        frontier.extend(by_parent.get(current, []))
    return names


def _copy_training_job(src: sqlite3.Connection, dst: sqlite3.Connection, job_id: str) -> None:
    shared = [d[1] for d in src.execute("PRAGMA table_info(training_jobs)")]
    dst_shared = [d[1] for d in dst.execute("PRAGMA table_info(training_jobs)")]
    cols = [c for c in shared if c in dst_shared]
    cursor = src.execute(
        f"SELECT {','.join(cols)} FROM training_jobs WHERE id = ?", (job_id,)
    )
    for row in cursor.fetchall():
        dst.execute(
            f"INSERT OR REPLACE INTO training_jobs ({','.join(cols)}) "
            f"VALUES ({','.join('?' for _ in cols)})",
            row,
        )
    dst.commit()
    for key_row in src.execute(
        "SELECT key, value_json FROM kv_store WHERE key LIKE ?",
        (f"train_telemetry_v1:{job_id}",),
    ).fetchall():
        dst.execute(
            "INSERT OR REPLACE INTO kv_store (key, value_json) VALUES (?, ?)", key_row
        )
        dst.commit()


def _cleanup_leftovers() -> dict[str, int]:
    """Re-home rows/files keyed by a dataset name instead of a collection id.

    Legacy training jobs and dataset exports can be keyed by a free-form dataset
    name, so the collection-subtree walk cannot see them. This pass matches them
    against the split plans and prunes thumbnail cache entries whose asset no
    longer exists in any workspace.
    """
    summary = {"jobsMoved": 0, "exportsMoved": 0, "thumbsRemoved": 0}

    src_db = workspace_dir(SOURCE_WS) / "workspace.sqlite3"
    dst_exports: dict[str, tuple[Path, str]] = {}
    for ws_name, root_id in SPLIT_PLAN:
        entry = next((e for e in list_workspaces() if e["name"] == ws_name), None)
        if entry:
            dst_exports[ws_name] = (workspace_dir(entry["id"]) / "exports", root_id)

    src = sqlite3.connect(src_db)
    try:
        for ws_name, (dst_dir, root_id) in dst_exports.items():
            dst_db = dst_dir.parent / "workspace.sqlite3"
            if not dst_db.exists():
                continue
            # Resolve the dataset names in the destination workspace: after a
            # split the source no longer holds the subtree.
            dst = sqlite3.connect(dst_db)
            try:
                names = [n.lower() for n in _workspace_collection_names(dst, root_id)]
                if not names:
                    names = [ws_name.lower()]
                for job_id, dataset_id, dataset_name in src.execute(
                    "SELECT id, dataset_id, dataset_name FROM training_jobs"
                ).fetchall():
                    haystack = f"{dataset_id or ''} {dataset_name or ''}".lower()
                    if any(n and n in haystack for n in names):
                        _copy_training_job(src, dst, job_id)
                        src.execute("DELETE FROM training_jobs WHERE id = ?", (job_id,))
                        summary["jobsMoved"] += 1
            finally:
                dst.close()
        src.commit()

        src_exports = workspace_dir(SOURCE_WS) / "exports"
        if src_exports.is_dir():
            # Export archives are named after a dataset slug, which may differ
            # from the workspace name (e.g. workspace "rick_morty" vs slug
            # "rickmorty_..."). Match on the normalised slug of any name in the
            # destination subtree, not just the workspace name.
            slug_prefixes: list[str] = []
            for ws_name, (dst_dir, root_id) in dst_exports.items():
                dst_db = dst_dir.parent / "workspace.sqlite3"
                prefixes = {ws_name}
                if dst_db.exists():
                    conn = sqlite3.connect(dst_db)
                    try:
                        prefixes.update(
                            _workspace_collection_names(conn, root_id)
                        )
                    finally:
                        conn.close()
                for name in prefixes:
                    slug = "".join(ch for ch in name.lower() if ch.isalnum())
                    if slug:
                        slug_prefixes.append(slug)
            for child in list(src_exports.iterdir()):
                slug = "".join(ch for ch in child.name.lower() if ch.isalnum())
                for prefix in slug_prefixes:
                    if slug.startswith(prefix):
                        dst_dir = next(
                            d for n, (d, _r) in dst_exports.items()
                            if any(
                                "".join(c for c in c2.lower() if c.isalnum()).startswith(prefix)
                                or prefix.startswith(
                                    "".join(c for c in c2.lower() if c.isalnum())
                                )
                                for c2 in [n]
                            )
                        )
                        dst_dir.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(child), str(dst_dir / child.name))
                        summary["exportsMoved"] += 1
                        break
    finally:
        src.close()

    live_ids: set[str] = set()
    for db_file in sorted(DATA_ROOT.glob("ws-*/workspace.sqlite3")):
        conn = sqlite3.connect(db_file)
        try:
            live_ids |= {r[0] for r in conn.execute("SELECT id FROM assets")}
        finally:
            conn.close()
    for thumbs in sorted(DATA_ROOT.glob("ws-*/.thumbs")):
        if not thumbs.is_dir():
            continue
        for child in thumbs.iterdir():
            parts = child.name.split("_")
            if len(parts) < 2:
                continue
            if f"{parts[0]}_{parts[1]}" not in live_ids:
                child.unlink(missing_ok=True)
                summary["thumbsRemoved"] += 1
    return summary


def run(*, dry_run: bool) -> int:
    src_root = workspace_dir(SOURCE_WS)
    src_db = src_root / "workspace.sqlite3"
    if not src_db.exists():
        print(f"源工作区数据库不存在：{src_db}")
        return 1

    conn = sqlite3.connect(src_db)
    try:
        existing = {e["name"]: e for e in list_workspaces()}
        report: list[dict[str, Any]] = []
        for ws_name, root_id in SPLIT_PLAN:
            plan = _plan(conn, root_id)
            target = existing.get(ws_name)
            if not plan["rootName"]:
                # Root collection already lives in another workspace: nothing to
                # move, but name-keyed leftovers may still be there.
                print(f"[SKIP] {ws_name}: 根集合 {root_id} 不在源工作区（已拆分）")
                if target:
                    report.append(
                        {
                            "name": ws_name,
                            "plan": {
                                **plan,
                                "collectionIds": [],
                                "assetIds": [],
                                "trainingJobIds": [],
                            },
                            "workspaceId": target["id"],
                            "leftoversOnly": True,
                        }
                    )
                continue
            print(
                f"[{'DRY' if dry_run else 'RUN'}] {ws_name}: 根集合 {plan['rootName']} "
                f"({root_id}) -> 集合 {plan['counts']['collections']}、"
                f"素材 {plan['counts']['assets']}、配对 {plan['counts']['i2i_pairs']}、"
                f"池条目 {plan['counts']['i2i_pool_items']}、"
                f"标注 {plan['counts']['annotations']}、"
                f"训练任务 {plan['counts']['training_jobs']}"
            )
            if target is None:
                print(f"        将新建工作区 {ws_name}")
            else:
                target_db = workspace_dir(target["id"]) / "workspace.sqlite3"
                if target_db.exists():
                    probe = sqlite3.connect(target_db)
                    try:
                        has_schema = probe.execute(
                            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='assets'"
                        ).fetchone()[0]
                        n = probe.execute("SELECT COUNT(*) FROM assets").fetchone()[0] if has_schema else 0
                    finally:
                        probe.close()
                    print(f"        目标工作区已存在（{target['id']}，{n} 素材）")
                    if n > 0:
                        print("        跳过：目标非空")
                        continue
                    print("        复用：目标为空，将建表并写入")
            report.append({"name": ws_name, "plan": plan, "workspaceId": target["id"] if target else None})
        return 0 if dry_run else _execute(conn, report)
    finally:
        conn.close()


def _execute(conn: sqlite3.Connection, report: list[dict[str, Any]]) -> int:
    src_root = workspace_dir(SOURCE_WS)
    src_db = src_root / "workspace.sqlite3"
    stamp = _now_stamp()
    rollback_path = DATA_ROOT / "migrations" / f"split_workspace_datasets_{stamp}.json"
    rollback: dict[str, Any] = {
        "schema": 1,
        "kind": "migration",
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source_workspace": SOURCE_WS,
        "undo": [],
    }

    for entry in report:
        plan = entry["plan"]
        ws_name = entry["name"]
        collection_ids = set(plan["collectionIds"])

        ws_entry = entry.get("workspaceId")
        if not ws_entry:
            ws_entry = add_workspace(ws_name)["id"]
        dst_root = ensure_workspace_dirs(ws_entry)
        dst_db = dst_root / "workspace.sqlite3"
        if not dst_db.exists():
            _ensure_target_schema(dst_db)

        # Rewrite stored absolute paths so they point at the new workspace.
        _copy_collection_subtree(src_db, dst_db, plan)
        dst_conn = sqlite3.connect(dst_db)
        try:
            _rebase_paths(dst_conn, dst_root, plan["assetIds"])
        finally:
            dst_conn.close()

        moved = _move_asset_files(src_root, dst_root, plan["assetIds"], collection_ids)
        _delete_collection_subtree(src_db, plan)
        conn.commit()

        # Per-workspace manifest covering the files that moved in.
        file_records: list[dict[str, Any]] = []
        for sub in ("blobs", ".thumbs"):
            base = dst_root / sub
            if base.is_dir():
                for child in base.rglob("*"):
                    if child.is_file():
                        file_records.append(_file_record(child, dst_root))
        manifest_path = _write_manifest(
            dst_root, "dataset", f"{ws_name} · 独立工作区", file_records
        )

        rollback["undo"].append(
            {
                "workspaceId": ws_entry,
                "workspaceName": ws_name,
                "sourceWorkspace": SOURCE_WS,
                "collectionIds": plan["collectionIds"],
                "assetIds": plan["assetIds"],
                "trainingJobIds": plan["trainingJobIds"],
                "moved": moved,
                "manifest": str(manifest_path),
            }
        )
        print(
            f"  -> {ws_name}: {ws_entry}，搬移 blobs {moved['blobs']}、"
            f"缩略图 {moved['thumbs']}、导出 {moved['exports']}、"
            f"标注 {moved['annotations']}"
        )

    # Record the split in the migrations folder (single tombstone, no duplicate
    # manifest there).
    _write_json(rollback_path, rollback)
    print(f"回滚记录：{rollback_path}")

    # Re-home leftovers keyed by dataset name and prune orphan thumbnails.
    leftovers = _cleanup_leftovers()
    print(
        f"遗留处理：训练任务 {leftovers['jobsMoved']}、"
        f"导出 {leftovers['exportsMoved']}、"
        f"清理缩略图 {leftovers['thumbsRemoved']}"
    )

    # Source workspace summary.
    conn2 = sqlite3.connect(src_db)
    try:
        n_assets = conn2.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
        n_cols = conn2.execute("SELECT COUNT(*) FROM collections").fetchone()[0]
    finally:
        conn2.close()
    print(f"{SOURCE_WS} 剩余：{n_cols} 集合 / {n_assets} 素材")
    return 0


def _rebase_paths(conn: sqlite3.Connection, dst_root: Path, asset_ids: list[str]) -> None:
    """Rewrite absolute blob/thumb paths stored in the DB to the new workspace."""
    for column in ("orig_path", "current_path", "hr_path", "thumb_path"):
        rows = conn.execute(
            f"SELECT id, {column} FROM assets WHERE {column} IS NOT NULL"
        ).fetchall()
        for aid, value in rows:
            try:
                path = Path(value)
            except (TypeError, ValueError):
                continue
            for sub in ("blobs", ".thumbs"):
                marker = f"/{sub}/"
                idx = value.find(marker)
                if idx == -1:
                    continue
                tail = value[idx + len(marker) :]
                new_value = str(dst_root / sub / tail)
                conn.execute(
                    f"UPDATE assets SET {column} = ? WHERE id = ?", (new_value, aid)
                )
                break
    conn.commit()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def rollback(migration_path: Path) -> int:
    record = json.loads(migration_path.read_text(encoding="utf-8"))
    for item in record.get("undo", []):
        ws_id = item["workspaceId"]
        src_root = workspace_dir(item["sourceWorkspace"])
        dst_root = workspace_dir(ws_id)
        dst_db = dst_root / "workspace.sqlite3"
        src_db = src_root / "workspace.sqlite3"
        if not dst_db.exists():
            print(f"跳过（不存在）：{ws_id}")
            continue
        conn = sqlite3.connect(dst_db)
        try:
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        finally:
            conn.close()
        # Move files back.
        for sub in ("blobs", ".thumbs", "annotations"):
            src_sub = dst_root / sub
            if not src_sub.is_dir():
                continue
            dst_sub = src_root / sub
            dst_sub.mkdir(parents=True, exist_ok=True)
            for child in list(src_sub.iterdir()):
                shutil.move(str(child), str(dst_sub / child.name))
        # Re-insert rows into the source DB then drop the workspace.
        if src_db.exists():
            _copy_rows_back(dst_db, src_db, item)
        remove_workspace(ws_id, delete_files=False)
        shutil.rmtree(dst_root, ignore_errors=True)
        print(f"已回滚 {item['workspaceName']} ({ws_id})")
    return 0


def _copy_rows_back(dst_db: Path, src_db: Path, item: dict[str, Any]) -> None:
    dst = sqlite3.connect(dst_db)
    src = sqlite3.connect(src_db)
    try:
        id_list = item["collectionIds"]
        placeholders = ",".join("?" for _ in id_list)
        for table in ("collections", "assets", "i2i_pairs", "i2i_pool_items",
                      "annotations", "annotation_assets", "annotation_datasets"):
            shared = [d[1] for d in src.execute(f"PRAGMA table_info({table})")]
            dst_shared = [d[1] for d in dst.execute(f"PRAGMA table_info({table})")]
            cols = [c for c in shared if c in dst_shared]
            cursor = dst.execute(
                f"SELECT {','.join(cols)} FROM {table} WHERE collection_id IN ({placeholders})",
                id_list,
            )
            for row in cursor.fetchall():
                src.execute(
                    f"INSERT OR REPLACE INTO {table} ({','.join(cols)}) "
                    f"VALUES ({','.join('?' for _ in cols)})",
                    row,
                )
        job_ids = item.get("trainingJobIds") or []
        if job_ids:
            job_placeholders = ",".join("?" for _ in job_ids)
            shared = [d[1] for d in src.execute("PRAGMA table_info(training_jobs)")]
            dst_shared = [d[1] for d in dst.execute("PRAGMA table_info(training_jobs)")]
            cols = [c for c in shared if c in dst_shared]
            cursor = dst.execute(
                f"SELECT {','.join(cols)} FROM training_jobs WHERE id IN ({job_placeholders})",
                job_ids,
            )
            for row in cursor.fetchall():
                src.execute(
                    f"INSERT OR REPLACE INTO training_jobs ({','.join(cols)}) "
                    f"VALUES ({','.join('?' for _ in cols)})",
                    row,
                )
        src.commit()
    finally:
        dst.close()
        src.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true")
    group.add_argument("--execute", action="store_true")
    parser.add_argument("--rollback", type=Path, default=None)
    args = parser.parse_args()
    if args.rollback:
        return rollback(args.rollback)
    return run(dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())