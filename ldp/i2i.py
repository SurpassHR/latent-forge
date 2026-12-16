"""i2i paired datasets: two inboxes, manual start/end pairs, finalize, build.

The i2i module is deliberately separate from the t2i fetch pipeline.  A
dataset is a single raw directory whose ``i2i.json`` marker switches the UI and
the build/training path::

    data/raw/<name>/
      i2i.json
      _i2i/inbox/start/   unpaired start images
      _i2i/inbox/end/     unpaired end images
      _i2i/index.json     dimensions + md5 per side
      pairs.json
      start/ end/         finalized pairs (+ captions.json each)

The core works on paths and names only; the web layer adds URLs and job
progress.  Fizgig's Edit LoRA reads the end folder as the training set and the
start folder as its originals/control directory.
"""

from __future__ import annotations

import re
import shutil
import time

from pathlib import Path

from .atomicio import atomic_write_json, atomic_write_text, read_json
from .build import compose_txt
from .media import IMAGE_EXTS, ImageValidationError, probe_image
from . import schemes as scheme_mod

SIDES = {"start", "end"}
ASPECT_TOLERANCE = 0.02
MIN_SHORT = 256

_SAFE_NAME = re.compile(r"[\\/:*?\"<>|]+")
_PAIR_ID = re.compile(r"^\d{4,}$")


def marker_path(raw_dir: Path) -> Path:
    return Path(raw_dir) / "i2i.json"


def is_i2i(raw_dir: Path) -> bool:
    return marker_path(raw_dir).is_file()


def read_marker(raw_dir: Path) -> dict:
    path = marker_path(raw_dir)
    if not path.is_file():
        raise ValueError(f"不是 i2i 数据集：{raw_dir}")
    return read_json(path, {}, expected_type=dict)


def write_marker(raw_dir: Path, **patch) -> dict:
    raw_dir = Path(raw_dir)
    data = read_marker(raw_dir) if marker_path(raw_dir).is_file() else {
        "type": "i2i", "version": 1, "created": time.time(),
    }
    data.update(patch)
    data["type"] = "i2i"
    atomic_write_json(marker_path(raw_dir), data, indent=2)
    return data


def create_i2i(raw_dir: Path, *, trigger: str = "", edit_instruction: str = "",
               caption_mode: str = "long", scheme: str = "") -> dict:
    raw_dir = Path(raw_dir)
    if is_i2i(raw_dir):
        (raw_dir / "_i2i" / "inbox" / "start").mkdir(parents=True, exist_ok=True)
        (raw_dir / "_i2i" / "inbox" / "end").mkdir(parents=True, exist_ok=True)
        if not (raw_dir / "pairs.json").exists():
            _write_json(raw_dir / "pairs.json", {"pairs": [], "next": 1})
        if not index_path(raw_dir).exists():
            _write_json(index_path(raw_dir), {"start": {}, "end": {}})
        return read_marker(raw_dir)
    if raw_dir.exists() and any(raw_dir.iterdir()):
        raise ValueError(f"data/raw/{raw_dir.name} 已存在，不能覆盖")
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "_i2i" / "inbox" / "start").mkdir(parents=True, exist_ok=True)
    (raw_dir / "_i2i" / "inbox" / "end").mkdir(parents=True, exist_ok=True)
    if not marker_path(raw_dir).exists():
        atomic_write_json(marker_path(raw_dir), {
            "type": "i2i", "version": 1, "created": time.time(),
            "trigger": trigger.strip(), "edit_instruction": edit_instruction.strip(),
            "caption_mode": caption_mode or "long", "scheme": scheme,
        }, indent=2)
    if not (raw_dir / "pairs.json").exists():
        _write_json(raw_dir / "pairs.json", {"pairs": [], "next": 1})
    if not (raw_dir / "_i2i" / "index.json").exists():
        _write_json(raw_dir / "_i2i" / "index.json", {"start": {}, "end": {}})
    return read_marker(raw_dir)


def _write_json(path: Path, value) -> None:
    atomic_write_json(path, value, indent=1)


def inbox_dir(raw_dir: Path, side: str) -> Path:
    if side not in SIDES:
        raise ValueError("side 只能是 start 或 end")
    return Path(raw_dir) / "_i2i" / "inbox" / side


def index_path(raw_dir: Path) -> Path:
    return Path(raw_dir) / "_i2i" / "index.json"


def load_index(raw_dir: Path) -> dict:
    data = read_json(index_path(raw_dir), {"start": {}, "end": {}},
                     expected_type=dict)
    for side in SIDES:
        if not isinstance(data.get(side), dict):
            data[side] = {}
    return data


def save_index(raw_dir: Path, data: dict) -> None:
    _write_json(index_path(raw_dir), data)


def pairs_path(raw_dir: Path) -> Path:
    return Path(raw_dir) / "pairs.json"


def load_pairs(raw_dir: Path) -> dict:
    data = read_json(pairs_path(raw_dir), {"pairs": [], "next": 1},
                     expected_type=dict)
    if not isinstance(data.get("pairs"), list):
        data["pairs"] = []
    if not isinstance(data.get("next"), int) or data["next"] < 1:
        data["next"] = len(data["pairs"]) + 1
    return data


def save_pairs(raw_dir: Path, data: dict) -> None:
    _write_json(pairs_path(raw_dir), data)


def _safe_filename(name: str) -> str:
    base = Path(str(name or "")).name
    base = _SAFE_NAME.sub("_", base).strip(". ")
    if not base:
        base = "image"
    stem, suffix = Path(base).stem, Path(base).suffix.lower()
    # Preserve an unsupported/missing suffix so import_side rejects it
    # explicitly instead of silently writing it with a fabricated extension.
    return f"{stem[:96]}{suffix}"


def _image_size(path: Path) -> tuple[int, int]:
    info = probe_image(path)
    return info.width, info.height


def import_side(raw_dir: Path, side: str, files: list[tuple[str, bytes]],
                *, min_short: int = MIN_SHORT) -> dict:
    """Add pasted/dropped/folder files to one inbox, de-duplicating by md5."""
    raw_dir = Path(raw_dir)
    create_i2i(raw_dir)
    target_dir = inbox_dir(raw_dir, side)
    target_dir.mkdir(parents=True, exist_ok=True)
    index = load_index(raw_dir)
    known_md5 = {str(row.get("md5") or "") for row in index[side].values()}
    imported: list[str] = []
    skipped: dict[str, int] = {}
    errors: list[dict] = []
    for name, blob in files:
        filename = _safe_filename(name)
        try:
            info = probe_image(
                blob,
                name=filename,
                min_bytes=1024,
                min_short=min_short,
                with_md5=True,
            )
        except ImageValidationError as exc:
            if exc.code == "empty":
                skipped["empty"] = skipped.get("empty", 0) + 1
            elif exc.code == "too_small_bytes":
                skipped["too_small"] = skipped.get("too_small", 0) + 1
            elif exc.code == "too_small_px":
                skipped["too_small_px"] = skipped.get("too_small_px", 0) + 1
            else:
                errors.append({"file": name, "error": exc.message})
            continue
        digest = info.md5
        if digest in known_md5:
            skipped["duplicate"] = skipped.get("duplicate", 0) + 1
            continue
        stem, suffix = Path(filename).stem, Path(filename).suffix
        candidate = target_dir / filename
        n = 1
        while candidate.exists():
            candidate = target_dir / f"{stem}_{n}{suffix}"
            n += 1
        try:
            candidate.write_bytes(blob)
        except OSError as exc:
            candidate.unlink(missing_ok=True)
            errors.append({"file": name, "error": f"写入失败：{exc}"})
            continue
        index[side][candidate.name] = {
            "width": info.width, "height": info.height, "md5": digest,
            "added": time.time(),
        }
        known_md5.add(digest)
        imported.append(candidate.name)
    save_index(raw_dir, index)
    return {"imported": imported, "skipped": skipped, "errors": errors}


def remove_inbox(raw_dir: Path, side: str, filename: str) -> bool:
    raw_dir = Path(raw_dir)
    index = load_index(raw_dir)
    if filename not in index[side]:
        return False
    path = inbox_dir(raw_dir, side) / filename
    path.unlink(missing_ok=True)
    index[side].pop(filename, None)
    save_index(raw_dir, index)
    return True


def paired_names(raw_dir: Path, side: str) -> set[str]:
    return {str(pair.get(side)) for pair in load_pairs(raw_dir)["pairs"]}


def available(raw_dir: Path, side: str) -> list[dict]:
    index = load_index(raw_dir)
    used = paired_names(raw_dir, side)
    rows = []
    for name in sorted(index[side]):
        if name in used:
            continue
        row = index[side][name]
        rows.append({"file": name, "width": int(row.get("width") or 0),
                     "height": int(row.get("height") or 0)})
    return rows


def pair_problem(start: dict, end: dict) -> str | None:
    """The reason a start/end pair cannot be used, or None."""
    sw, sh = int(start.get("width") or 0), int(start.get("height") or 0)
    ew, eh = int(end.get("width") or 0), int(end.get("height") or 0)
    if min(sw, sh, ew, eh) <= 0:
        return "图片尺寸读取失败"
    ratio_s, ratio_e = sw / sh, ew / eh
    if abs(ratio_s - ratio_e) / ratio_s > ASPECT_TOLERANCE:
        return (f"长宽比相差超过 2%：{sw}×{sh} vs {ew}×{eh}"
                "（需要同裁剪/同比例）")
    return None


def add_pair(raw_dir: Path, start: str, end: str) -> dict:
    raw_dir = Path(raw_dir)
    index = load_index(raw_dir)
    start_row = index["start"].get(start)
    end_row = index["end"].get(end)
    if not start_row or not end_row:
        raise ValueError("start 或 end 图片不存在")
    pairs = load_pairs(raw_dir)
    used_start = {p.get("start") for p in pairs["pairs"]}
    used_end = {p.get("end") for p in pairs["pairs"]}
    if start in used_start or end in used_end:
        raise ValueError("其中一张图已经配对")
    problem = pair_problem(start_row, end_row)
    if problem:
        raise ValueError(problem)
    pair_id = str(pairs["next"]).zfill(4)
    while any(p.get("id") == pair_id for p in pairs["pairs"]):
        pairs["next"] += 1
        pair_id = str(pairs["next"]).zfill(4)
    pair = {"id": pair_id, "start": start, "end": end, "created": time.time()}
    pairs["pairs"].append(pair)
    pairs["next"] += 1
    save_pairs(raw_dir, pairs)
    return pair


def remove_pair(raw_dir: Path, pair_id: str) -> bool:
    raw_dir = Path(raw_dir)
    if not _PAIR_ID.match(str(pair_id or "")):
        return False
    pairs = load_pairs(raw_dir)
    before = len(pairs["pairs"])
    pairs["pairs"] = [p for p in pairs["pairs"] if p.get("id") != pair_id]
    if len(pairs["pairs"]) == before:
        return False
    save_pairs(raw_dir, pairs)
    return True


def _captions(raw_dir: Path, side: str) -> dict:
    path = Path(raw_dir) / side / "captions.json"
    return read_json(path, {}, expected_type=dict)


def _caption_lookup(directory: Path) -> dict[str, dict]:
    """Caption rows keyed by stem; `_hr` borrows its parent collection's file."""
    directory = Path(directory)
    candidates = [directory / "captions.json"]
    if directory.name == "_hr":
        candidates.append(directory.parent / "captions.json")
    for path in candidates:
        data = read_json(path, None, expected_type=dict)
        if data is None:
            continue
        rows: dict[str, dict] = {}
        for name, row in data.items():
            if isinstance(row, dict) and row.get("caption"):
                rows[Path(str(name)).stem.casefold()] = dict(row)
        if rows:
            return rows
    return {}


def save_captions(raw_dir: Path, side: str, captions: dict) -> None:
    _write_json(Path(raw_dir) / side / "captions.json", captions)


def _atomic_text(path: Path, text: str) -> None:
    """Write one caption/instruction sidecar without exposing a partial file."""
    atomic_write_text(path, text)


def _set_caption(raw_dir: Path, side: str, filename: str, text: str) -> None:
    captions = _captions(raw_dir, side)
    existing = captions.get(filename)
    caption = str(text or "").strip()
    if caption:
        captions[filename] = {
            **(existing if isinstance(existing, dict) else {}),
            "caption": caption,
        }
    else:
        captions.pop(filename, None)
    save_captions(raw_dir, side, captions)


def _set_instruction(raw_dir: Path, pair: dict, text: str) -> None:
    instruction = str(text or "").strip()
    targets: list[tuple[Path, str | None]] = []
    for side, filename in (("start", pair["start"]), ("end", pair["end"])):
        name = Path(str(filename)).name
        if not name or name != str(filename):
            raise ValueError(f"非法文件名：{filename}")
        path = Path(raw_dir) / side / Path(name).with_suffix(".txt")
        old = path.read_text(encoding="utf-8") if path.is_file() else None
        targets.append((path, old))
    try:
        for path, _ in targets:
            if instruction:
                _atomic_text(path, instruction + "\n")
            else:
                path.unlink(missing_ok=True)
    except OSError:
        for path, old in targets:
            if old is None:
                path.unlink(missing_ok=True)
            else:
                _atomic_text(path, old)
        raise


def update_pair_caption(
    raw_dir: Path,
    pair_id: str,
    *,
    start_caption: str | None = None,
    end_caption: str | None = None,
    instruction: str | None = None,
) -> dict:
    """Manually rewrite one finalized pair's captions and/or edit instruction.

    ``None`` leaves a field untouched; an empty string clears it.  Captions
    live in each side's ``captions.json``; the pair-level instruction is the
    same ``<stem>.txt`` on both sides (the layout the instruction writer and
    builder already understand).
    """
    raw_dir = Path(raw_dir)
    current = state(raw_dir)
    if not current.get("finalized"):
        raise ValueError("先完成配对并写入 start/end")
    pair = next((row for row in current["pairs"]
                 if str(row.get("id")) == str(pair_id)), None)
    if pair is None:
        raise KeyError("pair 不存在")
    if start_caption is not None:
        _set_caption(raw_dir, "start", str(pair["start"]), start_caption)
    if end_caption is not None:
        _set_caption(raw_dir, "end", str(pair["end"]), end_caption)
    if instruction is not None:
        _set_instruction(raw_dir, pair, instruction)
    return state(raw_dir)


def _caption_text(row) -> str:
    if not isinstance(row, dict):
        return ""
    return str(row.get("caption") or "").strip()


def instruction_text(raw_dir: Path, side: str, filename: str) -> str:
    """The pair-level instruction sidecar written beside one finalized image."""
    path = Path(raw_dir) / side / Path(filename).with_suffix(".txt")
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def finalize(raw_dir: Path) -> dict:
    """Copy every pair from the inboxes into ``start/`` and ``end/``."""
    raw_dir = Path(raw_dir)
    pairs = load_pairs(raw_dir)["pairs"]
    if not pairs:
        raise ValueError("还没有配对，先至少配一对")
    start_names = {p["start"] for p in pairs}
    end_names = {p["end"] for p in pairs}
    for side, names in (("start", start_names), ("end", end_names)):
        src = inbox_dir(raw_dir, side)
        dest = raw_dir / side
        dest.mkdir(parents=True, exist_ok=True)
        for old in dest.iterdir():
            if old.is_file() and old.suffix.lower() in IMAGE_EXTS and old.name not in names:
                old.unlink(missing_ok=True)
        for name in names:
            source = src / name
            if not source.is_file():
                raise ValueError(f"配对文件丢失：{side}/{name}")
            shutil.copy2(source, dest / name)
        captions = _captions(raw_dir, side)
        save_captions(raw_dir, side, {k: v for k, v in captions.items() if k in names})
    return {"pairs": len(pairs), "start": len(start_names), "end": len(end_names)}


def state(raw_dir: Path) -> dict:
    raw_dir = Path(raw_dir)
    marker = read_marker(raw_dir)
    index = load_index(raw_dir)
    pairs_data = load_pairs(raw_dir)
    pair_rows = []
    for pair in pairs_data["pairs"]:
        s = index["start"].get(pair.get("start")) or {}
        e = index["end"].get(pair.get("end")) or {}
        pair_rows.append({**pair,
                          "start_width": int(s.get("width") or 0),
                          "start_height": int(s.get("height") or 0),
                          "end_width": int(e.get("width") or 0),
                          "end_height": int(e.get("height") or 0)})
    start_caps = _captions(raw_dir, "start") if (raw_dir / "start").is_dir() else {}
    end_caps = _captions(raw_dir, "end") if (raw_dir / "end").is_dir() else {}
    start_files = {p.name for p in (raw_dir / "start").iterdir()
                   if p.is_file() and p.suffix.lower() in IMAGE_EXTS} if (raw_dir / "start").is_dir() else set()
    end_files = {p.name for p in (raw_dir / "end").iterdir()
                 if p.is_file() and p.suffix.lower() in IMAGE_EXTS} if (raw_dir / "end").is_dir() else set()
    start_instructions = {
        name: instruction_text(raw_dir, "start", name) for name in start_files
    }
    end_instructions = {
        name: instruction_text(raw_dir, "end", name) for name in end_files
    }
    for row in pair_rows:
        start_name = str(row.get("start") or "")
        end_name = str(row.get("end") or "")
        start_caption = _caption_text(start_caps.get(start_name))
        end_caption = _caption_text(end_caps.get(end_name))
        start_instruction = start_instructions.get(start_name, "")
        end_instruction = end_instructions.get(end_name, "")
        row.update({
            "start_caption": start_caption,
            "end_caption": end_caption,
            "start_instruction": start_instruction,
            "end_instruction": end_instruction,
            "instruction": end_instruction or start_instruction,
            "start_captioned": bool(start_caption or start_instruction),
            "end_captioned": bool(end_caption or end_instruction),
        })
    return {
        "type": "i2i",
        "trigger": str(marker.get("trigger") or ""),
        "scheme": str(marker.get("scheme") or ""),
        "edit_instruction": str(marker.get("edit_instruction") or ""),
        "caption_mode": str(marker.get("caption_mode") or "long"),
        "instruction_mode": bool(any(start_instructions.values())
                                 or any(end_instructions.values())),
        "sides": {
            "start": {"total": len(index["start"]), "available": available(raw_dir, "start"),
                      "paired": len(pairs_data["pairs"]),
                      "finalized": len(start_files),
                      "captioned": sum(
                          1 for name in start_files
                          if start_caps.get(name, {}).get("caption")
                          or start_instructions.get(name)
                      )},
            "end": {"total": len(index["end"]), "available": available(raw_dir, "end"),
                    "paired": len(pairs_data["pairs"]),
                    "finalized": len(end_files),
                    "captioned": sum(
                        1 for name in end_files
                        if end_caps.get(name, {}).get("caption")
                        or end_instructions.get(name)
                    )},
        },
        "pairs": pair_rows,
        "finalized": bool(start_files and end_files and len(pair_rows) == len(start_files) == len(end_files)),
    }


def build_i2i(raw_dir: Path, out_dir: Path, *, trigger: str = "") -> dict:
    """Assemble the end training set and its ``_control`` originals folder."""
    raw_dir, out_dir = Path(raw_dir), Path(out_dir)
    pairs = load_pairs(raw_dir)["pairs"]
    if not pairs:
        raise ValueError("还没有配对，先完成配对")
    trigger = (trigger or read_marker(raw_dir).get("trigger") or "").strip()
    scheme = str(read_marker(raw_dir).get("scheme") or "")
    caption_trigger = scheme_mod.effective_trigger(scheme, trigger)
    caps = _captions(raw_dir, "end")
    missing = [p["end"] for p in pairs
               if not caps.get(p["end"], {}).get("caption")
               and not instruction_text(raw_dir, "end", p["end"])
               and not instruction_text(raw_dir, "start", p["start"])]
    if missing:
        raise ValueError("还有 end 图没有 caption 或 instruction："
                         + ", ".join(missing[:5]))
    out_dir.mkdir(parents=True, exist_ok=True)
    control = out_dir / "_control"
    control.mkdir(parents=True, exist_ok=True)
    expected = set()
    control_expected = set()
    items: list[dict] = []
    start_caps = _captions(raw_dir, "start")
    instruction_mode = False
    for index, pair in enumerate(pairs, 1):
        start_src = raw_dir / "start" / pair["start"]
        end_src = raw_dir / "end" / pair["end"]
        if not start_src.is_file() or not end_src.is_file():
            raise ValueError(f"配对 {pair['id']} 的文件不完整，重新 finalize")
        stem = f"{index - 1:04d}"
        end_dest = out_dir / f"{stem}{end_src.suffix.lower()}"
        start_dest = control / f"{stem}{start_src.suffix.lower()}"
        shutil.copy2(end_src, end_dest)
        shutil.copy2(start_src, start_dest)
        end_instruction = instruction_text(raw_dir, "end", pair["end"])
        start_instruction = instruction_text(raw_dir, "start", pair["start"])
        pair_instruction = end_instruction or start_instruction
        if pair_instruction:
            instruction_mode = True
            caption = pair_instruction
            shipped = pair_instruction
        else:
            caption = str(caps[pair["end"]].get("caption") or "").strip()
            shipped = compose_txt(caption_trigger, caption)
        atomic_write_text(end_dest.with_suffix(".txt"), shipped.rstrip() + "\n")
        if pair_instruction:
            control_txt = control / f"{stem}.txt"
            atomic_write_text(control_txt, pair_instruction.rstrip() + "\n")
            control_expected.add(control_txt.name)
        width, height = _image_size(end_dest)
        expected.update({end_dest.name, end_dest.with_suffix(".txt").name})
        control_expected.add(start_dest.name)
        items.append({
            "file": end_dest.name, "src": pair["end"], "src_start": pair["start"],
            "pair_id": pair["id"], "variant": "src", "width": width, "height": height,
            "tags": [], "caption": caption, "captioned": True,
            "instruction": bool(pair_instruction),
        })
    for old in out_dir.iterdir():
        if old.is_file() and old.suffix.lower() in IMAGE_EXTS | {".txt"} and old.name not in expected:
            old.unlink(missing_ok=True)
    for old in control.iterdir():
        if old.is_file() and old.name not in control_expected:
            old.unlink(missing_ok=True)
    info = {
        "type": "i2i", "images": len(items), "pairs": len(pairs),
        "trigger": trigger, "captioned": len(items), "uncaptioned": 0,
        "from": str(raw_dir), "variants": {"src": len(items)},
        "start_captioned": sum(
            1 for p in pairs
            if start_caps.get(p["start"], {}).get("caption")
            or instruction_text(raw_dir, "start", p["start"])
        ),
        "edit_instruction": str(read_marker(raw_dir).get("edit_instruction") or ""),
        "instruction_mode": instruction_mode,
        "control_dir": "_control",
    }
    if scheme:
        info["scheme"] = scheme
    _write_json(out_dir / "items.json", items)
    _write_json(out_dir / "dataset_info.json", info)
    return info


def from_collections(raw_dir: Path, start_dir: Path, end_dir: Path, *,
                     trigger: str = "", edit_instruction: str = "",
                     caption_mode: str = "long", scheme: str = "",
                     append: bool = False, reuse_captions: bool = False) -> dict:
    """Create a paired i2i dataset from two existing raw collections.

    Files are matched by stem (case-insensitive, extension may differ).  One
    unreadable/duplicate/mismatched pair is reported and skipped; the rest of
    the collection still becomes a usable pairing workspace.
    """
    raw_dir, start_dir, end_dir = Path(raw_dir), Path(start_dir), Path(end_dir)
    if not start_dir.is_dir() or not end_dir.is_dir():
        raise ValueError("start/end 采集目录不存在")
    if append and is_i2i(raw_dir):
        create_i2i(raw_dir)
    else:
        create_i2i(raw_dir, trigger=trigger, edit_instruction=edit_instruction,
                   caption_mode=caption_mode, scheme=scheme)
    starts = {p.stem.casefold(): p for p in sorted(start_dir.iterdir())
              if p.is_file() and p.suffix.lower() in IMAGE_EXTS}
    ends = {p.stem.casefold(): p for p in sorted(end_dir.iterdir())
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS}
    common = sorted(set(starts) & set(ends))
    if not common:
        if not append:
            shutil.rmtree(raw_dir, ignore_errors=True)
        raise ValueError("两个采集里没有同名文件，无法配对")
    pairs: list[dict] = []
    warnings: list[str] = []
    start_captions = _caption_lookup(start_dir) if reuse_captions else {}
    end_captions = _caption_lookup(end_dir) if reuse_captions else {}
    start_reused: dict[str, dict] = {}
    end_reused: dict[str, dict] = {}
    for stem in common:
        start, end = starts[stem], ends[stem]
        start_name = _safe_filename(start.name)
        end_name = _safe_filename(end.name)
        left = import_side(raw_dir, "start", [(start_name, start.read_bytes())])
        right = import_side(raw_dir, "end", [(end_name, end.read_bytes())])
        if not left["imported"] or not right["imported"]:
            warnings.append(f"{start.name}: 重复或无法读取，已跳过")
            continue
        try:
            pair = add_pair(raw_dir, left["imported"][0], right["imported"][0])
            pairs.append(pair)
            if start_captions.get(stem):
                start_reused[left["imported"][0]] = start_captions[stem]
            if end_captions.get(stem):
                end_reused[right["imported"][0]] = end_captions[stem]
        except ValueError as exc:
            warnings.append(f"{start.name} / {end.name}: {exc}")
    if not pairs:
        if not append:
            shutil.rmtree(raw_dir, ignore_errors=True)
        raise ValueError("没有一对可用：" + "；".join(warnings[:5]))
    if start_reused:
        merged = _captions(raw_dir, "start")
        merged.update(start_reused)
        save_captions(raw_dir, "start", merged)
    if end_reused:
        merged = _captions(raw_dir, "end")
        merged.update(end_reused)
        save_captions(raw_dir, "end", merged)
    return {"pairs": pairs, "warnings": warnings,
            "start": len(starts), "end": len(ends),
            "captions_reused": len(start_reused) + len(end_reused)}
