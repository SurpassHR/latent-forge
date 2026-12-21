"""Rebuild the decensor / rick_morty workspaces from ``data/raw``.

The workspaces were deleted, so this recreates one workspace per dataset family
and imports the matching raw folders into it. Idempotent: a workspace whose name
already exists is reused, and folders already imported are skipped by the import
service.

Usage::

    python scripts/rebuild_workspaces.py --dry-run
    python scripts/rebuild_workspaces.py --execute
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend import workspaces as ws_registry  # noqa: E402
from backend.config import get_data_dir  # noqa: E402
from backend.services import import_service  # noqa: E402

# workspace name -> raw folder names to import into it
PLAN: dict[str, list[str]] = {
    "decensor": [
        "decensor_moss_edit",
        "decensor_moss_edit_v2",
        "decensor_sample_refs",
        # i2i patch packs: these feed the nested *_i2i / *_uncensored sub-collections
        # that were empty after the first import pass.
        "3d_patch",
        "doujin_patch",
        "illustration_patch",
        "real_patch",
    ],
    "rick_morty": [
        "rickmorty_style_edit_v1_flow_targets",
        "rickmorty_style_edit_v1_start",
        "rickmorty_style_holdout_v1",
    ],
    # The remaining datasets were living in the shared primary workspace and were
    # lost with it. Each gets its own workspace so nothing stays unaccounted for.
    "a2r_v3": ["a2r_v3"],
    "aqua_crying_meme": ["aqua_crying_meme"],
    "aqua_screaming_meme": ["aqua_screaming_meme"],
    "butakoma_300g_style_v1": ["butakoma_300g_style_v1"],
    "gonggong_ill_v2": ["gonggong_ill_v2"],
    "honoka_v1_patch": ["honoka_v1_patch"],
    "ps2_style": ["ps2_style"],
}


def _ensure_workspace(name: str) -> dict[str, Any]:
    for entry in ws_registry.list_workspaces():
        if entry["name"] == name:
            return entry
    return ws_registry.add_workspace(name)


def run(*, dry_run: bool) -> int:
    scan = import_service.scan_sources()
    available = {
        (item.get("kind"), item.get("name")): item for item in scan.get("folders", [])
    }
    total_assets = 0
    for ws_name, folder_names in PLAN.items():
        print(f"== {ws_name}")
        if dry_run:
            for folder in folder_names:
                key = ("raw", folder)
                found = available.get(key)
                path = found.get("path") if found else None
                print(f"   [dry] raw/{folder} -> {'OK' if found else 'MISSING'} {path or ''}")
            continue

        entry = _ensure_workspace(ws_name)
        token = ws_registry.set_active_workspace(entry["id"])
        try:
            sources = [
                {"kind": "raw", "name": folder, "targetName": folder}
                for folder in folder_names
                if ("raw", folder) in available
            ]
            missing = [f for f in folder_names if ("raw", f) not in available]
            for folder in missing:
                print(f"   skip (missing): raw/{folder}")
            if not sources:
                print("   nothing to import")
                continue
            result = import_service.execute_import(sources=sources)
            total_assets += int(result.get("assetsImported") or 0)
            print(
                f"   imported {result.get('assetsImported', 0)} assets into "
                f"{result.get('collectionsCreated', 0)} collections "
                f"(skipped {result.get('skippedFiles', 0)})"
            )
        finally:
            ws_registry.set_active_workspace(token)
    if not dry_run:
        print(f"total assets imported: {total_assets}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true")
    group.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    return run(dry_run=args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())