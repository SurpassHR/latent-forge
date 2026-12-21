"""Rebuild the doujin_patch i2i pack from the user-supplied end images.

The two ``masked-2026-12-21*.zip`` files are the UNMASKED end (uncensored)
images despite the "-masked" filename suffix (confirmed by the user). We use
the latest re-generation (``/tmp/masked2``) as the end source.

Pairing:
  * 11 images (image*, paste_20261219-152434) have a masked counterpart in the
    dedup/HF-start numbered set -> real masked start + user end.
  * 4 images (paste_20261220-*) have no masked counterpart anywhere -> paired
    end-vs-itself as a placeholder so all 15 are recorded; flagged for a real
    masked start later.

Usage:
  .venv/bin/python scripts/rebuild_doujin_from_masked.py --dry-run
  .venv/bin/python scripts/rebuild_doujin_from_masked.py --execute
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from ldp import i2i  # noqa: E402

# The user-supplied zips are the UNMASKED end (uncensored) images despite the
# "-masked" filename suffix. end source = zip2 (latest re-generation).
END_DIR = Path("/tmp/masked2")
# masked (start) source: dedup/HF-start numbered jpgs, matched per pair below.
HF_START_DIR = Path("/tmp/hf_start/decensor_anything_moss_edit_dedup_start")
PACK = REPO / "data" / "raw" / "doujin_patch"
DB = REPO / "data" / "workspace" / "ws-decensor-fedf62" / "workspace.sqlite3"
DEDUP_COLL = "col-f33a9c93e4"

# end filename (in END_DIR) -> dedup/HF-start number for the masked start,
# or None when there is no masked counterpart (placeholder end-vs-itself).
END_TO_DEDUP = {
    "image-masked.png": 1,
    "image_1-masked.png": 2,
    "image_2-masked.png": 3,
    "image_3-masked.png": 4,
    "image_4-masked.png": 5,
    "image_5-masked.png": 6,
    "image_6-masked.png": 7,
    "image_7-masked.png": 8,
    "image_8-masked.png": 9,
    "image_9-masked.png": 27,
    "paste_20261219-152434-masked.png": 0,
    "paste_20261220-143149-masked.png": None,
    "paste_20261220-143256-masked.png": None,
    "paste_20261220-143356-masked.png": None,
    "paste_20261220-143629-masked.png": None,
}


def load_dedup_start() -> dict[int, Path]:
    con = sqlite3.connect(DB)
    cur = con.cursor()
    cur.execute(
        "SELECT a.title, a.orig_path FROM i2i_pool_items i "
        "JOIN assets a ON a.id = i.asset_id "
        "WHERE i.collection_id = ? AND i.side = 'start'",
        (DEDUP_COLL,),
    )
    out: dict[int, Path] = {}
    for title, op in cur.fetchall():
        out[int(Path(title).stem)] = Path(op)
    con.close()
    return out


def reset_pack(pack: Path) -> None:
    for sub in ("_i2i/inbox/start", "_i2i/inbox/end", "start", "end"):
        d = pack / sub
        if d.is_dir():
            for f in d.iterdir():
                if f.is_file():
                    f.unlink()
    for p in (pack / "_i2i" / "index.json", pack / "pairs.json"):
        if p.is_file():
            p.unlink()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    if not (args.dry_run or args.execute):
        ap.error("pass --dry-run or --execute")

    dedup_start = load_dedup_start()
    end_files = sorted(p for p in END_DIR.iterdir() if p.is_file())
    print(f"end files: {len(end_files)}  (source {END_DIR})")

    # Build pair plan: (start_src, end_src, start_name, end_name, placeholder?)
    plan: list[tuple[Path, Path, str, str, bool]] = []
    for ep in end_files:
        num = END_TO_DEDUP.get(ep.name, "??")
        stem = ep.name[: -len("-masked.png")]
        start_name = f"{stem}_start.png"
        end_name = f"{stem}.jpg"
        if num is None:
            # no masked counterpart: placeholder end-vs-itself
            plan.append((ep, ep, start_name, end_name, True))
        else:
            sp = dedup_start.get(num)
            if sp is None or not sp.is_file():
                print(f"  MISSING dedup start #{num} for {ep.name}")
                continue
            plan.append((sp, ep, start_name, end_name, False))

    real = sum(1 for p in plan if not p[4])
    ph = sum(1 for p in plan if p[4])
    print(f"planned pairs: {len(plan)}  (real masked: {real}, placeholder: {ph})")
    for sp, ep, sn, en, is_ph in plan:
        tag = "PLACEHOLDER" if is_ph else "real"
        print(f"  [{tag}] {sn} <- {ep.name}")

    if args.dry_run:
        return 0

    reset_pack(PACK)
    i2i.import_side(PACK, "end", [(en, ep.read_bytes()) for _s, ep, _sn, en, _p in plan])
    i2i.import_side(PACK, "start", [(sn, sp.read_bytes()) for sp, _e, sn, _en, _p in plan])

    index = i2i.load_index(PACK)
    paired = 0
    for sp, ep, sn, en, is_ph in plan:
        s_name = sn if sn in index["start"] else None
        e_name = en if en in index["end"] else None
        if s_name is None:
            for k in index["start"]:
                if Path(k).stem == Path(sn).stem:
                    s_name = k
                    break
        if e_name is None:
            for k in index["end"]:
                if Path(k).stem == Path(en).stem:
                    e_name = k
                    break
        if not s_name or not e_name:
            print(f"  PAIR FAIL {sn}/{en}")
            continue
        try:
            i2i.add_pair(PACK, s_name, e_name)
            paired += 1
        except Exception as exc:
            print(f"  PAIR ERR {sn}/{en}: {exc}")
    print(f"paired: {paired}")
    print(f"finalize: {i2i.finalize(PACK)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())