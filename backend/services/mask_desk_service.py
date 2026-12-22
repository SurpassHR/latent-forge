"""Local image masking engine and workspace bridge (Mask Desk / 遮一下).

Ported from the standalone ``fast-censoring`` MCP masking service into Latent
Forge's active workspace domain. Sessions keep source metadata, apply redaction
regions (mosaic / blur / bar / heart with rect / ellipse / polygon shapes) at
full source resolution, and export the results back into the workspace as new
assets. Source assets are never modified or overwritten.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import io
import json
import math
from pathlib import Path
import re
import threading
import time
from typing import Any
import uuid

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from .. import config, db, workspaces as ws_registry
from ..events import event_bus
from . import media_service

DEFAULT_MAX_DIMENSION = 1600
MIN_MAX_DIMENSION = 128
MAX_MAX_DIMENSION = 4096
MAX_SESSIONS = 60
MAX_MASKS_PER_SESSION = 500
DEFAULT_PIXEL_SIZE = 16
DEFAULT_BLUR_RADIUS = 18.0
DEFAULT_BAR_COLOR = "#252b2c"
DEFAULT_HEART_COLOR = "#b9858a"

HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-f]{3}|[0-9a-f]{6})$", re.IGNORECASE)
MODES = {"mosaic", "blur", "bar", "heart"}
SHAPES = {"rect", "ellipse", "polygon"}
EXPORT_FORMATS = {"png", "jpeg", "webp"}
EXPORT_DATASET_TYPES = {"normal", "t2i"}


def _now() -> datetime:
    return datetime.now()


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return min(maximum, max(minimum, value))


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    return number


def _positive_number(value: Any, label: str) -> float:
    number = _finite_number(value, label)
    if number <= 0:
        raise ValueError(f"{label} must be greater than 0")
    return number


def _normalize_hex_color(value: Any, fallback: str, label: str = "color") -> str:
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{label} must be a hex color such as #111827")
    color = (fallback if value is None else value).strip()
    if not HEX_COLOR_RE.match(color):
        raise ValueError(f"{label} must be a hex color such as #111827")
    if len(color) == 4:
        return f"#{color[1]}{color[1]}{color[2]}{color[2]}{color[3]}{color[3]}".lower()
    return color.lower()


def _hex_to_rgba(color: str) -> tuple[int, int, int, int]:
    normalized = _normalize_hex_color(color, "#000000")
    return (
        int(normalized[1:3], 16),
        int(normalized[3:5], 16),
        int(normalized[5:7], 16),
        255,
    )


def _fit_dimensions(width: int, height: int, max_dimension: int) -> tuple[int, int]:
    scale = min(1.0, max_dimension / max(width, height))
    return max(1, round(width * scale)), max(1, round(height * scale))


def _natural_key(text: str) -> list[Any]:
    parts = re.split(r"(\d+)", str(text or "").casefold())
    return [int(part) if part.isdigit() else part for part in parts]


def _format_timestamp(date: datetime | None = None) -> str:
    d = date or _now()
    return d.strftime("%Y%m%d-%H%M%S")


def _clean_collection_source_name(source_name: str) -> str:
    clean = str(source_name or "mask_desk").strip()
    clean = re.sub(r"[\\/]+", "_", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean or "mask_desk"


def default_masked_collection_name(
    source_name: str, date: datetime | None = None
) -> str:
    return f"{_clean_collection_source_name(source_name)}_masked_{_format_timestamp(date)}"


def _clone_mask(mask: dict[str, Any]) -> dict[str, Any]:
    copy = dict(mask)
    if "points" in copy:
        copy["points"] = [[float(p[0]), float(p[1])] for p in copy["points"]]
    return copy


def _collection_path_segments(
    collection_id: str | None, collections_by_id: dict[str, dict[str, Any]]
) -> list[str]:
    if not collection_id:
        return []
    segments: list[str] = []
    visited: set[str] = set()
    current = collections_by_id.get(collection_id)
    while current:
        cid = str(current.get("id") or "")
        if not cid:
            break
        if cid in visited:
            raise ValueError(f"Collection cycle detected at {cid}")
        visited.add(cid)
        segments.insert(0, str(current.get("name") or ""))
        parent_id = current.get("parentId") or current.get("parent_id")
        current = collections_by_id.get(str(parent_id)) if parent_id else None
    return segments


def collection_path_label(
    collection_id: str | None, collections_by_id: dict[str, dict[str, Any]]
) -> str:
    segments = _collection_path_segments(collection_id, collections_by_id)
    return " / ".join(["根", *segments])


def _row_to_collection(row: Any) -> dict[str, Any]:
    item = dict(row)
    return {
        "id": str(item.get("id") or ""),
        "name": str(item.get("name") or ""),
        "parentId": item.get("parent_id") or None,
        "trashed": bool(item.get("trashed")),
        "datasetType": str(item.get("dataset_type") or "normal"),
        "createdAt": int(item.get("created_at") or 0),
        "updatedAt": int(item.get("updated_at") or item.get("created_at") or 0),
    }


def _load_collections() -> list[dict[str, Any]]:
    with db.get_conn() as conn:
        rows = conn.execute("SELECT * FROM collections ORDER BY created_at ASC").fetchall()
    return [_row_to_collection(r) for r in rows]


def _load_collection_sources() -> dict[str, list[str]]:
    with db.get_conn() as conn:
        rows = conn.execute(
            "SELECT merged_collection_id, source_collection_id FROM collection_sources ORDER BY sort_order ASC, added_at ASC"
        ).fetchall()
    out: dict[str, list[str]] = {}
    for row in rows:
        merged = str(row["merged_collection_id"])
        source = str(row["source_collection_id"])
        if merged and source:
            out.setdefault(merged, []).append(source)
    return out


def _load_assets() -> list[dict[str, Any]]:
    with db.get_conn() as conn:
        rows = conn.execute("SELECT * FROM assets ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


def _effective_collection_ids(
    root_id: str,
    collections: list[dict[str, Any]],
    sources_map: dict[str, list[str]],
    *,
    include_subcollections: bool = True,
    include_sources: bool = True,
) -> list[str]:
    col_by_id = {c["id"]: c for c in collections if c.get("id")}
    if root_id not in col_by_id or col_by_id[root_id].get("trashed"):
        raise KeyError(f"Collection not found or trashed: {root_id}")
    children_map: dict[str, list[str]] = {}
    for col in collections:
        if col.get("trashed") or not col.get("id"):
            continue
        pid = col.get("parentId")
        if pid and include_subcollections:
            children_map.setdefault(str(pid), []).append(str(col["id"]))
    queue = [root_id]
    result: list[str] = []
    seen: set[str] = set()
    while queue:
        cid = queue.pop(0)
        if cid in seen:
            continue
        seen.add(cid)
        result.append(cid)
        for child in children_map.get(cid, []):
            if child not in seen:
                queue.append(child)
        if include_sources:
            for src in sources_map.get(cid, []):
                if src in col_by_id and not col_by_id[src].get("trashed") and src not in seen:
                    queue.append(src)
    return result


def _resolved_collection_image_assets(
    root_id: str,
    collections: list[dict[str, Any]],
    sources_map: dict[str, list[str]],
    assets: list[dict[str, Any]],
    *,
    include_subcollections: bool = True,
    include_sources: bool = True,
) -> list[dict[str, Any]]:
    effective = _effective_collection_ids(
        root_id,
        collections,
        sources_map,
        include_subcollections=include_subcollections,
        include_sources=include_sources,
    )
    priority = {cid: idx for idx, cid in enumerate(effective)}
    matched = [
        asset
        for asset in assets
        if not asset.get("trashed")
        and asset.get("kind") == "image"
        and str(asset.get("collection_id") or "") in priority
        and asset.get("current_path")
    ]
    is_merged = bool(sources_map.get(root_id))
    if is_merged:
        seen_sha: set[str] = set()
        deduped: list[dict[str, Any]] = []
        for asset in sorted(
            matched,
            key=lambda a: (
                priority.get(str(a.get("collection_id") or ""), 999999),
                _natural_key(str(a.get("title") or a.get("id") or "")),
            ),
        ):
            sha = str(asset.get("sha256") or "")
            if sha and sha in seen_sha:
                continue
            if sha:
                seen_sha.add(sha)
            deduped.append(asset)
        matched = deduped
    matched.sort(
        key=lambda a: _natural_key(str(a.get("title") or a.get("id") or ""))
    )
    return matched


def _resolve_parent_id(
    collections: list[dict[str, Any]],
    parent_id: str | None = None,
    parent_path: str = "",
) -> str | None:
    active = [c for c in collections if not c.get("trashed")]
    explicit_id = None if parent_id in (None, "") else str(parent_id).strip()
    has_path = isinstance(parent_path, str) and parent_path.strip() != ""
    path_id: str | None = None
    if has_path:
        parts = [
            part.strip()
            for part in parent_path.split("/")
            if part.strip() and part.strip() != "根"
        ]
        current_parent: str | None = None
        for part in parts:
            matches = [
                c
                for c in active
                if (c.get("parentId") or None) == current_parent and c.get("name") == part
            ]
            if not matches:
                raise ValueError(f"Latent Forge parent path not found: {parent_path}")
            if len(matches) > 1:
                raise ValueError(
                    f'Latent Forge parent path is ambiguous ({len(matches)} collections named "{part}"): {parent_path}'
                )
            current_parent = str(matches[0]["id"])
        path_id = current_parent
    if explicit_id:
        collection = next((c for c in active if c["id"] == explicit_id), None)
        if not collection:
            raise ValueError(f"Latent Forge parent collection not found: {explicit_id}")
        if has_path and path_id != explicit_id:
            raise ValueError(
                "parentId and parentPath refer to different Latent Forge collections"
            )
        return explicit_id
    return path_id


def _unique_collection_name(
    name: str, collections: list[dict[str, Any]], parent_id: str | None
) -> str:
    siblings = {
        str(c.get("name") or "")
        for c in collections
        if not c.get("trashed") and (c.get("parentId") or None) == (parent_id or None)
    }
    if name not in siblings:
        return name
    for index in range(2, 1000):
        candidate = f"{name}-{index}"
        if candidate not in siblings:
            return candidate
    raise ValueError(f'Unable to find a unique collection name based on "{name}"')


def _normalize_format(format: str | None, *, allow_webp: bool) -> str:
    normalized = str(format or "png").strip().lower()
    if normalized == "jpg":
        normalized = "jpeg"
    allowed = EXPORT_FORMATS if allow_webp else {"png", "jpeg"}
    if normalized not in allowed:
        if allow_webp:
            raise ValueError("format must be png, jpeg, or webp")
        raise ValueError("format must be png or jpeg")
    return normalized


def _normalize_region(
    region: Any, session: "MaskSession", mask_id: str
) -> dict[str, Any]:
    if not isinstance(region, dict):
        raise ValueError("Each region must be an object")
    mode = str(region.get("mode") or "mosaic").strip().lower()
    if mode not in MODES:
        raise ValueError(
            f'Unsupported mask mode "{mode}". Use mosaic, blur, bar, or heart.'
        )
    shape = "rect" if mode == "heart" else str(region.get("shape") or "rect").strip().lower()
    if shape not in SHAPES:
        raise ValueError(f'Unsupported shape "{shape}". Use rect, ellipse, or polygon.')

    mask: dict[str, Any] = {"id": mask_id, "mode": mode, "shape": shape}
    label = region.get("label")
    if isinstance(label, str) and label.strip():
        mask["label"] = label.strip()[:120]

    if shape == "polygon":
        raw_points = region.get("points")
        if not isinstance(raw_points, list) or len(raw_points) < 3:
            raise ValueError(
                "Polygon regions require points: [[x, y], ...] with at least 3 points"
            )
        points: list[list[float]] = []
        for index, point in enumerate(raw_points):
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                raise ValueError(f"points[{index}] must be [x, y]")
            points.append(
                [
                    _finite_number(point[0], f"points[{index}][0]"),
                    _finite_number(point[1], f"points[{index}][1]"),
                ]
            )
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        if (
            max(xs) <= 0
            or max(ys) <= 0
            or min(xs) >= session.preview_width
            or min(ys) >= session.preview_height
        ):
            raise ValueError("Polygon region is outside the preview image")
        mask["points"] = points
    else:
        x = _finite_number(region.get("x"), "x")
        y = _finite_number(region.get("y"), "y")
        width = _positive_number(region.get("width"), "width")
        height = _positive_number(region.get("height"), "height")
        if (
            x + width <= 0
            or y + height <= 0
            or x >= session.preview_width
            or y >= session.preview_height
        ):
            raise ValueError("Mask region is outside the preview image")
        mask.update({"x": x, "y": y, "width": width, "height": height})

    if mode == "mosaic":
        raw = region.get("pixelSize")
        value = DEFAULT_PIXEL_SIZE if raw is None else _positive_number(raw, "pixelSize")
        mask["pixelSize"] = _clamp(value, 2, 512)
    elif mode == "blur":
        raw = region.get("blurRadius")
        value = DEFAULT_BLUR_RADIUS if raw is None else _positive_number(raw, "blurRadius")
        mask["blurRadius"] = _clamp(value, 0.5, 512)
    elif mode == "bar":
        mask["color"] = _normalize_hex_color(region.get("color"), DEFAULT_BAR_COLOR)
    elif mode == "heart":
        mask["color"] = _normalize_hex_color(region.get("color"), DEFAULT_HEART_COLOR)
    return mask


def _get_target_bounds(
    mask: dict[str, Any],
    session: "MaskSession",
    target_width: int,
    target_height: int,
) -> dict[str, Any] | None:
    scale_x = target_width / max(1, session.preview_width)
    scale_y = target_height / max(1, session.preview_height)
    points: list[dict[str, float]] | None = None
    if mask.get("shape") == "polygon":
        points = [
            {"x": float(p[0]) * scale_x, "y": float(p[1]) * scale_y}
            for p in mask["points"]
        ]
        xs = [p["x"] for p in points]
        ys = [p["y"] for p in points]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
    else:
        min_x = float(mask["x"]) * scale_x
        max_x = (float(mask["x"]) + float(mask["width"])) * scale_x
        min_y = float(mask["y"]) * scale_y
        max_y = (float(mask["y"]) + float(mask["height"])) * scale_y

    left = int(_clamp(math.floor(min_x), 0, target_width))
    top = int(_clamp(math.floor(min_y), 0, target_height))
    right = int(_clamp(math.ceil(max_x), 0, target_width))
    bottom = int(_clamp(math.ceil(max_y), 0, target_height))
    if right <= left or bottom <= top:
        return None
    return {
        "left": left,
        "top": top,
        "width": right - left,
        "height": bottom - top,
        "shape": mask.get("shape"),
        "points": (
            [{"x": p["x"] - left, "y": p["y"] - top} for p in points]
            if points
            else None
        ),
    }


def _apply_shape_mask(patch: Image.Image, bounds: dict[str, Any]) -> Image.Image:
    shape = bounds.get("shape")
    if shape in ("rect", "heart"):
        return patch
    width = int(bounds["width"])
    height = int(bounds["height"])
    alpha = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(alpha)
    if shape == "ellipse":
        draw.ellipse([0, 0, max(0, width - 1), max(0, height - 1)], fill=255)
    elif shape == "polygon":
        points = bounds.get("points") or []
        if len(points) >= 3:
            draw.polygon([(p["x"], p["y"]) for p in points], fill=255)
    patch = patch.convert("RGBA")
    existing_alpha = patch.getchannel("A")
    combined = ImageChops.multiply(existing_alpha, alpha)
    patch.putalpha(combined)
    return patch


def _cubic_points(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    steps: int = 20,
) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    for index in range(1, steps + 1):
        t = index / steps
        mt = 1 - t
        x = (
            mt**3 * p0[0]
            + 3 * mt**2 * t * p1[0]
            + 3 * mt * t**2 * p2[0]
            + t**3 * p3[0]
        )
        y = (
            mt**3 * p0[1]
            + 3 * mt**2 * t * p1[1]
            + 3 * mt * t**2 * p2[1]
            + t**3 * p3[1]
        )
        points.append((x, y))
    return points


def _render_heart_patch(width: int, height: int, color: str) -> Image.Image:
    """Render the Mask Desk heart sticker (same bezier outline as SVG)."""
    width = max(1, int(width))
    height = max(1, int(height))
    max_dim = max(width, height)
    supersample = 4 if max_dim <= 512 else 2 if max_dim <= 1536 else 1
    scale = min(width / 100.0, height / 100.0) * supersample
    offset_x = (width * supersample - 100.0 * scale) / 2.0
    offset_y = (height * supersample - 100.0 * scale) / 2.0

    segments = [
        ((50, 97), (11, 73), (2, 27), (20, 12)),
        ((20, 12), (36, 1), (48, 12), (50, 29)),
        ((50, 29), (52, 12), (64, 1), (80, 12)),
        ((80, 12), (98, 27), (89, 73), (50, 97)),
    ]
    raw_points: list[tuple[float, float]] = [(50.0, 97.0)]
    for p0, p1, p2, p3 in segments:
        raw_points.extend(_cubic_points(p0, p1, p2, p3)[1:])
    polygon = [
        (offset_x + x * scale, offset_y + y * scale) for x, y in raw_points
    ]

    canvas = Image.new(
        "RGBA", (width * supersample, height * supersample), (0, 0, 0, 0)
    )
    draw = ImageDraw.Draw(canvas)
    fill = _hex_to_rgba(color)
    draw.polygon(polygon, fill=fill)
    stroke_width = max(1, int(round(1.8 * scale)))
    stroke_color = (233, 238, 234, 255)
    closed = [*polygon, polygon[0]]
    draw.line(closed, fill=stroke_color, width=stroke_width, joint="curve")
    radius = stroke_width / 2.0
    for px, py in (polygon[0],):
        draw.ellipse(
            [px - radius, py - radius, px + radius, py + radius], fill=stroke_color
        )
    if supersample > 1:
        canvas = canvas.resize((width, height), Image.Resampling.LANCZOS)
    return canvas


def _build_mask_patch(
    mask: dict[str, Any],
    current: Image.Image,
    session: "MaskSession",
    target_width: int,
    target_height: int,
    bounds: dict[str, Any],
) -> Image.Image:
    left = int(bounds["left"])
    top = int(bounds["top"])
    width = int(bounds["width"])
    height = int(bounds["height"])
    scale = target_width / max(1, session.preview_width)
    mode = mask["mode"]

    if mode == "mosaic":
        block_size = max(2, round(float(mask["pixelSize"]) * scale))
        small_width = max(1, round(width / block_size))
        small_height = max(1, round(height / block_size))
        crop = current.crop((left, top, left + width, top + height))
        downsampled = crop.resize((small_width, small_height), Image.Resampling.BICUBIC)
        patch = downsampled.resize((width, height), Image.Resampling.NEAREST)
        return _apply_shape_mask(patch, bounds)

    if mode == "blur":
        sigma = _clamp(float(mask["blurRadius"]) * scale, 0.3, 1000.0)
        crop = current.crop((left, top, left + width, top + height))
        patch = crop.filter(ImageFilter.GaussianBlur(radius=sigma))
        return _apply_shape_mask(patch, bounds)

    if mode == "bar":
        patch = Image.new("RGBA", (width, height), _hex_to_rgba(mask["color"]))
        return _apply_shape_mask(patch, bounds)

    return _render_heart_patch(width, height, str(mask["color"]))


@dataclass
class MaskSession:
    id: str
    workspace_id: str | None
    source_path: str | None
    source_bytes: bytes | None
    source: dict[str, Any]
    format: str
    width: int
    height: int
    preview_width: int
    preview_height: int
    masks: list[dict[str, Any]] = field(default_factory=list)
    next_mask_number: int = 1
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


def _decode_oriented_image(data: bytes) -> tuple[Image.Image, int, int, str]:
    try:
        with Image.open(io.BytesIO(data)) as im:
            image_format = (im.format or "unknown").lower()
            im.load()
            oriented = ImageOps.exif_transpose(im)
            width, height = oriented.size
            return oriented.convert("RGBA"), int(width), int(height), image_format
    except Exception as exc:  # noqa: BLE001 - surface readable image errors
        raise ValueError(f"Unable to read image: {exc}") from exc


def _read_image_dimensions(data: bytes) -> tuple[int, int, str]:
    try:
        with Image.open(io.BytesIO(data)) as im:
            image_format = (im.format or "unknown").lower()
            width = int(im.width or 0)
            height = int(im.height or 0)
            orientation = int(im.getexif().get(274, 1) or 1)
            page_height = int(getattr(im, "pageHeight", 0) or height)
            if orientation >= 5 and orientation <= 8:
                width, height = page_height, width
            if not width or not height:
                raise ValueError("no readable pixel dimensions")
            return width, height, image_format
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Unable to read image: {exc}") from exc


def _source_image_data(session: MaskSession) -> bytes:
    if session.source_bytes is not None:
        return session.source_bytes
    if session.source_path:
        path = Path(session.source_path)
        if path.exists():
            return path.read_bytes()
        raise FileNotFoundError(f"Image file not found: {session.source_path}")
    raise ValueError("Session has no image source")


def _render_masked_image(
    session: MaskSession, target_width: int, target_height: int
) -> Image.Image:
    data = _source_image_data(session)
    current, _, _, _ = _decode_oriented_image(data)
    if current.size != (target_width, target_height):
        current = current.resize(
            (target_width, target_height), Image.Resampling.LANCZOS
        )
    for mask in session.masks:
        bounds = _get_target_bounds(mask, session, target_width, target_height)
        if not bounds:
            continue
        patch = _build_mask_patch(
            mask, current, session, target_width, target_height, bounds
        )
        layer = Image.new("RGBA", (target_width, target_height), (0, 0, 0, 0))
        layer.paste(patch, (int(bounds["left"]), int(bounds["top"])))
        current = Image.alpha_composite(current, layer)
    return current


def _render_masked_png(
    session: MaskSession, target_width: int, target_height: int
) -> bytes:
    image = _render_masked_image(session, target_width, target_height)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _encode_output(image: Image.Image, fmt: str, quality: int) -> bytes:
    buffer = io.BytesIO()
    if fmt == "png":
        image.save(buffer, format="PNG")
    elif fmt == "jpeg":
        if image.mode == "RGBA":
            background = Image.new("RGB", image.size, (255, 255, 255))
            background.paste(image, mask=image.getchannel("A"))
            image = background
        else:
            image = image.convert("RGB")
        image.save(buffer, format="JPEG", quality=quality)
    else:
        image.save(buffer, format="WEBP", quality=quality)
    return buffer.getvalue()


def session_info(session: MaskSession) -> dict[str, Any]:
    source_name = session.source.get("originalFilename") or (
        Path(session.source_path).name if session.source_path else "image"
    )
    return {
        "sessionId": session.id,
        "source": {
            **session.source,
            "name": source_name,
            "path": session.source_path,
            "workspaceId": session.workspace_id,
        },
        "original": {
            "width": session.width,
            "height": session.height,
            "format": session.format,
        },
        "preview": {
            "width": session.preview_width,
            "height": session.preview_height,
            "coordinateSpace": "preview-pixels-origin-top-left",
        },
        "maskCount": len(session.masks),
        "masks": [_clone_mask(m) for m in session.masks],
    }


def _operation_key_for(fingerprint: str, operation_id: str) -> str:
    clean = str(operation_id or "").strip()
    if clean:
        return f"op:{clean}"
    digest = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:24]
    return f"auto:{digest}"


def _serialize_collection_row(row: Any) -> dict[str, Any]:
    with db.get_conn() as conn:
        sources_map = db.fetch_collection_sources_map(conn)
    return db.serialize_collection(
        row, source_ids=sources_map.get(str(row["id"]), [])
    )


def _publish_collection_updated(collection_id: str | None) -> None:
    if not collection_id:
        return
    with db.get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM collections WHERE id = ?", (collection_id,)
        ).fetchone()
    if row:
        event_bus.publish(
            "collection.updated", {"collection": _serialize_collection_row(row)}
        )


def _create_collection_record(
    name: str, parent_id: str | None, dataset_type: str
) -> dict[str, Any]:
    col_id = f"col-{uuid.uuid4().hex[:10]}"
    now_ms = int(time.time() * 1000)
    with db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO collections (
                id, name, parent_id, favorite, date_group, created_at, updated_at, trashed,
                expanded, dataset_type, trigger_word, scheme, caption_mode
            ) VALUES (?, ?, ?, 0, '今天', ?, ?, 0, 1, ?, '', 'style', 'long')
            """,
            (col_id, name, parent_id, now_ms, now_ms, dataset_type),
        )
        row = conn.execute(
            "SELECT * FROM collections WHERE id = ?", (col_id,)
        ).fetchone()
    serialized = _serialize_collection_row(row)
    event_bus.publish("collection.updated", {"collection": serialized})
    return serialized


def _asset_file_for_variant(row: dict[str, Any], variant: str) -> Path | None:
    key = "orig_path" if variant == "orig" else "current_path"
    raw_path = row.get(key) or row.get("orig_path")
    return media_service.resolve_asset_file(raw_path)


def _normalize_quality(value: Any) -> int:
    if value is None:
        return 90
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        number = 90
    return max(1, min(100, number))


class MaskDeskService:
    """In-memory masking sessions and workspace export orchestration."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.sessions: dict[str, MaskSession] = {}
        self.export_runs: dict[str, dict[str, Any]] = {}

    # -- session lifecycle -------------------------------------------------
    def _require_session(self, session_id: str) -> MaskSession:
        session = self.sessions.get(str(session_id or ""))
        if not session:
            raise KeyError(
                f'Unknown sessionId "{session_id}". Open an image or collection first.'
            )
        return session

    def _prune_sessions(self) -> None:
        while len(self.sessions) > MAX_SESSIONS:
            oldest = next(iter(self.sessions))
            self.sessions.pop(oldest, None)

    def _create_session(
        self,
        *,
        data: bytes,
        filename: str,
        source: dict[str, Any],
        workspace_id: str | None,
        source_path: str | None,
        max_dimension: int | None,
    ) -> tuple[MaskSession, bytes, dict[str, Any]]:
        width, height, image_format = _read_image_dimensions(data)
        if not width or not height:
            raise ValueError(f'Image "{filename}" has no readable pixel dimensions')
        requested_max = int(
            _clamp(
                round(
                    float(max_dimension)
                    if isinstance(max_dimension, (int, float))
                    and math.isfinite(float(max_dimension))
                    else DEFAULT_MAX_DIMENSION
                ),
                MIN_MAX_DIMENSION,
                MAX_MAX_DIMENSION,
            )
        )
        preview_width, preview_height = _fit_dimensions(
            width, height, requested_max
        )
        session = MaskSession(
            id=f"md-{uuid.uuid4().hex}",
            workspace_id=workspace_id,
            source_path=source_path,
            source_bytes=data,
            source={**source, "originalFilename": filename},
            format=image_format,
            width=width,
            height=height,
            preview_width=preview_width,
            preview_height=preview_height,
        )
        preview = _render_masked_png(session, preview_width, preview_height)
        with self._lock:
            self.sessions[session.id] = session
            self._prune_sessions()
        return session, preview, session_info(session)

    def open_image(
        self, image_path: str, max_dimension: int = DEFAULT_MAX_DIMENSION
    ) -> tuple[MaskSession, bytes, dict[str, Any]]:
        raw = str(image_path or "").strip()
        if not raw:
            raise ValueError("path must be a non-empty string")
        expanded = Path(raw).expanduser()
        resolved = expanded if expanded.is_absolute() else (config.REPO_ROOT / expanded)
        resolved = resolved.resolve()
        if not resolved.exists():
            raise FileNotFoundError(f"Image file not found: {image_path}")
        if not resolved.is_file():
            raise ValueError(f"Not a file: {image_path}")
        data = resolved.read_bytes()
        source = {"originalFilename": resolved.name, "path": str(resolved)}
        return self._create_session(
            data=data,
            filename=resolved.name,
            source=source,
            workspace_id=ws_registry.resolve_active_workspace_id(),
            source_path=str(resolved),
            max_dimension=max_dimension,
        )

    def open_asset(
        self,
        asset_id: str,
        *,
        max_dimension: int = DEFAULT_MAX_DIMENSION,
        variant: str = "current",
    ) -> tuple[MaskSession, bytes, dict[str, Any]]:
        clean_id = str(asset_id or "").strip()
        if not clean_id:
            raise ValueError("assetId is required")
        variant = "orig" if str(variant or "").strip().lower() == "orig" else "current"
        with db.get_conn() as conn:
            row = conn.execute("SELECT * FROM assets WHERE id = ?", (clean_id,)).fetchone()
        if not row:
            raise KeyError(f"Asset not found: {clean_id}")
        asset = dict(row)
        if asset.get("trashed"):
            raise ValueError(f"Asset is trashed: {clean_id}")
        if asset.get("kind") != "image":
            raise ValueError(f"Asset is not an image: {clean_id}")
        path = _asset_file_for_variant(asset, variant)
        if path is None or not path.exists():
            raise FileNotFoundError(f"Image file missing for asset: {clean_id}")
        data = path.read_bytes()
        collections = _load_collections()
        col_by_id = {c["id"]: c for c in collections if c.get("id")}
        collection_id = asset.get("collection_id")
        collection = col_by_id.get(str(collection_id)) if collection_id else None
        source = {
            "assetId": clean_id,
            "collectionId": collection["id"] if collection else None,
            "collectionName": collection["name"] if collection else "",
            "collectionPath": (
                collection_path_label(collection["id"], col_by_id)
                if collection
                else "未归类（不放入集合）"
            ),
            "originalFilename": asset.get("title") or f"{clean_id}.png",
            "dimensions": asset.get("dimensions"),
            "variant": variant,
            "workspaceId": ws_registry.resolve_active_workspace_id(),
        }
        filename = str(source["originalFilename"])
        return self._create_session(
            data=data,
            filename=filename,
            source=source,
            workspace_id=ws_registry.resolve_active_workspace_id(),
            source_path=None,
            max_dimension=max_dimension,
        )

    def open_collection(
        self,
        collection_id: str,
        *,
        max_dimension: int = DEFAULT_MAX_DIMENSION,
        max_images: int = 50,
        include_subcollections: bool = True,
        variant: str = "current",
    ) -> dict[str, Any]:
        clean_id = str(collection_id or "").strip()
        if not clean_id:
            raise ValueError("collectionId is required")
        collections = _load_collections()
        col_by_id = {c["id"]: c for c in collections if c.get("id")}
        collection = col_by_id.get(clean_id)
        if not collection or collection.get("trashed"):
            raise KeyError(f"Latent Forge collection not found or trashed: {clean_id}")
        if collection.get("datasetType") == "annotation":
            raise ValueError("Annotation datasets cannot be opened for masking")
        sources_map = _load_collection_sources()
        assets = _load_assets()
        images = _resolved_collection_image_assets(
            clean_id,
            collections,
            sources_map,
            assets,
            include_subcollections=bool(include_subcollections),
            include_sources=True,
        )
        limit = max(1, min(100, int(max_images or 50)))
        selected = images[:limit]
        variant = "orig" if str(variant or "").strip().lower() == "orig" else "current"
        workspace_id = ws_registry.resolve_active_workspace_id()
        path_label = collection_path_label(clean_id, col_by_id)
        opened: list[dict[str, Any]] = []
        for asset in selected:
            file_path = _asset_file_for_variant(asset, variant)
            if file_path is None or not file_path.exists():
                raise FileNotFoundError(
                    f"Image file missing for asset: {asset.get('id')}"
                )
            data = file_path.read_bytes()
            title = str(asset.get("title") or f"{asset.get('id')}.png")
            source = {
                "assetId": str(asset.get("id")),
                "collectionId": clean_id,
                "collectionName": collection["name"],
                "collectionPath": path_label,
                "originalFilename": title,
                "dimensions": asset.get("dimensions"),
                "variant": variant,
                "workspaceId": workspace_id,
            }
            session, preview, info = self._create_session(
                data=data,
                filename=title,
                source=source,
                workspace_id=workspace_id,
                source_path=None,
                max_dimension=max_dimension,
            )
            opened.append(
                {
                    "assetId": str(asset.get("id")),
                    "title": title,
                    "dimensions": asset.get("dimensions"),
                    "sessionId": session.id,
                    "info": info,
                    "previewBuffer": preview,
                }
            )
        return {
            "workspaceId": workspace_id,
            "collection": {
                "id": collection["id"],
                "name": collection["name"],
                "parentId": collection.get("parentId"),
                "datasetType": collection.get("datasetType") or "normal",
            },
            "path": path_label,
            "totalImages": len(images),
            "truncated": len(images) > len(selected),
            "images": opened,
        }

    def apply_masks(
        self, session_id: str, regions: list[dict[str, Any]], *, replace: bool = False
    ) -> tuple[MaskSession, bytes, dict[str, Any], list[dict[str, Any]]]:
        with self._lock:
            session = self._require_session(session_id)
            if not isinstance(regions, list):
                raise ValueError("regions must be an array")
            normalized = [
                _normalize_region(
                    region, session, f"mask-{session.next_mask_number + index}"
                )
                for index, region in enumerate(regions)
            ]
            next_count = (0 if replace else len(session.masks)) + len(normalized)
            if next_count > MAX_MASKS_PER_SESSION:
                raise ValueError(
                    f"A session supports at most {MAX_MASKS_PER_SESSION} masks"
                )
            if replace:
                session.masks = normalized
            else:
                session.masks.extend(normalized)
            session.next_mask_number += len(normalized)
            session.updated_at = time.time()
        preview = _render_masked_png(
            session, session.preview_width, session.preview_height
        )
        return session, preview, session_info(session), normalized

    def render_preview(
        self, session_id: str
    ) -> tuple[MaskSession, bytes, dict[str, Any]]:
        with self._lock:
            session = self._require_session(session_id)
        preview = _render_masked_png(
            session, session.preview_width, session.preview_height
        )
        return session, preview, session_info(session)

    def render_output(
        self, session_id: str, *, format: str = "png", quality: int = 90
    ) -> dict[str, Any]:
        with self._lock:
            session = self._require_session(session_id)
        normalized_format = _normalize_format(format, allow_webp=True)
        extension = "jpg" if normalized_format == "jpeg" else normalized_format
        mime = "image/jpeg" if normalized_format == "jpeg" else f"image/{normalized_format}"
        image = _render_masked_image(session, session.width, session.height)
        output = _encode_output(image, normalized_format, _normalize_quality(quality))
        original_name = session.source.get("originalFilename") or (
            Path(session.source_path).name if session.source_path else "image"
        )
        stem = Path(str(original_name)).stem or "image"
        return {
            "buffer": output,
            "filename": f"{stem}-masked.{extension}",
            "format": normalized_format,
            "mimeType": mime,
            "width": session.width,
            "height": session.height,
            "maskCount": len(session.masks),
        }

    def close_session(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            if session_id not in self.sessions:
                raise KeyError(f'Unknown sessionId "{session_id}"')
            self.sessions.pop(session_id, None)
        return {"closed": True, "sessionId": session_id}

    def export_image(
        self,
        session_id: str,
        *,
        output_path: str | None = None,
        format: str = "png",
        quality: int = 90,
        overwrite_source: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            session = self._require_session(session_id)
        normalized_format = _normalize_format(format, allow_webp=True)
        extension = "jpg" if normalized_format == "jpeg" else normalized_format
        if not output_path and not session.source_path:
            raise ValueError("outputPath is required for in-memory images")
        if output_path:
            expanded = Path(str(output_path)).expanduser()
            resolved_output = (
                expanded if expanded.is_absolute() else (config.REPO_ROOT / expanded)
            ).resolve()
        else:
            source_path = Path(str(session.source_path))
            resolved_output = source_path.with_name(
                f"{source_path.stem}-masked.{extension}"
            ).resolve()
        if session.source_path:
            source_resolved = Path(session.source_path).resolve()
            if resolved_output == source_resolved and not overwrite_source:
                raise ValueError(
                    "outputPath resolves to the source image. Choose another path or set overwriteSource: true."
                )
        image = _render_masked_image(session, session.width, session.height)
        output = _encode_output(image, normalized_format, _normalize_quality(quality))
        media_service.atomic_write_bytes(resolved_output, output)
        session.updated_at = time.time()
        workspace_root = config._workspace_root().resolve()
        try:
            relative = resolved_output.relative_to(workspace_root).as_posix()
        except ValueError:
            relative = None
        return {
            "sessionId": session.id,
            "outputPath": str(resolved_output),
            "workspaceRelative": relative,
            "format": normalized_format,
            "width": session.width,
            "height": session.height,
            "bytes": len(output),
            "maskCount": len(session.masks),
        }

    # -- workspace bridge --------------------------------------------------
    def list_collections(self) -> dict[str, Any]:
        collections = _load_collections()
        sources_map = _load_collection_sources()
        assets = _load_assets()
        col_by_id = {c["id"]: c for c in collections if c.get("id")}
        active = [
            c
            for c in collections
            if not c.get("trashed") and c.get("datasetType") != "annotation"
        ]
        active.sort(
            key=lambda c: _natural_key(collection_path_label(c["id"], col_by_id))
        )
        rows: list[dict[str, Any]] = []
        for col in active:
            resolved = _resolved_collection_image_assets(
                col["id"], collections, sources_map, assets
            )
            direct = [
                a
                for a in assets
                if not a.get("trashed")
                and a.get("kind") == "image"
                and str(a.get("collection_id") or "") == col["id"]
            ]
            rows.append(
                {
                    "id": col["id"],
                    "name": col["name"],
                    "parentId": col.get("parentId"),
                    "path": collection_path_label(col["id"], col_by_id),
                    "datasetType": col.get("datasetType") or "normal",
                    "imageCount": len(resolved),
                    "directImageCount": len(direct),
                }
            )
        return {
            "workspaceId": ws_registry.resolve_active_workspace_id(),
            "collections": rows,
        }

    def _validate_upload_target(
        self,
        collection: dict[str, Any],
        *,
        label: str = "collection",
    ) -> None:
        if collection.get("trashed"):
            raise ValueError(f"Latent Forge {label} not found or trashed: {collection['id']}")
        if collection.get("datasetType") == "annotation":
            raise ValueError("标注数据集不支持直接上传素材，请通过检测结果接口创建源图引用")
        with db.get_conn() as conn:
            if db.is_merged_collection(conn, collection["id"]):
                raise ValueError(db.MERGED_READONLY_ERROR)

    def _load_fresh_workspace(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        with db.get_conn() as conn:
            col_rows = conn.execute(
                "SELECT * FROM collections ORDER BY created_at ASC"
            ).fetchall()
            asset_rows = conn.execute("SELECT * FROM assets").fetchall()
        return (
            [_row_to_collection(r) for r in col_rows],
            [dict(r) for r in asset_rows],
        )

    def export_sessions(
        self,
        session_ids: list[str],
        *,
        target_collection_id: str = "",
        parent_id: str | None = None,
        parent_path: str = "",
        collection_name: str = "",
        dataset_type: str = "normal",
        format: str = "png",
        quality: int = 90,
        operation_id: str = "",
        force_new: bool = False,
    ) -> dict[str, Any]:
        normalized_session_ids = list(dict.fromkeys([str(s).strip() for s in session_ids if str(s).strip()]))
        if not normalized_session_ids:
            raise ValueError("At least one sessionId is required")
        normalized_format = _normalize_format(format, allow_webp=False)
        normalized_target = str(target_collection_id or "").strip()
        if normalized_target and len(normalized_session_ids) != 1:
            raise ValueError("targetCollectionId can only be used when exporting a single session")
        if normalized_target and force_new:
            raise ValueError("forceNew cannot be combined with targetCollectionId")
        normalized_quality = _normalize_quality(quality)
        normalized_dataset_type = str(dataset_type or "normal").strip().lower()
        if normalized_dataset_type not in EXPORT_DATASET_TYPES:
            raise ValueError(
                f"datasetType must be one of: {', '.join(sorted(EXPORT_DATASET_TYPES))}"
            )

        active_workspace_id = ws_registry.resolve_active_workspace_id()
        with self._lock:
            session_infos = []
            for sid in normalized_session_ids:
                session = self._require_session(sid)
                if (
                    session.workspace_id
                    and active_workspace_id
                    and session.workspace_id != active_workspace_id
                ):
                    raise ValueError(
                        f"Session {sid} belongs to workspace {session.workspace_id}, not {active_workspace_id}"
                    )
                session_infos.append(session_info(session))

        fingerprint = json.dumps(
            {
                "workspaceId": active_workspace_id,
                "targetCollectionId": normalized_target or None,
                "parentId": parent_id or None,
                "parentPath": str(parent_path or "").strip(),
                "collectionName": str(collection_name or "").strip() or None,
                "datasetType": normalized_dataset_type,
                "sessionIds": sorted(normalized_session_ids),
                "format": normalized_format,
                "quality": normalized_quality,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        base_operation_key = _operation_key_for(fingerprint, operation_id)
        with self._lock:
            existing_run = self.export_runs.get(base_operation_key)
            if existing_run and existing_run["fingerprint"] != fingerprint:
                raise ValueError(
                    "operationId was already used with different Latent Forge export parameters"
                )
            existing_run_complete = bool(
                existing_run
                and all(sid in existing_run["uploaded"] for sid in normalized_session_ids)
                and not existing_run["failures"]
            )
            run = (
                existing_run
                if existing_run
                and not (force_new and existing_run_complete)
                else None
            )

        created_this_call = False
        if run is None:
            collections, assets = self._load_fresh_workspace()
            col_by_id = {c["id"]: c for c in collections if c.get("id")}
            collection: dict[str, Any]
            collection_path: str
            created_by_run = False
            if normalized_target:
                target = col_by_id.get(normalized_target)
                if not target:
                    raise ValueError(
                        f"Latent Forge target collection not found or trashed: {normalized_target}"
                    )
                self._validate_upload_target(target, label="target collection")
                collection = {
                    "id": target["id"],
                    "name": target["name"],
                    "parentId": target.get("parentId"),
                    "datasetType": target.get("datasetType") or "normal",
                    "trashed": False,
                }
                collection_path = collection_path_label(target["id"], col_by_id)
            else:
                active_collections = [c for c in collections if not c.get("trashed")]
                resolved_parent_id = _resolve_parent_id(
                    collections, parent_id=parent_id, parent_path=parent_path
                )
                if resolved_parent_id:
                    parent_col = col_by_id.get(resolved_parent_id)
                    if parent_col and parent_col.get("datasetType") == "annotation":
                        raise ValueError("标注数据集下不能创建新的集合")
                source_name = next(
                    (
                        str(info["source"].get("collectionName") or "")
                        for info in session_infos
                        if info["source"].get("collectionId")
                        and info["source"].get("collectionName")
                        and not (
                            col_by_id.get(str(info["source"].get("collectionId")))
                            and col_by_id[
                                str(info["source"].get("collectionId"))
                            ].get("trashed")
                        )
                    ),
                    "",
                ) or "mask_desk"
                requested_name = (
                    str(collection_name or "").strip()
                    or default_masked_collection_name(source_name)
                )
                final_name = (
                    _unique_collection_name(
                        requested_name, active_collections, resolved_parent_id
                    )
                    if force_new
                    else requested_name
                )
                collection = _create_collection_record(
                    final_name, resolved_parent_id, normalized_dataset_type
                )
                collection["trashed"] = False
                collection_path = collection_path_label(
                    collection["id"], {**col_by_id, collection["id"]: collection}
                )
                created_by_run = True
            run = {
                "key": base_operation_key,
                "fingerprint": fingerprint,
                "workspaceId": active_workspace_id,
                "collection": collection,
                "collectionPath": collection_path,
                "createdByRun": created_by_run,
                "targetCollectionId": normalized_target or None,
                "datasetType": normalized_dataset_type,
                "uploaded": {},
                "failures": {},
                "sourceCollectionIds": {
                    str(info["source"].get("collectionId"))
                    for info in session_infos
                    if info["source"].get("collectionId")
                },
                "sourceAssetIds": {
                    str(info["source"].get("assetId"))
                    for info in session_infos
                    if info["source"].get("assetId")
                },
                "existingAssetIds": {str(a.get("id")) for a in assets if a.get("id")},
            }
            with self._lock:
                self.export_runs[base_operation_key] = run
            created_this_call = created_by_run

        already_completed_before_call = all(
            sid in run["uploaded"] for sid in normalized_session_ids
        ) and not run["failures"]

        if not already_completed_before_call:
            for sid in normalized_session_ids:
                if sid in run["uploaded"]:
                    continue
                if run["createdByRun"] and run["collection"]["id"] in run["sourceCollectionIds"]:
                    raise ValueError("Refusing to upload into a source collection")
                try:
                    output = self.render_output(
                        sid, format=normalized_format, quality=normalized_quality
                    )
                    uploaded_asset = media_service.save_uploaded_file(
                        output["filename"],
                        output["buffer"],
                        collection_id=run["collection"]["id"],
                    )
                    new_asset_id = str(uploaded_asset.get("id") or "")
                    if not new_asset_id:
                        raise ValueError("Latent Forge upload did not return a new assetId")
                    if (
                        new_asset_id in run["sourceAssetIds"]
                        or new_asset_id in run["existingAssetIds"]
                    ):
                        raise ValueError(
                            f"Refusing export: upload returned an existing or source asset id {new_asset_id}"
                        )
                    if "collectionId" in uploaded_asset:
                        if (uploaded_asset.get("collectionId") or None) != run["collection"]["id"]:
                            raise ValueError(
                                "Refusing export: upload landed in an unexpected collection"
                            )
                    run["uploaded"][sid] = {
                        "sessionId": sid,
                        "assetId": new_asset_id,
                        "filename": output["filename"],
                        "width": output["width"],
                        "height": output["height"],
                        "bytes": len(output["buffer"]),
                    }
                    run["existingAssetIds"].add(new_asset_id)
                    run["failures"].pop(sid, None)
                except Exception as exc:  # noqa: BLE001 - per-item failure kept in run
                    run["failures"][sid] = {
                        "sessionId": sid,
                        "message": str(exc),
                    }

        _publish_collection_updated(run["collection"]["id"])

        uploaded = [
            run["uploaded"][sid]
            for sid in normalized_session_ids
            if sid in run["uploaded"]
        ]
        failed = [
            run["failures"][sid]
            for sid in normalized_session_ids
            if sid in run["failures"]
        ]
        destination = (
            f"existing collection {run['collection']['id']}"
            if run["targetCollectionId"]
            else "the newly created collection"
        )
        return {
            "complete": len(uploaded) == len(normalized_session_ids) and not failed,
            "workspaceId": run["workspaceId"],
            "operationKey": run["key"],
            "parentId": run["collection"].get("parentId"),
            "collection": {
                "id": run["collection"]["id"],
                "name": run["collection"]["name"],
                "parentId": run["collection"].get("parentId"),
                "datasetType": run["collection"].get("datasetType") or "normal",
            },
            "collectionPath": run["collectionPath"],
            "createdCollection": created_this_call,
            "reusedCollection": not created_this_call,
            "reusedExistingCollection": bool(run["targetCollectionId"]),
            "alreadyCompleted": already_completed_before_call,
            "uploaded": uploaded,
            "failed": failed,
            "next": (
                f"Retry with the same operationId ({run['key']}) to reuse collection "
                f"{run['collection']['id']} and upload only failed items."
                if failed
                else f"All masked images were uploaded as new assets to {destination}."
            ),
        }


service = MaskDeskService()
