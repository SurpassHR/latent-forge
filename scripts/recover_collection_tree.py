"""Recover the pre-deletion collection tree from the agent transcript.

The workspace DBs were deleted, but the session log still contains the full
``collections`` dump printed earlier. This extracts every collection row and
writes it to data/workspace/migrations/recovered_collection_tree.json.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

TRANSCRIPT = Path(
    "/Users/xmsthc/.gemini/antigravity/brain/"
    "e24e48ea-6b50-468e-9ab7-33039602dd33/.system_generated/steps/1344/output.txt"
)
OUT = Path(
    "/Users/xmsthc/Projects/Code/latent-forge/data/workspace/migrations/"
    "recovered_collection_tree.json"
)

# Matches the dict repr printed by the earlier DB dump, tolerating escaped
# quotes inside the JSONL envelope.
PAT = re.compile(
    r"\{'id': '(col-[a-z0-9]+)', 'name': '([A-Za-z0-9_]+)', "
    r"'parent_id': (?:'(col-[a-z0-9]+)'|None), 'dataset_type': '([a-z0-9_]+)'"
)


def main() -> int:
    text = TRANSCRIPT.read_text(errors="ignore")
    found: dict[str, dict[str, str | None]] = {}
    for match in PAT.finditer(text):
        cid, name, parent, dtype = match.groups()
        found[cid] = {"id": cid, "name": name, "parent": parent, "type": dtype}
    rows = sorted(found.values(), key=lambda c: (c["parent"] or "", c["name"]))
    OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"recovered {len(rows)} collections -> {OUT}")
    for c in rows:
        print(f"  {c['parent'] or 'ROOT':<16} {c['name']:<46} {c['type']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())