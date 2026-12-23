"""Dataset subtree lookup and AGENTS.md-compliant ZIP + manifest export."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any
import uuid
import zipfile

from ..config import exports_dir
from ..db import fetch_collection_source_ids, fetch_collection_sources_map, get_conn
from .media_service import resolve_asset_file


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


def compatible_source_types(target_dataset_type: str) -> set[str]:
    dtype = (target_dataset_type or "normal").strip()
    if dtype == "annotation":
        return set()
    if dtype == "i2i":
        return {"normal", "i2i"}
    if dtype == "t2i":
        return {"normal", "t2i"}
    if dtype == "i2i_val":
        return {"normal", "i2i_val"}
    return set()


def _has_source_cycle(
    sources_map: dict[str, list[str]], merged_id: str, candidate_source_ids: list[str]
) -> bool:
    """Return True if setting merged_id -> candidate_source_ids introduces a cycle."""
    # BFS from each candidate through existing source links; if we reach merged_id -> cycle
    stack = list(candidate_source_ids)
    seen: set[str] = set()
    while stack:
        cur = stack.pop()
        if cur == merged_id:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        for nxt in sources_map.get(cur, []):
            if nxt not in seen:
                stack.append(nxt)
    return False


def validate_and_set_collection_sources(
    conn: sqlite3.Connection,
    merged_id: str,
    target_dataset_type: str,
    source_ids: list[str],
) -> list[str]:
    """Validate linked source IDs and replace collection_sources rows atomically."""
    clean_ids: list[str] = []
    seen_input: set[str] = set()
    for raw_id in source_ids:
        sid = str(raw_id or "").strip()
        if not sid or sid in seen_input:
            continue
        seen_input.add(sid)
        clean_ids.append(sid)

    if not clean_ids:
        conn.execute(
            "DELETE FROM collection_sources WHERE merged_collection_id = ?",
            (merged_id,),
        )
        return []

    if merged_id in clean_ids:
        raise ValueError("合并数据集不能关联自身")

    placeholders = ",".join("?" for _ in clean_ids)
    rows = conn.execute(
        f"SELECT id, name, dataset_type, trashed FROM collections WHERE id IN ({placeholders})",
        clean_ids,
    ).fetchall()
    by_id = {str(r["id"]): r for r in rows}
    candidate_types: set[str] = set()
    for sid in clean_ids:
        row = by_id.get(sid)
        if not row:
            raise KeyError(f"关联的子数据集不存在：{sid}")
        candidate_types.add(str(row["dataset_type"] or "normal").strip())

    target_type = (target_dataset_type or "normal").strip()
    if target_type == "i2i":
        existing_ids = fetch_collection_source_ids(conn, merged_id)
        existing_types: set[str] = set()
        if existing_ids:
            existing_ph = ",".join("?" for _ in existing_ids)
            existing_types = {
                str(r["dataset_type"] or "normal").strip()
                for r in conn.execute(
                    f"SELECT dataset_type FROM collections WHERE id IN ({existing_ph})",
                    existing_ids,
                ).fetchall()
            }
        if "i2i" in existing_types:
            allowed_types = {"i2i"}
        elif "normal" in existing_types:
            allowed_types = {"normal"}
        elif candidate_types == {"i2i"}:
            allowed_types = {"i2i"}
        elif candidate_types == {"normal"}:
            allowed_types = {"normal"}
        else:
            raise ValueError(
                "I2I 数据集的关联来源只能是普通 I2I 数据集，或两个普通数据集，不能混用"
            )
        if allowed_types == {"normal"} and len(clean_ids) != 2:
            raise ValueError(
                "普通 I2I 数据集必须且只能关联两个普通数据集（Start 原图池和 End 目标池）"
            )
    else:
        allowed_types = compatible_source_types(target_dataset_type)
        if not allowed_types:
            if target_type == "annotation":
                raise ValueError("标注数据集不支持动态关联子数据集，也不能作为 T2I/I2I 合并来源")
            raise ValueError("请先将集合类型设置为 T2I 训练集或 I2I 训练集后再关联子数据集")

    for sid in clean_ids:
        row = by_id[sid]
        src_type = str(row["dataset_type"] or "normal").strip()
        if src_type not in allowed_types:
            raise ValueError(
                f"子数据集“{row['name']}”类型（{src_type}）与当前合并数据集类型（{target_dataset_type}）不兼容"
            )

    sources_map = fetch_collection_sources_map(conn)
    for sid in clean_ids:
        if not sources_map.get(sid):
            continue
        row = by_id.get(sid)
        src_type = str(row["dataset_type"] or "normal").strip()
        if target_type == "i2i" and src_type == "i2i":
            src_source_ids = sources_map.get(sid) or []
            if src_source_ids:
                src_ph = ",".join("?" for _ in src_source_ids)
                nested_types = {
                    str(r["dataset_type"] or "normal").strip()
                    for r in conn.execute(
                        f"SELECT dataset_type FROM collections WHERE id IN ({src_ph})",
                        src_source_ids,
                    ).fetchall()
                }
                if "i2i" not in nested_types:
                    continue
        raise ValueError(
            f"子数据集“{row['name']}”本身是合并数据集：一个合并数据集不能关联另一个合并数据集"
        )
    if _has_source_cycle(sources_map, merged_id, clean_ids):
        raise ValueError("检测到循环关联，不能形成环形子数据集引用")

    now_ms = int(time.time() * 1000)
    conn.execute(
        "DELETE FROM collection_sources WHERE merged_collection_id = ?",
        (merged_id,),
    )
    for idx, sid in enumerate(clean_ids):
        conn.execute(
            """
            INSERT INTO collection_sources (
                merged_collection_id, source_collection_id, sort_order, added_at
            ) VALUES (?, ?, ?, ?)
            """,
            (merged_id, sid, idx, now_ms + idx),
        )
    return clean_ids


def validate_existing_sources_for_type(
    conn: sqlite3.Connection,
    merged_id: str,
    target_dataset_type: str,
) -> None:
    """Reject switching dataset_type if existing linked sources become incompatible."""
    existing_ids = fetch_collection_source_ids(conn, merged_id)
    if not existing_ids:
        return
    allowed_types = compatible_source_types(target_dataset_type)
    if not allowed_types:
        raise ValueError(
            "该数据集当前关联了子数据集，请先在「动态关联」中清空关联后再切换类型"
        )
    placeholders = ",".join("?" for _ in existing_ids)
    rows = conn.execute(
        f"SELECT id, name, dataset_type FROM collections WHERE id IN ({placeholders})",
        existing_ids,
    ).fetchall()
    incompatible = [
        str(r["name"])
        for r in rows
        if str(r["dataset_type"] or "normal").strip() not in allowed_types
    ]
    if incompatible:
        joined = "、".join(incompatible)
        raise ValueError(
            f"已关联的子数据集（{joined}）与新类型（{target_dataset_type}）不兼容，请先移除不兼容的子数据集"
        )


def get_effective_collection_ids(
    conn: sqlite3.Connection, root_id: str, *, include_sources: bool = True
) -> list[str]:
    """Return ordered unique non-trashed collection IDs including descendants and linked sources."""
    col_rows = conn.execute(
        "SELECT id, parent_id, trashed, dataset_type FROM collections"
    ).fetchall()
    trashed_map = {str(r["id"]): bool(r["trashed"]) for r in col_rows}
    type_map = {str(r["id"]): str(r["dataset_type"] or "normal") for r in col_rows}
    children_map: dict[str, list[str]] = {}
    for r in col_rows:
        if r["trashed"]:
            continue
        pid = r["parent_id"]
        if pid:
            children_map.setdefault(str(pid), []).append(str(r["id"]))

    sources_map = fetch_collection_sources_map(conn) if include_sources else {}

    result: list[str] = []
    queue = [root_id]
    seen: set[str] = set()
    while queue:
        cur = queue.pop(0)
        if cur in seen:
            continue
        if cur != root_id and trashed_map.get(cur, True):
            continue
        if type_map.get(cur) == "annotation":
            raise ValueError("标注数据集不参与 T2I/I2I 训练，也不能作为训练/合并数据源")
        seen.add(cur)
        result.append(cur)
        for child_id in children_map.get(cur, []):
            if child_id not in seen:
                queue.append(child_id)
        if include_sources:
            for src_id in sources_map.get(cur, []):
                if src_id not in seen and not trashed_map.get(src_id, True):
                    queue.append(src_id)
    return result


def resolve_dataset_asset_rows(
    conn: sqlite3.Connection,
    collection_id: str,
    *,
    kind: str | None = None,
    deduplicate_sha256: bool | None = None,
) -> list[sqlite3.Row]:
    """Resolve active assets across own subtree and dynamically linked source datasets."""
    has_sources = bool(fetch_collection_source_ids(conn, collection_id))
    should_dedup = has_sources if deduplicate_sha256 is None else deduplicate_sha256
    eff_ids = get_effective_collection_ids(conn, collection_id, include_sources=True)
    if not eff_ids:
        return []
    priority = {cid: idx for idx, cid in enumerate(eff_ids)}
    placeholders = ",".join("?" for _ in eff_ids)
    kind_clause = "AND kind = ?" if kind else ""
    params: list[Any] = list(eff_ids)
    if kind:
        params.append(kind)
    rows = conn.execute(
        f"""
        SELECT * FROM assets
        WHERE trashed = 0 AND collection_id IN ({placeholders}) {kind_clause}
        ORDER BY created_at ASC, id ASC
        """,
        params,
    ).fetchall()
    rows.sort(key=lambda r: (priority.get(str(r["collection_id"]), 999999), int(r["created_at"]), str(r["id"])))

    if not should_dedup:
        return rows
    out: list[sqlite3.Row] = []
    seen_shas: set[str] = set()
    for r in rows:
        sha = str(r["sha256"] or "").strip()
        if sha:
            if sha in seen_shas:
                continue
            seen_shas.add(sha)
        out.append(r)
    return out


def resolve_i2i_pair_rows(
    conn: sqlite3.Connection,
    collection_id: str,
    *,
    deduplicate: bool | None = None,
) -> list[dict[str, Any]]:
    """Resolve active I2I pairs across the collection and recursively linked I2I sources."""
    col_rows = conn.execute("SELECT id, name, trashed FROM collections").fetchall()
    trashed_map = {str(r["id"]): bool(r["trashed"]) for r in col_rows}
    name_map = {str(r["id"]): str(r["name"]) for r in col_rows}
    sources_map = fetch_collection_sources_map(conn)

    ordered_ids: list[str] = []
    queue = [collection_id]
    seen_cols: set[str] = set()
    while queue:
        cur = queue.pop(0)
        if cur in seen_cols:
            continue
        if cur != collection_id and trashed_map.get(cur, True):
            continue
        seen_cols.add(cur)
        ordered_ids.append(cur)
        for src_id in sources_map.get(cur, []):
            if src_id not in seen_cols and not trashed_map.get(src_id, True):
                queue.append(src_id)

    if not ordered_ids:
        return []

    priority = {cid: idx for idx, cid in enumerate(ordered_ids)}
    placeholders = ",".join("?" for _ in ordered_ids)
    raw_rows = conn.execute(
        f"""
        SELECT ip.id AS pair_id,
               ip.collection_id AS owner_collection_id,
               ip.pair_index,
               ip.instruction,
               ip.created_at AS pair_created_at,
               ip.start_asset_id,
               ip.end_asset_id,
               sa.current_path AS start_path,
               sa.sha256 AS start_sha256,
               ea.current_path AS end_path,
               ea.sha256 AS end_sha256,
               ea.caption AS end_caption,
               ea.title AS end_title
        FROM i2i_pairs ip
        JOIN assets sa ON sa.id = ip.start_asset_id
        JOIN assets ea ON ea.id = ip.end_asset_id
        WHERE ip.collection_id IN ({placeholders})
          AND sa.trashed = 0 AND sa.kind = 'image'
          AND ea.trashed = 0 AND ea.kind = 'image'
        ORDER BY ip.pair_index ASC, ip.created_at ASC
        """,
        ordered_ids,
    ).fetchall()
    raw_rows.sort(
        key=lambda r: (
            priority.get(str(r["owner_collection_id"]), 999999),
            int(r["pair_index"]),
            int(r["pair_created_at"]),
        )
    )

    end_ids = {str(r["end_asset_id"]) for r in raw_rows}
    context_ids = set(ordered_ids) | {
        str(r["owner_collection_id"]) for r in raw_rows
    }
    end_tags: dict[tuple[str, str], str] = {}
    if end_ids and context_ids:
        end_ph = ",".join("?" for _ in end_ids)
        ctx_ph = ",".join("?" for _ in context_ids)
        for tag_row in conn.execute(
            f"""
            SELECT collection_id, asset_id, instruction
            FROM i2i_end_instructions
            WHERE asset_id IN ({end_ph}) AND collection_id IN ({ctx_ph})
            """,
            [*end_ids, *context_ids],
        ).fetchall():
            end_tags[(str(tag_row["collection_id"]), str(tag_row["asset_id"]))] = str(
                tag_row["instruction"] or ""
            )

    out: list[dict[str, Any]] = []
    should_dedup = (len(ordered_ids) > 1) if deduplicate is None else deduplicate
    seen_id_pairs: set[tuple[str, str]] = set()
    seen_sha_pairs: set[tuple[str, str]] = set()
    for r in raw_rows:
        sid = str(r["start_asset_id"])
        eid = str(r["end_asset_id"])
        s_sha = str(r["start_sha256"] or "").strip()
        e_sha = str(r["end_sha256"] or "").strip()
        if should_dedup:
            if (sid, eid) in seen_id_pairs:
                continue
            if s_sha and e_sha and (s_sha, e_sha) in seen_sha_pairs:
                continue
            seen_id_pairs.add((sid, eid))
            if s_sha and e_sha:
                seen_sha_pairs.add((s_sha, e_sha))
        owner_id = str(r["owner_collection_id"])
        display_idx = len(out) + 1
        own_tag = (collection_id, eid)
        owner_tag = (owner_id, eid)
        if own_tag in end_tags:
            dataset_instruction = end_tags[own_tag]
            dataset_instruction_set = True
        elif owner_id != collection_id and owner_tag in end_tags:
            dataset_instruction = end_tags[owner_tag]
            dataset_instruction_set = True
        else:
            dataset_instruction = ""
            dataset_instruction_set = False
        out.append(
            {
                "pair_id": str(r["pair_id"]),
                "owner_collection_id": owner_id,
                "source_collection_name": name_map.get(owner_id, ""),
                "is_inherited": owner_id != collection_id,
                "pair_index": int(r["pair_index"]) if owner_id == collection_id else display_idx,
                "display_index": display_idx,
                "pair_number": f"{(int(r['pair_index']) if owner_id == collection_id and len(ordered_ids) == 1 else display_idx):04d}",
                "start_asset_id": sid,
                "end_asset_id": eid,
                "start_path": str(r["start_path"]),
                "end_path": str(r["end_path"]),
                "instruction": str(r["instruction"] or ""),
                "dataset_instruction": dataset_instruction,
                "dataset_instruction_set": dataset_instruction_set,
                "end_caption": str(r["end_caption"] or ""),
                "end_title": str(r["end_title"] or ""),
                "pair_created_at": int(r["pair_created_at"]),
            }
        )
    return out


def effective_pair_instruction(pair: dict[str, Any]) -> str:
    if pair.get("dataset_instruction_set"):
        raw = str(pair.get("dataset_instruction") or "").strip()
    else:
        raw = str(pair.get("instruction") or "").strip()
    if raw:
        return raw
    return str(pair.get("end_caption") or pair.get("end_title") or "").strip()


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
        if dataset_type == "annotation":
            raise ValueError(
                "标注数据集不能作为训练数据集导出或加入训练队列，请使用标注导出接口"
            )
        direct_source_ids = fetch_collection_source_ids(conn, collection_id)
        source_meta: list[dict[str, str]] = []
        if direct_source_ids:
            ph_src = ",".join("?" for _ in direct_source_ids)
            srows = conn.execute(
                f"SELECT id, name, dataset_type, trashed FROM collections WHERE id IN ({ph_src})",
                direct_source_ids,
            ).fetchall()
            sby = {str(r["id"]): r for r in srows}
            for sid in direct_source_ids:
                sr = sby.get(sid)
                if sr and not sr["trashed"]:
                    source_meta.append(
                        {"id": sid, "name": str(sr["name"]), "datasetType": str(sr["dataset_type"] or "normal")}
                    )
        if dataset_type == "i2i":
            pairs = resolve_i2i_pair_rows(conn, collection_id)
            assets = []
        else:
            assets = resolve_dataset_asset_rows(conn, collection_id)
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
                    start_src = resolve_asset_file(pair["start_path"])
                    end_src = resolve_asset_file(pair["end_path"])
                    if start_src is None or end_src is None:
                        continue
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
                    raw_text = effective_pair_instruction(pair)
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
                    src = resolve_asset_file(asset["current_path"])
                    if src is None or not src.exists():
                        continue
                    ext = src.suffix.lower() or ".png"
                    stem = f"{idx:04d}"
                    _write_archive_entry(
                        zf, f"{stem}{ext}", src.read_bytes(), manifest_entries
                    )
                    txt_content = _compose_caption(
                        asset["description"]
                        or asset["caption"]
                        or asset["title"]
                        or "",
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
        "isMerged": bool(direct_source_ids),
        "sourceCollectionIds": direct_source_ids,
        "sourceCollections": source_meta,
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
