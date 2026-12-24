"""Image-to-Image pairing service backed by SQLite i2i_pool_items and i2i_pairs."""

from __future__ import annotations

import sqlite3
import time
from typing import Any
import uuid

from ..db import (
    assert_not_merged_collection,
    fetch_collection_source_ids,
    fetch_collection_sources_map,
    get_conn,
    serialize_asset,
    serialize_collection,
    touch_collections_updated_at,
)
from ..events import event_bus
from . import dataset_service, media_service

SIDES = ("start", "end")
ASPECT_TOLERANCE = 0.02


def _parse_dims(raw_dims: str | None) -> tuple[int, int] | None:
    if not raw_dims or "x" not in str(raw_dims):
        return None
    parts = str(raw_dims).lower().split("x", 1)
    try:
        w, h = int(parts[0].strip()), int(parts[1].strip())
    except ValueError:
        return None
    if w <= 0 or h <= 0:
        return None
    return w, h


def _asset_ratio(row: dict[str, Any]) -> float:
    parsed = _parse_dims(row.get("dimensions"))
    if parsed:
        return parsed[0] / parsed[1]
    nr = float(row.get("numeric_ratio") or 0.0)
    return nr if nr > 0 else 1.0


def _ratio_diff_pct(start_row: dict[str, Any], end_row: dict[str, Any]) -> float:
    rs = _asset_ratio(start_row)
    re = _asset_ratio(end_row)
    if rs <= 0 or re <= 0:
        return 100.0
    return abs(rs - re) / rs * 100.0


def list_pair_refs(conn, collection_id: str | None = None) -> list[dict[str, Any]]:
    where_clause = (
        "ip.collection_id = ? AND " if collection_id is not None else ""
    )
    params = (collection_id,) if collection_id is not None else ()
    rows = conn.execute(
        f"""
        SELECT ip.id, ip.collection_id, ip.pair_index, ip.start_asset_id, ip.end_asset_id,
               COALESCE(ei.instruction, '') AS instruction, ip.created_at
        FROM i2i_pairs ip
        LEFT JOIN i2i_end_instructions ei
          ON ei.collection_id = ip.collection_id AND ei.asset_id = ip.end_asset_id
        JOIN collections c ON c.id = ip.collection_id
        JOIN assets sa ON sa.id = ip.start_asset_id
        JOIN assets ea ON ea.id = ip.end_asset_id
        WHERE {where_clause} c.trashed = 0
          AND sa.trashed = 0 AND sa.kind = 'image'
          AND ea.trashed = 0 AND ea.kind = 'image'
        ORDER BY ip.pair_index ASC, ip.created_at ASC
        """,
        params,
    ).fetchall()
    return [
        {
            "id": r["id"],
            "collectionId": r["collection_id"],
            "pairNumber": f"{int(r['pair_index']):04d}",
            "pairIndex": int(r["pair_index"]),
            "startAssetId": r["start_asset_id"],
            "endAssetId": r["end_asset_id"],
            "instruction": r["instruction"] or "",
            "createdAt": int(r["created_at"]),
        }
        for r in rows
    ]


def _upsert_end_instruction(
    conn: sqlite3.Connection,
    collection_id: str,
    end_asset_id: str,
    instruction: str,
    now_ms: int,
) -> None:
    conn.execute(
        """
        INSERT INTO i2i_end_instructions (collection_id, asset_id, instruction, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(collection_id, asset_id) DO UPDATE SET
            instruction = excluded.instruction,
            updated_at = excluded.updated_at
        """,
        (collection_id, end_asset_id, str(instruction or "").strip(), now_ms),
    )


def _ensure_i2i_collection(conn, collection_id: str):
    col = conn.execute(
        "SELECT * FROM collections WHERE id = ? AND trashed = 0",
        (collection_id,),
    ).fetchone()
    if not col:
        raise KeyError(f"Collection not found: {collection_id}")
    if (col["dataset_type"] or "t2i") != "i2i":
        conn.execute(
            "UPDATE collections SET dataset_type = 'i2i' WHERE id = ?",
            (collection_id,),
        )
        col = conn.execute("SELECT * FROM collections WHERE id = ?", (collection_id,)).fetchone()
        event_bus.publish(
            "collection.updated",
            {"collection": serialize_collection(col, source_ids=fetch_collection_source_ids(conn, collection_id))},
        )
    return col


def _build_pairing_state(conn, collection_id: str) -> dict[str, Any]:
    col = conn.execute(
        "SELECT * FROM collections WHERE id = ? AND trashed = 0",
        (collection_id,),
    ).fetchone()
    if not col:
        raise KeyError(f"Collection not found: {collection_id}")

    source_ids = fetch_collection_source_ids(conn, collection_id)
    source_rows = []
    if source_ids:
        source_ph = ",".join("?" for _ in source_ids)
        source_rows = conn.execute(
            f"SELECT id, dataset_type FROM collections WHERE id IN ({source_ph})",
            source_ids,
        ).fetchall()
    is_paired_pool_i2i = (
        (col["dataset_type"] or "normal") == "i2i"
        and len(source_ids) == 2
        and len(source_rows) == 2
        and all((r["dataset_type"] or "normal") == "normal" for r in source_rows)
    )

    if is_paired_pool_i2i:
        pool_rows = []
        for side, source_id in (("start", source_ids[0]), ("end", source_ids[1])):
            for r in conn.execute(
                """
                SELECT * FROM assets
                WHERE trashed = 0 AND kind = 'image' AND collection_id = ?
                ORDER BY created_at ASC
                """,
                (source_id,),
            ).fetchall():
                row_dict = dict(r)
                row_dict["pool_side"] = side
                row_dict["pool_added_at"] = row_dict.get("created_at")
                pool_rows.append(row_dict)
    else:
        pool_rows = conn.execute(
            """
            SELECT p.side AS pool_side, p.added_at AS pool_added_at, a.*
            FROM i2i_pool_items p
            JOIN assets a ON a.id = p.asset_id
            WHERE p.collection_id = ? AND a.trashed = 0 AND a.kind = 'image'
            ORDER BY p.added_at ASC, a.created_at DESC
            """,
            (collection_id,),
        ).fetchall()

    pair_rows = dataset_service.resolve_i2i_pair_rows(conn, collection_id)

    asset_ids_needed = {
        r["start_asset_id"] for r in pair_rows
    } | {r["end_asset_id"] for r in pair_rows}
    pair_asset_map: dict[str, Any] = {}
    if asset_ids_needed:
        placeholders = ",".join("?" for _ in asset_ids_needed)
        for ar in conn.execute(
            f"SELECT * FROM assets WHERE id IN ({placeholders})",
            list(asset_ids_needed),
        ).fetchall():
            pair_asset_map[ar["id"]] = ar

    own_pair_rows = [r for r in pair_rows if not r["is_inherited"]]
    paired_start_ids = {r["start_asset_id"] for r in own_pair_rows}
    end_pair_counts: dict[str, int] = {}
    for r in own_pair_rows:
        end_id = r["end_asset_id"]
        end_pair_counts[end_id] = end_pair_counts.get(end_id, 0) + 1

    start_total = 0
    end_total = 0
    start_pool: list[dict[str, Any]] = []
    end_pool: list[dict[str, Any]] = []
    for row in pool_rows:
        serialized = serialize_asset(row)
        if row["pool_side"] == "start":
            start_total += 1
            if row["id"] not in paired_start_ids:
                start_pool.append(serialized)
        else:
            end_total += 1
            end_pool.append(serialized)
            end_pair_counts.setdefault(row["id"], 0)

    pairs: list[dict[str, Any]] = []
    for pr in pair_rows:
        s_row = pair_asset_map.get(pr["start_asset_id"])
        e_row = pair_asset_map.get(pr["end_asset_id"])
        if not s_row or not e_row:
            continue
        diff = _ratio_diff_pct(dict(s_row), dict(e_row))
        effective_instruction = str(pr.get("dataset_instruction") or "")
        pairs.append(
            {
                "id": pr["pair_id"],
                "pairNumber": pr["pair_number"],
                "pairIndex": int(pr["display_index"]),
                "startAsset": serialize_asset(s_row),
                "endAsset": serialize_asset(e_row),
                "instruction": effective_instruction or "",
                "ratioDiffPct": round(diff, 2),
                "ratioCompatible": diff <= ASPECT_TOLERANCE * 100.0,
                "createdAt": int(pr["pair_created_at"]),
                "sourceCollectionId": pr["owner_collection_id"],
                "sourceCollectionName": pr["source_collection_name"],
                "isInherited": bool(pr["is_inherited"]),
            }
        )

    end_used = sum(1 for row in end_pool if end_pair_counts.get(row["id"], 0) > 0)
    end_unused = len(end_pool) - end_used
    inherited_count = sum(1 for pr in pairs if pr["isInherited"])
    end_instructions = {
        str(r["asset_id"]): str(r["instruction"] or "")
        for r in conn.execute(
            "SELECT asset_id, instruction FROM i2i_end_instructions WHERE collection_id = ?",
            (collection_id,),
        ).fetchall()
    }

    return {
        "collection": serialize_collection(col, source_ids=source_ids),
        "isMerged": bool(source_ids) and not is_paired_pool_i2i,
        "linkedPoolI2i": is_paired_pool_i2i,
        "startPoolCollectionId": source_ids[0] if is_paired_pool_i2i else None,
        "endPoolCollectionId": source_ids[1] if is_paired_pool_i2i else None,
        "sourceCollectionIds": source_ids,
        "endInstructions": end_instructions,
        "startPool": start_pool,
        "endPool": end_pool,
        "pairs": pairs,
        "endPairCounts": end_pair_counts,
        "counts": {
            "startTotal": start_total,
            "endTotal": end_total,
            "startUnpaired": len(start_pool),
            "endUnpaired": end_unused,
            "endUsed": end_used,
            "endAvailable": len(end_pool),
            "paired": len(pairs),
            "ownPaired": len(pairs) - inherited_count,
            "inheritedPaired": inherited_count,
        },
    }


def list_pairing_projects() -> list[dict[str, Any]]:
    with get_conn() as conn:
        cols = conn.execute(
            """
            SELECT * FROM collections
            WHERE trashed = 0 AND dataset_type = 'i2i'
            ORDER BY created_at DESC
            """
        ).fetchall()
        projects: list[dict[str, Any]] = []
        for col in cols:
            cid = col["id"]
            st = _build_pairing_state(conn, cid)
            cover_url: str | None = None
            if st["pairs"]:
                cover_url = st["pairs"][0]["endAsset"]["thumbnailUrl"]
            elif st["startPool"]:
                cover_url = st["startPool"][0]["thumbnailUrl"]
            elif st["endPool"]:
                cover_url = st["endPool"][0]["thumbnailUrl"]
            projects.append(
                {
                    "collection": st["collection"],
                    "startPoolCount": st["counts"]["startTotal"],
                    "endPoolCount": st["counts"]["endTotal"],
                    "pairCount": st["counts"]["paired"],
                    "coverUrl": cover_url,
                }
            )
        return projects


def get_pairing_state(collection_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        return _build_pairing_state(conn, collection_id)


def add_pool_assets(collection_id: str, side: str, asset_ids: list[str]) -> dict[str, Any]:
    if side not in SIDES:
        raise ValueError("side 只能是 start 或 end")
    now_ms = int(time.time() * 1000)
    clean_ids = list(dict.fromkeys([aid for aid in asset_ids if aid]))

    with get_conn() as conn:
        assert_not_merged_collection(conn, collection_id)
        _ensure_i2i_collection(conn, collection_id)
        if clean_ids:
            placeholders = ",".join("?" for _ in clean_ids)
            valid_rows = conn.execute(
                f"""
                SELECT id FROM assets
                WHERE trashed = 0 AND kind = 'image' AND id IN ({placeholders})
                """,
                clean_ids,
            ).fetchall()
            valid_set = {r["id"] for r in valid_rows}
            for idx, aid in enumerate(clean_ids):
                if aid not in valid_set:
                    continue
                conn.execute(
                    """
                    INSERT OR IGNORE INTO i2i_pool_items (
                        id, collection_id, side, asset_id, added_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (f"pool_{uuid.uuid4().hex[:10]}", collection_id, side, aid, now_ms + idx),
                )
            touch_collections_updated_at(conn, [collection_id], ts_ms=now_ms)
        state = _build_pairing_state(conn, collection_id)
        pair_refs = list_pair_refs(conn, collection_id)

    event_bus.publish("pairing.updated", {"collectionId": collection_id, "pairs": pair_refs})
    return state


def add_pool_from_collection(
    collection_id: str, side: str, source_collection_id: str
) -> dict[str, Any]:
    if side not in SIDES:
        raise ValueError("side 只能是 start 或 end")
    with get_conn() as conn:
        src_col = conn.execute(
            "SELECT * FROM collections WHERE id = ? AND trashed = 0",
            (source_collection_id,),
        ).fetchone()
        if not src_col:
            raise KeyError(f"Source collection not found: {source_collection_id}")
        ids = dataset_service.get_descendant_collection_ids(conn, source_collection_id)
        placeholders = ",".join("?" for _ in ids)
        rows = conn.execute(
            f"""
            SELECT id FROM assets
            WHERE trashed = 0 AND kind = 'image' AND collection_id IN ({placeholders})
            ORDER BY created_at ASC
            """,
            ids,
        ).fetchall()
        asset_ids = [r["id"] for r in rows]

    return add_pool_assets(collection_id, side, asset_ids)


def remove_pool_asset(collection_id: str, side: str, asset_id: str) -> dict[str, Any]:
    if side not in SIDES:
        raise ValueError("side 只能是 start 或 end")
    col_name = "start_asset_id" if side == "start" else "end_asset_id"
    with get_conn() as conn:
        col = conn.execute(
            "SELECT id FROM collections WHERE id = ? AND trashed = 0",
            (collection_id,),
        ).fetchone()
        if not col:
            raise KeyError(f"Collection not found: {collection_id}")
        assert_not_merged_collection(conn, collection_id)
        in_pair = conn.execute(
            f"""
            SELECT ip.id FROM i2i_pairs ip
            JOIN assets sa ON sa.id = ip.start_asset_id
            JOIN assets ea ON ea.id = ip.end_asset_id
            WHERE ip.collection_id = ? AND ip.{col_name} = ?
              AND sa.trashed = 0 AND sa.kind = 'image'
              AND ea.trashed = 0 AND ea.kind = 'image'
            """,
            (collection_id, asset_id),
        ).fetchone()
        if in_pair:
            raise ValueError("该图片已配对，请先拆开配对再移出池子")
        conn.execute(
            "DELETE FROM i2i_pool_items WHERE collection_id = ? AND side = ? AND asset_id = ?",
            (collection_id, side, asset_id),
        )
        touch_collections_updated_at(conn, [collection_id])
        state = _build_pairing_state(conn, collection_id)
        pair_refs = list_pair_refs(conn, collection_id)

    event_bus.publish("pairing.updated", {"collectionId": collection_id, "pairs": pair_refs})
    return state


def create_pair(
    collection_id: str,
    start_asset_id: str,
    end_asset_id: str,
    instruction: str = "",
) -> dict[str, Any]:
    now_ms = int(time.time() * 1000)
    with get_conn() as conn:
        assert_not_merged_collection(conn, collection_id)
        _ensure_i2i_collection(conn, collection_id)
        start_row = conn.execute(
            "SELECT * FROM assets WHERE id = ? AND trashed = 0 AND kind = 'image'",
            (start_asset_id,),
        ).fetchone()
        end_row = conn.execute(
            "SELECT * FROM assets WHERE id = ? AND trashed = 0 AND kind = 'image'",
            (end_asset_id,),
        ).fetchone()
        if not start_row or not end_row:
            raise KeyError("Start 或 End 图片不存在或已进入回收站")

        dup_rows = conn.execute(
            """
            SELECT ip.id,
                   CASE
                     WHEN ea.id IS NOT NULL AND ea.trashed = 0 AND ea.kind = 'image'
                     THEN 1 ELSE 0
                   END AS end_active
            FROM i2i_pairs ip
            LEFT JOIN assets ea ON ea.id = ip.end_asset_id
            WHERE ip.collection_id = ? AND ip.start_asset_id = ?
            """,
            (collection_id, start_asset_id),
        ).fetchall()
        for dup in dup_rows:
            if int(dup["end_active"] or 0):
                raise ValueError("该 Start 已经配对，同一集合内每张 Start 只能使用一次")
            conn.execute("DELETE FROM i2i_pairs WHERE id = ?", (dup["id"],))

        source_ids = fetch_collection_source_ids(conn, collection_id)
        if len(source_ids) == 2:
            source_rows = conn.execute(
                "SELECT id, dataset_type FROM collections WHERE id IN (?, ?)",
                (source_ids[0], source_ids[1]),
            ).fetchall()
            if len(source_rows) == 2 and all(
                (r["dataset_type"] or "normal") == "normal" for r in source_rows
            ):
                if (
                    start_row["collection_id"] != source_ids[0]
                    or end_row["collection_id"] != source_ids[1]
                ):
                    raise ValueError(
                        "Start 必须来自关联的 Start 原图池集合，End 必须来自 End 目标池集合"
                    )

        diff = _ratio_diff_pct(dict(start_row), dict(end_row))
        if diff > ASPECT_TOLERANCE * 100.0:
            s_dims = start_row["dimensions"] or "?"
            e_dims = end_row["dimensions"] or "?"
            raise ValueError(
                f"长宽比相差超过 2%（{diff:.1f}%）：{s_dims} vs {e_dims}，请先裁切到同比例"
            )

        for side, aid in (("start", start_asset_id), ("end", end_asset_id)):
            conn.execute(
                """
                INSERT OR IGNORE INTO i2i_pool_items (
                    id, collection_id, side, asset_id, added_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (f"pool_{uuid.uuid4().hex[:10]}", collection_id, side, aid, now_ms),
            )

        max_row = conn.execute(
            "SELECT COALESCE(MAX(pair_index), 0) AS max_idx FROM i2i_pairs WHERE collection_id = ?",
            (collection_id,),
        ).fetchone()
        next_index = int(max_row["max_idx"] or 0) + 1
        pair_id = f"pair_{uuid.uuid4().hex[:10]}"
        clean_instruction = str(instruction or "").strip()
        try:
            conn.execute(
                """
                INSERT INTO i2i_pairs (
                    id, collection_id, pair_index, start_asset_id, end_asset_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    pair_id,
                    collection_id,
                    next_index,
                    start_asset_id,
                    end_asset_id,
                    now_ms,
                ),
            )
        except sqlite3.IntegrityError as exc:
            if "UNIQUE" in str(exc).upper():
                raise ValueError(
                    "该 Start 已经配对，同一集合内每张 Start 只能使用一次"
                ) from exc
            raise
        if clean_instruction:
            _upsert_end_instruction(
                conn, collection_id, end_asset_id, clean_instruction, now_ms
            )
        touch_collections_updated_at(conn, [collection_id], ts_ms=now_ms)
        state = _build_pairing_state(conn, collection_id)
        pair_refs = list_pair_refs(conn, collection_id)

    event_bus.publish("pairing.updated", {"collectionId": collection_id, "pairs": pair_refs})
    return {**state, "createdPairId": pair_id}


def update_pair(collection_id: str, pair_id: str, instruction: str) -> dict[str, Any]:
    with get_conn() as conn:
        assert_not_merged_collection(conn, collection_id)
        row = conn.execute(
            "SELECT id, end_asset_id FROM i2i_pairs WHERE id = ? AND collection_id = ?",
            (pair_id, collection_id),
        ).fetchone()
        if not row:
            raise KeyError(f"Pair not found: {pair_id}")
        clean_instruction = str(instruction or "").strip()
        now_ms = int(time.time() * 1000)
        _upsert_end_instruction(
            conn, collection_id, str(row["end_asset_id"]), clean_instruction, now_ms
        )
        touch_collections_updated_at(conn, [collection_id], ts_ms=now_ms)
        state = _build_pairing_state(conn, collection_id)
        pair_refs = list_pair_refs(conn, collection_id)

    event_bus.publish("pairing.updated", {"collectionId": collection_id, "pairs": pair_refs})
    return state


def delete_pair(collection_id: str, pair_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        assert_not_merged_collection(conn, collection_id)
        row = conn.execute(
            "SELECT id FROM i2i_pairs WHERE id = ? AND collection_id = ?",
            (pair_id, collection_id),
        ).fetchone()
        if not row:
            raise KeyError(f"Pair not found: {pair_id}")
        conn.execute(
            "DELETE FROM i2i_pairs WHERE id = ? AND collection_id = ?",
            (pair_id, collection_id),
        )
        touch_collections_updated_at(conn, [collection_id])
        state = _build_pairing_state(conn, collection_id)
        pair_refs = list_pair_refs(conn, collection_id)

    event_bus.publish("pairing.updated", {"collectionId": collection_id, "pairs": pair_refs})
    return state


def paste_pairs(collection_id: str, pairs: list[dict[str, Any]]) -> dict[str, Any]:
    clean_pairs: list[dict[str, str]] = []
    for item in pairs or []:
        start_id = str(item.get("startAssetId") or "").strip()
        end_id = str(item.get("endAssetId") or "").strip()
        if not start_id or not end_id:
            continue
        clean_pairs.append(
            {
                "startAssetId": start_id,
                "endAssetId": end_id,
                "instruction": str(item.get("instruction") or "").strip(),
            }
        )
    if not clean_pairs:
        raise ValueError("没有可粘贴的配对")

    with get_conn() as conn:
        col = conn.execute(
            "SELECT * FROM collections WHERE id = ? AND trashed = 0",
            (collection_id,),
        ).fetchone()
        if not col:
            raise KeyError(f"Collection not found: {collection_id}")
        assert_not_merged_collection(conn, collection_id)
        if (col["dataset_type"] or "normal") != "i2i":
            raise ValueError("只有 I2I 数据集可以粘贴配对")

        source_ids = list(
            dict.fromkeys(
                asset_id
                for pair in clean_pairs
                for asset_id in (pair["startAssetId"], pair["endAssetId"])
            )
        )
        placeholders = ",".join("?" for _ in source_ids)
        rows = conn.execute(
            f"""
            SELECT * FROM assets
            WHERE trashed = 0 AND kind = 'image' AND id IN ({placeholders})
            """,
            source_ids,
        ).fetchall()
        source_by_id = {r["id"]: dict(r) for r in rows}
        target_rows = conn.execute(
            "SELECT id, sha256 FROM assets WHERE trashed = 0 AND collection_id = ?",
            (collection_id,),
        ).fetchall()
        sha_to_id = {
            str(r["sha256"]): r["id"] for r in target_rows if r["sha256"]
        }

    missing_ids: list[str] = []
    missing_shas: set[str] = set()
    for pair in clean_pairs:
        for asset_id in (pair["startAssetId"], pair["endAssetId"]):
            row = source_by_id.get(asset_id)
            if not row:
                continue
            sha = str(row.get("sha256") or "")
            if sha and sha in sha_to_id:
                continue
            if sha and sha in missing_shas:
                continue
            if sha:
                missing_shas.add(sha)
            if asset_id not in missing_ids:
                missing_ids.append(asset_id)

    created_assets: list[dict[str, Any]] = []
    if missing_ids:
        copy_result = media_service.copy_assets_to_collection(
            missing_ids, collection_id, allow_i2i=True
        )
        created_assets = copy_result.get("assets", [])
        for asset in created_assets:
            sha = str(asset.get("sha256") or "")
            if sha:
                sha_to_id[sha] = asset["id"]

    now_ms = int(time.time() * 1000)
    created_pair_ids: list[str] = []
    skipped = 0
    failures: list[dict[str, Any]] = []
    with get_conn() as conn:
        conn.execute(
            """
            DELETE FROM i2i_pairs
            WHERE collection_id = ?
              AND id NOT IN (
                SELECT ip.id FROM i2i_pairs ip
                JOIN assets sa ON sa.id = ip.start_asset_id
                JOIN assets ea ON ea.id = ip.end_asset_id
                WHERE ip.collection_id = ?
                  AND sa.trashed = 0 AND sa.kind = 'image'
                  AND ea.trashed = 0 AND ea.kind = 'image'
              )
            """,
            (collection_id, collection_id),
        )
        existing_pairs = conn.execute(
            """
            SELECT ip.start_asset_id, ip.end_asset_id
            FROM i2i_pairs ip
            JOIN assets sa ON sa.id = ip.start_asset_id
            JOIN assets ea ON ea.id = ip.end_asset_id
            WHERE ip.collection_id = ?
              AND sa.trashed = 0 AND sa.kind = 'image'
              AND ea.trashed = 0 AND ea.kind = 'image'
            """,
            (collection_id,),
        ).fetchall()
        pair_by_start = {
            r["start_asset_id"]: r["end_asset_id"] for r in existing_pairs
        }
        max_row = conn.execute(
            "SELECT COALESCE(MAX(pair_index), 0) AS max_idx FROM i2i_pairs WHERE collection_id = ?",
            (collection_id,),
        ).fetchone()
        next_index = int(max_row["max_idx"] or 0)

        for index, pair in enumerate(clean_pairs, start=1):
            start_row = source_by_id.get(pair["startAssetId"])
            end_row = source_by_id.get(pair["endAssetId"])
            if not start_row or not end_row:
                failures.append(
                    {"index": index, "message": "Start 或 End 图片不存在或已进入回收站"}
                )
                continue
            start_sha = str(start_row.get("sha256") or "")
            end_sha = str(end_row.get("sha256") or "")
            target_start_id = sha_to_id.get(start_sha) if start_sha else None
            target_end_id = sha_to_id.get(end_sha) if end_sha else None
            if not target_start_id or not target_end_id:
                failures.append({"index": index, "message": "复制配对图片失败"})
                continue
            if target_start_id == target_end_id:
                failures.append(
                    {"index": index, "message": "Start 和 End 不能是同一张图片"}
                )
                continue
            if target_start_id in pair_by_start:
                if pair_by_start[target_start_id] == target_end_id:
                    skipped += 1
                else:
                    failures.append(
                        {
                            "index": index,
                            "message": "目标集合中该 Start 已配对到其他 End",
                        }
                    )
                continue
            ratio_diff = _ratio_diff_pct(start_row, end_row)
            if ratio_diff > ASPECT_TOLERANCE * 100.0:
                failures.append(
                    {
                        "index": index,
                        "message": f"长宽比相差超过 2%（{ratio_diff:.1f}%）",
                    }
                )
                continue

            for side, asset_id in (
                ("start", target_start_id),
                ("end", target_end_id),
            ):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO i2i_pool_items (
                        id, collection_id, side, asset_id, added_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        f"pool_{uuid.uuid4().hex[:10]}",
                        collection_id,
                        side,
                        asset_id,
                        now_ms + index,
                    ),
                )
            next_index += 1
            pair_id = f"pair_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO i2i_pairs (
                    id, collection_id, pair_index, start_asset_id, end_asset_id,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    pair_id,
                    collection_id,
                    next_index,
                    target_start_id,
                    target_end_id,
                    now_ms + index,
                ),
            )
            clean_instruction = str(pair.get("instruction") or "").strip()
            if clean_instruction:
                _upsert_end_instruction(
                    conn, collection_id, target_end_id, clean_instruction, now_ms + index
                )
            pair_by_start[target_start_id] = target_end_id
            created_pair_ids.append(pair_id)

        if created_pair_ids or skipped:
            touch_collections_updated_at(conn, [collection_id], ts_ms=now_ms)
        pair_refs = list_pair_refs(conn, collection_id)

    if created_pair_ids:
        event_bus.publish(
            "pairing.updated", {"collectionId": collection_id, "pairs": pair_refs}
        )
    return {
        "created": len(created_pair_ids),
        "skipped": skipped,
        "failures": failures,
        "createdAssets": created_assets,
        "pairRefs": pair_refs,
    }


def _list_asset_i2i_associations(
    conn, asset_id: str
) -> list[dict[str, Any]]:
    asset = conn.execute(
        "SELECT id, collection_id FROM assets WHERE id = ? AND trashed = 0",
        (asset_id,),
    ).fetchone()
    if not asset:
        raise KeyError(f"Asset not found: {asset_id}")
    asset_col_id = str(asset["collection_id"] or "")
    all_cols = conn.execute(
        "SELECT id, name, dataset_type, trashed, created_at FROM collections"
    ).fetchall()
    col_by_id = {str(r["id"]): dict(r) for r in all_cols}
    i2i_cols = [
        r
        for r in all_cols
        if not r["trashed"] and (r["dataset_type"] or "") == "i2i"
    ]
    sources_map = fetch_collection_sources_map(conn)
    own_end_pool_ids = {
        str(r["collection_id"])
        for r in conn.execute(
            "SELECT collection_id FROM i2i_pool_items WHERE asset_id = ? AND side = 'end'",
            (asset_id,),
        ).fetchall()
    }
    own_tags = {
        str(r["collection_id"]): str(r["instruction"] or "")
        for r in conn.execute(
            "SELECT collection_id, instruction FROM i2i_end_instructions WHERE asset_id = ?",
            (asset_id,),
        ).fetchall()
    }
    items: list[dict[str, Any]] = []
    for col in sorted(
        i2i_cols, key=lambda r: (int(r["created_at"] or 0), str(r["id"]))
    ):
        cid = str(col["id"])
        source_ids = sources_map.get(cid, [])
        is_paired_pool = len(source_ids) == 2 and all(
            sid in col_by_id
            and (col_by_id[sid].get("dataset_type") or "normal") == "normal"
            for sid in source_ids
        )
        # 动态关联/合并的 I2I 数据集只继承子数据集配对，不持有自己的打标数据。
        if source_ids and not is_paired_pool:
            continue
        pool_end = (
            asset_col_id == source_ids[1]
            if is_paired_pool
            else cid in own_end_pool_ids
        )
        pairs = dataset_service.resolve_i2i_pair_rows(conn, cid)
        end_pairs = [
            p for p in pairs if str(p["end_asset_id"]) == asset_id
        ]
        if not end_pairs and not pool_end:
            continue
        if cid in own_tags:
            instruction = own_tags[cid]
        else:
            instruction = ""
            for pair in end_pairs:
                candidate = str(pair.get("instruction") or "")
                if candidate.strip():
                    instruction = candidate
                    break
        items.append(
            {
                "collectionId": cid,
                "collectionName": str(col["name"] or ""),
                "instruction": instruction,
            }
        )
    return items


def list_asset_i2i_instructions(asset_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        return {"items": _list_asset_i2i_associations(conn, asset_id)}


def update_asset_i2i_instruction(
    asset_id: str, collection_id: str, instruction: str
) -> dict[str, Any]:
    clean = str(instruction or "")
    now_ms = int(time.time() * 1000)
    with get_conn() as conn:
        items = _list_asset_i2i_associations(conn, asset_id)
        if not any(item["collectionId"] == collection_id for item in items):
            raise ValueError("该图像不是该 I2I 数据集的 End 目标图")
        _upsert_end_instruction(
            conn, collection_id, asset_id, clean, now_ms
        )
        touch_collections_updated_at(conn, [collection_id], ts_ms=now_ms)
        updated_items = _list_asset_i2i_associations(conn, asset_id)
        pair_refs = list_pair_refs(conn, collection_id)
    event_bus.publish(
        "pairing.updated", {"collectionId": collection_id, "pairs": pair_refs}
    )
    return {"items": updated_items, "collectionId": collection_id}
