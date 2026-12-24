"""Import the Hugging Face dataset archive into the decensor workspace.

The Hugging Face repo ``poke7887/decensor_anything_dedup`` stores the deduplicated
training set as three tarballs under ``v1/dataset``:

- ``decensor_anything_moss_edit_dedup.tar.gz``      end side + captions
- ``decensor_anything_moss_edit_dedup_start.tar.gz`` start side
- ``sample_refs_decensor_anything_moss_edit_dedup.tar.gz`` reference images

These files are numbered ``0000.jpg`` / ``0001.jpg`` … and pair by index, which is
exactly how the training export laid them out. This script imports the two sides
into one i2i collection and builds the pairs by index.

Usage::

    python scripts/import_hf_dedup_dataset.py --extract-dir /tmp/hf_dl/extract --execute
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend import workspaces as ws_registry  # noqa: E402
from backend.config import blobs_dir, thumbs_dir  # noqa: E402
from ldp.media import IMAGE_EXTS  # noqa: E402

END_DIR = "decensor_anything_moss_edit_dedup"
START_DIR = "decensor_anything_moss_edit_dedup_start"
COLLECTION_NAME = "decensor_anything_moss_edit_dedup"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _list_images(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS),
        key=lambda p: p.name,
    )


def _list_numbered_images(folder: Path) -> list[Path]:
    """Only the numerically named training images.

    The reference-image tarball extracts into the same folder, so its
    ``NN_paste_*.jpg`` files must not be counted as end-side training images.
    """
    out: list[Path] = []
    for path in _list_images(folder):
        stem = path.stem
        if stem.isdigit():
            out.append(path)
    return sorted(out, key=lambda p: int(p.stem))


def _ingest(src: Path, col_id: str, created_at: int, caption: str) -> tuple[str, dict[str, Any]]:
    """Copy an image into the workspace blob store and build an asset row."""
    from PIL import Image

    from backend.services.media_service import _aspect_label, generate_thumbnail

    with Image.open(src) as im:
        width, height = im.width, im.height
    ar_label, numeric_ratio = _aspect_label(width, height)

    asset_id = f"ast_{uuid.uuid4().hex[:12]}"
    target_dir = blobs_dir() / asset_id
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"orig{src.suffix.lower()}"
    shutil.copy2(src, target)
    thumb = generate_thumbnail(target, asset_id, "orig")
    row = {
        "id": asset_id,
        "title": src.name,
        "kind": "image",
        "origin": "uploaded",
        "aspect_ratio": ar_label,
        "numeric_ratio": numeric_ratio,
        "dimensions": f"{width}x{height}",
        "resolution": "2K" if max(width, height) >= 1600 else "1K",
        "date_group": "今天",
        "orig_path": str(target),
        "current_path": str(target),
        "thumb_path": str(thumb) if thumb else str(target),
        "sha256": _sha256(src),
        "collection_id": col_id,
        "created_at": created_at,
        "caption": caption,
        "caption_status": "done" if caption else "none",
    }
    return asset_id, row


def run(*, extract_dir: Path, dry_run: bool) -> int:
    end_dir = extract_dir / END_DIR
    start_dir = extract_dir / START_DIR
    end_images = _list_numbered_images(end_dir)
    start_images = _list_numbered_images(start_dir)
    if not end_images or not start_images:
        print(f"missing images: end={len(end_images)} start={len(start_images)}")
        return 1

    entry = next(
        (e for e in ws_registry.list_workspaces() if e["name"] == "decensor"), None
    )
    if not entry:
        print("decensor workspace not found")
        return 1
    db_path = ws_registry.workspace_dir(entry["id"]) / "workspace.sqlite3"

    pair_count = min(len(end_images), len(start_images))
    print(f"end={len(end_images)} start={len(start_images)} pairs={pair_count}")
    if dry_run:
        return 0

    token = ws_registry.set_active_workspace(entry["id"])
    try:
        now = int(time.time() * 1000)
        col_id = f"col-{uuid.uuid4().hex[:10]}"
        conn = sqlite3.connect(db_path)
        try:
            # Reuse the existing collection if a previous run created it.
            existing = conn.execute(
                "SELECT id FROM collections WHERE name = ?", (COLLECTION_NAME,)
            ).fetchone()
            if existing:
                col_id = existing[0]
                conn.execute("DELETE FROM assets WHERE collection_id = ?", (col_id,))
                conn.execute("DELETE FROM i2i_pairs WHERE collection_id = ?", (col_id,))
                conn.execute("DELETE FROM i2i_pool_items WHERE collection_id = ?", (col_id,))

            if not existing:
                conn.execute(
                    "INSERT INTO collections (id, name, parent_id, favorite, date_group,"
                    " created_at, trashed, expanded, dataset_type, trigger_word, scheme,"
                    " caption_mode, updated_at)"
                    " VALUES (?, ?, ?, 0, '今天', ?, 0, 1, 'i2i', '', '', 'long', ?)",
                    (col_id, COLLECTION_NAME, "col-03a4ba75dd", now, now),
                )

            rows: list[tuple[Any, ...]] = []
            pool_rows: list[tuple[Any, ...]] = []
            pair_rows: list[tuple[Any, ...]] = []
            end_instruction_rows: list[tuple[Any, ...]] = []
            for idx in range(pair_count):
                end_src = end_images[idx]
                caption_path = end_src.with_suffix(".txt")
                caption = (
                    caption_path.read_text(encoding="utf-8").strip()
                    if caption_path.is_file()
                    else ""
                )
                _, end_row = _ingest(end_src, col_id, now + idx * 2, caption)
                _, start_row = _ingest(
                    start_images[idx], col_id, now + idx * 2 + 1, ""
                )
                rows.append(tuple(end_row[k] for k in _ASSET_COLUMNS))
                rows.append(tuple(start_row[k] for k in _ASSET_COLUMNS))
                pool_rows.append(
                    (f"pool_{uuid.uuid4().hex[:10]}", col_id, "end", end_row["id"], now)
                )
                pool_rows.append(
                    (
                        f"pool_{uuid.uuid4().hex[:10]}",
                        col_id,
                        "start",
                        start_row["id"],
                        now,
                    )
                )
                pair_rows.append(
                    (
                        f"pair_{uuid.uuid4().hex[:10]}",
                        col_id,
                        idx + 1,
                        start_row["id"],
                        end_row["id"],
                        now + idx,
                    )
                )
                if caption.strip():
                    end_instruction_rows.append(
                        (col_id, end_row["id"], caption.strip(), now + idx)
                    )

            conn.executemany(
                f"INSERT INTO assets ({','.join(_ASSET_COLUMNS)}) "
                f"VALUES ({','.join('?' * len(_ASSET_COLUMNS))})",
                rows,
            )
            conn.executemany(
                "INSERT INTO i2i_pool_items (id, collection_id, side, asset_id, added_at)"
                " VALUES (?, ?, ?, ?, ?)",
                pool_rows,
            )
            conn.executemany(
                "INSERT INTO i2i_pairs (id, collection_id, pair_index, start_asset_id,"
                " end_asset_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                pair_rows,
            )
            if end_instruction_rows:
                conn.executemany(
                    "INSERT OR REPLACE INTO i2i_end_instructions "
                    "(collection_id, asset_id, instruction, updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    end_instruction_rows,
                )
            conn.commit()
            print(
                f"imported {len(rows)} assets, {len(pool_rows)} pool rows, "
                f"{len(pair_rows)} pairs into {COLLECTION_NAME} ({col_id})"
            )
        finally:
            conn.close()
    finally:
        ws_registry.set_active_workspace(token)
    return 0


_ASSET_COLUMNS = (
    "id",
    "title",
    "kind",
    "origin",
    "aspect_ratio",
    "numeric_ratio",
    "dimensions",
    "resolution",
    "date_group",
    "orig_path",
    "current_path",
    "thumb_path",
    "sha256",
    "collection_id",
    "created_at",
    "caption",
    "caption_status",
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extract-dir", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true")
    group.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    return run(extract_dir=args.extract_dir, dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())