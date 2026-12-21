"""Rebuild the doujin_patch i2i pack from the user-supplied masked/unmasked folders.

The user supplied two folders:
  masked-2026-12-21/   -> masked (censored) images = i2i START side
  unmasked-2026-12-21/ -> unmasked (uncensored) images = i2i END side

Both contain 15 images. We pair them by content (size + pHash), ignoring the
filename, rename to clean start/end names, and finalize.

Usage:
  .venv/bin/python scripts/rebuild_doujin_from_folders.py --dry-run
  .venv/bin/python scripts/rebuild_doujin_from_folders.py --execute
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from numpy.fft import fft2

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from ldp import i2i  # noqa: E402

MASKED_DIR = Path("/Users/xmsthc/Downloads/masked-2026-12-21")
UNMASKED_DIR = Path("/Users/xmsthc/Downloads/unmasked-2026-12-21")
PACK = REPO / "data" / "raw" / "doujin_patch"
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

    masked_files = sorted(p for p in MASKED_DIR.iterdir() if p.suffix.lower() in IMAGE_EXTS)
    unmasked_files = sorted(p for p in UNMASKED_DIR.iterdir() if p.suffix.lower() in IMAGE_EXTS)
    print(f"masked: {len(masked_files)}  unmasked: {len(unmasked_files)}")

    # Index unmasked by size -> list of (phash, path)
    u_by_size: dict[tuple[int, int], list[tuple[int, Path]]] = {}
    for p in unmasked_files:
        s = Image.open(p).size
        u_by_size.setdefault(s, []).append((phash(p), p))

    # Pair each masked to its closest unmasked of the same size (by content).
    plan: list[tuple[Path, Path, str, str]] = []
    used_u: set[str] = set()
    for idx, mp in enumerate(masked_files):
        s = Image.open(mp).size
        mph = phash(mp)
        best = None
        for ph, up in u_by_size.get(s, []):
            if str(up) in used_u:
                continue
            d = ham(mph, ph)
            if best is None or d < best[0]:
                best = (d, up)
        if best is None:
            print(f"  NO MATCH for {mp.name} {s}")
            continue
        d, up = best
        used_u.add(str(up))
        start_name = f"{idx:02d}_start.png"
        end_name = f"{idx:02d}.png"
        plan.append((mp, up, start_name, end_name))
        print(f"  {start_name} <- {up.name} (ham={d})")

    print(f"planned pairs: {len(plan)}")
    if args.dry_run:
        return 0

    reset_pack(PACK)
    i2i.import_side(PACK, "start", [(sn, mp.read_bytes()) for mp, _u, sn, _e in plan])
    i2i.import_side(PACK, "end", [(en, up.read_bytes()) for _m, up, _sn, en in plan])

    index = i2i.load_index(PACK)
    paired = 0
    for _mp, _up, sn, en in plan:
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