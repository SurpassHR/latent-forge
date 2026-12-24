"""Rebuild i2i ``start`` images from their ``end`` images with Mask Desk.

Supports two censoring styles, auto-detected from the original ``start`` vs
``end`` diff:

- ``mosaic``: block mosaic over the same polygon regions; emits frontend
  ``MaskEffect`` brush entries (``type: mosaic``, ``mode: brush``).
- ``bar``: solid white/black rotated line bars; emits backend ``bar`` polygon
  regions and frontend ``MaskEffect`` line entries (``type: bar``, ``mode: line``).

For every pair in an i2i collection the script:
1. Diffs the original ``start`` (``orig_path``) against ``end``.
2. Renders the detected censoring over ``end`` through a Mask Desk session.
3. Converts the regions into frontend-compatible ``MaskEffect`` entries so the
   asset stays editable in AssetEditor / 遮一下.
4. Uploads the new masked image + ``maskData`` + ``maskBase`` (clean ``end``) to
   ``POST /api/assets/{start_id}/mask``. ``orig_path`` is preserved.

Usage:
  .venv/bin/python scripts/rebuild_mosaic_starts.py --dry-run
  .venv/bin/python scripts/rebuild_mosaic_starts.py --apply
  .venv/bin/python scripts/rebuild_mosaic_starts.py --collection doujin_white_bar_i2i_editable --apply
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import requests
from PIL import Image

REPO = Path(__file__).resolve().parents[1]
DEFAULT_WORKSPACE = "ws-decensor-fedf62"
DEFAULT_COLLECTION = "doujin_mosaic_i2i_editable"
DEFAULT_API = "http://127.0.0.1:8000"
DEFAULT_MAX_DIMENSION = 1600
BLOCKS_PER_SHORT_SIDE = 70.0
DIFF_THRESHOLD = 8
MIN_CONTOUR_AREA_RATIO = 0.15

BAR_DIFF_THRESHOLD = 25
BAR_MIN_AREA = 150
BAR_MIN_THICKNESS = 4.0
BAR_MIN_ASPECT = 1.5
BAR_MIN_FILL = 0.7
WHITE = "#ffffff"
BLACK = "#000000"


def preview_dims(width: int, height: int, max_dimension: int) -> tuple[int, int]:
    scale = min(1.0, max_dimension / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def resolve_collection(conn: sqlite3.Connection, value: str) -> str:
    row = conn.execute(
        "SELECT id FROM collections WHERE id = ? OR name = ? ORDER BY trashed ASC LIMIT 1",
        (value, value),
    ).fetchone()
    if not row:
        raise SystemExit(f"collection not found: {value}")
    return str(row["id"])


def load_pairs(db_path: Path, collection: str, pair_index: int) -> list[dict[str, Any]]:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    try:
        collection_id = resolve_collection(con, collection)
        sql = """
            SELECT p.pair_index, COALESCE(ei.instruction, '') AS instruction,
                   s.id AS start_id, s.title AS start_title, s.orig_path AS start_path,
                   e.id AS end_id, e.title AS end_title, e.current_path AS end_path
            FROM i2i_pairs p
            LEFT JOIN i2i_end_instructions ei
              ON ei.collection_id = p.collection_id AND ei.asset_id = p.end_asset_id
            JOIN assets s ON s.id = p.start_asset_id
            JOIN assets e ON e.id = p.end_asset_id
            WHERE p.collection_id = ?
        """
        params: list[Any] = [collection_id]
        if pair_index:
            sql += " AND p.pair_index = ?"
            params.append(pair_index)
        sql += " ORDER BY p.pair_index"
        return [dict(r) for r in con.execute(sql, params).fetchall()]
    finally:
        con.close()


def detect_bar_style(start_arr: np.ndarray, end_arr: np.ndarray) -> tuple[bool, str] | None:
    diff_mask = np.abs(start_arr - end_arr).max(2) > BAR_DIFF_THRESHOLD
    total = int(diff_mask.sum())
    if total == 0:
        return None
    white_frac = float((diff_mask & (start_arr.min(2) > 245)).sum()) / total
    black_frac = float((diff_mask & (start_arr.max(2) < 15)).sum()) / total
    if max(white_frac, black_frac) < 0.6:
        return None
    return (white_frac >= black_frac), (WHITE if white_frac >= black_frac else BLACK)


def detect_bars(
    start_arr: np.ndarray, end_arr: np.ndarray, is_white: bool, color: str
) -> list[dict[str, Any]]:
    diff = np.abs(start_arr - end_arr).max(2)
    color_mask = start_arr.min(2) > 245 if is_white else start_arr.max(2) < 15
    mask = ((diff > BAR_DIFF_THRESHOLD) & color_mask).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    bars: list[dict[str, Any]] = []
    for label in range(1, count):
        area = int(stats[label, cv2.CC_STAT_AREA])
        if area < BAR_MIN_AREA:
            continue
        ys, xs = np.where(labels == label)
        points = np.stack([xs, ys], 1).astype(np.float32)
        rect = cv2.minAreaRect(points)
        box = cv2.boxPoints(rect).astype(np.float32)
        edge0 = box[1] - box[0]
        edge1 = box[2] - box[1]
        len0 = float(np.hypot(*edge0))
        len1 = float(np.hypot(*edge1))
        if len0 >= len1:
            major_edge, length, thickness = edge0, len0, len1
        else:
            major_edge, length, thickness = edge1, len1, len0
        if thickness < BAR_MIN_THICKNESS or length / max(thickness, 1e-6) < BAR_MIN_ASPECT:
            continue
        if area / max(length * thickness, 1.0) < BAR_MIN_FILL:
            continue
        major = major_edge / max(len0 if len0 >= len1 else len1, 1e-6)
        center = box.mean(axis=0)
        start = center - major * (length / 2.0)
        end = center + major * (length / 2.0)
        bars.append(
            {
                "corners": box.tolist(),
                "center": [float(center[0]), float(center[1])],
                "start": [float(start[0]), float(start[1])],
                "end": [float(end[0]), float(end[1])],
                "length": length,
                "thickness": thickness,
                "angle": math.atan2(float(major[1]), float(major[0])),
                "color": color,
            }
        )
    return bars


def build_regions(
    diff_mask: np.ndarray, preview_w: int, preview_h: int, block_size: float
) -> list[dict[str, Any]]:
    height, width = diff_mask.shape
    sx = preview_w / width
    sy = preview_h / height
    mask = (diff_mask > DIFF_THRESHOLD).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_area = block_size * block_size * MIN_CONTOUR_AREA_RATIO
    regions: list[dict[str, Any]] = []
    for contour in contours:
        if cv2.contourArea(contour) < min_area:
            continue
        approx = cv2.approxPolyDP(contour, 1.0, True).reshape(-1, 2)
        if len(approx) < 3:
            continue
        points = [
            [round(float(x) * sx, 2), round(float(y) * sy, 2)]
            for x, y in approx
        ]
        regions.append(
            {"mode": "mosaic", "shape": "polygon", "points": points, "label": "auto"}
        )
    return regions


def render_regions(
    api: str,
    workspace: str,
    session_id: str,
    regions: list[dict[str, Any]],
    pixel_size: float | None,
    out_path: Path,
) -> list[dict[str, Any]]:
    headers = {"X-Workspace-Id": workspace}
    for region in regions:
        if pixel_size is not None and region.get("mode") == "mosaic":
            region["pixelSize"] = pixel_size
    res = requests.post(
        f"{api}/api/mask-desk/sessions/{session_id}/masks",
        headers=headers,
        json={"regions": regions, "replace": True},
        timeout=120,
    )
    res.raise_for_status()
    masks = res.json().get("masks", [])
    exp = requests.post(
        f"{api}/api/mask-desk/sessions/{session_id}/export-image",
        headers=headers,
        json={"outputPath": str(out_path), "format": "png"},
        timeout=180,
    )
    exp.raise_for_status()
    payload = exp.json()
    if not payload.get("outputPath"):
        raise RuntimeError(f"mask-desk export failed: {payload}")
    return masks


def polygon_to_brush_effect(
    points_norm: list[list[float]],
    width: int,
    height: int,
    block: float,
    index: int,
) -> dict[str, Any]:
    pts = np.array([[p[0] * width, p[1] * height] for p in points_norm], np.float32)
    radius = max(3.0, block * 0.4)
    step = radius * 1.4
    polygon_mask = np.zeros((height, width), np.uint8)
    cv2.fillPoly(polygon_mask, [np.round(pts).astype(np.int32)], 255)
    k = max(1, int(round(radius)))
    eroded = cv2.erode(
        polygon_mask, np.ones((2 * k + 1, 2 * k + 1), np.uint8)
    )
    contours, _ = cv2.findContours(eroded, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    path: list[tuple[float, float]] = []
    for contour in contours:
        if cv2.contourArea(contour) < 10:
            continue
        poly = contour.reshape(-1, 2).astype(np.float32)
        ys = poly[:, 1]
        y = float(ys.min()) + radius * 0.3
        direction = 1
        while y <= float(ys.max()) - radius * 0.3:
            intersections: list[float] = []
            n = len(poly)
            for i in range(n):
                x1, y1 = poly[i]
                x2, y2 = poly[(i + 1) % n]
                if (y1 <= y < y2) or (y2 <= y < y1):
                    t = (y - y1) / (y2 - y1)
                    intersections.append(float(x1 + t * (x2 - x1)))
            intersections.sort()
            intervals = [
                (intersections[i], intersections[i + 1])
                for i in range(0, len(intersections) - 1, 2)
            ]
            if direction < 0:
                intervals = intervals[::-1]
            for start, end in intervals:
                if end - start < 1:
                    continue
                count = max(1, int(math.ceil((end - start) / step)))
                segment = [start + (end - start) * j / count for j in range(count + 1)]
                if direction < 0:
                    segment = segment[::-1]
                path.extend((x, y) for x in segment)
            direction *= -1
            y += step
    if not path:
        path = [(float(pts[:, 0].mean()), float(pts[:, 1].mean()))]
        radius = max(radius, block * 0.6)

    norm_points = [
        {"x": round(x / width, 6), "y": round(y / height, 6)} for x, y in path
    ]
    xs = [p["x"] for p in norm_points]
    ys = [p["y"] for p in norm_points]
    strength = ((block / min(width, height)) - 0.005) / 0.035 * 100.0
    return {
        "id": f"effect-auto-{index}",
        "type": "mosaic",
        "mode": "brush",
        "points": norm_points,
        "radius": round(radius / width, 6),
        "strength": round(max(0.0, min(100.0, strength)), 2),
        "transform": {
            "centerX": round((min(xs) + max(xs)) / 2.0, 6),
            "centerY": round((min(ys) + max(ys)) / 2.0, 6),
            "scaleX": 1,
            "scaleY": 1,
            "rotation": 0,
        },
    }


def convert_to_frontend_effects(
    masks: list[dict[str, Any]],
    preview_w: int,
    preview_h: int,
    width: int,
    height: int,
    block: float,
) -> list[dict[str, Any]]:
    effects: list[dict[str, Any]] = []
    for index, mask in enumerate(masks, start=1):
        if mask.get("shape") != "polygon":
            continue
        points_norm = [[p[0] / preview_w, p[1] / preview_h] for p in mask.get("points", [])]
        if len(points_norm) < 3:
            continue
        effects.append(
            polygon_to_brush_effect(points_norm, width, height, block, index)
        )
    return effects


def bars_to_backend_regions(
    bars: list[dict[str, Any]], preview_w: int, preview_h: int, width: int, height: int
) -> list[dict[str, Any]]:
    sx = preview_w / width
    sy = preview_h / height
    regions = []
    for bar in bars:
        points = [[round(x * sx, 2), round(y * sy, 2)] for x, y in bar["corners"]]
        regions.append(
            {
                "mode": "bar",
                "shape": "polygon",
                "points": points,
                "color": bar["color"],
                "label": "auto",
            }
        )
    return regions


def bars_to_frontend_effects(
    bars: list[dict[str, Any]], width: int, height: int
) -> list[dict[str, Any]]:
    effects = []
    for index, bar in enumerate(bars, start=1):
        start_x, start_y = bar["start"]
        end_x, end_y = bar["end"]
        effects.append(
            {
                "id": f"effect-auto-{index}",
                "type": "bar",
                "mode": "line",
                "start": {"x": round(start_x / width, 6), "y": round(start_y / height, 6)},
                "end": {"x": round(end_x / width, 6), "y": round(end_y / height, 6)},
                "width": round(bar["thickness"] / width, 6),
                "color": bar["color"],
                "strength": 100,
                "transform": {
                    "centerX": round((start_x + end_x) / 2.0 / width, 6),
                    "centerY": round((start_y + end_y) / 2.0 / height, 6),
                    "scaleX": 1,
                    "scaleY": 1,
                    "rotation": round(
                        math.atan2(end_y - start_y, end_x - start_x), 6
                    ),
                },
            }
        )
    return effects


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", default=DEFAULT_WORKSPACE)
    parser.add_argument("--collection", default=DEFAULT_COLLECTION)
    parser.add_argument("--api", default=DEFAULT_API)
    parser.add_argument("--pair", type=int, default=0)
    parser.add_argument("--max-dimension", type=int, default=DEFAULT_MAX_DIMENSION)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--report", default="")
    args = parser.parse_args()
    if args.apply and args.dry_run:
        parser.error("use either --dry-run or --apply")
    apply = args.apply
    api = args.api.rstrip("/")
    headers = {"X-Workspace-Id": args.workspace}

    db_path = REPO / "data" / "workspace" / args.workspace / "workspace.sqlite3"
    if not db_path.is_file():
        raise SystemExit(f"workspace database not found: {db_path}")
    pairs = load_pairs(db_path, args.collection, args.pair)
    if not pairs:
        raise SystemExit("no i2i pairs matched")

    report: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="rebuild-mosaic-") as tmp:
        tmp_dir = Path(tmp)
        for pair in pairs:
            index = pair["pair_index"]
            start_img = Image.open(pair["start_path"]).convert("RGB")
            end_img = Image.open(pair["end_path"]).convert("RGB")
            if start_img.size != end_img.size:
                raise RuntimeError(
                    f"size mismatch pair {index}: {start_img.size} vs {end_img.size}"
                )
            width, height = start_img.size
            start_arr = np.asarray(start_img).astype(np.int16)
            end_arr = np.asarray(end_img).astype(np.int16)
            diff = np.abs(start_arr - end_arr).max(2)

            opened = requests.post(
                f"{api}/api/mask-desk/sessions/open-image",
                headers=headers,
                json={"path": pair["end_path"], "maxDimension": args.max_dimension},
                timeout=120,
            )
            opened.raise_for_status()
            info = opened.json()
            session_id = info["sessionId"]
            preview_w = int(info["preview"]["width"])
            preview_h = int(info["preview"]["height"])

            bar_style = detect_bar_style(start_arr, end_arr)
            mode = "mosaic"
            bar_color = ""
            bars: list[dict[str, Any]] = []
            if bar_style is not None:
                is_white, bar_color = bar_style
                bars = detect_bars(start_arr, end_arr, is_white, bar_color)
                if bars:
                    mode = "bar"
            try:
                if mode == "bar":
                    regions = bars_to_backend_regions(
                        bars, preview_w, preview_h, width, height
                    )
                    out_path = tmp_dir / f"pair{index:02d}_bar.png"
                    masks = render_regions(
                        api, args.workspace, session_id, regions, None, out_path
                    )
                    rendered = np.asarray(Image.open(out_path).convert("RGB")).astype(
                        np.int16
                    )
                    vs_start = float(np.abs(rendered - start_arr).max(2).mean())
                    vs_end = float(np.abs(rendered - end_arr).max(2).mean())
                    effects = bars_to_frontend_effects(bars, width, height)
                    line = (
                        f"pair {index:02d} {pair['start_title']} -> {pair['end_title']} "
                        f"mode=bar color={bar_color} bars={len(bars)} "
                        f"vs_start={vs_start:.3f} vs_end={vs_end:.3f} effects={len(effects)}"
                    )
                    extra = {
                        "mode": "bar",
                        "bar_color": bar_color,
                        "bars": len(bars),
                        "vs_start_mean": vs_start,
                        "vs_end_mean": vs_end,
                    }
                    best_path = out_path
                else:
                    base_block = max(
                        4, int(round(min(width, height) / BLOCKS_PER_SHORT_SIDE))
                    )
                    scale = width / preview_w
                    regions = build_regions(diff, preview_w, preview_h, base_block)
                    if not regions:
                        raise RuntimeError(f"no diff regions for pair {index}")
                    candidates: list[dict[str, Any]] = []
                    for block in (base_block - 1, base_block - 0.5, base_block):
                        pixel_size = round(block / scale, 2)
                        out_path = tmp_dir / f"pair{index:02d}_bs{block}.png"
                        masks = render_regions(
                            api, args.workspace, session_id, regions, pixel_size, out_path
                        )
                        rendered = np.asarray(
                            Image.open(out_path).convert("RGB")
                        ).astype(np.int16)
                        candidates.append(
                            {
                                "block": block,
                                "pixelSize": pixel_size,
                                "path": out_path,
                                "masks": masks,
                                "vs_start_mean": float(
                                    np.abs(rendered - start_arr).max(2).mean()
                                ),
                                "vs_end_mean": float(
                                    np.abs(rendered - end_arr).max(2).mean()
                                ),
                            }
                        )
                    best = min(candidates, key=lambda c: c["vs_start_mean"])
                    effects = convert_to_frontend_effects(
                        best["masks"], preview_w, preview_h, width, height, best["block"]
                    )
                    if not effects:
                        raise RuntimeError(
                            f"failed to build MaskEffect data for pair {index}"
                        )
                    line = (
                        f"pair {index:02d} {pair['start_title']} -> {pair['end_title']} "
                        f"mode=mosaic block={best['block']} pixelSize={best['pixelSize']} "
                        f"vs_start={best['vs_start_mean']:.3f} "
                        f"vs_end={best['vs_end_mean']:.3f} effects={len(effects)}"
                    )
                    extra = {
                        "mode": "mosaic",
                        "block": best["block"],
                        "pixelSize": best["pixelSize"],
                        "vs_start_mean": best["vs_start_mean"],
                        "vs_end_mean": best["vs_end_mean"],
                    }
                    best_path = best["path"]

                if apply:
                    with best_path.open("rb") as image_f, Path(pair["end_path"]).open(
                        "rb"
                    ) as base_f:
                        res = requests.post(
                            f"{api}/api/assets/{pair['start_id']}/mask",
                            headers=headers,
                            data={"maskData": json.dumps(effects, ensure_ascii=False)},
                            files={
                                "image": (
                                    f"{Path(pair['start_title']).stem}_masked.png",
                                    image_f,
                                    "image/png",
                                ),
                                "maskBase": ("mask_base.png", base_f, "image/png"),
                            },
                            timeout=180,
                        )
                    res.raise_for_status()
                    updated = res.json()
                    line += f" updated={updated.get('id')}"
                print(line, flush=True)
                report.append(
                    {
                        "pair_index": index,
                        "start_id": pair["start_id"],
                        "start_title": pair["start_title"],
                        "end_id": pair["end_id"],
                        "end_title": pair["end_title"],
                        "effects": len(effects),
                        "applied": apply,
                        **extra,
                    }
                )
            finally:
                requests.delete(
                    f"{api}/api/mask-desk/sessions/{session_id}",
                    headers=headers,
                    timeout=30,
                )

    if args.report:
        Path(args.report).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("report:", args.report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
