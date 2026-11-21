"""Quota curation: turn a raw folder into a training set of the chosen shape.

Booru tags and the reviewer's ``labels.json`` are two sources for the same three
dimensions (framing / angle / background). Rare buckets are filled first: full
body and back views are the scarcest shots in an anime episode and the ones a
character LoRA misses most, so a flat 35/35/20/10 split must not let the
plentiful close-ups eat their slots.

Surplus is *not* thrown away: images that pass every filter but lose the quota
race go to ``_reserve/`` (recoverable, and invisible to :func:`ldp.build`), while
real rejects go to ``_rejected/`` exactly like the studio's ✕ button does.
"""

from __future__ import annotations

import json
import shutil

from pathlib import Path

from PIL import Image

from . import labels as labels_mod

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

DEFAULT_QUOTAS = {
    "framing": {"full_body": 0.35, "upper_body": 0.35, "close_up": 0.20, "back": 0.10},
    "angle": {"front": 0.45, "three_quarter": 0.30, "profile": 0.15, "back": 0.10},
    "background": {"scene": 0.70, "sky": 0.20, "simple": 0.10},
}

FRAMING_TAGS = {
    "full_body": {"full_body"},
    "upper_body": {"upper_body", "cowboy_shot"},
    "close_up": {"portrait", "close-up"},
    "back": {"from_behind"},
}
ANGLE_TAGS = {
    "profile": {"from_side", "profile"},
    "three_quarter": {"three_quarter_view"},
    "back": {"from_behind"},
}
BACKGROUND_TAGS = {
    "simple": {"white_background", "simple_background", "transparent_background",
               "grey_background", "gradient_background"},
    "sky": {"sky", "blue_sky", "cloud", "clouds"},
}


# ----------------------------------------------------------------- helpers
def _images(raw_dir: Path) -> list[Path]:
    return sorted(p for p in raw_dir.iterdir()
                  if p.is_file() and p.suffix.lower() in IMAGE_EXTS)


def _meta(raw_dir: Path) -> dict[str, dict]:
    path = raw_dir / "meta.jsonl"
    rows: dict[str, dict] = {}
    if path.exists():
        with path.open() as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if row.get("file"):
                    rows[row["file"]] = row
    return rows


def _size(path: Path, row: dict) -> tuple[int, int]:
    width, height = int(row.get("width") or 0), int(row.get("height") or 0)
    if width and height:
        return width, height
    try:
        with Image.open(path) as im:
            return im.size
    except Exception:  # noqa: BLE001 - a broken file is a finding, not a crash
        return 0, 0


def _from_tags(tags: set[str], table: dict[str, set[str]], default: str) -> str:
    for bucket, names in table.items():
        if tags & names:
            return bucket
    return default


def resolve_label(file: str, row: dict, store: dict) -> dict:
    """Reviewer labels win; booru tags fill the gaps; angle defaults to front."""
    entry = store.get(file) or {}
    tags = {t.lower() for t in (row.get("tags") or [])}
    framing = entry.get("framing") or _from_tags(tags, FRAMING_TAGS, "unknown")
    if framing == "unknown" and "from_behind" in tags:
        framing = "back"
    angle = entry.get("angle") or _from_tags(tags, ANGLE_TAGS, "front")
    background = entry.get("background") or _from_tags(tags, BACKGROUND_TAGS, "scene")
    return {"framing": framing, "angle": angle, "background": background,
            "verdict": entry.get("verdict") or "keep"}


def _caps(target: int, quotas: dict | None) -> dict[str, dict[str, int]]:
    quotas = quotas or DEFAULT_QUOTAS
    return {dim: {b: max(1, round(frac * target)) for b, frac in buckets.items()}
            for dim, buckets in quotas.items()}


def _episode_of(row: dict, name: str) -> int | None:
    if isinstance(row.get("episode"), int):
        return row["episode"]
    digits = "".join(ch if ch.isdigit() else " " for ch in name).split()
    return int(digits[0]) if digits else None


def _enforced(entries: list[dict], caps: dict) -> dict[str, bool]:
    """A dimension with a single bucket present carries no quota information."""
    return {dim: len({e["label"].get(dim) for e in entries} & set(buckets)) >= 2
            for dim, buckets in caps.items()}


# ------------------------------------------------------------------ plan
def plan(raw_dir: Path, *, target: int = 40, require_tags: list[str] | None = None,
         reject_tags: list[str] | None = None, rejected: list[str] | None = None,
         min_short_edge: int = 768, max_aspect: float = 2.2,
         quotas: dict | None = None, max_per_episode: int = 0,
         labels: dict | None = None) -> dict:
    """Pick ``target`` images into the quota shape; classify everything else."""
    if target < 1:
        raise ValueError("target 至少为 1")
    store = labels if labels is not None else labels_mod.load(raw_dir)
    meta = _meta(raw_dir)
    require = {t.lower() for t in (require_tags or [])}
    forbid = {t.lower() for t in (reject_tags or [])}
    named = set(rejected or [])
    caps = _caps(target, quotas)
    floor = 1.0 / max_aspect

    entries, rejects, reserved = [], [], []
    for path in _images(raw_dir):
        row = meta.get(path.name, {})
        width, height = _size(path, row)
        tags = {t.lower() for t in (row.get("tags") or [])}
        label = resolve_label(path.name, row, store)
        short = min(width, height)
        aspect = (width / height) if height else 0.0
        entry = {"file": path.name, "path": path, "label": label, "short": short,
                 "episode": _episode_of(row, path.name), "tags": tags}

        reason = ""
        if not width or not height:
            reason = "unreadable"
        elif path.name in named:
            reason = "review_reject"
        elif short < min_short_edge:
            reason = "too_small"
        elif aspect and not (floor <= aspect <= max_aspect):
            reason = "aspect"
        elif label["verdict"] == "reject":
            reason = "labeled_reject"
        elif forbid & tags:
            reason = "tag_reject"
        elif require and not require <= tags:
            reason = "tag_missing"

        if reason:
            rejects.append({"file": path.name, "reason": reason})
        elif label["verdict"] == "unsure":
            reserved.append({"file": path.name, "reason": "unsure"})
        else:
            entries.append(entry)

    enforced = _enforced(entries, caps)
    selected: list[dict] = []
    counts = {dim: {b: 0 for b in buckets} for dim, buckets in caps.items()}
    per_episode: dict[int, int] = {}
    notes: list[str] = []
    if not any(enforced.values()):
        notes.append("没有可用的构图/角度/背景标签：只按尺寸挑选，配额仅作报告")

    def episode_full(entry: dict) -> bool:
        if not max_per_episode or entry["episode"] is None:
            return False
        return per_episode.get(entry["episode"], 0) >= max_per_episode

    def over_cap(entry: dict) -> bool:
        for dim, buckets in caps.items():
            if not enforced[dim]:
                continue
            bucket = entry["label"].get(dim)
            if bucket in buckets and counts[dim][bucket] >= buckets[bucket]:
                return True
        return False

    def take(entry: dict) -> None:
        selected.append(entry)
        for dim, buckets in caps.items():
            bucket = entry["label"].get(dim)
            if bucket in buckets:
                counts[dim][bucket] += 1
        if entry["episode"] is not None:
            per_episode[entry["episode"]] = per_episode.get(entry["episode"], 0) + 1

    pool = list(entries)

    def pick(predicate) -> dict | None:
        """Best remaining candidate for a bucket: biggest pixels, stable name."""
        best, best_key = None, None
        for entry in pool:
            if episode_full(entry) or over_cap(entry) or not predicate(entry):
                continue
            key = (entry["short"], [-ord(c) for c in entry["file"]])
            if best_key is None or key > best_key:
                best, best_key = entry, key
        return best

    # phase 1: scarcest buckets first, never exceeding any enforced cap
    buckets = [(caps[dim][b], dim, b) for dim in caps if enforced[dim] for b in caps[dim]]
    for _cap, dim, bucket in sorted(buckets):
        while len(selected) < target:
            entry = pick(lambda e, d=dim, b=bucket: e["label"].get(d) == b)
            if entry is None:
                break
            take(entry)
            pool.remove(entry)

    # phase 2: fill what is left from any bucket that still has room
    while len(selected) < target:
        entry = pick(lambda _e: True)
        if entry is None:
            break
        take(entry)
        pool.remove(entry)
    if selected and len(selected) < target:
        notes.append(f"候选不足以填满目标：只选出 {len(selected)} 张")

    for entry in pool:
        reserved.append({"file": entry["file"], "reason": "surplus"})

    gaps = {dim: {b: caps[dim][b] - counts[dim][b] for b in buckets_}
            for dim, buckets_ in caps.items()}
    report = {
        "target": target, "candidates": len(_images(raw_dir)),
        "selected": [e["file"] for e in selected],
        "rejected": rejects, "reserved": reserved,
        "counts": counts, "quotas": caps, "gaps": gaps,
        "enforced": enforced,
        "per_episode": {str(k): v for k, v in sorted(per_episode.items())},
        "notes": notes,
    }
    report["report_md"] = render_markdown(raw_dir.name, report)
    return report


def render_markdown(name: str, report: dict) -> str:
    lines = [f"# 训练集挑选报告 — {name}", "",
             f"- 目标张数：**{report['target']}**；候选 {report['candidates']} 张；"
             f"入选 **{len(report['selected'])}** 张",
             f"- 淘汰 {len(report['rejected'])} 张，留用 {len(report['reserved'])} 张（`_reserve/`）", ""]
    for dim, buckets in report["counts"].items():
        flag = "" if report["enforced"].get(dim, True) else "（无标签差异，仅报告）"
        cells = " · ".join(f"{b} {n}/{report['quotas'].get(dim, {}).get(b, '-')}"
                           for b, n in buckets.items() if n or b != "unknown")
        lines.append(f"- **{dim}**{flag}：{cells}")
    gaps = [(dim, b, n) for dim, buckets in report["gaps"].items()
            for b, n in buckets.items() if n > 0]
    if gaps:
        lines += ["", "## 缺口（差多少张）", ""]
        lines += [f"- {dim}.{b}：还差 {n} 张" for dim, b, n in gaps]
    if report["per_episode"]:
        lines += ["", "## 每集占用", ""]
        lines += [f"- 第 {ep} 集：{n} 张" for ep, n in report["per_episode"].items()]
    if report["notes"]:
        lines += ["", "## 说明", ""] + [f"- {n}" for n in report["notes"]]
    if report["rejected"]:
        by_reason: dict[str, list[str]] = {}
        for row in report["rejected"]:
            by_reason.setdefault(row["reason"], []).append(row["file"])
        lines += ["", "## 淘汰原因", ""]
        lines += [f"- {reason}：{len(files)} 张（{', '.join(files[:6])}"
                  f"{' …' if len(files) > 6 else ''}）" for reason, files in by_reason.items()]
    if report["reserved"]:
        by_reason = {}
        for row in report["reserved"]:
            by_reason.setdefault(row["reason"], []).append(row["file"])
        lines += ["", "## 留用（未进数据集，可随时捞回）", ""]
        lines += [f"- {reason}：{len(files)} 张" for reason, files in by_reason.items()]
    return "\n".join(lines) + "\n"


def _move(raw_dir: Path, sub: str, files: list[str]) -> list[str]:
    if not files:
        return []
    target = raw_dir / sub
    target.mkdir(exist_ok=True)
    moved = []
    for name in files:
        src = raw_dir / name
        if not src.exists():
            continue
        dst = target / name
        n = 1
        while dst.exists():
            dst = target / f"{src.stem}_{n}{src.suffix}"
            n += 1
        shutil.move(str(src), str(dst))
        moved.append(name)
    return moved


def curate(raw_dir: Path, *, dry_run: bool = False, **kwargs) -> dict:
    """Plan, then move rejects to ``_rejected/`` and surplus to ``_reserve/``."""
    report = plan(raw_dir, **kwargs)
    report["moved"] = []
    report["reserved_moved"] = []
    if not dry_run:
        report["moved"] = _move(raw_dir, "_rejected",
                                [r["file"] for r in report["rejected"]])
        report["reserved_moved"] = _move(raw_dir, "_reserve",
                                         [r["file"] for r in report["reserved"]])
        (raw_dir / "curate_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2))
        (raw_dir / "curate_report.md").write_text(report["report_md"])
    report["dry_run"] = dry_run
    return report
