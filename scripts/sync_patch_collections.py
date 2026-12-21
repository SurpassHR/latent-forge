"""Re-import the completed patch packs into the decensor workspace.

The patch-pack raw folders under ``data/raw/<name>_patch`` were completed by
``complete_patch_packs.py`` (finalized ``start/`` + ``end/`` + ``pairs.json``).
The workspace still holds the older, half-finished import. This script drops the
old top-level ``*_patch`` collections and re-imports the completed folders so the
workspace matches the rebuilt raw data.

Usage:
  .venv/bin/python scripts/sync_patch_collections.py --dry-run
  .venv/bin/python scripts/sync_patch_collections.py --execute
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from backend import workspaces as ws_registry  # noqa: E402
from backend.services import import_service  # noqa: E402

WS_NAME = "decensor"
PACKS = ["3d_patch", "doujin_patch", "illustration_patch", "real_patch"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    if not (args.dry_run or args.execute):
        ap.error("pass --dry-run or --execute")

    entry = None
    for e in ws_registry.list_workspaces():
        if e["name"] == WS_NAME:
            entry = e
            break
    if entry is None:
        print(f"workspace {WS_NAME} not found")
        return 1
    ws_id = entry["id"]
    # Use set_active_workspace then operate on the active conn.
    token = ws_registry.set_active_workspace(ws_id)
    try:
        from backend.db import get_conn
        with get_conn() as conn:
            old = conn.execute(
                "SELECT id, name FROM collections WHERE name IN ({}) AND parent_id IS NULL".format(
                    ",".join("?" for _ in PACKS)
                ),
                PACKS,
            ).fetchall()
            print(f"workspace {ws_id}: old patch collections = {[(r[0], r[1]) for r in old]}")
            for cid, name in old:
                n_assets = conn.execute(
                    "SELECT COUNT(*) FROM assets WHERE collection_id=?", (cid,)
                ).fetchone()[0]
                print(f"  dropping {name} ({n_assets} assets)")
                if args.execute:
                    conn.execute("DELETE FROM collections WHERE id=?", (cid,))
            conn.commit()

        if args.execute:
            scan = import_service.scan_sources()
            available = {
                (it.get("kind"), it.get("name")): it for it in scan.get("folders", [])
            }
            sources = []
            for name in PACKS:
                if ("raw", name) in available:
                    sources.append({"kind": "raw", "name": name, "targetName": name})
                else:
                    print(f"  MISSING raw/{name}")
            if sources:
                result = import_service.execute_import(sources=sources)
                print(
                    f"  imported {result.get('assetsImported', 0)} assets into "
                    f"{result.get('collectionsCreated', 0)} collections "
                    f"(skipped {result.get('skippedFiles', 0)})"
                )
            # report final state
            with get_conn() as conn:
                rows = conn.execute(
                    """
                    SELECT c.name,
                           (SELECT COUNT(*) FROM assets a WHERE a.collection_id=c.id AND a.trashed=0) AS assets,
                           (SELECT COUNT(*) FROM i2i_pool_items p WHERE p.collection_id=c.id) AS pool,
                           (SELECT COUNT(*) FROM i2i_pairs pr WHERE pr.collection_id=c.id) AS pairs
                    FROM collections c WHERE c.name IN ({}) ORDER BY c.name
                    """.format(",".join("?" for _ in PACKS)),
                    PACKS,
                ).fetchall()
                print("\nfinal patch collections:")
                for name, assets, pool, pairs in rows:
                    print(f"  {name}: assets={assets} pool={pool} pairs={pairs}")
        else:
            print("\n[dry-run] no changes written")
    finally:
        ws_registry.set_active_workspace(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())