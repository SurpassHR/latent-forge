"""Make the 6 bar/mosaic i2i collections self-contained, then archive dedup.

The six ``decensor_moss_edit_*_i2i`` collections own 0 assets; their pools and
pairs reference assets that live in ``decensor_anything_moss_edit_dedup``.
Archiving (trashing) dedup would orphan those references. So for each of the six
we copy every referenced dedup asset into the collection itself, repoint its
pool items and pairs to the new asset ids, and only then is dedup safe to trash.

Usage:
  .venv/bin/python scripts/rehome_then_archive_dedup.py --dry-run
  .venv/bin/python scripts/rehome_then_archive_dedup.py --execute
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from backend import workspaces as ws_registry  # noqa: E402
from backend.db import get_conn  # noqa: E402

WS_NAME = "decensor"
DEDUP = "col-f33a9c93e4"
BARS = [
    "col-1b4ded329f",  # illustration_black
    "col-378a1eda59",  # doujin_white_bar
    "col-3ea6605458",  # doujin_black_bar
    "col-4f332339b1",  # illustration_white
    "col-7a303da08f",  # 3d_mosaic
    "col-ed76aa8c5a",  # real_mosaic
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    if not (args.dry_run or args.execute):
        ap.error("pass --dry-run or --execute")

    ws_id = next(e["id"] for e in ws_registry.list_workspaces() if e["name"] == WS_NAME)
    token = ws_registry.set_active_workspace(ws_id)
    ws_root = REPO / "data" / "workspace" / ws_id
    try:
        with get_conn() as conn:
            now = int(time.time() * 1000)
            total_copied = 0
            for cid in BARS:
                nm = conn.execute("SELECT name FROM collections WHERE id=?", (cid,)).fetchone()
                if not nm:
                    print(f"  SKIP {cid} (missing)")
                    continue
                name = nm[0]
                # dedup assets referenced by this collection's pool
                rows = conn.execute(
                    """SELECT DISTINCT a.id, a.title, a.orig_path, a.dimensions,
                              a.resolution, a.aspect_ratio, a.numeric_ratio, a.sha256
                       FROM i2i_pool_items p JOIN assets a ON a.id=p.asset_id
                       WHERE p.collection_id=? AND a.collection_id=?""",
                    (cid, DEDUP),
                ).fetchall()
                print(f"  {name}: {len(rows)} dedup assets to rehome")
                if args.dry_run:
                    total_copied += len(rows)
                    continue
                id_map: dict[str, str] = {}
                for i, r in enumerate(rows):
                    new_id = f"ast_{uuid.uuid4().hex[:12]}"
                    d = ws_root / "blobs" / new_id
                    d.mkdir(parents=True, exist_ok=True)
                    src = Path(r["orig_path"])
                    dst = d / src.name
                    shutil.copy2(src, dst)
                    conn.execute(
                        """INSERT INTO assets (id,title,kind,origin,aspect_ratio,
                           numeric_ratio,dimensions,resolution,orig_path,current_path,
                           hr_path,thumb_path,sha256,favorite,collection_id,date_group,
                           created_at,trashed,trashed_at,upscaled,upscale_scale,
                           crop_box_json,crop_skipped,caption,caption_status,caption_model)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,'今天',?,0,NULL,0,
                                   NULL,NULL,0,'','none',NULL)""",
                        (new_id, r["title"], "image", "import", r["aspect_ratio"],
                         r["numeric_ratio"], r["dimensions"], r["resolution"],
                         str(dst), str(dst), None, None, r["sha256"], cid, now + i))
                    id_map[r["id"]] = new_id
                # repoint pool items
                for old, new in id_map.items():
                    conn.execute(
                        "UPDATE i2i_pool_items SET asset_id=? WHERE collection_id=? AND asset_id=?",
                        (new, cid, old))
                # repoint pairs
                for old, new in id_map.items():
                    conn.execute(
                        "UPDATE i2i_pairs SET start_asset_id=? WHERE collection_id=? AND start_asset_id=?",
                        (new, cid, old))
                    conn.execute(
                        "UPDATE i2i_pairs SET end_asset_id=? WHERE collection_id=? AND end_asset_id=?",
                        (new, cid, old))
                total_copied += len(id_map)
                print(f"    rehomed {len(id_map)} assets -> {name} self-contained")

            if not args.dry_run:
                conn.commit()
                # verify no bar still references dedup
                print("\npost-rehome check (bar pool refs to dedup):")
                for cid in BARS:
                    n = conn.execute(
                        """SELECT COUNT(*) FROM i2i_pool_items p JOIN assets a ON a.id=p.asset_id
                           WHERE p.collection_id=? AND a.collection_id=?""", (cid, DEDUP)).fetchone()[0]
                    nm = conn.execute("SELECT name FROM collections WHERE id=?", (cid,)).fetchone()[0]
                    print(f"  {nm}: {n} dedup refs remaining")

                # archive dedup: trash collection + its assets
                conn.execute("UPDATE collections SET trashed=1 WHERE id=?", (DEDUP,))
                conn.execute(
                    "UPDATE assets SET trashed=1, trashed_at=? WHERE collection_id=? AND trashed=0",
                    (now, DEDUP))
                conn.commit()
                t = conn.execute("SELECT trashed FROM collections WHERE id=?", (DEDUP,)).fetchone()[0]
                print(f"\ndedup archived (trashed={t}), copied {total_copied} assets total")
    finally:
        ws_registry.set_active_workspace(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())