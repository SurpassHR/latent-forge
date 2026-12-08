"""Instruction writing and pair-level analysis for i2i edit datasets.

The normal i2i caption stage describes pixels.  Edit LoRA training needs the
opposite: one imperative instruction per pair ("remove the censorship...").
This module writes those instructions without invoking a caption model, keeps
the previous values for rollback, and can analyse the start/end pixel diff to
suggest the censoring type.
"""

from __future__ import annotations

import io
import json
import os
import random
import re
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, ImageOps

from . import i2i


_SRGB_PROFILE = ImageCms.createProfile("sRGB")
_ANALYSIS_EDGE = 512
_LONG_EDGE = 3072
_SIGNIFICANT_DELTA = 64
_CHANGED_DELTA = 8
_CENSOR_TYPES = {"pixelation", "bar", "blur", "sticker", "steam", "unknown"}

DEFAULT_TEMPLATES: dict[str, list[str]] = {
    "pixelation": [
        "Remove the mosaic pixelation and restore the hidden detail.",
        "Remove the pixelation and reconstruct the covered area.",
        "Remove the mosaic censor and restore the underlying image.",
    ],
    "bar": [
        "Remove the censorship bar and restore the covered area.",
        "Remove the black bar and reconstruct the hidden detail.",
    ],
    "blur": [
        "Remove the blur and restore the hidden detail.",
        "Remove the blur effect and reconstruct the covered area.",
    ],
    "sticker": [
        "Remove the sticker and restore the hidden detail.",
        "Remove the censor sticker and restore the covered area.",
    ],
    "steam": [
        "Remove the steam and restore the hidden detail.",
        "Remove the steam and reconstruct the covered area.",
    ],
    "unknown": [
        "Remove the censorship and restore the hidden detail.",
        "Remove the censor overlay and keep the rest of the image unchanged.",
        "Remove the obstruction and restore the underlying content.",
    ],
}

DEFAULT_KEEP_CLAUSES = [
    "Keep the rest of the image unchanged.",
    "Leave the rest of the image untouched.",
    "Keep the composition and details intact.",
]

_ZH_TEMPLATES: dict[str, list[str]] = {
    "pixelation": [
        "移除马赛克像素化并恢复被遮挡的细节。",
        "移除像素化遮挡并重建被覆盖的区域。",
    ],
    "bar": [
        "移除审查条并恢复被遮挡的区域。",
        "移除黑条并重建被隐藏的细节。",
    ],
    "blur": [
        "移除模糊并恢复被遮挡的细节。",
        "移除模糊效果并重建被覆盖的区域。",
    ],
    "sticker": [
        "移除贴纸并恢复被遮挡的细节。",
        "移除遮挡贴纸并重建被覆盖的区域。",
    ],
    "steam": [
        "移除蒸汽遮挡并恢复被隐藏的细节。",
        "移除蒸汽并重建被覆盖的区域。",
    ],
    "unknown": [
        "移除审查遮挡并恢复被隐藏的细节。",
        "移除遮挡并恢复图像原本的内容。",
    ],
}

_ZH_KEEP_CLAUSES = [
    "保持图像其余部分不变。",
    "保持构图和其他细节不变。",
]

_CONTENT_STARTS = {
    "a", "an", "the", "this", "that", "there", "she", "he", "it",
    "they", "we", "i", "photo", "image", "woman", "man", "girl", "boy",
}


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.part")
    try:
        with part.open("x", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""


def _atomic_json(path: Path, value) -> None:
    _atomic_write(path, json.dumps(value, ensure_ascii=False, indent=1) + "\n")


def _side_text(raw_dir: Path, side: str, filename: str) -> str:
    path = Path(raw_dir) / side / Path(filename).with_suffix(".txt")
    return _read_text(path).strip()


def _pair_lookup(pairs: list[dict]) -> dict[str, list[dict]]:
    lookup: dict[str, list[dict]] = {}
    for pair in pairs:
        keys = {
            str(pair.get("id") or ""),
            str(pair.get("start") or ""),
            str(pair.get("end") or ""),
            Path(str(pair.get("start") or "")).stem,
            Path(str(pair.get("end") or "")).stem,
        }
        for key in keys:
            key = key.strip()
            if key:
                lookup.setdefault(key.casefold(), []).append(pair)
    return lookup


def _resolve_pair(selector: str, lookup: dict[str, list[dict]]) -> tuple[dict | None, str]:
    value = str(selector or "").strip()
    if not value:
        return None, "empty selector"
    candidates = lookup.get(value.casefold(), [])
    if not candidates and Path(value).name != value:
        candidates = lookup.get(Path(value).name.casefold(), [])
    unique = {str(pair.get("id")): pair for pair in candidates}
    if not unique:
        return None, f"unknown pair selector: {value}"
    if len(unique) > 1:
        return None, f"ambiguous pair selector: {value}"
    return next(iter(unique.values())), ""


def _profile_image(path: Path) -> Image.Image:
    """Small sRGB-normalised thumbnail, so ICC-only differences are not changes."""
    with Image.open(path) as opened:
        im = ImageOps.exif_transpose(opened)
        icc = im.info.get("icc_profile")
        im.thumbnail((_ANALYSIS_EDGE, _ANALYSIS_EDGE), Image.Resampling.LANCZOS)
        if icc:
            try:
                source = ImageCms.ImageCmsProfile(io.BytesIO(icc))
                target = ImageCms.ImageCmsProfile(_SRGB_PROFILE)
                return ImageCms.profileToProfile(
                    im, source, target, outputMode="RGB",
                )
            except Exception:  # noqa: BLE001 - malformed ICC falls back to RGB
                pass
        return im.convert("RGB")


def _connected_components(mask: np.ndarray, min_area: int = 8) -> list[dict]:
    height, width = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    components: list[dict] = []
    for y0, x0 in zip(*np.nonzero(mask)):
        if seen[y0, x0]:
            continue
        queue = [(int(y0), int(x0))]
        seen[y0, x0] = True
        area = 0
        min_x = min_y = 10**9
        max_x = max_y = -1
        while queue:
            y, x = queue.pop()
            area += 1
            min_x, max_x = min(min_x, x), max(max_x, x)
            min_y, max_y = min(min_y, y), max(max_y, y)
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                yy, xx = y + dy, x + dx
                if (0 <= yy < height and 0 <= xx < width
                        and mask[yy, xx] and not seen[yy, xx]):
                    seen[yy, xx] = True
                    queue.append((yy, xx))
        if area >= min_area:
            components.append({
                "area": area,
                "bbox": [min_x, min_y, max_x - min_x + 1, max_y - min_y + 1],
            })
    components.sort(key=lambda row: row["area"], reverse=True)
    return components


def _analyse_pair(start_path: Path, end_path: Path,
                  assignment: str = "") -> dict:
    try:
        start = _profile_image(start_path)
        end = _profile_image(end_path)
    except Exception as exc:  # noqa: BLE001 - one bad pair must not sink the batch
        return {"ok": False, "error": str(exc)}

    if start.size != end.size:
        end = end.resize(start.size, Image.Resampling.LANCZOS)
    left = np.asarray(start, dtype=np.int16)
    right = np.asarray(end, dtype=np.int16)
    delta = np.abs(left - right)
    max_delta = delta.max(axis=2)
    changed = max_delta > _CHANGED_DELTA
    significant = max_delta > _SIGNIFICANT_DELTA
    changed_pct = round(float(changed.mean() * 100), 3)
    significant_pct = round(float(significant.mean() * 100), 4)
    mean_diff_pct = round(float(delta.mean() / 255 * 100), 3)
    max_value = int(max_delta.max()) if max_delta.size else 0

    components = _connected_components(changed)
    if changed.any():
        ys, xs = np.nonzero(changed)
        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        bbox = {
            "x": x0, "y": y0, "w": x1 - x0 + 1, "h": y1 - y0 + 1,
            "center_x": round((x0 + x1) / 2, 1),
            "center_y": round((y0 + y1) / 2, 1),
            "width_pct": round((x1 - x0 + 1) / start.width * 100, 2),
            "height_pct": round((y1 - y0 + 1) / start.height * 100, 2),
        }
        region = max_delta[y0:y1 + 1, x0:x1 + 1].astype(np.float32)
        if region.shape[0] >= 2 and region.shape[1] >= 2:
            gy, gx = np.gradient(region)
            edge = float(np.mean(np.hypot(gx, gy)))
        else:
            edge = 0.0
        edge_smoothness = round(1.0 / (1.0 + edge / 16.0), 3)
        start_pixels = left[y0:y1 + 1, x0:x1 + 1][changed[y0:y1 + 1, x0:x1 + 1]]
        if len(start_pixels):
            rgb = start_pixels.astype(np.float32) / 255.0
            brightness = float(rgb.max(axis=1).mean())
            saturation = float(
                ((rgb.max(axis=1) - rgb.min(axis=1)) /
                 (rgb.max(axis=1) + 1e-6)).mean()
            )
        else:
            brightness = saturation = 0.0
    else:
        bbox = {"x": 0, "y": 0, "w": 0, "h": 0,
                "center_x": 0, "center_y": 0,
                "width_pct": 0, "height_pct": 0}
        edge_smoothness = 1.0
        brightness = saturation = 0.0

    largest = components[0] if components else None
    largest_area = int(largest["area"]) if largest else 0
    largest_bbox = largest["bbox"] if largest else [0, 0, 0, 0]
    largest_rect = (largest_area / (largest_bbox[2] * largest_bbox[3])
                    if largest_bbox[2] and largest_bbox[3] else 0.0)
    largest_aspect = (largest_bbox[2] / largest_bbox[3]
                      if largest_bbox[3] else 0.0)
    largest_brightness = largest_saturation = 0.0
    if largest and largest_bbox[2] and largest_bbox[3]:
        lx, ly, lw, lh = largest_bbox
        local_mask = changed[ly:ly + lh, lx:lx + lw]
        local_pixels = left[ly:ly + lh, lx:lx + lw][local_mask]
        if len(local_pixels):
            local_rgb = local_pixels.astype(np.float32) / 255.0
            largest_brightness = float(local_rgb.max(axis=1).mean())
            largest_saturation = float(
                ((local_rgb.max(axis=1) - local_rgb.min(axis=1)) /
                 (local_rgb.max(axis=1) + 1e-6)).mean()
            )

    censor_type = assignment.lower().strip() if assignment else ""
    if censor_type not in _CENSOR_TYPES:
        censor_type = ""
    if not censor_type:
        if (largest_area >= 200 and
                (largest_aspect >= 4 or
                 (largest_aspect and largest_aspect <= 0.25))):
            censor_type = "bar"
        elif len(components) >= 8:
            censor_type = "pixelation"
        elif len(components) <= 3 and largest_area < 900:
            censor_type = "sticker"
        elif (largest_area >= 800 and largest_rect >= 0.55
              and largest_brightness >= 0.75
              and largest_saturation <= 0.40):
            censor_type = "bar"
        elif (len(components) <= 6 and changed_pct < 0.6
              and largest_area < 900):
            censor_type = "sticker"
        elif edge_smoothness >= 0.82:
            censor_type = "blur"
        else:
            censor_type = "pixelation"

    # Weighted structural diff: 0.06 means the visually significant changed
    # pixels are only 0.0006% of the frame.  It keeps near-identical pairs
    # distinguishable from small but real censor edits.
    structural_diff_pct = round(significant_pct * 100, 2)
    near_identical = structural_diff_pct < 0.1 and max_value < 150
    degenerate = near_identical
    suspicious = changed_pct > 40
    return {
        "ok": True,
        "diff_pct": structural_diff_pct,
        "changed_pct": changed_pct,
        "significant_pct": significant_pct,
        "mean_diff_pct": mean_diff_pct,
        "max_delta": max_value,
        "bbox": bbox,
        "components": len(components),
        "largest_component_area": largest_area,
        "edge_smoothness": edge_smoothness,
        "brightness": round(brightness, 3),
        "saturation": round(saturation, 3),
        "censoring_type": censor_type or "unknown",
        "degenerate": bool(degenerate),
        "near_identical": bool(near_identical),
        "suspicious": bool(suspicious),
    }


def _clean_instruction(value: str) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip().strip("\"'`")
    if not text:
        return ""
    if text[0].islower():
        text = text[0].upper() + text[1:]
    if not text.endswith((".", "!", "?")):
        text += "."
    return text


def _word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9']+|[\u4e00-\u9fff]", text))


def _instruction_violation(text: str, *, max_words: int,
                           banned_words: list[str], trigger: str) -> str:
    if not text:
        return "empty instruction"
    if _word_count(text) > max_words:
        return f"exceeds max_words ({max_words})"
    for word in banned_words:
        word = str(word or "").strip()
        if not word:
            continue
        if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.I):
            return f"contains banned word: {word}"
    if trigger and re.search(rf"(?<!\w){re.escape(trigger)}(?!\w)", text, re.I):
        return "contains the dataset trigger"
    first = re.match(r"[A-Za-z]+", text)
    if first and first.group(0).casefold() in _CONTENT_STARTS:
        return "not an imperative instruction"
    return ""


def _append_keep(text: str, language: str) -> str:
    lower = text.casefold()
    if any(marker in lower for marker in ("unchanged", "untouched", "保持不变", "不变")):
        return text
    clauses = _ZH_KEEP_CLAUSES if language == "zh" else DEFAULT_KEEP_CLAUSES
    clause = clauses[0]
    if language == "zh":
        return text.rstrip("。.!?") + "。" + clause
    return text.rstrip(".!?") + ". " + clause


def _templates_for(censor_type: str, *, template_pool: list[str],
                   per_template: dict[str, list[str]], language: str
                   ) -> tuple[list[str], str]:
    defaults = _ZH_TEMPLATES if language == "zh" else DEFAULT_TEMPLATES
    if censor_type in per_template and per_template[censor_type]:
        return [str(item) for item in per_template[censor_type] if str(item).strip()], censor_type
    if template_pool:
        return [str(item) for item in template_pool if str(item).strip()], "generic"
    return defaults.get(censor_type) or defaults["unknown"], censor_type or "unknown"


def _prev_path(raw_dir: Path) -> Path:
    return Path(raw_dir) / "_i2i" / "instruction.prev.json"


def _load_prev(raw_dir: Path) -> dict:
    path = _prev_path(raw_dir)
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if not isinstance(data.get("files"), dict):
        data["files"] = {}
    return data


def write_instructions(
    raw_dir: Path,
    *,
    instructions: dict[str, str] | None = None,
    template_pool: list[str] | None = None,
    per_template: dict[str, list[str]] | None = None,
    assignment: dict[str, str] | None = None,
    keep_clause_prob: float = 0.6,
    seed: int = 42,
    max_words: int = 20,
    language: str = "en",
    banned_words: list[str] | None = None,
    analyze: bool = False,
    dry_run: bool = False,
    skip_degenerate: bool = False,
    force: bool = False,
    preview_pairs: list[str] | None = None,
) -> dict:
    """Write pair-level edit instructions and optionally report pixel analysis."""
    raw_dir = Path(raw_dir)
    if not i2i.is_i2i(raw_dir):
        raise ValueError("不是 i2i 数据集")
    state = i2i.state(raw_dir)
    if not state.get("finalized"):
        raise ValueError("先完成配对并写入 start/end")
    language = (language or "en").strip().lower()
    if language not in {"en", "zh"}:
        raise ValueError("language 只能是 en 或 zh")
    if not 1 <= int(max_words) <= 100:
        raise ValueError("max_words 必须在 1–100")
    keep_clause_prob = max(0.0, min(1.0, float(keep_clause_prob)))
    per_template_norm = {
        str(key).strip().lower(): [str(item) for item in values if str(item).strip()]
        for key, values in (per_template or {}).items()
    }

    pairs = state.get("pairs") or []
    lookup = _pair_lookup(pairs)
    selected = list(pairs)
    if preview_pairs:
        chosen: dict[str, dict] = {}
        for selector in preview_pairs:
            pair, reason = _resolve_pair(selector, lookup)
            if pair is None:
                raise ValueError(reason)
            chosen[str(pair["id"])] = pair
        selected = [pair for pair in pairs if str(pair["id"]) in chosen]
    if not selected:
        raise ValueError("没有可处理的 pair")

    errors: list[dict] = []
    violations: list[dict] = []
    explicit: dict[str, str] = {}
    for selector, value in (instructions or {}).items():
        pair, reason = _resolve_pair(selector, lookup)
        if pair is None:
            errors.append({"pair": selector, "reason": reason})
            continue
        explicit[str(pair["id"])] = str(value or "")
    assignments: dict[str, str] = {}
    for selector, value in (assignment or {}).items():
        pair, reason = _resolve_pair(selector, lookup)
        if pair is None:
            errors.append({"pair": selector, "reason": reason})
            continue
        assignments[str(pair["id"])] = str(value or "")

    banned = [str(word) for word in (banned_words or []) if str(word).strip()]
    rng = random.Random(int(seed))
    marker = i2i.read_marker(raw_dir)
    trigger = str(marker.get("trigger") or "")
    template_usage: dict[str, int] = {}
    skipped_pairs: list[dict] = []
    skipped_degenerate: list[str] = []
    skipped_existing: list[str] = []
    exclude_suggested: list[str] = []
    exclude_details: list[dict] = []
    long_pairs: list[dict] = []
    pair_reports: list[dict] = []
    planned: list[tuple[dict, str, str, str]] = []

    for pair in selected:
        pair_id = str(pair.get("id") or "")
        end_name = str(pair.get("end") or "")
        start_name = str(pair.get("start") or "")
        start_width = int(pair.get("start_width") or 0)
        start_height = int(pair.get("start_height") or 0)
        end_width = int(pair.get("end_width") or 0)
        end_height = int(pair.get("end_height") or 0)
        size = max(start_width, start_height, end_width, end_height)
        if size > _LONG_EDGE:
            long_pairs.append({
                "pair": pair_id, "file": end_name,
                "size": f"{max(start_width, end_width)}x{max(start_height, end_height)}",
                "hint": "exceeds 3072 bucket limit; resize before training",
            })

        analysis = None
        if analyze:
            start_path = raw_dir / "start" / start_name
            end_path = raw_dir / "end" / end_name
            try:
                analysis = _analyse_pair(
                    start_path, end_path, assignments.get(pair_id, ""))
            except Exception as exc:  # noqa: BLE001 - keep the batch reportable
                analysis = {"ok": False, "error": str(exc)}
            if not analysis.get("ok"):
                errors.append({"pair": pair_id, "reason": analysis.get("error", "analysis failed")})
            if analysis.get("degenerate"):
                exclude_suggested.append(end_name)
                exclude_details.append({"pair": pair_id, "file": end_name,
                                        "reason": "degenerate/near-identical"})
            if analysis.get("suspicious"):
                if end_name not in exclude_suggested:
                    exclude_suggested.append(end_name)
                exclude_details.append({"pair": pair_id, "file": end_name,
                                        "reason": "diff > 40%; possible different image"})

        censor_type = (assignments.get(pair_id)
                       or (analysis or {}).get("censoring_type")
                       or "unknown").lower()
        if censor_type not in _CENSOR_TYPES:
            violations.append({"pair": pair_id, "reason": f"unknown censoring type: {censor_type}"})
            censor_type = "unknown"

        existing = _side_text(raw_dir, "end", end_name) or _side_text(raw_dir, "start", start_name)
        report = {
            "pair": pair_id, "start": start_name, "end": end_name,
            "censoring_type": censor_type,
            "status": "skipped",
            "instruction": "", "requested_instruction": "",
            "effective_instruction": existing,
            "template": "", "skip_reason": "", "reason": "",
            "rejection_reason": "",
            "written": False, "would_write": False,
        }
        if analysis:
            report.update({key: value for key, value in analysis.items() if key != "ok"})

        if analysis and analysis.get("degenerate") and skip_degenerate:
            skipped_degenerate.append(end_name)
            report["status"] = "skipped"
            report["skip_reason"] = "degenerate"
            report["reason"] = "degenerate"
            skipped_pairs.append({"pair": pair_id, "file": end_name, "reason": "degenerate"})
            pair_reports.append(report)
            continue
        if existing and not force:
            skipped_existing.append(end_name)
            report["status"] = "skipped"
            report["skip_reason"] = "existing instruction"
            report["reason"] = "existing instruction"
            skipped_pairs.append({"pair": pair_id, "file": end_name,
                                  "reason": "existing instruction"})
            pair_reports.append(report)
            continue

        template_key = "explicit"
        instruction = explicit.get(pair_id, "")
        if instruction:
            template_usage[template_key] = template_usage.get(template_key, 0) + 1
        else:
            templates, prefix = _templates_for(
                censor_type, template_pool=template_pool or [],
                per_template=per_template_norm, language=language)
            if not templates:
                violations.append({"pair": pair_id, "reason": "no instruction template"})
                report["status"] = "skipped"
                report["skip_reason"] = "no template"
                report["reason"] = "no template"
                skipped_pairs.append({"pair": pair_id, "file": end_name,
                                      "reason": "no template"})
                pair_reports.append(report)
                continue
            index = rng.randrange(len(templates))
            instruction = templates[index]
            template_key = f"{prefix}#{index + 1}"
            template_usage[template_key] = template_usage.get(template_key, 0) + 1
            if rng.random() < keep_clause_prob:
                instruction = _append_keep(instruction, language)

        instruction = _clean_instruction(instruction)
        report["requested_instruction"] = instruction
        violation = _instruction_violation(
            instruction, max_words=int(max_words), banned_words=banned,
            trigger=trigger,
        )
        if violation:
            violations.append({"pair": pair_id, "file": end_name, "reason": violation})
            report["status"] = "rejected"
            report["skip_reason"] = violation
            report["reason"] = violation
            report["rejection_reason"] = violation
            skipped_pairs.append({"pair": pair_id, "file": end_name, "reason": violation})
            pair_reports.append(report)
            continue

        report.update({
            "status": "would_write",
            "instruction": instruction,
            "template": template_key,
            "written": False,
            "would_write": True,
        })
        pair_reports.append(report)
        planned.append((pair, end_name, start_name, instruction, report))

    would_write = len(planned)
    written = 0
    written_pairs: list[dict] = []
    rollback_file = ""
    if planned and not dry_run:
        prev = _load_prev(raw_dir)
        prev.setdefault("schema", 1)
        prev["dataset"] = raw_dir.name
        prev["created_at"] = prev.get("created_at") or _now()
        prev_files = prev["files"]
        for _, end_name, start_name, _, _ in planned:
            for side, filename in (("end", end_name), ("start", start_name)):
                path = raw_dir / side / Path(filename).with_suffix(".txt")
                rel = path.relative_to(raw_dir).as_posix()
                if rel not in prev_files:
                    prev_files[rel] = _read_text(path) if path.is_file() else None
        _atomic_json(_prev_path(raw_dir), prev)
        rollback_file = str(_prev_path(raw_dir))

        for pair, end_name, start_name, instruction, report in planned:
            end_txt = raw_dir / "end" / Path(end_name).with_suffix(".txt")
            start_txt = raw_dir / "start" / Path(start_name).with_suffix(".txt")
            old_end = _read_text(end_txt) if end_txt.is_file() else ""
            old_start = _read_text(start_txt) if start_txt.is_file() else ""
            try:
                _atomic_write(end_txt, instruction + "\n")
                _atomic_write(start_txt, instruction + "\n")
                report.update({
                    "status": "written",
                    "instruction": instruction,
                    "effective_instruction": instruction,
                    "written": True,
                    "would_write": True,
                    "skip_reason": "",
                    "reason": "",
                    "rejection_reason": "",
                })
                written += 1
                written_pairs.append({
                    "pair": str(pair.get("id")), "file": end_name,
                })
            except OSError as exc:
                if old_end:
                    _atomic_write(end_txt, old_end)
                else:
                    end_txt.unlink(missing_ok=True)
                if old_start:
                    _atomic_write(start_txt, old_start)
                else:
                    start_txt.unlink(missing_ok=True)
                reason = f"write failed: {exc}"
                report.update({
                    "status": "error",
                    "instruction": "",
                    "effective_instruction": old_end or old_start,
                    "written": False,
                    "would_write": False,
                    "skip_reason": reason,
                    "reason": reason,
                })
                errors.append({"pair": str(pair.get("id")), "reason": str(exc)})

    skipped = len(skipped_existing)
    skipped_total = len(skipped_pairs) + len(errors)
    template_total = sum(template_usage.values())
    template_warnings = [
        f"{key} used {count}/{template_total} times (>40%)"
        for key, count in sorted(template_usage.items())
        if template_total and count / template_total > 0.4
    ]
    return {
        "ok": not errors,
        "mode": "instruction",
        "dry_run": bool(dry_run),
        "analyzed": sum(1 for row in pair_reports if "diff_pct" in row),
        "pairs": pair_reports,
        "would_write": would_write,
        "written": written,
        "written_pairs": written_pairs,
        "skipped": skipped,
        "skipped_total": skipped_total,
        "skipped_degenerate": skipped_degenerate,
        "skipped_existing": skipped_existing,
        "skipped_pairs": skipped_pairs,
        "errors": errors,
        "violations": violations,
        "template_usage": template_usage,
        "template_warnings": template_warnings,
        "exclude_suggested": exclude_suggested,
        "exclude_suggested_details": exclude_details,
        "long_pairs": long_pairs,
        "rollback_file": rollback_file,
        "total_pairs": len(selected),
    }


def rollback_instructions(raw_dir: Path) -> dict:
    """Restore the values saved by the most recent instruction write."""
    raw_dir = Path(raw_dir)
    prev_path = _prev_path(raw_dir)
    if not prev_path.is_file():
        raise ValueError("没有可回滚的 instruction.prev.json")
    prev = _load_prev(raw_dir)
    restored = 0
    for rel, old in prev["files"].items():
        target = (raw_dir / str(rel)).resolve()
        try:
            target.relative_to(raw_dir.resolve())
        except ValueError:
            continue
        if old is None:
            target.unlink(missing_ok=True)
        else:
            _atomic_write(target, str(old))
        restored += 1
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    used = prev_path.with_name(f"instruction.prev.used-{stamp}.json")
    os.replace(prev_path, used)
    return {"ok": True, "restored": restored, "rollback_file": str(used)}
