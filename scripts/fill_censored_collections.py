"""Fill the empty *_censored collections from the corresponding *_i2i pools.

Each ``decensor_moss_edit_*_i2i`` collection has a pool of start/end assets that
all live in the ``dedup`` collection (orphan pool rows). The user wants the
**start (masked)** side of each i2i collection copied into the matching
``*_censored`` collection (a ``normal`` collection that needs its own assets).

Mapping (i2i collection -> censored collection):
  decensor_moss_edit_doujin_black_bar_i2i   -> doujin_black_bar_censored
  decensor_moss_edit_doujin_white_bar_i2i   -> doujin_white_bar_censored
  decensor_moss_edit_illustration_black_i2i-> illustration_black_bar_censored
  decensor_moss_edit_illustration_white_i2i-> illustration_white_bar_censored
  decensor_moss_edit_3d_mosaic_i2i          -> 3d_mosaic_censored
  decensor_moss_edit_real_mosaic_i2i        -> real_mosaic_censored

For each start asset in the i2i pool we create a NEW asset row in the censored
collection, copying the blob file (so the censored collection is self-contained).

Usage:
  .venv/bin/python scripts/fill_censored_collections.py --dry-run
  .venv/bin/python scripts/fill_censored_collections.py --execute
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
# i2i collection name -> censored collection name
I2I_TO_CENSORED = {
    "decensor_moss_edit_doujin_black_bar_i2i": "doujin_black_bar_censored",
    "decensor_moss_edit_doujin_white_bar_i2i": "doujin_white_bar_censored",
    "decensor_moss_edit_illustration_black_i2i": "illustration_black_bar_censored",
    "decensor_moss_edit_illustration_white_i2i": "illustration_white_bar_censored",
    "decensor_moss_edit_3d_mosaic_i2i": "3d_mosaic_censored",
    "decensor_moss_edit_real_mosaic_i2i": "real_mosaic_censored",
}


def resolve_ws_db() -> Path:
    for e in ws_registry.list_workspaces():
        if e["name"] == WS_NAME:
            return REPO / "data" / "workspace" / e["id"] / "workspace.sqlite3"
    raise SystemExit(f"workspace {WS_NAME} not found")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    if not (args.dry_run or args.execute):
        ap.error("pass --dry-run or --execute")

    ws_id = next(e["id"] for e in ws_registry.list_workspaces() if e["name"] == WS_NAME)
    token = ws_registry.set_active_workspace(ws_id)
    try:
        with get_conn() as conn:
            # build name -> id maps
            colls = {r["name"]: r["id"] for r in conn.execute(
                "SELECT id, name FROM collections WHERE trashed=0").fetchall()}
            ws_root = REPO / "data" / "workspace" / ws_id

            total_copied = 0
            for i2i_name, cens_name in I2I_TO_CENSORED.items():
                i2i_id = colls.get(i2i_name)
                cens_id = colls.get(cens_name)
                if not i2i_id or not cens_id:
                    print(f"  SKIP {i2i_name} -> {cens_name} (missing collection)")
                    continue
                # start assets in the i2i pool
                rows = conn.execute(
                    "SELECT a.id, a.title, a.orig_path, a.current_path, a.dimensions, "
                    "a.resolution, a.aspect_ratio, a.numeric_ratio, a.sha256 "
                    "FROM i2i_pool_items p JOIN assets a ON a.id=p.asset_id "
                    "WHERE p.collection_id=? AND p.side='start' ORDER BY a.title",
                    (i2i_id,),
                ).fetchall()
                existing = {r["title"] for r in conn.execute(
                    "SELECT title FROM assets WHERE collection_id=? AND trashed=0",
                    (cens_id,)).fetchall()}
                to_copy = [r for r in rows if r["title"] not in existing]
                print(f"  {i2i_name} -> {cens_name}: pool_start={len(rows)} "
                      f"existing={len(existing)} to_copy={len(to_copy)}")
                if args.dry_run:
                    total_copied += len(to_copy)
                    continue
                now_ms = int(time.time() * 1000)
                for i, r in enumerate(to_copy):
                    new_id = f"ast_{uuid.uuid4().hex[:12]}"
                    # copy blob into the new asset's blob dir
                    src = Path(r["orig_path"])
                    dst_dir = ws_root / "blobs" / new_id
                    dst_dir.mkdir(parents=True, exist_ok=True)
                    dst = dst_dir / src.name
                    shutil.copy2(src, dst)
                    conn.execute(
                        """
                        INSERT INTO assets (
                            id, title, kind, origin, aspect_ratio, numeric_ratio,
                            dimensions, resolution, orig_path, current_path,
                            hr_path, thumb_path, sha256, favorite, collection_id,
                            date_group, created_at, trashed, trashed_at, upscaled,
                            upscale_scale, crop_box_json, crop_skipped, caption,
                            caption_status, caption_model
                        ) VALUES (
                            :id, :title, :kind, :origin, :aspect_ratio, :numeric_ratio,
                            :dimensions, :resolution, :orig_path, :current_path,
                            :hr_path, :thumb_path, :sha256, 0, :collection_id,
                            '今天', :created_at, 0, NULL, 0,
                            NULL, NULL, 0, '', 'none', NULL
                        )
                        """,
                        {
                            "id": new_id, "title": r["title"], "kind": "image",
                            "origin": "import", "aspect_ratio": r["aspect_ratio"],
                            "numeric_ratio": r["numeric_ratio"],
                            "dimensions": r["dimensions"], "resolution": r["resolution"],
                            "orig_path": str(dst), "current_path": str(dst),
                            "hr_path": None, "thumb_path": None,
                            "sha256": r["sha256"], "collection_id": cens_id,
                            "created_at": now_ms + i,
                        },
                    )
                total_copied += len(to_copy)
            conn.commit()

            # report final counts
            print("\nfinal censored counts:")
            for cens_name in I2I_TO_CENSORED.values():
                cens_id = colls.get(cens_name)
                if not cens_id:
                    continue
                n = conn.execute(
                    "SELECT COUNT(*) FROM assets WHERE collection_id=? AND trashed=0",
                    (cens_id,)).fetchone()[0]
                print(f"  {cens_name}: {n} assets")
            print(f"\ntotal copied: {total_copied}")
    finally:
        ws_registry.set_active_workspace(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())