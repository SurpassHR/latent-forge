"""Merge the flat imported collections into the recovered collection tree.

The import created top-level collections (``decensor_moss_edit_v2`` etc.) that
duplicate names already present in the recovered hierarchy. This moves each
imported collection's assets into the matching recovered collection (preferring
the one nested under the workspace root) and removes the now-empty duplicate.

Usage::

    python scripts/merge_imported_collections.py --dry-run
    python scripts/merge_imported_collections.py --execute
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend import workspaces as ws_registry  # noqa: E402

WORKSPACES = {
    "decensor": "col-03a4ba75dd",
    "rick_morty": "col-3373d4cfa7",
}


def _counts(conn: sqlite3.Connection, collection_id: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM assets WHERE collection_id = ?", (collection_id,)
    ).fetchone()[0]


def run(*, dry_run: bool) -> int:
    for ws_name, root_id in WORKSPACES.items():
        entry = next(
            (e for e in ws_registry.list_workspaces() if e["name"] == ws_name), None
        )
        if not entry:
            print(f"== {ws_name}: workspace missing")
            continue
        db = ws_registry.workspace_dir(entry["id"]) / "workspace.sqlite3"
        if not db.exists():
            print(f"== {ws_name}: db missing")
            continue
        conn = sqlite3.connect(db)
        try:
            # Recovered collections = those with the original ids (nested or root).
            recovered = {
                r[0]: r[1]
                for r in conn.execute(
                    "SELECT id, name FROM collections WHERE parent_id = ? OR id = ?",
                    (root_id, root_id),
                )
            }
            by_name: dict[str, list[str]] = {}
            for cid, name in recovered.items():
                by_name.setdefault(name, []).append(cid)

            imported = conn.execute(
                "SELECT id, name FROM collections WHERE parent_id IS NULL AND id != ?",
                (root_id,),
            ).fetchall()

            merged = 0
            nested: list[str] = []
            for imp_id, imp_name in imported:
                n = _counts(conn, imp_id)
                if n == 0:
                    continue
                candidates = by_name.get(imp_name, [])
                # Prefer a nested (non-root) collection with the same name.
                target = next((c for c in candidates if c != root_id), None)
                if target is None and candidates:
                    target = candidates[0]
                if target is None:
                    # No recovered collection has this name (the raw folder is new
                    # relative to the old tree): keep the imported collection but
                    # nest it under the workspace root so the tree stays coherent.
                    conn.execute(
                        "UPDATE collections SET parent_id = ? WHERE id = ?",
                        (root_id, imp_id),
                    )
                    nested.append(imp_name)
                    print(f"   {imp_name}: {n} assets -> nested under root")
                    continue
                print(
                    f"   {imp_name}: {n} assets -> {target}"
                )
                if dry_run or target is None:
                    continue
                conn.execute(
                    "UPDATE assets SET collection_id = ? WHERE collection_id = ?",
                    (target, imp_id),
                )
                # Pairing/pool rows follow the assets.
                conn.execute(
                    "UPDATE i2i_pool_items SET collection_id = ? WHERE collection_id = ?",
                    (target, imp_id),
                )
                conn.execute(
                    "DELETE FROM collections WHERE id = ?", (imp_id,)
                )
                merged += 1
            if not dry_run:
                conn.commit()
                total = conn.execute(
                    "SELECT COUNT(*) FROM assets WHERE trashed = 0"
                ).fetchone()[0]
                orphan = conn.execute(
                    "SELECT COUNT(*) FROM assets a LEFT JOIN collections c "
                    "ON c.id = a.collection_id WHERE a.trashed = 0 AND c.id IS NULL"
                ).fetchone()[0]
                print(f"   merged {merged}; nested {len(nested)}; {total} assets, {orphan} orphaned")
        finally:
            conn.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true")
    group.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    return run(dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())