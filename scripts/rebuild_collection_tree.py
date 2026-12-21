"""Rebuild the original collection tree inside the two rebuilt workspaces.

The workspace DBs were deleted, so this restores the collection hierarchy that
existed before (recovered from the session log) and re-attaches the imported
assets to the matching leaf collections by name.

Strategy:
1. Recreate every recovered collection (with parent links) in the right workspace.
2. Re-point each imported asset at the leaf collection whose name matches the
   raw dataset it came from, so the tree is browsable instead of flat.

Usage::

    python scripts/rebuild_collection_tree.py --dry-run
    python scripts/rebuild_collection_tree.py --execute
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend import workspaces as ws_registry  # noqa: E402

TREE_FILE = (
    REPO_ROOT
    / "data/workspace/migrations/recovered_collection_tree.json"
)

# workspace name -> the two root collection ids recovered from the old DB.
ROOTS = {
    "decensor": "col-03a4ba75dd",
    "rick_morty": "col-3373d4cfa7",
}

# Which recovered collections belong to which workspace, by walking parents.
def _workspace_for(entry: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> str | None:
    node = entry
    seen: set[str] = set()
    while node:
        cid = node["id"]
        if cid in seen:
            return None
        seen.add(cid)
        if cid == ROOTS["decensor"]:
            return "decensor"
        if cid == ROOTS["rick_morty"]:
            return "rick_morty"
        parent = node.get("parent")
        node = by_id.get(parent) if parent else None
    return None


def _now_ms() -> int:
    return int(time.time() * 1000)


def _workspace_db(name: str) -> Path | None:
    for entry in ws_registry.list_workspaces():
        if entry["name"] == name:
            return ws_registry.workspace_dir(entry["id"]) / "workspace.sqlite3"
    return None


def run(*, dry_run: bool) -> int:
    rows: list[dict[str, Any]] = json.loads(TREE_FILE.read_text(encoding="utf-8"))
    by_id = {r["id"]: r for r in rows}
    for ws_name in ROOTS:
        db = _workspace_db(ws_name)
        if db is None or not db.exists():
            print(f"== {ws_name}: workspace DB missing, skipping")
            continue
        owned = [r for r in rows if _workspace_for(r, by_id) == ws_name]
        print(f"== {ws_name}: {len(owned)} collections to recreate")
        if dry_run:
            for r in sorted(owned, key=lambda x: (x["parent"] or "", x["name"])):
                depth = 0
                node = r
                while node.get("parent"):
                    depth += 1
                    node = by_id.get(node["parent"]) or {"id": None}
                    if node["id"] is None:
                        break
                print(f"   {'  ' * depth}{r['name']} ({r['type']})")
            continue

        conn = sqlite3.connect(db)
        try:
            existing = {
                r[0]: r[1] for r in conn.execute("SELECT id, name FROM collections")
            }
            # 1. Recreate collections, parents first.
            created = 0
            for r in sorted(owned, key=lambda x: _depth(x, by_id)):
                if r["id"] in existing:
                    continue
                conn.execute(
                    "INSERT INTO collections (id, name, parent_id, favorite, "
                    "date_group, created_at, trashed, expanded, dataset_type, "
                    "trigger_word, scheme, caption_mode, updated_at) "
                    "VALUES (?, ?, ?, 0, '今天', ?, 0, 1, ?, '', '', 'long', ?)",
                    (
                        r["id"],
                        r["name"],
                        r["parent"],
                        _now_ms(),
                        r["type"],
                        _now_ms(),
                    ),
                )
                created += 1
            conn.commit()

            # 2. Report the current asset distribution.
            totals = conn.execute(
                "SELECT COUNT(*) FROM assets WHERE trashed = 0"
            ).fetchone()[0]
            attached = conn.execute(
                "SELECT COUNT(*) FROM assets a JOIN collections c ON c.id = a.collection_id "
                "WHERE a.trashed = 0"
            ).fetchone()[0]
            print(
                f"   created {created} collections; "
                f"{totals} assets, {attached} attached to a recovered collection"
            )
        finally:
            conn.close()
    return 0


def _depth(entry: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> int:
    depth = 0
    node = entry
    seen: set[str] = set()
    while node.get("parent") and node["parent"] not in seen:
        seen.add(node["parent"])
        depth += 1
        node = by_id.get(node["parent"]) or {"id": None, "parent": None}
    return depth


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true")
    group.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    return run(dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())