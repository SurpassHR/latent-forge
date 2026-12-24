"""Copy-split existing I2I collections into Start/End normal collections.

For each active I2I collection with pairs, create two NEW normal collections
(``<base>_start`` and ``<base>_end``) under the same parent:

- Start pool: copies every unique pair Start asset.
- End pool: copies every unique pair End asset and sets its caption to the pair
  instruction (caption_status=done).

Existing I2I collections and their assets/pairs are only read, never modified.
I2I collections without pairs are listed and skipped.

Usage:
  .venv/bin/python scripts/split_i2i_to_normal_pools.py --dry-run
  .venv/bin/python scripts/split_i2i_to_normal_pools.py --apply
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any

import requests

REPO = Path(__file__).resolve().parents[1]
DEFAULT_WORKSPACE = "ws-decensor-fedf62"
DEFAULT_API = "http://127.0.0.1:8000"


def resolve_db(workspace: str) -> Path:
    path = REPO / "data" / "workspace" / workspace / "workspace.sqlite3"
    if not path.is_file():
        raise SystemExit(f"workspace database not found: {path}")
    return path


def load_inventory(db_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        collections = con.execute(
            "SELECT id, name, parent_id, dataset_type, trashed FROM collections"
        ).fetchall()
        existing_names = {str(r["name"]) for r in collections}
        i2i_rows = [
            r
            for r in collections
            if not r["trashed"] and r["dataset_type"] == "i2i"
        ]
        i2i_rows.sort(key=lambda r: str(r["name"]))
        ready: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for col in i2i_rows:
            pairs = con.execute(
                """
                SELECT ip.pair_index, ip.start_asset_id, ip.end_asset_id,
                       COALESCE(ei.instruction, '') AS instruction,
                       sa.title AS start_title, ea.title AS end_title,
                       sa.sha256 AS start_sha, ea.sha256 AS end_sha
                FROM i2i_pairs ip
                LEFT JOIN i2i_end_instructions ei
                  ON ei.collection_id = ip.collection_id AND ei.asset_id = ip.end_asset_id
                JOIN assets sa ON sa.id = ip.start_asset_id
                JOIN assets ea ON ea.id = ip.end_asset_id
                WHERE ip.collection_id = ? AND sa.trashed = 0 AND ea.trashed = 0
                ORDER BY ip.pair_index ASC, ip.created_at ASC
                """,
                (col["id"],),
            ).fetchall()
            if not pairs:
                skipped.append(
                    {
                        "id": col["id"],
                        "name": col["name"],
                        "reason": "no pairs",
                    }
                )
                continue
            start_ids: list[str] = []
            end_ids: list[str] = []
            start_shas: list[str] = []
            end_shas: list[str] = []
            instruction_by_end_sha: dict[str, str] = {}
            for pair in pairs:
                if pair["start_asset_id"] not in start_ids:
                    start_ids.append(pair["start_asset_id"])
                if pair["end_asset_id"] not in end_ids:
                    end_ids.append(pair["end_asset_id"])
                if pair["start_sha"] and pair["start_sha"] not in start_shas:
                    start_shas.append(str(pair["start_sha"]))
                if pair["end_sha"] and pair["end_sha"] not in end_shas:
                    end_shas.append(str(pair["end_sha"]))
                instruction = str(pair["instruction"] or "").strip()
                if pair["end_sha"]:
                    instruction_by_end_sha[str(pair["end_sha"])] = instruction
            base = col["name"][:-4] if col["name"].endswith("_i2i") else col["name"]
            ready.append(
                {
                    "source_id": col["id"],
                    "source_name": col["name"],
                    "parent_id": col["parent_id"],
                    "base": base,
                    "start_name": f"{base}_start",
                    "end_name": f"{base}_end",
                    "pair_count": len(pairs),
                    "start_ids": start_ids,
                    "end_ids": end_ids,
                    "start_shas": set(start_shas),
                    "end_shas": set(end_shas),
                    "instruction_by_end_sha": instruction_by_end_sha,
                    "existing_names": existing_names,
                }
            )
        return ready, skipped
    finally:
        con.close()


def unique_name(base: str, existing: set[str]) -> str:
    if base not in existing:
        existing.add(base)
        return base
    index = 2
    while f"{base}_{index}" in existing:
        index += 1
    name = f"{base}_{index}"
    existing.add(name)
    return name


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=DEFAULT_WORKSPACE)
    parser.add_argument("--api", default=DEFAULT_API)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--report", default="")
    args = parser.parse_args()
    if not (args.dry_run or args.apply):
        parser.error("pass --dry-run or --apply")
    if args.dry_run and args.apply:
        parser.error("use either --dry-run or --apply")

    db_path = resolve_db(args.workspace)
    ready, skipped = load_inventory(db_path)
    api = args.api.rstrip("/")
    headers = {"X-Workspace-Id": args.workspace}
    report: list[dict[str, Any]] = []

    print(f"workspace: {args.workspace}")
    print(f"i2i collections with pairs: {len(ready)}")
    print(f"i2i collections skipped (no pairs): {len(skipped)}")
    for item in skipped:
        print(f"  SKIP {item['id']} {item['name']} ({item['reason']})")

    for item in ready:
        start_name = item["start_name"]
        end_name = item["end_name"]
        print(
            f"  {item['source_id']} {item['source_name']} -> "
            f"{start_name} ({len(item['start_ids'])} start), "
            f"{end_name} ({len(item['end_ids'])} end, "
            f"{sum(1 for x in item['instruction_by_end_sha'].values() if x)} instructions)"
        )
        if args.dry_run:
            continue

        def find_reusable(name: str, expected_shas: set[str]) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
            con = sqlite3.connect(db_path)
            con.row_factory = sqlite3.Row
            try:
                row = con.execute(
                    "SELECT * FROM collections WHERE name = ? AND trashed = 0",
                    (name,),
                ).fetchone()
            finally:
                con.close()
            if not row:
                return None
            if (
                row["dataset_type"] != "normal"
                or row["parent_id"] != item["parent_id"]
            ):
                raise RuntimeError(f"existing collection {name} has different parent/type")
            res = requests.get(
                f"{api}/api/assets",
                headers=headers,
                params={"collectionId": row["id"]},
                timeout=60,
            )
            res.raise_for_status()
            assets = [
                a
                for a in res.json()
                if str(a.get("collectionId") or "") == str(row["id"])
            ]
            if len(assets) != len(expected_shas) or {
                str(a.get("sha256") or "") for a in assets
            } != expected_shas:
                raise RuntimeError(f"existing collection {name} has different assets")
            return dict(row), assets

        def create_collection(name: str) -> dict[str, Any]:
            res = requests.post(
                f"{api}/api/collections",
                headers=headers,
                json={
                    "name": name,
                    "parentId": item["parent_id"],
                    "datasetType": "normal",
                },
                timeout=60,
            )
            res.raise_for_status()
            return res.json()

        def copy_assets(asset_ids: list[str], collection_id: str) -> list[dict[str, Any]]:
            res = requests.post(
                f"{api}/api/assets/copy",
                headers=headers,
                json={"assetIds": asset_ids, "collectionId": collection_id},
                timeout=300,
            )
            res.raise_for_status()
            payload = res.json()
            created = payload.get("assets") or []
            if payload.get("skipped") or len(created) != len(asset_ids):
                raise RuntimeError(
                    f"copy mismatch for {collection_id}: "
                    f"expected {len(asset_ids)}, got {len(created)}, skipped={payload.get('skipped')}"
                )
            return created

        def ensure_collection(
            name: str, expected_shas: set[str], asset_ids: list[str]
        ) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
            reusable = find_reusable(name, expected_shas)
            if reusable is not None:
                return reusable[0], reusable[1], True
            col = create_collection(name)
            assets = copy_assets(asset_ids, col["id"])
            return col, assets, False

        start_col, start_assets, start_reused = ensure_collection(
            item["start_name"], item["start_shas"], item["start_ids"]
        )
        end_col, end_assets, end_reused = ensure_collection(
            item["end_name"], item["end_shas"], item["end_ids"]
        )

        captioned = 0
        for asset in end_assets:
            instruction = item["instruction_by_end_sha"].get(
                str(asset.get("sha256") or ""), ""
            )
            if not instruction or str(asset.get("caption") or "") == instruction:
                continue
            res = requests.patch(
                f"{api}/api/assets/{asset['id']}",
                headers=headers,
                json={"caption": instruction},
                timeout=60,
            )
            res.raise_for_status()
            captioned += 1

        entry = {
            "source_id": item["source_id"],
            "source_name": item["source_name"],
            "pair_count": item["pair_count"],
            "start_collection": {
                "id": start_col["id"],
                "name": start_col["name"],
                "assets": len(start_assets),
                "reused": start_reused,
            },
            "end_collection": {
                "id": end_col["id"],
                "name": end_col["name"],
                "assets": len(end_assets),
                "captioned": captioned,
                "reused": end_reused,
            },
        }
        report.append(entry)
        print(
            f"    {'reused' if start_reused else 'created'} start={start_col['id']} "
            f"{'reused' if end_reused else 'created'} end={end_col['id']} "
            f"captioned={captioned}",
            flush=True,
        )

    if args.report:
        Path(args.report).write_text(
            json.dumps(
                {"ready": [r for r in report] if args.apply else [], "skipped": skipped},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print("report:", args.report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
