"""Dataset subtree lookup and AGENTS.md-compliant ZIP + manifest export."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid
import zipfile

from ..config import exports_dir
from ..db import get_conn


def get_descendant_collection_ids(conn: sqlite3.Connection, root_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT id, parent_id FROM collections WHERE trashed = 0"
    ).fetchall()
    children_map: dict[str, list[str]] = {}
    for r in rows:
        pid = r["parent_id"]
        if pid:
            children_map.setdefault(pid, []).append(r["id"])

    result: list[str] = []
    stack = [root_id]
    seen: set[str] = set()
    while stack:
        cur = stack.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        result.append(cur)
        stack.extend(children_map.get(cur, []))
    return result


def _ascii_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "_", (name or "dataset").strip().lower()).strip("._-")
    return slug or "dataset"


def _unique_export_path(slug: str, ts: str) -> Path:
    base_dir = exports_dir()
    base_dir.mkdir(parents=True, exist_ok=True)
    candidate = base_dir / f"{slug}_dataset_{ts}.zip"
    idx = 2
    while candidate.exists():
        candidate = base_dir / f"{slug}_dataset_{ts}-{idx:02d}.zip"
        idx += 1
    return candidate


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _contains_trigger(base_text: str, trigger: str) -> bool:
    base = base_text.strip()
    trig = trigger.strip()
    if not base or not trig:
        return False
    if trig.isascii() and re.fullmatch(r"[A-Za-z0-9_.\-\s]+", trig):
        return bool(re.search(rf"(?<!\w){re.escape(trig)}(?!\w)", base, re.IGNORECASE))
    return trig.casefold() in base.casefold()


def _compose_caption(base_text: str, trigger: str, prepend_trigger: bool) -> str:
    base = base_text.strip()
    trig = trigger.strip()
    if prepend_trigger and trig:
        if not base:
            return trig
        if _contains_trigger(base, trig):
            return base
        return f"{trig}, {base}"
    return base


def _write_archive_entry(
    zf: zipfile.ZipFile, arc_path: str, payload: bytes, manifest_entries: list[dict]
) -> None:
    zf.writestr(arc_path, payload)
    manifest_entries.append(
        {
            "path": arc_path,
            "size": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
    )


def export_collection_zip(collection_id: str, *, prepend_trigger: bool = True) -> dict:
    with get_conn() as conn:
        col = conn.execute(
            "SELECT * FROM collections WHERE id = ? AND trashed = 0",
            (collection_id,),
        ).fetchone()
        if not col:
            raise KeyError(f"Collection not found: {collection_id}")
        dataset_type = (col["dataset_type"] or "t2i").strip()
        if dataset_type == "i2i":
            pairs = conn.execute(
                """
                SELECT ip.instruction,
                       sa.current_path AS start_path,
                       ea.current_path AS end_path,
                       ea.caption AS end_caption,
                       ea.title AS end_title
                FROM i2i_pairs ip
                JOIN assets sa ON sa.id = ip.start_asset_id
                JOIN assets ea ON ea.id = ip.end_asset_id
                WHERE ip.collection_id = ?
                  AND sa.trashed = 0 AND ea.trashed = 0
                ORDER BY ip.pair_index ASC, ip.created_at ASC
                """,
                (collection_id,),
            ).fetchall()
            assets = []
        else:
            ids = get_descendant_collection_ids(conn, collection_id)
            placeholders = ",".join("?" for _ in ids)
            assets = conn.execute(
                f"""
                SELECT * FROM assets
                WHERE trashed = 0 AND collection_id IN ({placeholders})
                ORDER BY created_at ASC
                """,
                ids,
            ).fetchall()
            pairs = []

    if dataset_type == "i2i" and not pairs:
        raise ValueError("该 I2I 数据集还没有已配对图像，请先在图像配对页完成配对")

    now = datetime.now(timezone.utc).astimezone()
    ts = now.strftime("%Y%m%d-%H%M%S")
    slug = _ascii_slug(col["name"])
    zip_path = _unique_export_path(slug, ts)
    part_path = zip_path.with_name(f".{zip_path.name}.{os.getpid()}.{uuid.uuid4().hex}.part")

    trigger = (col["trigger_word"] or "").strip()
    manifest_entries: list[dict] = []
    exported_count = 0

    try:
        with zipfile.ZipFile(part_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if dataset_type == "i2i":
                for pair in pairs:
                    start_src = Path(pair["start_path"])
                    end_src = Path(pair["end_path"])
                    if not start_src.exists() or not end_src.exists():
                        continue
                    stem = f"{exported_count:04d}"
                    start_ext = start_src.suffix.lower() or ".png"
                    end_ext = end_src.suffix.lower() or ".png"
                    _write_archive_entry(
                        zf, f"start/{stem}{start_ext}", start_src.read_bytes(), manifest_entries
                    )
                    _write_archive_entry(
                        zf, f"end/{stem}{end_ext}", end_src.read_bytes(), manifest_entries
                    )
                    raw_text = (
                        pair["instruction"] or pair["end_caption"] or pair["end_title"] or ""
                    )
                    txt_content = _compose_caption(raw_text, trigger, prepend_trigger)
                    _write_archive_entry(
                        zf,
                        f"end/{stem}.txt",
                        txt_content.encode("utf-8"),
                        manifest_entries,
                    )
                    exported_count += 1
                if exported_count == 0:
                    raise ValueError("该 I2I 数据集的配对源文件缺失，无法导出")
            else:
                for idx, asset in enumerate(assets):
                    src = Path(asset["current_path"])
                    if not src.exists():
                        continue
                    ext = src.suffix.lower() or ".png"
                    stem = f"{idx:04d}"
                    _write_archive_entry(
                        zf, f"{stem}{ext}", src.read_bytes(), manifest_entries
                    )
                    txt_content = _compose_caption(
                        asset["caption"] or asset["title"] or "",
                        trigger,
                        prepend_trigger,
                    )
                    _write_archive_entry(
                        zf,
                        f"{stem}.txt",
                        txt_content.encode("utf-8"),
                        manifest_entries,
                    )
                    exported_count += 1

        os.replace(part_path, zip_path)
    except BaseException:
        try:
            part_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    zip_size = zip_path.stat().st_size
    zip_sha = _sha256_file(zip_path)
    manifest_path = Path(f"{zip_path}.manifest.json")
    manifest_doc = {
        "schema": 1,
        "kind": "dataset-export",
        "created_at": now.isoformat(),
        "title": col["name"],
        "dataset": slug,
        "datasetType": dataset_type,
        "layout": "start-end" if dataset_type == "i2i" else "flat",
        "pairCount": exported_count if dataset_type == "i2i" else None,
        "triggerWord": trigger,
        "prependTrigger": prepend_trigger,
        "archive": {
            "path": zip_path.name,
            "size": zip_size,
            "sha256": zip_sha,
        },
        "files": manifest_entries,
    }
    manifest_part = manifest_path.with_name(f".{manifest_path.name}.{uuid.uuid4().hex}.part")
    manifest_part.write_text(json.dumps(manifest_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(manifest_part, manifest_path)

    return {
        "filename": zip_path.name,
        "downloadUrl": f"/api/exports/{zip_path.name}",
        "manifestPath": str(manifest_path),
        "itemCount": exported_count,
        "layout": "start-end" if dataset_type == "i2i" else "flat",
        "sizeBytes": zip_size,
        "sha256": zip_sha,
    }
