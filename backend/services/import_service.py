"""Read-only scanner and selective importer for legacy Latent Forge data and local folders."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import time
from typing import Any
from urllib.parse import quote
import uuid

from PIL import Image, ImageOps

from ldp.media import IMAGE_EXTS

from ..config import REPO_ROOT, blobs_dir, db_path, thumbs_dir, train_samples_dir
from ..db import get_conn, get_server_conn, servers_db_path
from ..events import event_bus
from .media_service import _aspect_label, atomic_write_bytes

_VALID_SCHEMES = {"anime_character", "real_person", "style", "scenery"}
_VALID_CAPTION_MODES = {"long", "short", "tags"}


def get_legacy_data_root() -> Path:
    override = os.environ.get("LATENT_FORGE_IMPORT_SOURCE_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return (REPO_ROOT / "data").resolve()


def _read_json_safe(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _list_top_images(folder: Path) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(
        (p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS),
        key=lambda p: p.name.lower(),
    )


def _list_reserve_images(folder: Path) -> list[Path]:
    """Curated spare source images kept in ``_reserve``.

    These are real assets that the curation step set aside rather than rejected,
    so they must be imported alongside the folder's main images.
    """
    reserve = folder / "_reserve"
    return _list_top_images(reserve)


def _list_original_images(folder: Path) -> list[Path]:
    """Pre-crop originals kept in ``_original``.

    Cropping overwrites the working copy, so the untrimmed source survives only
    here. They are real assets too; importing them keeps the pre-crop versions
    browsable instead of losing them with the crop.
    """
    original = folder / "_original"
    return _list_top_images(original)


def _load_captions_map(folder: Path, images: list[Path]) -> dict[str, str]:
    captions: dict[str, str] = {}
    cap_json = _read_json_safe(folder / "captions.json")
    if isinstance(cap_json, dict):
        for k, v in cap_json.items():
            if isinstance(v, str) and v.strip():
                captions[str(k)] = v.strip()
            elif isinstance(v, dict):
                txt = str(v.get("caption") or v.get("text") or "").strip()
                if txt:
                    captions[str(k)] = txt

    for img in images:
        if img.name in captions:
            continue
        if img.stem in captions:
            captions[img.name] = captions[img.stem]
            continue
        txt_path = img.with_suffix(".txt")
        if txt_path.is_file():
            try:
                content = txt_path.read_text(encoding="utf-8").strip()
                if content:
                    captions[img.name] = content
            except OSError:
                pass
    return captions


def _extract_folder_meta(folder: Path, kind: str) -> dict[str, Any]:
    info = _read_json_safe(folder / "dataset_info.json")
    info = info if isinstance(info, dict) else {}
    cfg = info.get("cfg") if isinstance(info.get("cfg"), dict) else {}
    i2i_info = _read_json_safe(folder / "i2i.json")
    i2i_info = i2i_info if isinstance(i2i_info, dict) else {}

    trigger = str(
        info.get("trigger") or cfg.get("trigger") or i2i_info.get("trigger") or ""
    ).strip()
    raw_type = str(
        info.get("type")
        or info.get("dataset_type")
        or cfg.get("type")
        or i2i_info.get("type")
        or ""
    ).lower()
    has_start_end = (folder / "start").is_dir() and (folder / "end").is_dir()
    has_control_dir = (folder / "_control").is_dir() and bool(_list_top_images(folder / "_control"))
    is_i2i = (
        raw_type == "i2i"
        or bool(info.get("control_dir") or info.get("pairs") or i2i_info)
        or (folder / "pairs.json").is_file()
        or has_start_end
        or has_control_dir
    )
    raw_scheme = str(
        info.get("scheme") or cfg.get("scheme") or i2i_info.get("scheme") or "style"
    ).strip()
    scheme = raw_scheme if raw_scheme in _VALID_SCHEMES else "style"
    raw_mode = str(
        info.get("caption_mode") or cfg.get("mode") or i2i_info.get("caption_mode") or "long"
    ).strip()
    caption_mode = raw_mode if raw_mode in _VALID_CAPTION_MODES else "long"
    edit_instruction = str(
        i2i_info.get("edit_instruction") or info.get("edit_instruction") or ""
    ).strip()

    return {
        "triggerWord": trigger,
        "datasetType": "i2i" if is_i2i else "t2i",
        "scheme": scheme,
        "captionMode": caption_mode,
        "editInstruction": edit_instruction,
        "hasHr": (folder / "_hr").is_dir() if kind == "raw" else False,
    }


def _inspect_folder_images(folder: Path) -> dict[str, Any]:
    """Detect flat vs i2i (start/end or _control) image layout inside a legacy folder."""
    top_images = _list_top_images(folder)
    control_dir = folder / "_control"
    start_dir = folder / "start"
    end_dir = folder / "end"
    # _reserve holds curated spare source images. They are real assets, so they
    # count towards the folder's contents instead of being silently ignored.
    reserve_images = _list_reserve_images(folder)
    original_images = _list_original_images(folder)

    if control_dir.is_dir():
        control_images = _list_top_images(control_dir)
        if control_images and top_images:
            return {
                "layout": "control_flat",
                "startImages": control_images,
                "endImages": top_images,
                "previewRelPaths": [p.name for p in top_images[:3]],
            }

    if start_dir.is_dir() or end_dir.is_dir():
        start_images = _list_top_images(start_dir)
        end_images = _list_top_images(end_dir)
        if start_images or end_images:
            if end_images:
                previews = [f"end/{p.name}" for p in end_images[:3]]
            else:
                previews = [f"start/{p.name}" for p in start_images[:3]]
            return {
                "layout": "start_end",
                "startImages": start_images,
                "endImages": end_images,
                "previewRelPaths": previews,
            }

    # Patch packs keep their pairs under _i2i/inbox/{start,end} instead of a
    # top-level start/end folder. Without this branch such a folder looks empty
    # and the scanner skips the whole pack.
    inbox = folder / "_i2i" / "inbox"
    if inbox.is_dir():
        start_images = _list_top_images(inbox / "start")
        end_images = _list_top_images(inbox / "end")
        if start_images or end_images:
            previews = (
                [f"_i2i/inbox/end/{p.name}" for p in end_images[:3]]
                if end_images
                else [f"_i2i/inbox/start/{p.name}" for p in start_images[:3]]
            )
            return {
                "layout": "start_end",
                "startImages": start_images,
                "endImages": end_images,
                "previewRelPaths": previews,
            }

    return {
        "layout": "flat",
        "images": top_images + reserve_images + original_images,
        "previewRelPaths": [
            p.name for p in (top_images or reserve_images or original_images)[:3]
        ],
    }


def _scan_server_configs(source_root: Path, existing_urls: set[str]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []

    fizgig = _read_json_safe(source_root / "fizgig.json")
    if isinstance(fizgig, dict):
        insts = fizgig.get("instances")
        if isinstance(insts, list):
            for idx, inst in enumerate(insts):
                if not isinstance(inst, dict) or not inst.get("url"):
                    continue
                url = str(inst["url"]).strip()
                results.append(
                    {
                        "id": f"fizgig:{inst.get('id') or idx}",
                        "kind": "fizgig",
                        "name": str(inst.get("name") or "Fizgig"),
                        "url": url,
                        "gpu": str(inst.get("gpu") or "") or None,
                        "modelName": None,
                        "hasSecret": bool(inst.get("proxy_token") or inst.get("password")),
                        "alreadyImported": url in existing_urls,
                    }
                )
        elif fizgig.get("url"):
            url = str(fizgig["url"]).strip()
            results.append(
                {
                    "id": "fizgig:default",
                    "kind": "fizgig",
                    "name": "Fizgig",
                    "url": url,
                    "gpu": None,
                    "modelName": None,
                    "hasSecret": bool(fizgig.get("proxy_token") or fizgig.get("password")),
                    "alreadyImported": url in existing_urls,
                }
            )

    modal = _read_json_safe(source_root / "modal.json")
    if isinstance(modal, dict):
        insts = modal.get("instances")
        if isinstance(insts, list):
            for idx, inst in enumerate(insts):
                if not isinstance(inst, dict):
                    continue
                url = str(inst.get("url") or inst.get("web_url") or "https://modal.com").strip()
                results.append(
                    {
                        "id": f"modal:{inst.get('id') or idx}",
                        "kind": "modal",
                        "name": f"Modal · {inst.get('name') or 'default'}",
                        "url": url,
                        "gpu": str(inst.get("default_gpu") or inst.get("gpu") or "L40S (48GB)"),
                        "modelName": None,
                        "hasSecret": bool(inst.get("proxy_token") or inst.get("token")),
                        "alreadyImported": url in existing_urls,
                    }
                )

    comfy = _read_json_safe(source_root / "comfyui.json")
    if isinstance(comfy, dict):
        endpoints = comfy.get("endpoints")
        if isinstance(endpoints, list) and endpoints:
            for idx, ep in enumerate(endpoints):
                if not isinstance(ep, dict) or not ep.get("url"):
                    continue
                url = str(ep["url"]).strip()
                results.append(
                    {
                        "id": f"comfyui:{ep.get('id') or idx}",
                        "kind": "comfyui",
                        "name": str(ep.get("name") or "ComfyUI SeedVR2"),
                        "url": url,
                        "gpu": f"max {comfy.get('max_short_edge', 1280)}px",
                        "modelName": None,
                        "hasSecret": bool(ep.get("proxy_token")),
                        "alreadyImported": url in existing_urls,
                    }
                )
        elif comfy.get("url"):
            url = str(comfy["url"]).strip()
            results.append(
                {
                    "id": "comfyui:default",
                    "kind": "comfyui",
                    "name": "ComfyUI SeedVR2",
                    "url": url,
                    "gpu": f"max {comfy.get('max_short_edge', 1280)}px",
                    "modelName": None,
                    "hasSecret": bool(comfy.get("proxy_token")),
                    "alreadyImported": url in existing_urls,
                }
            )

    caption = _read_json_safe(source_root / "caption.json")
    if isinstance(caption, dict):
        insts = caption.get("instances")
        if isinstance(insts, list):
            for idx, inst in enumerate(insts):
                if not isinstance(inst, dict) or not inst.get("url"):
                    continue
                url = str(inst["url"]).strip()
                results.append(
                    {
                        "id": f"caption:{inst.get('id') or idx}",
                        "kind": "caption",
                        "name": str(inst.get("name") or "Caption VLM"),
                        "url": url,
                        "gpu": None,
                        "modelName": str(inst.get("model") or "") or None,
                        "hasSecret": bool(inst.get("api_key")),
                        "alreadyImported": url in existing_urls,
                    }
                )
        elif caption.get("url"):
            url = str(caption["url"]).strip()
            results.append(
                {
                    "id": "caption:default",
                    "kind": "caption",
                    "name": "Caption VLM",
                    "url": url,
                    "gpu": None,
                    "modelName": str(caption.get("model") or "") or None,
                    "hasSecret": bool(caption.get("api_key")),
                    "alreadyImported": url in existing_urls,
                }
            )

    return results


def _legacy_server_extras(source_root: Path, candidate_id: str) -> dict[str, Any]:
    """Resolve auth secrets and config_json for a scanned server candidate during import."""
    kind, _, ident = candidate_id.partition(":")
    if kind == "fizgig":
        raw = _read_json_safe(source_root / "fizgig.json")
        if isinstance(raw, dict):
            insts = raw.get("instances")
            row = None
            if isinstance(insts, list):
                for idx, inst in enumerate(insts):
                    if isinstance(inst, dict) and str(inst.get("id") or idx) == ident:
                        row = inst
                        break
            elif ident == "default":
                row = raw
            if row:
                launcher = row.get("launcher") if isinstance(row.get("launcher"), dict) else {}
                return {
                    "auth_token": str(row.get("proxy_token") or "").strip() or None,
                    "auth_password": str(row.get("password") or "").strip() or None,
                    "auto_stop_idle": 0,
                    "config_json": json.dumps({"launcher": launcher}, ensure_ascii=False),
                }
    elif kind == "modal":
        raw = _read_json_safe(source_root / "modal.json")
        if isinstance(raw, dict) and isinstance(raw.get("instances"), list):
            for idx, inst in enumerate(raw["instances"]):
                if isinstance(inst, dict) and str(inst.get("id") or idx) == ident:
                    return {
                        "auth_token": str(inst.get("proxy_token") or inst.get("token") or "").strip() or None,
                        "auth_password": None,
                        "auto_stop_idle": int(bool(inst.get("auto_stop", True))),
                        "config_json": json.dumps(inst, ensure_ascii=False),
                    }
    elif kind == "comfyui":
        raw = _read_json_safe(source_root / "comfyui.json")
        if isinstance(raw, dict):
            cfg: dict[str, Any] = {
                "max_short_edge": int(raw.get("max_short_edge") or 1280),
                "workflow": str(raw.get("workflow") or ""),
                "color_correction": str(raw.get("color_correction") or "lab"),
            }
            if raw.get("max_resolution"):
                cfg["max_resolution"] = int(raw["max_resolution"])
            token = str(raw.get("proxy_token") or "").strip()
            endpoints = raw.get("endpoints")
            if isinstance(endpoints, list) and endpoints:
                for idx, ep in enumerate(endpoints):
                    if isinstance(ep, dict) and str(ep.get("id") or idx) == ident:
                        token = str(ep.get("proxy_token") or "").strip()
                        break
            return {
                "auth_token": token or None,
                "auth_password": None,
                "auto_stop_idle": 1,
                "config_json": json.dumps(cfg, ensure_ascii=False),
            }
    elif kind == "caption":
        raw = _read_json_safe(source_root / "caption.json")
        if isinstance(raw, dict):
            insts = raw.get("instances")
            row = None
            if isinstance(insts, list):
                for idx, inst in enumerate(insts):
                    if isinstance(inst, dict) and str(inst.get("id") or idx) == ident:
                        row = inst
                        break
            elif ident == "default":
                row = raw
            if row:
                openai_cfg = row.get("openai") if isinstance(row.get("openai"), dict) else {}
                tok = str(row.get("api_key") or openai_cfg.get("api_key") or "").strip()
                return {
                    "auth_token": tok or None,
                    "auth_password": None,
                    "auto_stop_idle": 0,
                    "config_json": json.dumps(row, ensure_ascii=False),
                }
    return {"auth_token": None, "auth_password": None, "auto_stop_idle": 1, "config_json": "{}"}


def scan_sources(source_root: Path | None = None) -> dict[str, Any]:
    root = (source_root or get_legacy_data_root()).resolve()
    with get_conn() as conn:
        existing_cols = {
            r["name"]
            for r in conn.execute("SELECT name FROM collections WHERE trashed = 0").fetchall()
        }
        existing_jobs = {
            r["id"] for r in conn.execute("SELECT id FROM training_jobs").fetchall()
        }
    with get_server_conn() as conn:
        existing_urls = {
            r["url"] for r in conn.execute("SELECT url FROM servers").fetchall()
        }

    folders: list[dict[str, Any]] = []
    for kind in ("raw", "dataset"):
        base = root / kind
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir(), key=lambda p: p.name.lower()):
            if not child.is_dir() or child.name.startswith("."):
                continue
            layout_info = _inspect_folder_images(child)
            layout = layout_info["layout"]
            if layout == "flat":
                images = layout_info["images"]
                if not images:
                    continue
                captions = _load_captions_map(child, images)
                image_count = len(images)
                captioned_count = len(captions)
            else:
                start_images = layout_info["startImages"]
                end_images = layout_info["endImages"]
                if not start_images and not end_images:
                    continue
                meta_preview_captions = _load_captions_map(child, end_images)
                image_count = len(start_images) + len(end_images)
                captioned_count = len(meta_preview_captions)
            meta = _extract_folder_meta(child, kind)
            if layout != "flat" and captioned_count == 0 and meta.get("editInstruction"):
                captioned_count = len(end_images) or len(start_images)
            previews = [
                f"/api/import/preview?kind={kind}&name={quote(child.name)}&file={quote(rel)}"
                for rel in layout_info["previewRelPaths"]
            ]
            folders.append(
                {
                    "id": f"{kind}:{child.name}",
                    "kind": kind,
                    "name": child.name,
                    "path": str(child),
                    "imageCount": image_count,
                    "captionedCount": captioned_count,
                    "triggerWord": meta["triggerWord"],
                    "datasetType": meta["datasetType"],
                    "scheme": meta["scheme"],
                    "captionMode": meta["captionMode"],
                    "hasHr": meta["hasHr"],
                    "previewUrls": previews,
                    "alreadyImported": child.name in existing_cols,
                }
            )

    training_jobs: list[dict[str, Any]] = []
    tq_path = root / "train_queue.sqlite3"
    if tq_path.is_file():
        try:
            qconn = sqlite3.connect(f"file:{tq_path}?mode=ro", uri=True)
            qconn.row_factory = sqlite3.Row
            rows = qconn.execute(
                "SELECT id, created, status, payload FROM jobs ORDER BY created DESC"
            ).fetchall()
            qconn.close()
            for r in rows:
                try:
                    payload = json.loads(r["payload"])
                except ValueError:
                    payload = {}
                jid = str(r["id"])
                lora_name = str(payload.get("lora_name") or payload.get("lora") or jid)
                ds_name = str(payload.get("dataset") or lora_name)
                samples_dir = root / "train_samples" / jid
                sample_count = len(_list_top_images(samples_dir)) if samples_dir.is_dir() else 0
                training_jobs.append(
                    {
                        "id": jid,
                        "loraName": lora_name,
                        "datasetName": ds_name,
                        "status": str(r["status"] or "completed"),
                        "epochs": int(payload.get("epochs") or payload.get("formal_epochs") or 20),
                        "family": str(payload.get("family") or ""),
                        "createdAt": int((r["created"] or time.time()) * 1000),
                        "sampleCount": sample_count,
                        "alreadyImported": jid in existing_jobs,
                    }
                )
        except sqlite3.Error:
            pass

    servers = _scan_server_configs(root, existing_urls)
    return {
        "sourceRoot": str(root),
        "folders": folders,
        "trainingJobs": training_jobs,
        "servers": servers,
    }


def resolve_preview_path(
    kind: str,
    name: str,
    filename: str,
    source_root: Path | None = None,
) -> Path:
    if kind not in ("raw", "dataset"):
        raise ValueError("Invalid source kind")
    root = (source_root or get_legacy_data_root()).resolve()
    base = (root / kind).resolve()
    target = (base / name / filename).resolve()
    if base not in target.parents or not target.is_file():
        raise FileNotFoundError("Preview file not found")
    if target.suffix.lower() not in IMAGE_EXTS:
        raise ValueError("Unsupported preview extension")
    return target


def _ingest_image_row(
    img_path: Path,
    *,
    col_id: str,
    created_at_ms: int,
    caption: str,
    hr_candidate: Path | None = None,
) -> tuple[str, tuple[Any, ...]] | None:
    try:
        raw_bytes = img_path.read_bytes()
        with Image.open(io.BytesIO(raw_bytes)) as im:
            im = ImageOps.exif_transpose(im)
            width, height = im.size
            if im.mode not in ("RGB", "RGBA"):
                thumb_im = im.convert("RGB")
            else:
                thumb_im = im.copy()
            thumb_im.thumbnail((480, 480), Image.Resampling.LANCZOS)
            tbuf = io.BytesIO()
            thumb_im.save(tbuf, format="WEBP", quality=85)
            thumb_bytes = tbuf.getvalue()
    except Exception:
        return None

    asset_id = f"ast_{uuid.uuid4().hex[:12]}"
    ext = img_path.suffix.lower() or ".png"
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    asset_dir = blobs_dir() / asset_id
    orig_out = asset_dir / f"orig{ext}"
    atomic_write_bytes(orig_out, raw_bytes)

    hr_out_str: str | None = None
    current_out = orig_out
    upscaled = 0
    upscale_scale = None
    resolution = "2K" if max(width, height) >= 1600 else "1K"

    if hr_candidate is not None and hr_candidate.is_file():
        try:
            hr_bytes = hr_candidate.read_bytes()
            with Image.open(io.BytesIO(hr_bytes)) as hr_im:
                hr_im = ImageOps.exif_transpose(hr_im)
                width, height = hr_im.size
            hr_out = asset_dir / f"hr{hr_candidate.suffix.lower() or ext}"
            atomic_write_bytes(hr_out, hr_bytes)
            hr_out_str = str(hr_out)
            current_out = hr_out
            upscaled = 1
            upscale_scale = "2x"
            resolution = "2K"
        except Exception:
            pass

    thumb_out = thumbs_dir() / f"{asset_id}_imp.webp"
    atomic_write_bytes(thumb_out, thumb_bytes)

    ar_label, num_ratio = _aspect_label(width, height)
    row = (
        asset_id,
        img_path.name,
        "image",
        "uploaded",
        ar_label,
        num_ratio,
        f"{width}x{height}",
        resolution,
        str(orig_out),
        str(current_out),
        hr_out_str,
        str(thumb_out),
        sha256,
        col_id,
        created_at_ms,
        upscaled,
        upscale_scale,
        caption,
        "done" if caption else "none",
        "历史导入" if caption else None,
    )
    return asset_id, row


def _import_folder_into_collection(
    folder: Path,
    *,
    kind: str,
    target_name: str,
) -> tuple[str, int, int]:
    layout_info = _inspect_folder_images(folder)
    layout = layout_info["layout"]
    meta = _extract_folder_meta(folder, kind)

    col_id = f"col-{uuid.uuid4().hex[:10]}"
    now_ms = int(time.time() * 1000)
    hr_dir = folder / "_hr"

    rows_to_insert: list[tuple[Any, ...]] = []
    pool_rows: list[tuple[Any, ...]] = []
    pair_rows: list[tuple[Any, ...]] = []
    end_instruction_rows: list[tuple[Any, ...]] = []
    skipped = 0
    thumbs_dir().mkdir(parents=True, exist_ok=True)

    if layout == "flat":
        images = layout_info["images"]
        if not images:
            return "", 0, 0
        captions = _load_captions_map(folder, images)
        for idx, img_path in enumerate(images):
            hr_cand = (hr_dir / img_path.name) if kind == "raw" else None
            ingested = _ingest_image_row(
                img_path,
                col_id=col_id,
                created_at_ms=now_ms + idx,
                caption=captions.get(img_path.name, ""),
                hr_candidate=hr_cand,
            )
            if ingested is None:
                skipped += 1
                continue
            rows_to_insert.append(ingested[1])
    else:
        start_images: list[Path] = layout_info["startImages"]
        end_images: list[Path] = layout_info["endImages"]
        if not start_images and not end_images:
            return "", 0, 0
        captions = _load_captions_map(folder, end_images)
        default_inst = meta.get("editInstruction") or ""
        start_by_name: dict[str, str] = {}
        start_by_stem: dict[str, str] = {}
        end_by_name: dict[str, str] = {}
        end_by_stem: dict[str, str] = {}

        idx_counter = 0
        for img_path in start_images:
            ingested = _ingest_image_row(
                img_path,
                col_id=col_id,
                created_at_ms=now_ms + idx_counter,
                caption="",
            )
            idx_counter += 1
            if ingested is None:
                skipped += 1
                continue
            aid, row = ingested
            rows_to_insert.append(row)
            start_by_name[img_path.name] = aid
            start_by_stem.setdefault(img_path.stem, aid)
            pool_rows.append((f"pool_{uuid.uuid4().hex[:10]}", col_id, "start", aid, now_ms + idx_counter))

        for img_path in end_images:
            cap = captions.get(img_path.name, "") or default_inst
            ingested = _ingest_image_row(
                img_path,
                col_id=col_id,
                created_at_ms=now_ms + idx_counter,
                caption=cap,
            )
            idx_counter += 1
            if ingested is None:
                skipped += 1
                continue
            aid, row = ingested
            rows_to_insert.append(row)
            end_by_name[img_path.name] = aid
            end_by_stem.setdefault(img_path.stem, aid)
            pool_rows.append((f"pool_{uuid.uuid4().hex[:10]}", col_id, "end", aid, now_ms + idx_counter))

        used_start: set[str] = set()
        used_end: set[str] = set()
        pairs_json = _read_json_safe(folder / "pairs.json")
        pair_idx = 1
        if isinstance(pairs_json, dict) and isinstance(pairs_json.get("pairs"), list):
            for entry in pairs_json["pairs"]:
                if not isinstance(entry, dict):
                    continue
                s_name = str(entry.get("start") or "")
                e_name = str(entry.get("end") or "")
                s_id = start_by_name.get(s_name) or start_by_stem.get(Path(s_name).stem)
                e_id = end_by_name.get(e_name) or end_by_stem.get(Path(e_name).stem)
                if not s_id or not e_id or s_id in used_start or e_id in used_end:
                    continue
                used_start.add(s_id)
                used_end.add(e_id)
                inst = str(entry.get("instruction") or captions.get(e_name, "") or default_inst)
                pair_rows.append(
                    (f"pair_{uuid.uuid4().hex[:10]}", col_id, pair_idx, s_id, e_id, now_ms + pair_idx)
                )
                if inst.strip():
                    end_instruction_rows.append((col_id, e_id, inst.strip(), now_ms + pair_idx))
                pair_idx += 1

        # Fallback: match remaining start/end images by filename or stem
        for img_path in end_images:
            e_id = end_by_name.get(img_path.name)
            if not e_id or e_id in used_end:
                continue
            s_id = start_by_name.get(img_path.name) or start_by_stem.get(img_path.stem)
            if not s_id or s_id in used_start:
                continue
            used_start.add(s_id)
            used_end.add(e_id)
            inst = captions.get(img_path.name, "") or default_inst
            pair_rows.append(
                (f"pair_{uuid.uuid4().hex[:10]}", col_id, pair_idx, s_id, e_id, inst, now_ms + pair_idx)
            )
            if inst.strip():
                end_instruction_rows.append((col_id, e_id, inst.strip(), now_ms + pair_idx))
            pair_idx += 1

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO collections (
                id, name, parent_id, favorite, date_group, created_at, trashed,
                expanded, dataset_type, trigger_word, scheme, caption_mode
            ) VALUES (?, ?, NULL, 0, '今天', ?, 0, 1, ?, ?, ?, ?)
            """,
            (
                col_id,
                target_name.strip() or folder.name,
                now_ms,
                meta["datasetType"],
                meta["triggerWord"],
                meta["scheme"],
                meta["captionMode"],
            ),
        )
        conn.executemany(
            """
            INSERT INTO assets (
                id, title, kind, origin, aspect_ratio, numeric_ratio, dimensions,
                resolution, orig_path, current_path, hr_path, thumb_path, sha256,
                favorite, collection_id, date_group, created_at, trashed,
                upscaled, upscale_scale, crop_skipped, caption, caption_status, caption_model
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, '今天', ?, 0, ?, ?, 0, ?, ?, ?)
            """,
            rows_to_insert,
        )
        if pool_rows:
            conn.executemany(
                """
                INSERT OR IGNORE INTO i2i_pool_items (id, collection_id, side, asset_id, added_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                pool_rows,
            )
        if pair_rows:
            conn.executemany(
                """
                INSERT OR IGNORE INTO i2i_pairs (
                    id, collection_id, pair_index, start_asset_id, end_asset_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                pair_rows,
            )
        if end_instruction_rows:
            conn.executemany(
                """
                INSERT OR REPLACE INTO i2i_end_instructions (
                    collection_id, asset_id, instruction, updated_at
                ) VALUES (?, ?, ?, ?)
                """,
                end_instruction_rows,
            )

    return col_id, len(rows_to_insert), skipped


def execute_import(
    *,
    sources: list[dict[str, Any]],
    custom_folder_path: str | None = None,
    custom_collection_name: str | None = None,
    training_job_ids: list[str] | None = None,
    server_ids: list[str] | None = None,
    source_root: Path | None = None,
) -> dict[str, Any]:
    root = (source_root or get_legacy_data_root()).resolve()
    collections_created = 0
    assets_imported = 0
    skipped_files = 0
    jobs_imported = 0
    servers_imported = 0

    for pick in sources:
        kind = pick.get("kind")
        name = str(pick.get("name") or "")
        if kind not in ("raw", "dataset") or not name:
            continue
        base = (root / kind).resolve()
        folder = (base / name).resolve()
        if base not in folder.parents or not folder.is_dir():
            continue
        target_name = str(pick.get("targetName") or name).strip() or name
        cid, count, skipped = _import_folder_into_collection(
            folder, kind=kind, target_name=target_name
        )
        if cid:
            collections_created += 1
        assets_imported += count
        skipped_files += skipped

    if custom_folder_path and custom_folder_path.strip():
        custom_dir = Path(custom_folder_path.strip()).expanduser().resolve()
        if not custom_dir.is_dir():
            raise ValueError(f"自定义目录不存在：{custom_dir}")
        target_name = (custom_collection_name or custom_dir.name).strip() or custom_dir.name
        cid, count, skipped = _import_folder_into_collection(
            custom_dir, kind="raw", target_name=target_name
        )
        if cid:
            collections_created += 1
        assets_imported += count
        skipped_files += skipped

    # Import selected training history rows
    want_jobs = set(training_job_ids or [])
    tq_path = root / "train_queue.sqlite3"
    if want_jobs and tq_path.is_file():
        try:
            qconn = sqlite3.connect(f"file:{tq_path}?mode=ro", uri=True)
            qconn.row_factory = sqlite3.Row
            rows = qconn.execute("SELECT id, created, status, payload FROM jobs").fetchall()
            qconn.close()
        except sqlite3.Error:
            rows = []

        with get_conn() as conn:
            for r in rows:
                jid = str(r["id"])
                if jid not in want_jobs:
                    continue
                exists = conn.execute(
                    "SELECT 1 FROM training_jobs WHERE id = ?", (jid,)
                ).fetchone()
                if exists:
                    continue
                try:
                    payload = json.loads(r["payload"])
                except ValueError:
                    payload = {}
                lora_name = str(payload.get("lora_name") or payload.get("lora") or jid)
                ds_name = str(payload.get("dataset") or lora_name)
                epochs = int(payload.get("epochs") or payload.get("formal_epochs") or 20)
                rank = int(payload.get("rank") or 16)
                raw_status = str(r["status"] or "completed")
                phase = (
                    raw_status
                    if raw_status
                    in {
                        "queued",
                        "modal_starting",
                        "training",
                        "completed",
                        "stopped",
                    }
                    else "completed"
                )
                prompts = payload.get("sample_prompts")
                if not isinstance(prompts, list):
                    prompts = []
                # Copy sample thumbnails if present
                samples_out: list[dict[str, Any]] = []
                src_sample_dir = root / "train_samples" / jid
                if src_sample_dir.is_dir():
                    dst_sample_dir = train_samples_dir() / jid
                    dst_sample_dir.mkdir(parents=True, exist_ok=True)
                    for idx, smp in enumerate(_list_top_images(src_sample_dir)[:4]):
                        dst = dst_sample_dir / smp.name
                        shutil.copy2(smp, dst)
                        samples_out.append(
                            {
                                "id": f"smp-{jid}-{idx}",
                                "epoch": epochs,
                                "prompt": prompts[idx] if idx < len(prompts) else ds_name,
                                "thumbnailUrl": "",
                            }
                        )

                conn.execute(
                    """
                    INSERT INTO training_jobs (
                        id, dataset_id, dataset_name, trigger_word, train_mode,
                        server_name, gpu, rank, epochs, current_epoch,
                        step, total_steps, loss, lr, speed_it_per_sec, eta_sec,
                        phase, sample_prompts_json, samples_json,
                        lora_filename, created_at
                    ) VALUES (?, ?, ?, '', 't2i', ?, 'L40S', ?, ?, ?, ?, ?, 0.04, '1.0e-4', 0.0, 0, ?, ?, ?, ?, ?)
                    """,
                    (
                        jid,
                        ds_name,
                        ds_name,
                        str(payload.get("family") or "历史导入"),
                        rank,
                        epochs,
                        epochs if phase == "completed" else 0,
                        epochs * 24 if phase == "completed" else 0,
                        epochs * 24,
                        phase,
                        json.dumps(prompts, ensure_ascii=False),
                        json.dumps(samples_out, ensure_ascii=False),
                        f"{lora_name}.safetensors",
                        int((r["created"] or time.time()) * 1000),
                    ),
                )
                jobs_imported += 1

    # Import selected server configs with full secrets/config fidelity
    want_srvs = set(server_ids or [])
    if want_srvs:
        with get_server_conn() as conn:
            existing_urls = {
                r["url"] for r in conn.execute("SELECT url FROM servers").fetchall()
            }
            candidates = _scan_server_configs(root, existing_urls)
            now_ms = int(time.time() * 1000)
            for c in candidates:
                if c["id"] not in want_srvs or c["alreadyImported"]:
                    continue
                srv_id = f"srv-imp-{uuid.uuid4().hex[:8]}"
                extras = _legacy_server_extras(root, c["id"])
                tok = extras["auth_token"]
                pw = extras["auth_password"]
                conn.execute(
                    """
                    INSERT INTO servers (
                        id, kind, name, url, status, active, gpu,
                        auto_stop_idle, token_set, auth_token, password_set,
                        auth_password, config_json, model_name, created_at
                    ) VALUES (?, ?, ?, ?, 'offline', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        srv_id,
                        c["kind"],
                        c["name"],
                        c["url"],
                        c["gpu"],
                        extras["auto_stop_idle"],
                        1 if (tok or c["hasSecret"]) else 0,
                        tok,
                        1 if pw else 0,
                        pw,
                        extras["config_json"],
                        c["modelName"],
                        now_ms,
                    ),
                )
                servers_imported += 1
        if servers_imported:
            try:
                if servers_db_path().exists():
                    os.chmod(servers_db_path(), 0o600)
            except OSError:
                pass

    msg = f"导入完成：{collections_created} 个集合 / {assets_imported} 张图片"
    if jobs_imported or servers_imported:
        msg += f" / {jobs_imported} 条训练 / {servers_imported} 个节点"
    event_bus.publish("toast", {"message": msg})
    return {
        "collectionsCreated": collections_created,
        "assetsImported": assets_imported,
        "skippedFiles": skipped_files,
        "trainingJobsImported": jobs_imported,
        "serversImported": servers_imported,
        "message": msg,
    }
