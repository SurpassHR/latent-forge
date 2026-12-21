"""Complete the half-finished patch-pack i2i datasets.

Each ``data/raw/<name>_patch`` pack had only ``_i2i/inbox/end/`` filled (the
uncensored/after image) and an empty ``pairs.json``; the masked start side was
missing from ``data/raw``, and the original end PNGs were later lost (not in
git, not in backups). The matching masked/uncensored pairs live in the decensor
workspace's ``decensor_anything_moss_edit_dedup`` collection (94 start/end
pairs, same-resolution JPEG). We rebuild each patch pack from those pairs:

1. Match the pack's original end images to dedup *end* assets by pHash, which
   assigns each pack its style group (3d / doujin / illustration / real).
2. For every matched dedup pair, import the masked *start* and uncensored *end*
   into the pack inboxes, ``add_pair``, then ``finalize`` into ``start/``+``end/``.

The dedup images are JPEG (the original patch PNGs are gone), so the completed
packs are semantically equivalent but re-encoded. Re-runnable: existing pairs
are kept; the original end filenames are preserved under ``_i2i/_orig_end/``.

Usage:
  .venv/bin/python scripts/complete_patch_packs.py            # run
  .venv/bin/python scripts/complete_patch_packs.py --dry-run  # preview only
  .venv/bin/python scripts/complete_patch_packs.py --reset    # wipe inboxes first
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from PIL import Image
from numpy.fft import fft2

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from ldp import i2i  # noqa: E402
from ldp.media import probe_image  # noqa: E402

WS_ROOT = REPO / "data" / "workspace" / "ws-decensor-fedf62"
DB = WS_ROOT / "workspace.sqlite3"
DEDUP_COLL = "col-f33a9c93e4"
PACKS = ["3d_patch", "doujin_patch", "illustration_patch", "real_patch"]
# dedup numeric-title ranges per style group (used to rebuild lost patch packs)
STYLE_RANGES = {
    "3d_patch": (40, 56),
    "doujin_patch": (1, 27),
    "illustration_patch": (17, 37),
    "real_patch": (38, 39),
}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def phash(path: Path, size: int = 16) -> int:
    im = Image.open(path).convert("L").resize((32, 32))
    a = np.asarray(im, dtype=np.float32)
    c = fft2(a)[:size, :size].real
    med = np.median(c[1:, 1:])
    bits = (c > med).flatten()
    h = 0
    for b in bits:
        h = (h << 1) | int(b)
    return h


def ham(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def load_dedup() -> dict[int, dict]:
    """{numeric_title: {"start": Path, "end": Path, "end_ph": int}}."""
    con = sqlite3.connect(DB)
    cur = con.cursor()
    cur.execute(
        "SELECT i.side, a.title, a.orig_path "
        "FROM i2i_pool_items i JOIN assets a ON a.id = i.asset_id "
        "WHERE i.collection_id = ?",
        (DEDUP_COLL,),
    )
    rows = cur.fetchall()
    con.close()
    by: dict[int, dict] = defaultdict(dict)
    for side, title, op in rows:
        num = int(Path(title).stem)
        by[num][side] = Path(op)
    for num, dd in by.items():
        p = dd.get("end")
        if p is not None and p.is_file():
            try:
                dd["end_ph"] = phash(p)
            except Exception:
                dd["end_ph"] = None
    return by


def snapshot_orig_end(pack: Path) -> Path:
    """Preserve whatever end images exist before we rebuild."""
    orig = pack / "_i2i" / "_orig_end"
    cur_end = pack / "_i2i" / "inbox" / "end"
    if orig.is_dir() and any(orig.iterdir()):
        return orig
    if cur_end.is_dir() and any(cur_end.iterdir()):
        shutil.copytree(cur_end, orig, dirs_exist_ok=True)
    orig.mkdir(parents=True, exist_ok=True)
    return orig


def reset_pack(pack: Path) -> None:
    for sub in ("_i2i/inbox/start", "_i2i/inbox/end", "start", "end"):
        d = pack / sub
        if d.is_dir():
            for f in d.iterdir():
                if f.is_file():
                    f.unlink()
    # also reset the index/pairs state so md5 de-dup cannot false-skip
    for p in (pack / "_i2i" / "index.json", pack / "pairs.json"):
        if p.is_file():
            p.unlink()


def import_one(pack: Path, side: str, want: str, src: Path) -> str | None:
    """Import one file; return the actual indexed filename (or None)."""
    before = set(i2i.load_index(pack)[side].keys())
    i2i.import_side(pack, side, [(want, src.read_bytes())])
    after = set(i2i.load_index(pack)[side].keys())
    new = sorted(after - before)
    if new:
        return new[0]
    # md5 duplicate already indexed: reuse the existing entry with this want name
    if want in after:
        return want
    return None


def complete_pack(name: str, dedup: dict[int, dict], *, dry_run: bool, reset: bool) -> dict:
    pack = REPO / "data" / "raw" / name
    result = {"pack": name, "paired": 0, "skipped": [], "errors": [], "plan": []}

    # 1. Determine which dedup pairs belong to this pack.
    orig_dir = snapshot_orig_end(pack)
    orig_ends = sorted(f for f in orig_dir.iterdir() if f.suffix.lower() in IMAGE_EXTS)
    result["orig_ends"] = len(orig_ends)

    lo, hi = STYLE_RANGES.get(name, (0, 0))
    titles = sorted(n for n in dedup if lo <= n <= hi)
    # Prefer the original end images when they still exist (byte-faithful path).
    if orig_ends:
        matched_titles: list[tuple[str, int, int]] = []
        used: set[int] = set()
        for f in orig_ends:
            try:
                eph = phash(f)
            except Exception:
                continue
            best = None
            for num in titles:
                dph = dedup[num].get("end_ph")
                if dph is None:
                    continue
                h = ham(eph, dph)
                if best is None or h < best[0]:
                    best = (h, num)
            if best is None:
                continue
            h, num = best
            if num in used:
                continue
            used.add(num)
            matched_titles.append((f.name, num, h))
    else:
        matched_titles = [(f"{i:02d}", n, -1) for i, n in enumerate(titles)]
    result["matched"] = len(matched_titles)

    if reset and not dry_run:
        reset_pack(pack)

    # 2. Import each matched dedup pair (masked start + uncensored end).
    existing = i2i.load_pairs(pack)["pairs"]
    used_start = {p.get("start") for p in existing}
    used_end = {p.get("end") for p in existing}
    start_inbox = pack / "_i2i" / "inbox" / "start"
    end_inbox = pack / "_i2i" / "inbox" / "end"

    for orig_name, num, h in matched_titles:
        dd = dedup[num]
        sp, ep = dd.get("start"), dd.get("end")
        if sp is None or ep is None or not sp.is_file() or not ep.is_file():
            result["errors"].append(f"{orig_name}: dedup {num} missing side")
            continue
        stem = Path(orig_name).stem
        start_want = f"{stem}_start.jpg"
        end_want = f"{stem}.jpg"
        if dry_run:
            result["plan"].append({"orig": orig_name, "dedup": f"{num:04d}", "ham": h})
            result["paired"] += 1
            continue
        s_name = import_one(pack, "start", start_want, sp)
        e_name = import_one(pack, "end", end_want, ep)
        if not s_name or not e_name:
            result["errors"].append(f"{orig_name}: import failed")
            continue
        if s_name in used_start or e_name in used_end:
            continue
        try:
            si = probe_image(start_inbox / s_name)
            ei = probe_image(end_inbox / e_name)
        except Exception as exc:
            result["errors"].append(f"{orig_name}: probe {exc}")
            continue
        rs, re_ = si.width / si.height, ei.width / ei.height
        if abs(rs - re_) / rs > 0.02:
            result["skipped"].append(
                f"{orig_name}: aspect {si.width}x{si.height} vs {ei.width}x{ei.height}")
            continue
        try:
            i2i.add_pair(pack, s_name, e_name)
            result["paired"] += 1
            used_start.add(s_name)
            used_end.add(e_name)
        except Exception as exc:
            result["errors"].append(f"{orig_name}: add_pair {exc}")

    if not dry_run and result["paired"] > 0:
        try:
            result["finalize"] = i2i.finalize(pack)
        except Exception as exc:
            result["errors"].append(f"finalize: {exc}")

    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--reset", action="store_true", help="wipe inboxes/finalized dirs first")
    args = ap.parse_args()

    dedup = load_dedup()
    print(f"dedup pairs: {len(dedup)}")
    total = 0
    for name in PACKS:
        res = complete_pack(name, dedup, dry_run=args.dry_run, reset=args.reset)
        tag = "DRY-RUN" if args.dry_run else "DONE"
        print(f"\n=== {tag} {name} === orig_ends={res.get('orig_ends', '?')} "
              f"matched={res.get('matched', '?')} paired={res['paired']}")
        for p in res["plan"]:
            print(f"    {p['orig']} -> dedup {p['dedup']} (ham={p['ham']})")
        if res["skipped"]:
            print(f"  skipped({len(res['skipped'])}): {res['skipped']}")
        if res["errors"]:
            print(f"  errors({len(res['errors'])}): {res['errors']}")
        if res.get("finalize"):
            print(f"  finalize: {res['finalize']}")
        total += res["paired"]
    print(f"\nTOTAL paired: {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())