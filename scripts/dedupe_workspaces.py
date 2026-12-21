"""Deduplicate the rebuilt workspaces.

Repeated import runs created several same-named collections, each holding its own
copy of the same images. This collapses them: assets are matched by sha256 (the
same source image imported twice), kept once under the recovered hierarchy, and
the duplicate collections are removed.

Usage::

    python scripts/dedupe_workspaces.py --dry-run
    python scripts/dedupe_workspaces.py --execute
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

ROOTS = {"decensor": "col-03a4ba75dd", "rick_morty": "col-3373d4cfa7"}


def _recovered_ids(conn: sqlite3.Connection, root_id: str) -> set[str]:
    """Ids of the original tree (root + everything nested under it)."""
    ids: set[str] = set()
    frontier = [root_id]
    while frontier:
        cur = frontier.pop()
        if cur in ids:
            continue
        ids.add(cur)
        frontier.extend(
            r[0] for r in conn.execute(
                "SELECT id FROM collections WHERE parent_id = ?", (cur,)
            )
        )
    return ids


def run(*, dry_run: bool) -> int:
    for ws_name, root_id in ROOTS.items():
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
            recovered = _recovered_ids(conn, root_id)
            # Canonical collection per name: prefer one inside the recovered tree.
            by_name: dict[str, list[tuple[str, bool]]] = {}
            for cid, name in conn.execute("SELECT id, name FROM collections"):
                by_name.setdefault(name, []).append((cid, cid in recovered))

            duplicates = 0
            removed_cols = 0
            for name, entries in by_name.items():
                if len(entries) < 2:
                    continue
                # Keep the recovered one (or the first), drop the rest.
                keep = next((c for c, is_rec in entries if is_rec), entries[0][0])
                for cid, _ in entries:
                    if cid == keep:
                        continue
                    conn.execute(
                        "UPDATE assets SET collection_id = ? WHERE collection_id = ?",
                        (keep, cid),
                    )
                    conn.execute(
                        "UPDATE i2i_pool_items SET collection_id = ? WHERE collection_id = ?",
                        (keep, cid),
                    )
                    conn.execute("DELETE FROM collections WHERE id = ?", (cid,))
                    removed_cols += 1

            # Collapse assets that are byte-identical within the same collection.
            merged_assets = 0
            rows = conn.execute(
                "SELECT id, collection_id, sha256 FROM assets WHERE trashed = 0"
            ).fetchall()
            seen: dict[tuple[str, str], str] = {}
            for aid, cid, sha in rows:
                if not sha:
                    continue
                key = (cid, sha)
                if key in seen:
                    # Point pairing/pool rows at the survivor, then drop the dup.
                    survivor = seen[key]
                    # Re-point pairing/pool rows first; the pool has a unique
                    # (collection_id, side, asset_id) index, so drop rows that
                    # would collide with an existing one before updating.
                    conn.execute(
                        """
                        DELETE FROM i2i_pool_items
                        WHERE asset_id = ? AND EXISTS (
                          SELECT 1 FROM i2i_pool_items k
                          WHERE k.asset_id = ? AND k.collection_id = i2i_pool_items.collection_id
                            AND k.side = i2i_pool_items.side
                        )
                        """,
                        (aid, survivor),
                    )
                    conn.execute(
                        "UPDATE i2i_pool_items SET asset_id = ? WHERE asset_id = ?",
                        (survivor, aid),
                    )
                    conn.execute(
                        "DELETE FROM i2i_pool_items WHERE rowid NOT IN ("
                        "SELECT MIN(rowid) FROM i2i_pool_items"
                        " GROUP BY collection_id, side, asset_id)"
                    )
                    conn.execute(
                        "UPDATE i2i_pairs SET start_asset_id = ? WHERE start_asset_id = ?",
                        (survivor, aid),
                    )
                    conn.execute(
                        "UPDATE i2i_pairs SET end_asset_id = ? WHERE end_asset_id = ?",
                        (survivor, aid),
                    )
                    conn.execute(
                        "UPDATE annotations SET asset_id = ? WHERE asset_id = ?",
                        (survivor, aid),
                    )
                    conn.execute("DELETE FROM assets WHERE id = ?", (aid,))
                    merged_assets += 1
                else:
                    seen[key] = aid

            if not dry_run:
                conn.commit()
            assets = conn.execute(
                "SELECT COUNT(*) FROM assets WHERE trashed = 0"
            ).fetchone()[0]
            cols = conn.execute("SELECT COUNT(*) FROM collections").fetchone()[0]
            print(
                f"== {ws_name}: removed {removed_cols} duplicate collections, "
                f"merged {merged_assets} duplicate assets -> {cols} collections / {assets} assets"
            )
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