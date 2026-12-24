"""Restore the seven per-variant i2i collections from the dedup backup.

``data/backups/decensor_moss_edit_v2_dedup_*.json`` records, for every source
collection, the exact pairing state that existed before the merge: which start
asset (the censored ``*-masked.*`` variant) was paired with which end asset (the
uncensored original), plus the edit instruction.

The asset blobs for the censored variants were lost with the old workspace DB, so
this restores the STRUCTURE (collections, pairs, pool rows, instructions) and
links each side to whichever asset currently exists in the workspace, matching by
title within the owning collection. Pairs whose files cannot be found are reported
instead of silently dropped.

Usage::

    python scripts/restore_i2i_variants.py --dry-run
    python scripts/restore_i2i_variants.py --execute
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend import workspaces as ws_registry  # noqa: E402

BACKUP = (
    REPO_ROOT
    / "data/backups/decensor_moss_edit_v2_dedup_20261219-174345.json"
)

# Backup collection names that differ from the names in the recovered tree.
NAME_ALIASES = {
    "decensor_moss_edit_doujin_black_i2i": "decensor_moss_edit_doujin_black_bar_i2i",
    "decensor_moss_edit_doujin_white_i2i": "decensor_moss_edit_doujin_white_bar_i2i",
}


def _resolve_collection(
    conn: sqlite3.Connection, name: str
) -> tuple[str | None, str | None]:
    """Find a collection by name or alias; return (id, resolvedName)."""
    candidates = [name]
    if name in NAME_ALIASES:
        candidates.append(NAME_ALIASES[name])
    for candidate in candidates:
        row = conn.execute(
            "SELECT id, name FROM collections WHERE name = ?", (candidate,)
        ).fetchone()
        if row:
            return row[0], row[1]
    return None, None


def _find_asset(
    conn: sqlite3.Connection, collection_id: str | None, title: str | None
) -> str | None:
    """Locate an asset by title inside a collection (blobs may have moved)."""
    if not title:
        return None
    if collection_id:
        row = conn.execute(
            "SELECT id FROM assets WHERE collection_id = ? AND title = ? LIMIT 1",
            (collection_id, title),
        ).fetchone()
        if row:
            return row[0]
    # Fall back to any asset with that title (the same file may have been
    # imported into a sibling collection by a later import pass).
    row = conn.execute(
        "SELECT id FROM assets WHERE title = ? LIMIT 1", (title,)
    ).fetchone()
    return row[0] if row else None


def run(*, dry_run: bool) -> int:
    backup = json.loads(BACKUP.read_text(encoding="utf-8"))
    entry = next(
        (e for e in ws_registry.list_workspaces() if e["name"] == "decensor"), None
    )
    if not entry:
        print("decensor workspace not found")
        return 1
    db_path = ws_registry.workspace_dir(entry["id"]) / "workspace.sqlite3"
    conn = sqlite3.connect(db_path)
    now = int(time.time() * 1000)
    totals = {"collections": 0, "pairs": 0, "unresolved": 0}
    try:
        for source in backup["sources"]:
            meta = source["collection"]
            state = source.get("pairingState", {})
            pairs = state.get("pairs", [])
            if not pairs:
                continue
            cid, resolved = _resolve_collection(conn, meta["name"])
            if not cid:
                print(f"  skip (no collection): {meta['name']}")
                totals["unresolved"] += len(pairs)
                continue

            existing = conn.execute(
                "SELECT COUNT(*) FROM i2i_pairs WHERE collection_id = ?", (cid,)
            ).fetchone()[0]
            if existing:
                print(f"  skip (already has {existing} pairs): {resolved}")
                continue

            created = 0
            for index, pair in enumerate(pairs):
                start = pair.get("startAsset") or {}
                end = pair.get("endAsset") or {}
                start_id = _find_asset(
                    conn, start.get("collectionId"), start.get("title")
                )
                end_id = _find_asset(conn, end.get("collectionId"), end.get("title"))
                if not start_id or not end_id:
                    totals["unresolved"] += 1
                    if not dry_run:
                        continue
                    print(
                        f"     unresolved pair {pair.get('pairNumber')}: "
                        f"start={start.get('title')}({start_id}) "
                        f"end={end.get('title')}({end_id})"
                    )
                    continue
                created += 1
                if dry_run:
                    continue
                conn.execute(
                    "INSERT INTO i2i_pairs (id, collection_id, pair_index,"
                    " start_asset_id, end_asset_id, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        f"pair_{uuid.uuid4().hex[:10]}",
                        cid,
                        index + 1,
                        start_id,
                        end_id,
                        now + index,
                    ),
                )
                instruction = str(pair.get("instruction") or "").strip()
                if instruction:
                    conn.execute(
                        "INSERT OR REPLACE INTO i2i_end_instructions "
                        "(collection_id, asset_id, instruction, updated_at) "
                        "VALUES (?, ?, ?, ?)",
                        (cid, end_id, instruction, now + index),
                    )
                # Pool rows keep both sides browsable in the pairing UI.
                for side, asset_id in (("start", start_id), ("end", end_id)):
                    conn.execute(
                        "INSERT OR IGNORE INTO i2i_pool_items (id, collection_id,"
                        " side, asset_id, added_at) VALUES (?, ?, ?, ?, ?)",
                        (
                            f"pool_{uuid.uuid4().hex[:10]}",
                            cid,
                            side,
                            asset_id,
                            now,
                        ),
                    )
            totals["pairs"] += created
            if not dry_run:
                # Mark the collection as an i2i dataset so the pairing UI lists it.
                conn.execute(
                    "UPDATE collections SET dataset_type = 'i2i', updated_at = ? "
                    "WHERE id = ?",
                    (now, cid),
                )
            print(f"  {resolved}: {created} pairs restored")
        if not dry_run:
            conn.commit()
        attached = conn.execute(
            "SELECT COUNT(*) FROM i2i_pairs p JOIN collections c ON c.id = p.collection_id"
        ).fetchone()[0]
        total = conn.execute("SELECT COUNT(*) FROM i2i_pairs").fetchone()[0]
        print(
            f"== done: +{totals['pairs']} pairs, {totals['unresolved']} unresolved; "
            f"workspace now has {total} pairs ({attached} attached)"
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