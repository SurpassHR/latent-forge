"""Media upload, thumbnail generation, non-destructive crop, and generation."""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
from pathlib import Path
import shutil
import time
from typing import Any
import uuid

from PIL import Image, ImageDraw, ImageOps

from ldp.crop import fraction_box, max_centered_aspect_fractions, nearest_aspect
from ldp.media import IMAGE_EXTS, ImageValidationError, probe_image

from ..config import _workspace_root, blobs_dir, thumbs_dir
from ..db import (
    I2I_SINGLE_ASSET_ERROR,
    get_conn,
    serialize_asset,
    touch_collections_updated_at,
)
from ..events import event_bus

VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}


def atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f".{target.name}.{os.getpid()}.{uuid.uuid4().hex}.part")
    try:
        with open(part, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(part, target)
    except BaseException:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _aspect_label(width: int, height: int) -> tuple[str, float]:
    if width <= 0 or height <= 0:
        return "1:1", 1.0
    ratio = round(width / height, 4)
    try:
        preset = nearest_aspect(width, height)
        if abs(preset.ratio_float - ratio) / max(ratio, 0.01) < 0.08:
            return preset.label, ratio
    except Exception:
        pass
    gcd = math.gcd(width, height) or 1
    rw, rh = width // gcd, height // gcd
    if rw <= 24 and rh <= 24:
        return f"{rw}:{rh}", ratio
    return f"{round(ratio, 2)}:1", ratio


def generate_thumbnail(src_path: Path, asset_id: str, tag: str = "cur") -> Path | None:
    if not src_path.exists():
        return None
    suffix = src_path.suffix.lower()
    if suffix in VIDEO_EXTS or suffix == ".svg":
        return src_path
    thumbs_dir().mkdir(parents=True, exist_ok=True)
    out_path = thumbs_dir() / f"{asset_id}_{tag}_{int(time.time() * 1000)}.webp"
    with Image.open(src_path) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGB")
        im.thumbnail((640, 640), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="WEBP", quality=88)
        atomic_write_bytes(out_path, buf.getvalue())
    return out_path


def _mask_base_extension(data: bytes, filename: str | None) -> str:
    try:
        info = probe_image(
            data, name=filename or "base.png", require_extension=False
        )
    except ImageValidationError as exc:
        raise ValueError(f"maskBase 必须是有效的 JPG/PNG/WebP 图片：{exc}") from exc
    return info.canonical_extension


def _save_mask_base(asset_dir: Path, data: bytes, filename: str | None) -> Path:
    ext = _mask_base_extension(data, filename)
    path = asset_dir / f"mask-base{ext}"
    atomic_write_bytes(path, data)
    return path


def parse_mask_data(raw: Any) -> list[dict[str, Any]]:
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise ValueError("maskData must be valid JSON") from exc
    if not isinstance(raw, list):
        raise ValueError("maskData must be a JSON array")
    if len(raw) > 500:
        raise ValueError("maskData supports at most 500 regions")
    cleaned: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError("maskData entries must be objects")
        cleaned.append(entry)
    return cleaned


def save_uploaded_file(
    filename: str,
    data: bytes,
    *,
    collection_id: str | None = None,
    mask_data: list[dict[str, Any]] | None = None,
    mask_base: bytes | None = None,
    mask_base_filename: str | None = None,
    allow_i2i: bool = False,
) -> dict[str, Any]:
    if collection_id:
        with get_conn() as conn:
            col_row = conn.execute(
                "SELECT dataset_type FROM collections WHERE id = ?",
                (collection_id,),
            ).fetchone()
        if col_row and (col_row["dataset_type"] or "") == "annotation":
            raise ValueError(
                "标注数据集不支持直接上传素材，请通过检测结果接口创建源图引用"
            )
        if col_row and (col_row["dataset_type"] or "") == "i2i" and not allow_i2i:
            raise ValueError(I2I_SINGLE_ASSET_ERROR)
    raw_name = Path(filename or "upload.png").name
    ext = Path(raw_name).suffix.lower() or ".png"
    is_video = ext in VIDEO_EXTS
    asset_id = f"ast_{uuid.uuid4().hex[:12]}"
    now_ms = int(time.time() * 1000)

    if is_video:
        kind = "video"
        width, height = 1280, 720
        aspect_ratio, numeric_ratio = "16:9", round(16 / 9, 4)
        dimensions = "1280x720"
        resolution = "720p"
    else:
        try:
            info = probe_image(data, name=raw_name, require_extension=False)
            width, height = info.width, info.height
        except ImageValidationError as exc:
            raise ValueError(str(exc)) from exc
        kind = "image"
        aspect_ratio, numeric_ratio = _aspect_label(width, height)
        dimensions = f"{width}x{height}"
        resolution = "2K" if max(width, height) >= 1600 else "1K"

    sha256 = hashlib.sha256(data).hexdigest()
    if mask_base:
        _mask_base_extension(mask_base, mask_base_filename)
    asset_dir = blobs_dir() / asset_id
    orig_path = asset_dir / f"orig{ext if ext in IMAGE_EXTS or is_video else '.png'}"
    atomic_write_bytes(orig_path, data)
    mask_base_path: Path | None = None
    if mask_base:
        mask_base_path = _save_mask_base(asset_dir, mask_base, mask_base_filename)
    mask_json = json.dumps(mask_data or [], ensure_ascii=False)

    thumb_path = generate_thumbnail(orig_path, asset_id, "orig")

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO assets (
                id, title, kind, origin, aspect_ratio, numeric_ratio, dimensions,
                resolution, orig_path, current_path, thumb_path, sha256,
                favorite, collection_id, date_group, created_at, trashed,
                upscaled, crop_skipped, caption, caption_status,
                mask_data_json, mask_base_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, '今天', ?, 0, 0, 0, '', 'none', ?, ?)
            """,
            (
                asset_id,
                raw_name,
                kind,
                "uploaded",
                aspect_ratio,
                numeric_ratio,
                dimensions,
                resolution,
                str(orig_path),
                str(orig_path),
                str(thumb_path) if thumb_path else str(orig_path),
                sha256,
                collection_id,
                now_ms,
                mask_json,
                str(mask_base_path) if mask_base_path else None,
            ),
        )
        row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        touch_collections_updated_at(conn, [collection_id], ts_ms=now_ms)

    serialized = serialize_asset(row)
    event_bus.publish("asset.created", {"asset": serialized})
    return serialized


def _aspect_to_dims(aspect: str, resolution: str) -> tuple[int, int]:
    try:
        parts = [float(p) for p in aspect.split(":")]
        if len(parts) == 2 and parts[0] > 0 and parts[1] > 0:
            r = parts[0] / parts[1]
        else:
            r = 2 / 3
    except ValueError:
        r = 2 / 3
    base = 1024 if resolution == "2K" else 768
    if r >= 1:
        w = int(round(base * min(r, 2.0)))
        h = int(round(w / r))
    else:
        h = int(round(base / max(r, 0.5)))
        w = int(round(h * r))
    return max(256, w), max(256, h)


def generate_prompt_assets(
    *,
    prompt: str,
    mode: str = "image",
    aspect_ratio: str = "2:3",
    model: str = "Flux.1 Dev",
    resolution: str = "1K",
    thinking_level: str = "medium",
    count: int = 1,
    collection_id: str | None = None,
    ingredient_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    width, height = _aspect_to_dims(aspect_ratio, resolution)
    ar_label, num_ratio = _aspect_label(width, height)
    title_base = (prompt or "未命名创作").strip()[:48]
    created: list[dict[str, Any]] = []
    safe_count = max(1, min(4, int(count or 1)))

    for idx in range(safe_count):
        asset_id = f"ast_{uuid.uuid4().hex[:12]}"
        now_ms = int(time.time() * 1000) + idx
        seed_val = int(hashlib.sha256(f"{prompt}:{idx}:{now_ms}".encode()).hexdigest()[:8], 16)
        r0 = 24 + (seed_val % 48)
        g0 = 28 + ((seed_val >> 6) % 52)
        b0 = 42 + ((seed_val >> 12) % 68)

        img = Image.new("RGB", (width, height), (r0, g0, b0))
        draw = ImageDraw.Draw(img)
        for step in range(0, height, 6):
            t = step / max(1, height)
            col = (
                min(255, int(r0 + t * 54)),
                min(255, int(g0 + t * 42)),
                min(255, int(b0 + t * 65)),
            )
            draw.rectangle([0, step, width, min(height, step + 6)], fill=col)

        cx, cy = width // 2, height // 2
        rad = min(width, height) // 4
        draw.ellipse(
            [cx - rad, cy - rad, cx + rad, cy + rad],
            outline=(168, 199, 250),
            width=max(2, width // 180),
        )
        draw.rectangle(
            [24, height - 64, width - 24, height - 20],
            fill=(19, 19, 20),
            outline=(90, 100, 120),
        )
        draw.text((38, height - 48), f"{model} | {title_base[:28]}", fill=(235, 240, 250))

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        png_bytes = buf.getvalue()
        sha256 = hashlib.sha256(png_bytes).hexdigest()

        orig_path = blobs_dir() / asset_id / "orig.png"
        atomic_write_bytes(orig_path, png_bytes)
        thumb_path = generate_thumbnail(orig_path, asset_id, "gen")

        title = f"{title_base} #{idx + 1}" if safe_count > 1 else title_base
        with get_conn() as conn:
            conn.execute(
                """
                INSERT INTO assets (
                    id, title, kind, origin, aspect_ratio, numeric_ratio, dimensions,
                    duration_sec, resolution, model, thinking_level, prompt, ingredient_ids_json,
                    orig_path, current_path, thumb_path, sha256,
                    favorite, collection_id, date_group, created_at, trashed,
                    upscaled, crop_skipped, caption, caption_status
                ) VALUES (?, ?, ?, 'generated', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, '今天', ?, 0, 0, 0, '', 'none')
                """,
                (
                    asset_id,
                    title,
                    "video" if mode == "video" else "image",
                    ar_label,
                    num_ratio,
                    f"{width}x{height}",
                    8 if mode == "video" else None,
                    resolution,
                    model,
                    thinking_level,
                    prompt,
                    json.dumps(ingredient_ids or []),
                    str(orig_path),
                    str(orig_path),
                    str(thumb_path) if thumb_path else str(orig_path),
                    sha256,
                    collection_id,
                    now_ms,
                ),
            )
            row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
            touch_collections_updated_at(conn, [collection_id], ts_ms=now_ms)
        serialized = serialize_asset(row)
        event_bus.publish("asset.created", {"asset": serialized})
        created.append(serialized)
    return created


def update_asset_mask(
    asset_id: str,
    filename: str,
    data: bytes,
    *,
    mask_data: list[dict[str, Any]] | None = None,
    mask_base: bytes | None = None,
    mask_base_filename: str | None = None,
) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if not row:
            raise KeyError(f"Asset not found: {asset_id}")
        if row["kind"] != "image":
            raise ValueError("Only image assets support mask editing")

    raw_name = Path(filename or "masked.png").name
    ext = Path(raw_name).suffix.lower() or ".png"
    if ext not in IMAGE_EXTS:
        ext = ".png"
    try:
        info = probe_image(data, name=raw_name, require_extension=False)
    except ImageValidationError as exc:
        raise ValueError(str(exc)) from exc
    if mask_base:
        _mask_base_extension(mask_base, mask_base_filename)
    asset_dir = blobs_dir() / asset_id
    asset_dir.mkdir(parents=True, exist_ok=True)
    out_path = asset_dir / f"masked_{int(time.time() * 1000)}{ext}"
    atomic_write_bytes(out_path, data)
    thumb_path = generate_thumbnail(out_path, asset_id, "mask")
    base_path: Path | None = None
    if mask_base:
        base_path = _save_mask_base(asset_dir, mask_base, mask_base_filename)
    mask_json = json.dumps(mask_data or [], ensure_ascii=False)
    sha256 = hashlib.sha256(data).hexdigest()
    ar_label, num_ratio = _aspect_label(info.width, info.height)

    with get_conn() as conn:
        if base_path is not None:
            conn.execute(
                """
                UPDATE assets
                SET current_path = ?, thumb_path = ?, sha256 = ?,
                    dimensions = ?, aspect_ratio = ?, numeric_ratio = ?,
                    mask_data_json = ?, mask_base_path = ?
                WHERE id = ?
                """,
                (
                    str(out_path),
                    str(thumb_path) if thumb_path else str(out_path),
                    sha256,
                    f"{info.width}x{info.height}",
                    ar_label,
                    num_ratio,
                    mask_json,
                    str(base_path),
                    asset_id,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE assets
                SET current_path = ?, thumb_path = ?, sha256 = ?,
                    dimensions = ?, aspect_ratio = ?, numeric_ratio = ?,
                    mask_data_json = ?
                WHERE id = ?
                """,
                (
                    str(out_path),
                    str(thumb_path) if thumb_path else str(out_path),
                    sha256,
                    f"{info.width}x{info.height}",
                    ar_label,
                    num_ratio,
                    mask_json,
                    asset_id,
                ),
            )
        updated = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        touch_collections_updated_at(conn, [updated["collection_id"]])

    serialized = serialize_asset(updated)
    event_bus.publish("asset.updated", {"asset": serialized})
    return serialized


def apply_crop(asset_id: str, x: float, y: float, w: float, h: float) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if not row:
            raise KeyError(f"Asset not found: {asset_id}")
        source_path = Path(row["hr_path"] or row["orig_path"])
        if not source_path.exists():
            raise FileNotFoundError(f"Source file missing: {source_path}")

    with Image.open(source_path) as im:
        im = ImageOps.exif_transpose(im)
        left, top, right, bottom = fraction_box(
            im.width, im.height, x / 100.0, y / 100.0, w / 100.0, h / 100.0
        )
        cropped = im.crop((left, top, right, bottom))
        cw, ch = cropped.size
        buf = io.BytesIO()
        cropped.save(buf, format="PNG")
        png_bytes = buf.getvalue()

    crop_path = blobs_dir() / asset_id / f"crop_{int(time.time() * 1000)}.png"
    atomic_write_bytes(crop_path, png_bytes)
    thumb_path = generate_thumbnail(crop_path, asset_id, "crop")
    ar_label, num_ratio = _aspect_label(cw, ch)
    box_json = json.dumps({"x": x, "y": y, "w": w, "h": h})

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE assets
            SET current_path = ?, thumb_path = ?, dimensions = ?,
                aspect_ratio = ?, numeric_ratio = ?, crop_box_json = ?, crop_skipped = 0
            WHERE id = ?
            """,
            (
                str(crop_path),
                str(thumb_path) if thumb_path else str(crop_path),
                f"{cw}x{ch}",
                ar_label,
                num_ratio,
                box_json,
                asset_id,
            ),
        )
        updated = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        touch_collections_updated_at(conn, [updated["collection_id"]])

    serialized = serialize_asset(updated)
    event_bus.publish("asset.updated", {"asset": serialized})
    return serialized


def auto_crop_nearest(asset_id: str) -> tuple[dict[str, Any], str]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if not row:
            raise KeyError(f"Asset not found: {asset_id}")
        source_path = Path(row["hr_path"] or row["orig_path"])
        if not source_path.exists():
            raise FileNotFoundError(f"Source file missing: {source_path}")

    with Image.open(source_path) as im:
        im = ImageOps.exif_transpose(im)
        w, h = im.size
    preset = nearest_aspect(w, h)
    fx, fy, fw, fh = max_centered_aspect_fractions(w, h, preset)
    updated = apply_crop(asset_id, fx * 100.0, fy * 100.0, fw * 100.0, fh * 100.0)
    return updated, preset.id


def skip_crop(asset_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if not row:
            raise KeyError(f"Asset not found: {asset_id}")
        conn.execute(
            "UPDATE assets SET crop_skipped = 1, crop_box_json = NULL WHERE id = ?",
            (asset_id,),
        )
        updated = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    serialized = serialize_asset(updated)
    event_bus.publish("asset.updated", {"asset": serialized})
    return serialized


def restore_crop(asset_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if not row:
            raise KeyError(f"Asset not found: {asset_id}")
        restore_path = Path(row["hr_path"] or row["orig_path"])
        if not restore_path.exists():
            raise FileNotFoundError(f"Source file missing: {restore_path}")

    with Image.open(restore_path) as im:
        im = ImageOps.exif_transpose(im)
        rw, rh = im.size
    ar_label, num_ratio = _aspect_label(rw, rh)
    thumb_path = generate_thumbnail(restore_path, asset_id, "restore")

    with get_conn() as conn:
        conn.execute(
            """
            UPDATE assets
            SET current_path = ?, thumb_path = ?, dimensions = ?,
                aspect_ratio = ?, numeric_ratio = ?, crop_box_json = NULL, crop_skipped = 0
            WHERE id = ?
            """,
            (
                str(restore_path),
                str(thumb_path) if thumb_path else str(restore_path),
                f"{rw}x{rh}",
                ar_label,
                num_ratio,
                asset_id,
            ),
        )
        updated = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()

    serialized = serialize_asset(updated)
    event_bus.publish("asset.updated", {"asset": serialized})
    return serialized


def _clone_asset_row(
    r: dict[str, Any],
    *,
    target_collection_id: str | None,
    title_suffix: str = "",
) -> dict[str, Any]:
    new_id = f"ast_{uuid.uuid4().hex[:12]}"
    now_ms = int(time.time() * 1000)
    new_dir = blobs_dir() / new_id
    new_dir.mkdir(parents=True, exist_ok=True)

    orig_src = Path(r["orig_path"])
    new_orig = new_dir / orig_src.name
    if orig_src.exists():
        shutil.copy2(orig_src, new_orig)

    cur_src = Path(r["current_path"])
    if cur_src == orig_src:
        new_cur = new_orig
    else:
        new_cur = new_dir / cur_src.name
        if cur_src.exists():
            shutil.copy2(cur_src, new_cur)

    new_hr = None
    if r.get("hr_path"):
        hr_src = Path(r["hr_path"])
        candidate_hr = new_dir / hr_src.name
        if hr_src.exists():
            shutil.copy2(hr_src, candidate_hr)
            new_hr = str(candidate_hr)

    new_thumb = generate_thumbnail(new_cur, new_id, "dup")

    new_mask_base = None
    if r.get("mask_base_path"):
        mb_src = Path(r["mask_base_path"])
        if mb_src.exists():
            candidate_mb = new_dir / mb_src.name
            shutil.copy2(mb_src, candidate_mb)
            new_mask_base = str(candidate_mb)

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO assets (
                id, title, kind, origin, aspect_ratio, numeric_ratio, dimensions,
                duration_sec, resolution, model, thinking_level, prompt, ingredient_ids_json,
                orig_path, current_path, hr_path, thumb_path, sha256,
                favorite, collection_id, date_group, created_at, trashed,
                upscaled, upscale_scale, crop_box_json, crop_skipped,
                caption, caption_status, caption_model, description, mask_data_json, mask_base_path
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, '今天', ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_id,
                f"{r['title']}{title_suffix}",
                r["kind"],
                r["origin"],
                r["aspect_ratio"],
                r["numeric_ratio"],
                r.get("dimensions"),
                r.get("duration_sec"),
                r.get("resolution"),
                r.get("model"),
                r.get("thinking_level"),
                r.get("prompt"),
                r.get("ingredient_ids_json"),
                str(new_orig),
                str(new_cur),
                new_hr,
                str(new_thumb) if new_thumb else str(new_cur),
                r.get("sha256"),
                target_collection_id,
                now_ms,
                r["upscaled"],
                r.get("upscale_scale"),
                r.get("crop_box_json"),
                r["crop_skipped"],
                r.get("caption") or "",
                r.get("caption_status") or "none",
                r.get("caption_model"),
                r.get("description") or "",
                r.get("mask_data_json") or "[]",
                new_mask_base,
            ),
        )
        new_row = conn.execute("SELECT * FROM assets WHERE id = ?", (new_id,)).fetchone()
        touch_collections_updated_at(conn, [target_collection_id], ts_ms=now_ms)

    serialized = serialize_asset(new_row)
    event_bus.publish("asset.created", {"asset": serialized})
    return serialized


def duplicate_asset(asset_id: str) -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if not row:
            raise KeyError(f"Asset not found: {asset_id}")
        r = dict(row)
    return _clone_asset_row(
        r,
        target_collection_id=r.get("collection_id"),
        title_suffix=" 副本",
    )


def copy_assets_to_collection(
    asset_ids: list[str],
    target_collection_id: str | None,
    *,
    allow_i2i: bool = False,
) -> dict[str, Any]:
    clean_ids = list(dict.fromkeys([aid for aid in asset_ids if aid]))
    with get_conn() as conn:
        if target_collection_id is not None:
            col = conn.execute(
                "SELECT id, dataset_type FROM collections WHERE id = ? AND trashed = 0",
                (target_collection_id,),
            ).fetchone()
            if not col:
                raise KeyError(f"Collection not found: {target_collection_id}")
            if (col["dataset_type"] or "normal") == "i2i" and not allow_i2i:
                raise ValueError(I2I_SINGLE_ASSET_ERROR)
            sha_rows = conn.execute(
                "SELECT sha256 FROM assets WHERE trashed = 0 AND collection_id = ? AND sha256 IS NOT NULL",
                (target_collection_id,),
            ).fetchall()
        else:
            sha_rows = conn.execute(
                "SELECT sha256 FROM assets WHERE trashed = 0 AND collection_id IS NULL AND sha256 IS NOT NULL"
            ).fetchall()
        existing_shas = {str(r["sha256"]) for r in sha_rows if r["sha256"]}

        if not clean_ids:
            return {"assets": [], "skipped": 0}

        placeholders = ",".join("?" for _ in clean_ids)
        src_rows = conn.execute(
            f"SELECT * FROM assets WHERE trashed = 0 AND id IN ({placeholders})",
            clean_ids,
        ).fetchall()
        by_id = {r["id"]: dict(r) for r in src_rows}

    created: list[dict[str, Any]] = []
    skipped = 0
    for aid in clean_ids:
        row_dict = by_id.get(aid)
        if not row_dict:
            continue
        sha = str(row_dict.get("sha256") or "")
        if sha and sha in existing_shas:
            skipped += 1
            continue
        cloned = _clone_asset_row(
            row_dict,
            target_collection_id=target_collection_id,
            title_suffix="",
        )
        if sha:
            existing_shas.add(sha)
        created.append(cloned)
    return {"assets": created, "skipped": skipped}


def _relocate_stored_path(value: str | None, workspace_root: Path) -> Path | None:
    """Re-anchor a stored absolute path inside the active workspace.

    Asset rows store absolute paths, but a workspace move (legacy flat layout ->
    ``data/workspace/<id>/``, or splitting a dataset into its own workspace)
    leaves those paths pointing at a folder that no longer exists. Re-derive the
    path from the workspace-relative tail (``blobs/<asset_id>/x`` or
    ``.thumbs/<name>``) so the file resolves in whatever workspace is active.
    """
    if not value:
        return None
    raw = str(value)
    for sub in ("blobs", ".thumbs"):
        marker = f"/{sub}/"
        idx = raw.find(marker)
        if idx == -1:
            continue
        return workspace_root / sub / raw[idx + len(marker) :]
    path = Path(raw)
    return path if path.is_absolute() else None


def resolve_asset_file(value: str | None) -> Path | None:
    """Resolve a stored asset path against the active workspace.

    Asset rows keep absolute paths, so any code reading ``current_path`` /
    ``orig_path`` must re-anchor them before touching the filesystem; otherwise a
    workspace move leaves the row pointing at a folder that no longer exists.
    """
    return _relocate_stored_path(value, _workspace_root())


def resolve_media_path(asset_id: str, variant: str = "current") -> Path:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT orig_path, current_path, hr_path, thumb_path, mask_base_path FROM assets WHERE id = ?",
            (asset_id,),
        ).fetchone()
        if not row:
            raise KeyError(f"Asset not found: {asset_id}")
        root = _workspace_root()
        if variant == "orig":
            candidate = _relocate_stored_path(row["orig_path"], root)
        elif variant == "mask-base":
            candidate = _relocate_stored_path(row["mask_base_path"], root)
        elif variant == "thumb":
            candidate = _relocate_stored_path(row["thumb_path"], root)
            if candidate is None or not candidate.exists():
                candidate = _relocate_stored_path(row["current_path"], root)
        elif variant == "hr":
            candidate = _relocate_stored_path(row["hr_path"], root)
        else:
            candidate = _relocate_stored_path(row["current_path"], root)
        if candidate is None or not candidate.exists():
            raise FileNotFoundError(f"Media file missing: {candidate}")
        return candidate
