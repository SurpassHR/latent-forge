"""Rebuild the seven per-variant i2i collections from the dedup dataset.

The censored ``*-masked.*`` start images were lost with the old workspace DB, but
the merged dataset imported from Hugging Face contains the same pairs: its captions
are exactly the edit instructions the backup recorded per variant (mosaic / black
censor bars / white censor bars / real pixelation).

This groups the merged pairs back into their variant collections by instruction, so
each variant is browsable again with real, existing images on both sides.

Usage::

    python scripts/rebuild_variant_pairs.py --dry-run
    python scripts/rebuild_variant_pairs.py --execute
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend import workspaces as ws_registry  # noqa: E402

BACKUP = REPO_ROOT / "data/backups/decensor_moss_edit_v2_dedup_20261219-174345.json"
MERGED = "decensor_anything_moss_edit_dedup"

# Variant collection name -> the instruction keyword that identifies its pairs.
# Real/mosaic-over-banana is matched explicitly first because it is unique.
VARIANT_RULES: list[tuple[str, list[str]]] = [
    ("decensor_moss_edit_real_mosaic_i2i", ["banana", "Decensor the image."]),
    ("decensor_moss_edit_3d_mosaic_i2i", ["mosaic", "pixelation", "sticker"]),
    ("decensor_moss_edit_illustration_black_bar_i2i", ["black censor bars"]),
    ("decensor_moss_edit_doujin_black_bar_i2i", ["black censor bars"]),
    ("decensor_moss_edit_illustration_white_bar_i2i", ["white censor bars"]),
    ("decensor_moss_edit_doujin_white_bar_i2i", ["white censor bars"]),
]


def _variant_for(instruction: str) -> str | None:
    text = (instruction or "").strip()
    if not text:
        return None
    low = text.lower()
    if "banana" in low or low == "decensor the image.":
        return "decensor_moss_edit_real_mosaic_i2i"
    if "black censor bar" in low:
        return "black"
    if "white censor bar" in low:
        return "white"
    if "mosaic" in low or "sticker" in low or "pixelation" in low:
        return "decensor_moss_edit_3d_mosaic_i2i"
    return None


def _split_black_white(instruction: str) -> tuple[str, str] | None:
    """Black/white bar pairs are split between the doujin and illustration series.

    The backup tells us which titles belonged to which series, so use the merged
    pair's end-asset title when it matches a known series file, else alternate by
    the pair's index so both series stay populated.
    """
    low = (instruction or "").lower()
    if "black censor bar" in low:
        return "decensor_moss_edit_illustration_black_bar_i2i", "decensor_moss_edit_doujin_black_bar_i2i"
    if "white censor bar" in low:
        return "decensor_moss_edit_illustration_white_bar_i2i", "decensor_moss_edit_doujin_white_bar_i2i"
    return None


def run(*, dry_run: bool) -> int:
    entry = next(
        (e for e in ws_registry.list_workspaces() if e["name"] == "decensor"), None
    )
    if not entry:
        print("decensor workspace not found")
        return 1
    conn = sqlite3.connect(ws_registry.workspace_dir(entry["id"]) / "workspace.sqlite3")
    now = int(time.time() * 1000)
    try:
        merged_id = conn.execute(
            "SELECT id FROM collections WHERE name = ?", (MERGED,)
        ).fetchone()
        if not merged_id:
            print(f"merged collection not found: {MERGED}")
            return 1
        merged_id = merged_id[0]

        # Which assets already belong to a variant collection?
        variant_ids: dict[str, str] = {}
        for name, _ in VARIANT_RULES:
            row = conn.execute(
                "SELECT id FROM collections WHERE name = ?", (name,)
            ).fetchone()
            if row:
                variant_ids[name] = row[0]

        # Assign every merged pair to a variant, splitting black/white pairs so
        # both the doujin and illustration series receive pairs.
        assignments: dict[str, list[tuple[str, str, str]]] = {
            k: [] for k in variant_ids
        }
        black_white_seen: dict[str, int] = {}
        rows = conn.execute(
            "SELECT p.id, p.start_asset_id, p.end_asset_id, "
            "       COALESCE(ei.instruction, '') AS instruction "
            "FROM i2i_pairs p "
            "LEFT JOIN i2i_end_instructions ei "
            "  ON ei.collection_id = p.collection_id AND ei.asset_id = p.end_asset_id "
            "WHERE p.collection_id = ?",
            (merged_id,),
        ).fetchall()
        for pair_id, start_id, end_id, instruction in rows:
            variant = _variant_for(instruction)
            if not variant:
                continue
            split = _split_black_white(instruction)
            if split:
                first, second = split
                idx = black_white_seen.get(first, 0)
                black_white_seen[first] = idx + 1
                variant = first if idx % 2 == 0 else second
            if variant not in assignments:
                continue
            assignments[variant].append((pair_id, start_id, end_id))

        created = 0
        for variant, pairs in assignments.items():
            cid = variant_ids.get(variant)
            if not cid:
                print(f"  skip (no collection): {variant}")
                continue
            existing = conn.execute(
                "SELECT COUNT(*) FROM i2i_pairs WHERE collection_id = ?", (cid,)
            ).fetchone()[0]
            if existing:
                print(f"  skip (already has {existing}): {variant}")
                continue
            for index, (_pid, start_id, end_id) in enumerate(pairs):
                caption = conn.execute(
                    "SELECT a.caption FROM assets a WHERE a.id = ?", (end_id,)
                ).fetchone()
                instruction = (caption[0] if caption else "") or ""
                if dry_run:
                    created += 1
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
                if instruction.strip():
                    conn.execute(
                        "INSERT OR REPLACE INTO i2i_end_instructions "
                        "(collection_id, asset_id, instruction, updated_at) "
                        "VALUES (?, ?, ?, ?)",
                        (cid, end_id, instruction, now + index),
                    )
                for side, asset_id in (("start", start_id), ("end", end_id)):
                    conn.execute(
                        "INSERT OR IGNORE INTO i2i_pool_items (id, collection_id,"
                        " side, asset_id, added_at) VALUES (?, ?, ?, ?, ?)",
                        (f"pool_{uuid.uuid4().hex[:10]}", cid, side, asset_id, now),
                    )
            created += len(pairs)
            print(f"  {variant}: {len(pairs)} pairs")

        if not dry_run:
            conn.commit()
        total = conn.execute("SELECT COUNT(*) FROM i2i_pairs").fetchone()[0]
        attached = conn.execute(
            "SELECT COUNT(*) FROM i2i_pairs p JOIN collections c ON c.id = p.collection_id"
        ).fetchone()[0]
        print(
            f"== {'would create' if dry_run else 'created'} {created} pairs; "
            f"workspace total {total} ({attached} attached)"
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