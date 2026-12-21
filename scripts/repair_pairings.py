"""Repair pairing rows after the collection-tree rebuild.

The dedupe step merged duplicate collections, but ``i2i_pairs`` rows still point
at the deleted collection ids, so most pairs became invisible. This re-points
every pair (and pool row) at the collection that actually owns its assets, and
drops pairs whose two assets no longer exist.

Usage::

    python scripts/repair_pairings.py --dry-run
    python scripts/repair_pairings.py --execute
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend import workspaces as ws_registry  # noqa: E402


def _asset_collection(conn: sqlite3.Connection, asset_id: str) -> str | None:
    row = conn.execute(
        "SELECT collection_id FROM assets WHERE id = ?", (asset_id,)
    ).fetchone()
    return row[0] if row else None


def run(*, dry_run: bool) -> int:
    for entry in ws_registry.list_workspaces():
        db = ws_registry.workspace_dir(entry["id"]) / "workspace.sqlite3"
        if not db.exists():
            continue
        conn = sqlite3.connect(db)
        try:
            live_assets = {
                r[0]: r[1]
                for r in conn.execute("SELECT id, collection_id FROM assets")
            }
            # 1. Drop pairs whose assets are gone.
            orphan = conn.execute(
                "SELECT COUNT(*) FROM i2i_pairs p WHERE "
                "NOT EXISTS (SELECT 1 FROM assets a WHERE a.id = p.start_asset_id) OR "
                "NOT EXISTS (SELECT 1 FROM assets a WHERE a.id = p.end_asset_id)"
            ).fetchone()[0]

            # 2. Re-point every pair at the end asset's collection: the end side is
            #    the dataset the pair belongs to. A unique index covers
            #    (collection_id, start_asset_id), so a pair that would collide with
            #    an existing one is removed instead of updated.
            moved = 0
            dropped_collisions = 0
            for pair_id, current_cid, start_id, end_id in conn.execute(
                "SELECT id, collection_id, start_asset_id, end_asset_id FROM i2i_pairs"
            ).fetchall():
                target = live_assets.get(end_id) or live_assets.get(start_id)
                if not target or target == current_cid:
                    continue
                clash = conn.execute(
                    "SELECT 1 FROM i2i_pairs WHERE collection_id = ? "
                    "AND start_asset_id = ? AND id != ?",
                    (target, start_id, pair_id),
                ).fetchone()
                if clash:
                    dropped_collisions += 1
                    if not dry_run:
                        conn.execute("DELETE FROM i2i_pairs WHERE id = ?", (pair_id,))
                    continue
                moved += 1
                if not dry_run:
                    conn.execute(
                        "UPDATE i2i_pairs SET collection_id = ? WHERE id = ?",
                        (target, pair_id),
                    )

            # 3. Same for pool rows.
            pool_moved = 0
            for pool_id, current_cid, asset_id in conn.execute(
                "SELECT id, collection_id, asset_id FROM i2i_pool_items"
            ).fetchall():
                target = live_assets.get(asset_id)
                if target and target != current_cid:
                    pool_moved += 1
                    if not dry_run:
                        conn.execute(
                            "UPDATE i2i_pool_items SET collection_id = ? WHERE id = ?",
                            (target, pool_id),
                        )

            if not dry_run:
                conn.commit()
                # Collapse duplicates created by re-pointing (same collection,
                # same start/end asset).
                conn.execute(
                    """
                    DELETE FROM i2i_pairs WHERE rowid NOT IN (
                      SELECT MIN(rowid) FROM i2i_pairs
                      GROUP BY collection_id, start_asset_id, end_asset_id
                    )
                    """
                )
                conn.execute(
                    """
                    DELETE FROM i2i_pool_items WHERE rowid NOT IN (
                      SELECT MIN(rowid) FROM i2i_pool_items
                      GROUP BY collection_id, side, asset_id
                    )
                    """
                )
                conn.commit()

            pairs = conn.execute("SELECT COUNT(*) FROM i2i_pairs").fetchone()[0]
            visible = conn.execute(
                "SELECT COUNT(*) FROM i2i_pairs p JOIN collections c ON c.id = p.collection_id"
            ).fetchone()[0]
            print(
                f"== {entry['name']}: dropped {orphan} asset-less pairs, "
                f"re-pointed {moved} pairs ({dropped_collisions} collisions removed) / "
                f"{pool_moved} pool rows -> "
                f"{pairs} pairs ({visible} attached to a live collection)"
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