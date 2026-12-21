"""Rebuild the decensor censored / i2i collections with correct style attribution.

Earlier passes guessed style by dedup number range and mixed doujin into
illustration. Perceptual-hash matching against each style's ``*_uncensored``
images gives the true attribution:

  illustration: white bar 0011-0018, black bar 0030-0037
  doujin:       white bar 0001-0010, black bar 0019-0028
  3d:           mosaic    0040-0056
  real:         0038-0039

For each (style, mask) group we fill:
  * ``<style>_<mask>_censored`` (normal)  -> the START (masked) side assets
  * ``decensor_moss_edit_<style>_<mask>_i2i`` (i2i) -> pool start+end + pairs

The censored collections own their own asset rows (copied blobs); the i2i
collections reference the dedup assets (same pattern as before).

Usage:
  .venv/bin/python scripts/rebuild_style_collections.py --dry-run
  .venv/bin/python scripts/rebuild_style_collections.py --execute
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
DEDUP_COLL = "col-f33a9c93e4"

# (censored_collection_name, i2i_collection_name, [dedup numeric titles])
GROUPS = [
    ("illustration_white_bar_censored", "decensor_moss_edit_illustration_white_i2i",
     [f"{i:04d}.jpg" for i in range(11, 19)]),
    ("illustration_black_bar_censored", "decensor_moss_edit_illustration_black_i2i",
     [f"{i:04d}.jpg" for i in range(30, 38)]),
    ("doujin_white_bar_censored", "decensor_moss_edit_doujin_white_bar_i2i",
     [f"{i:04d}.jpg" for i in range(1, 11)]),
    ("doujin_black_bar_censored", "decensor_moss_edit_doujin_black_bar_i2i",
     [f"{i:04d}.jpg" for i in range(19, 29)]),
    ("3d_mosaic_censored", "decensor_moss_edit_3d_mosaic_i2i",
     [f"{i:04d}.jpg" for i in range(40, 57)]),
    ("real_mosaic_censored", "decensor_moss_edit_real_mosaic_i2i",
     ["0038.jpg", "0039.jpg"]),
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
            colls = {r["name"]: r["id"] for r in conn.execute(
                "SELECT id, name FROM collections WHERE trashed=0").fetchall()}
            # dedup asset lookup by title+side
            dedup: dict[str, dict[str, str]] = {}
            for side, title, op in conn.execute(
                "SELECT i.side, a.title, a.orig_path FROM i2i_pool_items i "
                "JOIN assets a ON a.id=i.asset_id WHERE i.collection_id=?",
                (DEDUP_COLL,)).fetchall():
                dedup.setdefault(title, {})[side] = op

            now = int(time.time() * 1000)
            for cens_name, i2i_name, titles in GROUPS:
                cens_id = colls.get(cens_name)
                i2i_id = colls.get(i2i_name)
                if not cens_id or not i2i_id:
                    print(f"  SKIP {cens_name}/{i2i_name} (missing)")
                    continue

                # 1. wipe existing censored assets + i2i pool/pairs
                if not args.dry_run:
                    for aid, in conn.execute(
                        "SELECT id FROM assets WHERE collection_id=?", (cens_id,)).fetchall():
                        blob = ws_root / "blobs" / aid
                        if blob.is_dir():
                            shutil.rmtree(blob, ignore_errors=True)
                    conn.execute("DELETE FROM assets WHERE collection_id=?", (cens_id,))
                    conn.execute("DELETE FROM i2i_pool_items WHERE collection_id=?", (i2i_id,))
                    conn.execute("DELETE FROM i2i_pairs WHERE collection_id=?", (i2i_id,))

                copied = 0
                pool_n = 0
                pair_n = 0
                for k, title in enumerate(titles):
                    dd = dedup.get(title)
                    if not dd or "start" not in dd or "end" not in dd:
                        print(f"    MISS {title}")
                        continue
                    # censored: copy START (masked) into censored collection
                    if not args.dry_run:
                        new_id = f"ast_{uuid.uuid4().hex[:12]}"
                        d = ws_root / "blobs" / new_id
                        d.mkdir(parents=True, exist_ok=True)
                        dst = d / Path(dd["start"]).name
                        shutil.copy2(dd["start"], dst)
                        conn.execute(
                            """INSERT INTO assets (id,title,kind,origin,aspect_ratio,
                               numeric_ratio,dimensions,resolution,orig_path,current_path,
                               hr_path,thumb_path,sha256,favorite,collection_id,date_group,
                               created_at,trashed,trashed_at,upscaled,upscale_scale,
                               crop_box_json,crop_skipped,caption,caption_status,caption_model)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,'今天',?,0,NULL,0,
                                       NULL,NULL,0,'','none',NULL)""",
                            (new_id, title, "image", "import", "", 0.0, "", "",
                             str(dst), str(dst), None, None, None, cens_id, now + k * 2))
                        copied += 1
                    # i2i: reference dedup start+end assets (find their asset ids)
                    if not args.dry_run:
                        s_row = conn.execute(
                            "SELECT asset_id FROM i2i_pool_items WHERE collection_id=? "
                            "AND side='start' AND asset_id IN "
                            "(SELECT id FROM assets WHERE orig_path=?)",
                            (DEDUP_COLL, dd["start"])).fetchone()
                        e_row = conn.execute(
                            "SELECT asset_id FROM i2i_pool_items WHERE collection_id=? "
                            "AND side='end' AND asset_id IN "
                            "(SELECT id FROM assets WHERE orig_path=?)",
                            (DEDUP_COLL, dd["end"])).fetchone()
                        if s_row and e_row:
                            conn.execute(
                                "INSERT OR IGNORE INTO i2i_pool_items "
                                "(id,collection_id,side,asset_id,added_at) VALUES (?,?,?,?,?)",
                                (f"pool_{uuid.uuid4().hex[:10]}", i2i_id, "start",
                                 s_row[0], now + k * 2))
                            conn.execute(
                                "INSERT OR IGNORE INTO i2i_pool_items "
                                "(id,collection_id,side,asset_id,added_at) VALUES (?,?,?,?,?)",
                                (f"pool_{uuid.uuid4().hex[:10]}", i2i_id, "end",
                                 e_row[0], now + k * 2 + 1))
                            conn.execute(
                                "INSERT OR IGNORE INTO i2i_pairs "
                                "(id,collection_id,pair_index,start_asset_id,end_asset_id,"
                                "instruction,created_at) VALUES (?,?,?,?,?,?,?)",
                                (f"pair_{uuid.uuid4().hex[:10]}", i2i_id, pair_n + 1,
                                 s_row[0], e_row[0], "", now + pair_n + 1))
                            pool_n += 2
                            pair_n += 1
                print(f"  {cens_name}: +{copied} censored | {i2i_name}: +{pool_n} pool +{pair_n} pairs")

            if not args.dry_run:
                conn.commit()
                print("\nfinal:")
                for cens_name, i2i_name, _ in GROUPS:
                    cens_id = colls.get(cens_name)
                    i2i_id = colls.get(i2i_name)
                    na = conn.execute("SELECT COUNT(*) FROM assets WHERE collection_id=? "
                                      "AND trashed=0", (cens_id,)).fetchone()[0]
                    np_ = conn.execute("SELECT COUNT(*) FROM i2i_pool_items WHERE "
                                       "collection_id=?", (i2i_id,)).fetchone()[0]
                    npr = conn.execute("SELECT COUNT(*) FROM i2i_pairs WHERE "
                                       "collection_id=?", (i2i_id,)).fetchone()[0]
                    print(f"  {cens_name}: {na} assets | {i2i_name}: pool={np_} pairs={npr}")
    finally:
        ws_registry.set_active_workspace(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())