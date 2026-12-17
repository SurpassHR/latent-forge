"""Google Flow image conversion automation with idempotent raw-dataset output.

The public entry points are :class:`FlowConverter` and
:class:`ChromeAppleScriptDriver`.  The converter owns validation, state,
downloads, deterministic output names, and raw-dataset provenance.  Browser
interaction lives behind a small driver protocol so the whole workflow is
testable without Chrome and so another transport (for example CDP) can be
added without changing the data/archive rules.

Only the configured Google Flow project URL is ever operated on.  The real
driver talks to an already logged-in Google Chrome via Apple Events JavaScript;
it never reads, stores, or writes cookies, tokens, or browser profile files.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Protocol

from . import workspace
from .atomicio import atomic_write_json, atomic_write_text
from .media import FORMAT_EXTENSIONS, IMAGE_EXTS, ImageValidationError, probe_image


FLOW_PROJECT_URL = "https://flow.google.com/project/4f79a510-2d1e-47b1-aea3-189832609737"
FLOW_PROJECT_PATH = "/project/4f79a510-2d1e-47b1-aea3-189832609737"

DEFAULT_SOURCE_DATASET = "rickmorty_style_edit_v1_start"
DEFAULT_FLOW_DATASET = "rickmorty_style_edit_v1_flow_targets"

MODEL_NAME = "Nano Banana 3"
MODE_NAME = "image"
RESOLUTION_NAME = "1K"
OUTPUT_COUNT = 2
THINKING_NAME = "medium"
THINKING_LABELS = ("中", "Medium")
MAX_CONCURRENCY = 2
MAX_1K_PIXELS = 2_500_000

# Flow's image aspect menu as of 2026-12.  There is deliberately no 2:1 / 1:2:
# unsupported values are rejected rather than silently snapped to a neighbour.
SUPPORTED_ASPECTS = (
    "8:1", "4:1", "21:9", "16:9", "3:2", "4:3", "5:4",
    "1:8", "1:4", "9:16", "2:3", "3:4", "4:5", "1:1",
)

FIXED_PROMPT = (
    "Edit this photograph into a mixed-media image: transform ONLY the human subject(s) "
    "(including their clothing, shoes, and worn accessories) into authentic 2D Rick and "
    "Morty cartoon characters, while keeping the entire real-world photographic background, "
    "environment, furniture, lighting, and camera depth-of-field 100% photorealistic and untouched.\n\n"
    "Keep each person's exact spatial position, pose skeleton, gesture, gaze, and recognizable "
    "traits (hairstyle, hair color, skin tone, facial hair, glasses, clothing colors), but "
    "completely replace realistic human body proportions with Rick and Morty stick-like cartoon "
    "anatomy: noticeably oversized head (1:3.5 to 1:4.5 head-to-body ratio), narrow drooping "
    "shoulders, simple tubular torso, thin uniform noodle-like arms and legs without muscle "
    "contours, and simplified flat-colored clothing without realistic creases.\n\n"
    "Draw only the characters using clean uniform thin black outlines, strictly flat 2D cel color "
    "fills with virtually no shading, large close-set round white eyes with signature irregular "
    "jagged/squiggly black pupils (not plain circular dots), and a simple single-line nose with no "
    "3D shading. Seamlessly reconstruct any thin strips of real photographic background revealed "
    "around the slimmer cartoon limbs, maintain any real-world objects overlapping in front of "
    "the character, and keep realistic ground contact shadows under their feet so the 2D character "
    "sits naturally inside the real photograph."
)
PROMPT_SHA256 = hashlib.sha256(FIXED_PROMPT.encode("utf-8")).hexdigest()

_DATASET_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
_RESERVED_DATASETS = {
    "start", "end", "test", "tmp", "new", "final", "latest",
    "dataset", "data", "run", "raw", "output",
}


# --------------------------------------------------------------- errors

class FlowError(ValueError):
    """An anticipated Flow conversion failure with a stable code and hint."""

    code = "flow_error"
    hint = ""

    def __init__(self, message: str, *, code: str | None = None, hint: str | None = None):
        super().__init__(message)
        self.message = str(message)
        self.code = code or self.code
        self.hint = self.hint if hint is None else hint

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "hint": self.hint}


class UnsupportedAspectError(FlowError):
    code = "unsupported_aspect"


class InvalidImageNameError(FlowError):
    code = "invalid_image_name"


class InvalidDatasetNameError(FlowError):
    code = "invalid_dataset_name"


class SourceFileNotFoundError(FlowError):
    code = "source_not_found"


class BrowserUnavailableError(FlowError):
    code = "browser_unavailable"


class AssetNotFoundError(FlowError):
    code = "asset_not_found"


class FlowVerificationError(FlowError):
    code = "ui_verification_failed"


class FlowGenerationTimeout(FlowError):
    code = "generation_timeout"


class FlowGenerationError(FlowError):
    code = "generation_failed"


class DownloadError(FlowError):
    code = "download_failed"


class OutputConflictError(FlowError):
    code = "output_conflict"


class OutputValidationError(FlowError):
    code = "output_validation_failed"


class FlowStateError(FlowError):
    code = "state_error"


# ---------------------------------------------------------- validation

def normalize_aspect(aspect: str) -> str:
    """Return a supported Flow aspect verbatim (apart from outer whitespace)."""
    value = str(aspect or "").strip()
    if value not in SUPPORTED_ASPECTS:
        raise UnsupportedAspectError(
            f"Flow 不支持宽高比 {value or aspect!r}；支持：{' / '.join(SUPPORTED_ASPECTS)}。"
            "工具不会自动改用最近比例，请显式传入受支持的值。",
            hint="注意 Flow 当前没有 2:1 或 1:2；例如可用 16:9、3:2、4:3 或 1:1。",
        )
    return value


def aspect_ratio(aspect: str) -> float:
    value = normalize_aspect(aspect)
    left, right = value.split(":")
    return int(left) / int(right)


def validate_dataset_name(name: str) -> str:
    """Validate a new raw archive name using the repository's ASCII rules."""
    value = str(name or "").strip()
    if (not _DATASET_RE.match(value) or value in _RESERVED_DATASETS
            or value.startswith("run_")
            or value.startswith(".") or value.endswith(".")):
        raise InvalidDatasetNameError(
            f"非法新数据集名 {name!r}：新归档路径只允许 3–64 位小写 ASCII "
            "字母、数字、点、下划线和连字符，且不能是 test/tmp/final 等通用名。",
            hint=f"例如使用 {DEFAULT_FLOW_DATASET}。",
        )
    return value


def validate_source_filename(image: str) -> str:
    name = str(image or "").strip()
    if (not name or name in {".", ".."} or Path(name).name != name
            or "/" in name or "\\" in name or "\x00" in name):
        raise InvalidImageNameError(
            f"image 只接受 Flow 资源库中的图片文件名，不接受目录或路径：{image!r}",
            hint='例如 image="google_07370d19bb947346.jpeg"。',
        )
    return name


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _archive_stem(source: str) -> str:
    """ASCII, lowercase output/log stem while keeping the manifest mapping."""
    stem = re.sub(r"[^a-z0-9._-]+", "_", Path(source).stem.lower()).strip("._-")
    return stem or "image"


def _relative_to_raw(path: Path | None, raw_dir: Path) -> str:
    if not path:
        return ""
    try:
        return str(Path(path).resolve().relative_to(raw_dir.resolve()))
    except (OSError, ValueError):
        return str(path)


# ---------------------------------------------------------- driver types

@dataclass(frozen=True)
class FlowSelection:
    label: str
    uploaded: bool = False
    media_id: str = ""


@dataclass(frozen=True)
class FlowSettings:
    mode: str
    model: str
    matched_aspect: str
    resolution: str
    output_count: str
    thinking: str


@dataclass(frozen=True)
class FlowMedia:
    media_id: str
    label: str = ""
    order: int = 0


@dataclass(frozen=True)
class FlowDownload:
    path: Path
    width: int
    height: int
    size: int
    sha256: str
    format: str
    media_id: str
    resolution: str = RESOLUTION_NAME


class FlowDriver(Protocol):
    """Small semantic surface the converter needs from a browser driver."""

    def session(self): ...

    def snapshot_media_ids(self) -> set[str]: ...

    def select_source(self, image: str, *, source_path: Path) -> FlowSelection: ...

    def configure(self, *, aspect: str, model: str, mode: str,
                  resolution: str, output_count: int, thinking: str) -> FlowSettings: ...

    def set_prompt(self, prompt: str) -> None: ...

    def generate(self, *, expected_aspect: str) -> None: ...

    def wait_for_results(self, *, baseline_ids: set[str], count: int,
                         timeout_s: float, poll_interval_s: float) -> list[FlowMedia]: ...

    def download_original(self, media: FlowMedia, *, resolution: str,
                          staging_dir: Path, index: int, timeout_s: float,
                          poll_interval_s: float) -> FlowDownload: ...

    def capture_screenshot(self, path: Path) -> Path | None: ...


# ------------------------------------------------------- converter/state

@dataclass(frozen=True)
class _BeginDecision:
    action: str                 # run | skip | recover
    entry: dict


class FlowStore:
    """Thread-safe raw-dataset registry, manifest, and per-source state."""

    def __init__(self, raw_dir: Path, *, dataset: str, source_dataset: str):
        self.raw_dir = Path(raw_dir)
        self.dataset = dataset
        self.source_dataset = source_dataset
        self.state_path = self.raw_dir / "flow_converted.json"
        self.manifest_path = self.raw_dir / "manifest.json"
        self.lock = threading.RLock()
        self._state: dict | None = None
        self._inflight: set[str] = set()

    def _load_disk_state(self) -> dict | None:
        if not self.state_path.is_file():
            return None
        try:
            data = json.loads(self.state_path.read_text())
        except (OSError, ValueError) as exc:
            raise FlowStateError(
                f"无法读取 Flow 状态文件 {self.state_path}：{exc}",
                hint="不要手工覆盖进行中的转换状态；请从备份恢复或指定新的数据集名。",
            ) from exc
        if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
            raise FlowStateError(f"Flow 状态文件结构无效：{self.state_path}")
        return data

    def _foreign_contents(self) -> list[str]:
        if not self.raw_dir.is_dir():
            return []
        return sorted(p.name for p in self.raw_dir.iterdir()
                      if p.name not in {".DS_Store", "flow_converted.json", "manifest.json",
                                          "meta.jsonl", "dataset_info.json"}
                      and not p.name.startswith("_flow_") and not p.name.startswith("."))

    def _ensure_state(self, *, create: bool) -> dict:
        with self.lock:
            if self._state is not None:
                return self._state
            disk = self._load_disk_state()
            if disk is None:
                foreign = self._foreign_contents()
                if foreign:
                    raise OutputConflictError(
                        f"目标采集目录 {self.raw_dir} 已存在且不是 Flow 自动转换数据集，"
                        f"其中已有：{', '.join(foreign[:5])}。工具不会改动或覆盖已有采集。",
                        hint="请用 --dataset / dataset 参数指定一个新的数据集名。",
                    )
                if not create:
                    # Read-only preview: keep an in-memory empty state only.
                    return {
                        "schema": 1, "kind": "flow-conversions", "dataset": self.dataset,
                        "source_dataset": self.source_dataset, "project_url": FLOW_PROJECT_URL,
                        "created_at": "", "updated_at": "", "entries": {},
                    }
                now = _now_iso()
                disk = {
                    "schema": 1,
                    "kind": "flow-conversions",
                    "dataset": self.dataset,
                    "source_dataset": self.source_dataset,
                    "project_url": FLOW_PROJECT_URL,
                    "created_at": now,
                    "updated_at": now,
                    "entries": {},
                }
                self.raw_dir.mkdir(parents=True, exist_ok=True)
                self._write_state(disk)
            self._state = disk
            return self._state

    def preview_state(self) -> dict | None:
        with self.lock:
            try:
                return self._load_disk_state()
            except FlowStateError:
                return None

    def _write_state(self, state: dict) -> None:
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.state_path, state, indent=2)

    def _verify_outputs(self, entry: dict) -> list[dict]:
        outputs = entry.get("outputs") or []
        if len(outputs) != OUTPUT_COUNT:
            raise OutputConflictError(
                f"{entry.get('source')} 的成功状态没有记录 {OUTPUT_COUNT} 个输出，拒绝继续覆盖。"
            )
        verified = []
        for item in outputs:
            path = self.raw_dir / str(item.get("path") or "")
            if not path.is_file():
                raise OutputConflictError(
                    f"已有成功记录但输出缺失：{path}。禁止覆盖或悄悄重生成；"
                    "请恢复该文件，或用新的数据集名重新转换。",
                    hint="也可以移除损坏记录后手动确认清理，但工具不会自动删除已有产物。",
                )
            stat = path.stat()
            if stat.st_size != int(item.get("size") or -1):
                raise OutputConflictError(
                    f"已有输出文件大小与记录不一致：{path}。禁止覆盖。",
                )
            digest = _sha256_file(path)
            if digest != str(item.get("sha256") or ""):
                raise OutputConflictError(
                    f"已有输出文件 SHA-256 与记录不一致：{path}。禁止覆盖。",
                )
            verified.append(item)
        return verified

    def _recover_publishing(self, source: str, entry: dict) -> _BeginDecision | None:
        if entry.get("status") not in {"running", "failed"} or entry.get("stage") != "publishing":
            return None
        outputs = entry.get("outputs") or []
        if len(outputs) != OUTPUT_COUNT:
            return None
        # Both final files already made it to the raw directory, but the
        # process stopped before flipping state to success / rewriting manifest.
        try:
            self._verify_outputs(entry)
        except OutputConflictError:
            return None
        recovered = copy.deepcopy(entry)
        recovered.update({"status": "success", "stage": "done", "error": None,
                          "updated_at": _now_iso()})
        state = self._ensure_state(create=True)
        state["entries"][source] = recovered
        state["updated_at"] = _now_iso()
        self._write_state(state)
        self._write_artifacts(state)
        return _BeginDecision("recover", recovered)

    def begin(self, source: str, aspect: str, source_sha256: str) -> _BeginDecision:
        with self.lock:
            state = self._ensure_state(create=True)
            existing = state["entries"].get(source)
            resume_media_ids: list[str] = []
            if existing:
                if existing.get("status") == "success":
                    if existing.get("requested_aspect") != aspect:
                        raise OutputConflictError(
                            f"{source} 已成功转换为 {existing.get('requested_aspect')}，"
                            f"本次请求是 {aspect}。同一数据集不会混用比例或覆盖旧结果。",
                            hint="如需另一比例，请为它指定新的 --dataset / dataset。",
                        )
                    self._verify_outputs(existing)
                    self._write_artifacts(state)
                    return _BeginDecision("skip", copy.deepcopy(existing))

                recovered = self._recover_publishing(source, existing)
                if recovered is not None:
                    return recovered

                stored_ids = existing.get("media_ids")
                if (existing.get("status") in {"failed", "running"}
                        and existing.get("stage") == "generated"
                        and isinstance(stored_ids, list)
                        and len(stored_ids) == OUTPUT_COUNT
                        and all(isinstance(mid, str) and mid for mid in stored_ids)):
                    if existing.get("requested_aspect") != aspect:
                        raise OutputConflictError(
                            f"{source} 已生成的结果比例为 {existing.get('requested_aspect')}，"
                            f"本次请求是 {aspect}；不会混用。",
                            hint="为另一比例指定新的数据集名。",
                        )
                    resume_media_ids = list(stored_ids)

                # A failed/running entry may only retry if no final output name
                # exists.  Interrupted .part files are safe to discard below.
                stem = _archive_stem(source)
                conflicts = sorted(p.name for p in self.raw_dir.glob(f"{stem}__flow_0[12].*")
                                   if p.is_file() and not p.name.endswith(".part"))
                if conflicts:
                    raise OutputConflictError(
                        f"{source} 的旧尝试已留下最终输出 {', '.join(conflicts)}；"
                        "工具不会覆盖已有文件。",
                        hint="请先核对并保留这些结果，或改用新的数据集名重试。",
                    )
            else:
                stem = _archive_stem(source)
                conflicts = sorted(p.name for p in self.raw_dir.glob(f"{stem}__flow_0[12].*")
                                   if p.is_file() and not p.name.endswith(".part"))
                if conflicts:
                    raise OutputConflictError(
                        f"目标文件名已存在：{', '.join(conflicts)}。工具不会覆盖已有输出。",
                    )

            if source in self._inflight:
                raise FlowStateError(
                    f"{source} 正在本批次转换中，不会重复启动生成任务。",
                    code="source_busy",
                )
            self._inflight.add(source)
            now = _now_iso()
            if existing:
                entry = copy.deepcopy(existing)
                if resume_media_ids:
                    entry.update({
                        "status": "running", "stage": "generated", "source": source,
                        "source_sha256": source_sha256, "requested_aspect": aspect,
                        "error": None, "updated_at": now, "outputs": [],
                        "media_ids": resume_media_ids,
                    })
                else:
                    entry.update({
                        "status": "running", "stage": "start", "source": source,
                        "source_sha256": source_sha256, "requested_aspect": aspect,
                        "matched_aspect": "", "error": None,
                        "updated_at": now, "outputs": [], "media_ids": [],
                    })
                entry.setdefault("created_at", now)
            else:
                entry = {
                    "source": source,
                    "source_sha256": source_sha256,
                    "status": "running",
                    "stage": "start",
                    "requested_aspect": aspect,
                    "matched_aspect": "",
                    "model": MODEL_NAME,
                    "mode": MODE_NAME,
                    "resolution": RESOLUTION_NAME,
                    "output_count": OUTPUT_COUNT,
                    "thinking": THINKING_NAME,
                    "prompt_sha256": PROMPT_SHA256,
                    "outputs": [],
                    "media_ids": [],
                    "created_at": now,
                    "updated_at": now,
                    "error": None,
                }
            state["entries"][source] = entry
            state["updated_at"] = now
            self._write_state(state)
            return _BeginDecision("resume_generated" if resume_media_ids else "run",
                                  copy.deepcopy(entry))

    def finish_inflight(self, source: str) -> None:
        with self.lock:
            self._inflight.discard(source)

    def mark_generated(self, source: str, *, media_ids: list[str], matched_aspect: str,
                       uploaded: bool, log_path: Path | None = None) -> dict:
        """Persist generated media ids before downloading, enabling download-only resume."""
        with self.lock:
            state = self._ensure_state(create=True)
            entry = copy.deepcopy(state["entries"][source])
            now = _now_iso()
            entry.update({
                "status": "running", "stage": "generated",
                "media_ids": list(media_ids), "matched_aspect": matched_aspect,
                "uploaded": bool(uploaded),
                "log_path": _relative_to_raw(log_path, self.raw_dir),
                "error": None, "updated_at": now, "outputs": [],
            })
            state["entries"][source] = entry
            state["updated_at"] = now
            self._write_state(state)
            return copy.deepcopy(entry)

    def mark_failure(self, source: str, error: FlowError, *, progress: dict | None = None,
                     log_path: Path | None = None, screenshot_path: Path | None = None) -> dict:
        with self.lock:
            state = self._ensure_state(create=True)
            entry = copy.deepcopy(state["entries"].get(source) or {
                "source": source, "created_at": _now_iso(),
            })
            if progress:
                entry.update(progress)
            stored_ids = entry.get("media_ids")
            has_generated = (isinstance(stored_ids, list)
                             and len(stored_ids) == OUTPUT_COUNT
                             and all(isinstance(mid, str) and mid for mid in stored_ids))
            now = _now_iso()
            entry.update({
                "status": "failed",
                "stage": "generated" if has_generated else "error",
                "error": error.as_dict(),
                "log_path": _relative_to_raw(log_path, self.raw_dir),
                "screenshot_path": _relative_to_raw(screenshot_path, self.raw_dir),
                "updated_at": now,
                "outputs": [],
            })
            state["entries"][source] = entry
            state["updated_at"] = now
            self._write_state(state)
            return copy.deepcopy(entry)

    def mark_publishing(self, source: str, *, outputs: list[dict], media_ids: list[str],
                        matched_aspect: str, uploaded: bool,
                        log_path: Path | None = None) -> dict:
        with self.lock:
            state = self._ensure_state(create=True)
            entry = copy.deepcopy(state["entries"][source])
            now = _now_iso()
            entry.update({
                "status": "running", "stage": "publishing",
                "outputs": outputs, "media_ids": media_ids,
                "matched_aspect": matched_aspect, "uploaded": uploaded,
                "log_path": _relative_to_raw(log_path, self.raw_dir),
                "error": None, "updated_at": now,
            })
            state["entries"][source] = entry
            state["updated_at"] = now
            self._write_state(state)
            return copy.deepcopy(entry)

    def mark_success(self, source: str, *, outputs: list[dict], media_ids: list[str],
                     matched_aspect: str, uploaded: bool,
                     log_path: Path | None = None) -> dict:
        with self.lock:
            state = self._ensure_state(create=True)
            entry = copy.deepcopy(state["entries"][source])
            now = _now_iso()
            entry.update({
                "status": "success", "stage": "done",
                "outputs": outputs, "media_ids": media_ids,
                "matched_aspect": matched_aspect, "uploaded": uploaded,
                "log_path": _relative_to_raw(log_path, self.raw_dir),
                "error": None, "updated_at": now,
            })
            state["entries"][source] = entry
            state["updated_at"] = now
            self._write_state(state)
            self._write_artifacts(state)
            return copy.deepcopy(entry)

    def _write_artifacts(self, state: dict) -> None:
        """Rebuild raw metadata + manifest from successful state entries."""
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        successes = sorted(
            (e for e in state.get("entries", {}).values() if e.get("status") == "success"),
            key=lambda e: str(e.get("source") or ""),
        )
        meta_lines: list[str] = []
        files: list[dict] = []
        sources: dict[str, dict] = {}
        for entry in successes:
            source = str(entry["source"])
            source_outputs: list[dict] = []
            for item in entry.get("outputs") or []:
                name = str(item["path"])
                path = self.raw_dir / name
                if not path.is_file():
                    raise OutputConflictError(f"清单生成时输出文件缺失：{path}")
                try:
                    info = probe_image(path, with_md5=True, with_dhash=True)
                except ImageValidationError as exc:
                    raise OutputValidationError(f"清单生成时无法校验图片 {path}：{exc}") from exc
                out = copy.deepcopy(item)
                out.update({"width": info.width, "height": info.height,
                            "md5": info.md5, "dhash": info.dhash})
                source_outputs.append(out)
                meta_lines.append(json.dumps({
                    "post_id": f"flow:{out.get('media_id') or str(out['sha256'])[:16]}",
                    "file": name,
                    "url": "",
                    "tags": [],
                    "rating": "",
                    "md5": info.md5,
                    "dhash": info.dhash,
                    "width": info.width,
                    "height": info.height,
                    "source": "google_flow",
                    "media": "image",
                    "origin": f"{FLOW_PROJECT_URL}#{source}/{out.get('media_id', '')}",
                    "flow_source": source,
                    "flow_output_index": out.get("index"),
                    "flow_aspect": entry.get("matched_aspect"),
                    "flow_resolution": entry.get("resolution", RESOLUTION_NAME),
                    "flow_model": entry.get("model", MODEL_NAME),
                    "flow_mode": entry.get("mode", MODE_NAME),
                    "flow_output_count": entry.get("output_count", OUTPUT_COUNT),
                    "flow_thinking": entry.get("thinking", THINKING_NAME),
                    "flow_prompt_sha256": entry.get("prompt_sha256", PROMPT_SHA256),
                    "flow_media_id": out.get("media_id", ""),
                }, ensure_ascii=False) + "\n")
                files.append({
                    "path": name,
                    "size": int(out["size"]),
                    "sha256": str(out["sha256"]),
                    "width": int(out["width"]),
                    "height": int(out["height"]),
                    "source": source,
                    "aspect": entry.get("matched_aspect"),
                    "media_id": out.get("media_id", ""),
                })
            sources[source] = {
                "source": source,
                "source_sha256": entry.get("source_sha256", ""),
                "requested_aspect": entry.get("requested_aspect"),
                "matched_aspect": entry.get("matched_aspect"),
                "outputs": source_outputs,
                "media_ids": entry.get("media_ids") or [],
                "model": entry.get("model", MODEL_NAME),
                "mode": entry.get("mode", MODE_NAME),
                "resolution": entry.get("resolution", RESOLUTION_NAME),
                "output_count": entry.get("output_count", OUTPUT_COUNT),
                "thinking": entry.get("thinking", THINKING_NAME),
                "prompt_sha256": entry.get("prompt_sha256", PROMPT_SHA256),
                "uploaded": bool(entry.get("uploaded")),
                "created_at": entry.get("created_at"),
            }

        atomic_write_text(self.raw_dir / "meta.jsonl", "".join(meta_lines))
        raw_info = {
            "series": "rickmorty" if self.source_dataset.startswith("rickmorty_") else "",
            "dataset": self.dataset,
            "source": "google_flow",
            "source_dataset": self.source_dataset,
            "flow_project_url": FLOW_PROJECT_URL,
            "model": MODEL_NAME,
            "mode": MODE_NAME,
            "resolution": RESOLUTION_NAME,
            "output_count": OUTPUT_COUNT,
            "thinking": THINKING_NAME,
            "prompt_sha256": PROMPT_SHA256,
            "images": len(files),
            "sources": len(sources),
            "updated_at": state.get("updated_at"),
        }
        if not raw_info["series"]:
            raw_info.pop("series")
        atomic_write_json(self.raw_dir / "dataset_info.json", raw_info, indent=2)
        manifest = {
            "schema": 1,
            "kind": "dataset",
            "created_at": state.get("created_at"),
            "updated_at": state.get("updated_at"),
            "title": "Rick and Morty Flow targets",
            "name": self.dataset,
            "source": "google_flow",
            "source_dataset": self.source_dataset,
            "flow_project_url": FLOW_PROJECT_URL,
            "model": MODEL_NAME,
            "mode": MODE_NAME,
            "resolution": RESOLUTION_NAME,
            "output_count": OUTPUT_COUNT,
            "thinking": THINKING_NAME,
            "prompt_sha256": PROMPT_SHA256,
            "files": files,
            "sources": sources,
        }
        atomic_write_json(self.manifest_path, manifest, indent=2)


class _AttemptLog:
    def __init__(self, raw_dir: Path, source: str):
        logs = raw_dir / "_flow_logs"
        logs.mkdir(parents=True, exist_ok=True)
        stem = _archive_stem(source)
        filename = f"{stem}__{_stamp()}.jsonl"
        self.path = logs / filename
        n = 1
        while self.path.exists():
            self.path = logs / f"{stem}__{_stamp()}-{n}.jsonl"
            n += 1

    def event(self, stage: str, **detail) -> None:
        row = {"at": _now_iso(), "stage": stage, **detail}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            handle.flush()


# ----------------------------------------------------------- converter

class FlowConverter:
    """Convert source images through Google Flow and archive into a raw dataset."""

    def __init__(self, *, data_dir: Path, source_dir: Path | None = None,
                 dataset: str = DEFAULT_FLOW_DATASET,
                 source_dataset: str = DEFAULT_SOURCE_DATASET,
                 driver_factory: Callable[[], FlowDriver] | None = None,
                 generation_timeout: float = 600.0,
                 download_timeout: float = 180.0,
                 poll_interval: float = 2.0):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.source_dataset = str(source_dataset or DEFAULT_SOURCE_DATASET)
        self.source_dir = (Path(source_dir).expanduser().resolve() if source_dir is not None else
                           self.data_dir / "raw" / self.source_dataset)
        self.dataset = validate_dataset_name(dataset)
        self.raw_dir = workspace.raw_dir(self.data_dir, self.dataset)
        self.driver_factory = driver_factory or ChromeAppleScriptDriver
        self.generation_timeout = float(generation_timeout)
        self.download_timeout = float(download_timeout)
        self.poll_interval = float(poll_interval)
        if self.generation_timeout <= 0 or self.download_timeout <= 0 or self.poll_interval <= 0:
            raise FlowError("timeout 与 poll_interval 必须大于 0")
        self._store = FlowStore(self.raw_dir, dataset=self.dataset,
                                source_dataset=self.source_dataset)
        self._driver: FlowDriver | None = None
        self._driver_lock = threading.Lock()

    def _get_driver(self) -> FlowDriver:
        with self._driver_lock:
            if self._driver is None:
                self._driver = self.driver_factory()
            return self._driver

    def _base_result(self, *, source: str, source_path: Path, aspect: str) -> dict:
        return {
            "ok": False,
            "status": "error",
            "source": source,
            "source_path": str(source_path),
            "dataset": self.dataset,
            "raw_dir": str(self.raw_dir),
            "requested_aspect": aspect,
            "matched_aspect": "",
            "model": MODEL_NAME,
            "mode": MODE_NAME,
            "resolution": RESOLUTION_NAME,
            "output_count": OUTPUT_COUNT,
            "thinking": THINKING_NAME,
            "prompt_sha256": PROMPT_SHA256,
            "manifest": str(self.raw_dir / "manifest.json"),
            "state_file": str(self.raw_dir / "flow_converted.json"),
            "outputs": [],
            "output_paths": [],
            "sizes": [],
            "skipped": False,
            "cache_hit": False,
        }

    def _error_result(self, *, source: str, source_path: Path, aspect: str,
                      error: FlowError, entry: dict | None = None,
                      log_path: Path | None = None,
                      screenshot_path: Path | None = None) -> dict:
        result = self._base_result(source=source, source_path=source_path, aspect=aspect)
        if entry:
            result["matched_aspect"] = str(entry.get("matched_aspect") or "")
        result["error"] = error.as_dict()
        if log_path:
            result["log_path"] = str(log_path)
        elif entry and entry.get("log_path"):
            result["log_path"] = str(self.raw_dir / str(entry["log_path"]))
        if screenshot_path:
            result["screenshot_path"] = str(screenshot_path)
        elif entry and entry.get("screenshot_path"):
            result["screenshot_path"] = str(self.raw_dir / str(entry["screenshot_path"]))
        return result

    def _entry_result(self, entry: dict, *, source_path: Path, skipped: bool,
                      recovered: bool = False) -> dict:
        source = str(entry["source"])
        aspect = str(entry.get("requested_aspect") or "")
        result = self._base_result(source=source, source_path=source_path, aspect=aspect)
        outputs = []
        for item in entry.get("outputs") or []:
            path = self.raw_dir / str(item["path"])
            out = copy.deepcopy(item)
            out["path"] = str(path)
            out["name"] = path.name
            outputs.append(out)
        result.update({
            "ok": True,
            "status": "skipped" if skipped else "success",
            "matched_aspect": str(entry.get("matched_aspect") or ""),
            "outputs": outputs,
            "output_paths": [o["path"] for o in outputs],
            "sizes": [[int(o["width"]), int(o["height"])] for o in outputs],
            "media_ids": entry.get("media_ids") or [],
            "uploaded": bool(entry.get("uploaded")),
            "skipped": skipped,
            "cache_hit": skipped,
            "recovered": recovered,
            "log_path": str(self.raw_dir / entry["log_path"]) if entry.get("log_path") else "",
        })
        return result

    def _prepare_request(self, image: str, aspect: str) -> tuple[str, str, Path]:
        source = validate_source_filename(image)
        normalized = normalize_aspect(aspect)
        source_path = self.source_dir / source
        if not source_path.is_file():
            raise SourceFileNotFoundError(
                f"源图 {source} 不存在于 {self.source_dir}",
                hint="确认图片文件名与 --source-dir / LDP_FLOW_SOURCE_DIR 指向裁剪后的源图目录。",
            )
        return source, normalized, source_path

    def convert(self, image: str, aspect: str, *, dry_run: bool = False) -> dict:
        """Convert one source image, or preview it without touching browser/disk."""
        raw_aspect = str(aspect or "")
        try:
            source, normalized, source_path = self._prepare_request(image, aspect)
        except FlowError as exc:
            return self._error_result(
                source=str(image or ""), source_path=self.source_dir / str(image or ""),
                aspect=raw_aspect, error=exc,
            )
        if dry_run:
            return self._dry_run(source=source, normalized=normalized, source_path=source_path)

        entry_for_error: dict | None = None
        try:
            source_sha = _sha256_file(source_path)
            decision = self._store.begin(source, normalized, source_sha)
            if decision.action == "skip":
                return self._entry_result(decision.entry, source_path=source_path, skipped=True)
            if decision.action == "recover":
                return self._entry_result(decision.entry, source_path=source_path,
                                          skipped=False, recovered=True)
            entry_for_error = decision.entry
            return self._run_conversion(source=source, source_path=source_path,
                                        aspect=normalized, source_sha256=source_sha,
                                        resume_entry=(decision.entry
                                                      if decision.action == "resume_generated"
                                                      else None))
        except FlowError as exc:
            if entry_for_error and exc.code not in {"output_conflict", "state_error"}:
                # Errors before browser work (for example driver construction)
                # still get the normal structured error returned to the caller.
                return self._error_result(source=source, source_path=source_path,
                                          aspect=normalized, error=exc, entry=entry_for_error)
            return self._error_result(source=source, source_path=source_path,
                                      aspect=normalized, error=exc, entry=entry_for_error)
        finally:
            self._store.finish_inflight(source)

    def _dry_run(self, *, source: str, normalized: str, source_path: Path) -> dict:
        result = self._base_result(source=source, source_path=source_path, aspect=normalized)
        state = self._store.preview_state()
        existing = (state or {}).get("entries", {}).get(source) or {}
        would_skip = bool(existing.get("status") == "success" and
                          existing.get("requested_aspect") == normalized)
        stem = _archive_stem(source)
        result.update({
            "ok": True,
            "status": "dry_run",
            "dry_run": True,
            "matched_aspect": normalized if would_skip else "",
            "planned_outputs": [f"{stem}__flow_{i:02d}.<flow-format-ext>"
                                for i in range(1, OUTPUT_COUNT + 1)],
            "would_skip": would_skip,
            "source_sha256": _sha256_file(source_path),
        })
        return result

    def _run_conversion(self, *, source: str, source_path: Path, aspect: str,
                        source_sha256: str, resume_entry: dict | None = None) -> dict:
        log = _AttemptLog(self.raw_dir, source)
        log.event("start", source=source, source_sha256=source_sha256,
                  requested_aspect=aspect, model=MODEL_NAME, resolution=RESOLUTION_NAME,
                  output_count=OUTPUT_COUNT, prompt_sha256=PROMPT_SHA256)
        staging_root = self.raw_dir / "_flow_staging"
        staging_dir = staging_root / _archive_stem(source)
        progress: dict = {"log_path": _relative_to_raw(log.path, self.raw_dir)}
        driver: FlowDriver | None = None
        selected_uploaded = False
        matched_aspect = aspect
        media_ids: list[str] = []
        results: list[FlowMedia] = []
        try:
            self._clean_own_parts(staging_dir)
            driver = self._get_driver()
            with driver.session():
                if resume_entry is not None:
                    media_ids = [str(mid) for mid in resume_entry.get("media_ids") or []]
                    results = [FlowMedia(media_id=mid, label=str(resume_entry.get("source") or ""),
                                         order=idx)
                               for idx, mid in enumerate(media_ids, start=1)]
                    matched_aspect = str(resume_entry.get("matched_aspect") or aspect)
                    selected_uploaded = bool(resume_entry.get("uploaded"))
                    progress.update({"uploaded": selected_uploaded,
                                     "matched_aspect": matched_aspect,
                                     "media_ids": media_ids})
                    log.event("resume_generated", media_ids=media_ids,
                              matched_aspect=matched_aspect)
                else:
                    baseline = driver.snapshot_media_ids()
                    log.event("baseline", count=len(baseline))
                    selection = driver.select_source(source, source_path=source_path)
                    selected_uploaded = bool(selection.uploaded)
                    progress["uploaded"] = selected_uploaded
                    log.event("source_selected", uploaded=selected_uploaded,
                              media_id=selection.media_id)

                    settings = driver.configure(
                        aspect=aspect, model=MODEL_NAME, mode=MODE_NAME,
                        resolution=RESOLUTION_NAME, output_count=OUTPUT_COUNT,
                        thinking=THINKING_NAME,
                    )
                    if settings.matched_aspect != aspect:
                        raise FlowVerificationError(
                            f"设置后界面确认的比例是 {settings.matched_aspect!r}，"
                            f"目标是 {aspect!r}，未开始生成。"
                        )
                    if settings.resolution != RESOLUTION_NAME or settings.output_count != "x2":
                        raise FlowVerificationError(
                            f"界面设置不是 1K / x2：{settings.resolution!r} / {settings.output_count!r}"
                        )
                    matched_aspect = settings.matched_aspect
                    progress["matched_aspect"] = matched_aspect
                    log.event("configured", matched_aspect=matched_aspect,
                              model=settings.model, mode=settings.mode,
                              resolution=settings.resolution, output_count=settings.output_count,
                              thinking=settings.thinking)

                    driver.set_prompt(FIXED_PROMPT)
                    log.event("prompt_set", prompt_sha256=PROMPT_SHA256, length=len(FIXED_PROMPT))
                    driver.generate(expected_aspect=aspect)
                    log.event("generation_started")
                    results = driver.wait_for_results(
                        baseline_ids=baseline, count=OUTPUT_COUNT,
                        timeout_s=self.generation_timeout, poll_interval_s=self.poll_interval,
                    )
                    if len(results) != OUTPUT_COUNT:
                        raise FlowGenerationError(
                            f"预期生成 {OUTPUT_COUNT} 张，实际收到 {len(results)} 张。"
                        )
                    media_ids = [r.media_id for r in results]
                    progress["media_ids"] = media_ids
                    log.event("generation_complete", media_ids=media_ids)
                    self._store.mark_generated(
                        source, media_ids=media_ids, matched_aspect=matched_aspect,
                        uploaded=selected_uploaded, log_path=log.path,
                    )

                staging_dir.mkdir(parents=True, exist_ok=True)
                downloads: list[FlowDownload] = []
                for idx, media in enumerate(results, start=1):
                    item = driver.download_original(
                        media, resolution=RESOLUTION_NAME, staging_dir=staging_dir,
                        index=idx, timeout_s=self.download_timeout,
                        poll_interval_s=self.poll_interval,
                    )
                    desc = self._validate_download(item, aspect)
                    downloads.append(item)
                    log.event("downloaded", index=idx, media_id=media.media_id,
                              width=item.width, height=item.height, size=item.size,
                              sha256=item.sha256)

            descriptors = self._descriptors_for(source, downloads, results, aspect)
            self._store.mark_publishing(source, outputs=descriptors, media_ids=media_ids,
                                        matched_aspect=matched_aspect,
                                        uploaded=selected_uploaded, log_path=log.path)
            published = self._publish_outputs(downloads, descriptors, staging_dir)
            log.event("published", files=[d["path"] for d in published])
            entry = self._store.mark_success(
                source, outputs=published, media_ids=media_ids, matched_aspect=matched_aspect,
                uploaded=selected_uploaded, log_path=log.path,
            )
            self._cleanup_staging(staging_root, staging_dir)
            return self._entry_result(entry, source_path=source_path, skipped=False)
        except FlowError as exc:
            screenshot = None
            if driver is not None:
                shot_path = self.raw_dir / "_flow_logs" / f"{_archive_stem(source)}__{_stamp()}.jpg"
                try:
                    screenshot = driver.capture_screenshot(shot_path)
                except Exception:  # noqa: BLE001 - screenshot must not mask real error
                    screenshot = None
            log.event("error", code=exc.code, message=exc.message, hint=exc.hint,
                      screenshot=str(screenshot) if screenshot else "")
            try:
                entry = self._store.mark_failure(
                    source, exc, progress=progress, log_path=log.path,
                    screenshot_path=screenshot,
                )
            except Exception:  # noqa: BLE001 - preserve the primary browser error
                entry = self._store.preview_state() or {}
                entry = (entry.get("entries") or {}).get(source) or entry
            finally:
                self._clean_own_parts(staging_dir)
            return self._error_result(source=source, source_path=source_path,
                                      aspect=aspect, error=exc, entry=entry,
                                      log_path=log.path, screenshot_path=screenshot)
        except Exception as exc:  # noqa: BLE001 - unexpected driver/API failure becomes structured
            wrapped = FlowGenerationError(
                f"Flow 自动转换发生未预期错误：{type(exc).__name__}: {exc}",
                hint="查看日志；已有结果未被覆盖。",
            )
            log.event("error", code=wrapped.code, message=wrapped.message)
            try:
                entry = self._store.mark_failure(
                    source, wrapped, progress=progress, log_path=log.path,
                )
            except Exception:  # noqa: BLE001
                entry = {}
            finally:
                self._clean_own_parts(staging_dir)
            return self._error_result(source=source, source_path=source_path,
                                      aspect=aspect, error=wrapped, entry=entry,
                                      log_path=log.path)

    def _validate_download(self, item: FlowDownload, aspect: str) -> dict:
        path = Path(item.path)
        if not path.is_file():
            raise DownloadError(f"浏览器下载未落盘到预期文件：{path}")
        size = path.stat().st_size
        if size <= 0:
            raise DownloadError(f"下载图片为空：{path}")
        digest = _sha256_file(path)
        if item.sha256 and digest != item.sha256:
            raise DownloadError(f"下载文件 SHA-256 与 driver 记录不一致：{path}")
        try:
            info = probe_image(path, require_extension=False)
        except ImageValidationError as exc:
            raise DownloadError(f"下载文件不是有效图片：{path}（{exc}）") from exc
        if item.width and (item.width, item.height) != (info.width, info.height):
            raise OutputValidationError(
                f"下载尺寸与 driver 报告不一致：{item.width}x{item.height} vs {info.width}x{info.height}"
            )
        target = aspect_ratio(aspect)
        actual = info.width / info.height
        if abs(actual - target) / target > 0.03:
            raise OutputValidationError(
                f"输出比例不符合目标 {aspect}：实际 {info.width}x{info.height} "
                f"（{actual:.4f} vs {target:.4f}）。",
                hint="未把错误比例写入数据集；请检查 Flow 设置。",
            )
        area = info.width * info.height
        if area > MAX_1K_PIXELS:
            raise OutputValidationError(
                f"输出像素量 {info.width}x{info.height}={area} 不像是 1K 原始大小，"
                "疑似选中了更高清选项。",
            )
        ext = FORMAT_EXTENSIONS.get(info.format, ".jpg")
        return {
            "width": info.width, "height": info.height, "size": size,
            "sha256": digest, "format": info.format, "extension": ext,
        }

    def _descriptors_for(self, source: str, downloads: list[FlowDownload],
                         results: list[FlowMedia], aspect: str) -> list[dict]:
        stem = _archive_stem(source)
        outputs = []
        for idx, item in enumerate(downloads, start=1):
            desc = self._validate_download(item, aspect)
            outputs.append({
                "path": f"{stem}__flow_{idx:02d}{desc['extension']}",
                "index": idx,
                "width": desc["width"],
                "height": desc["height"],
                "size": desc["size"],
                "sha256": desc["sha256"],
                "format": desc["format"],
                "extension": desc["extension"],
                "media_id": results[idx - 1].media_id,
                "resolution": RESOLUTION_NAME,
            })
        return outputs

    def _publish_outputs(self, downloads: list[FlowDownload], descriptors: list[dict],
                         staging_dir: Path) -> list[dict]:
        published: list[tuple[Path, dict]] = []
        try:
            for idx, (download, desc) in enumerate(zip(downloads, descriptors), start=1):
                part = Path(download.path)
                final = self.raw_dir / desc["path"]
                stat = part.stat()
                if stat.st_size != desc["size"]:
                    raise OutputValidationError(f"暂存文件大小变化：{part}")
                if _sha256_file(part) != desc["sha256"]:
                    raise OutputValidationError(f"暂存文件 SHA-256 变化：{part}")
                _publish_no_overwrite(part, final)
                if _sha256_file(final) != desc["sha256"] or final.stat().st_size != desc["size"]:
                    raise OutputValidationError(f"发布后校验失败：{final}")
                published.append((final, desc))
        except Exception:
            # Only unlink files this attempt published and verified as its own;
            # never touch pre-existing files.  Leaving a half pair is worse than
            # surfacing a clean retryable failure.
            for final, desc in published:
                try:
                    if final.is_file() and _sha256_file(final) == desc["sha256"]:
                        final.unlink()
                except OSError:
                    pass
            raise
        return [desc for _path, desc in published]

    def _clean_own_parts(self, staging_dir: Path) -> None:
        if not staging_dir.is_dir():
            return
        for path in staging_dir.glob("*.part"):
            try:
                if path.is_file() or path.is_symlink():
                    path.unlink()
            except OSError:
                pass

    def _cleanup_staging(self, staging_root: Path, staging_dir: Path) -> None:
        self._clean_own_parts(staging_dir)
        try:
            staging_dir.rmdir()
        except OSError:
            pass
        try:
            staging_root.rmdir()
        except OSError:
            pass

    def convert_batch(self, items: Iterable[dict], *, concurrency: int = 1,
                      dry_run: bool = False) -> list[dict]:
        """Convert ``[{image, aspect}, ...]`` with a hard concurrency cap of 2."""
        value = int(concurrency)
        if value < 1 or value > MAX_CONCURRENCY:
            raise FlowError(
                f"concurrency 必须在 1..{MAX_CONCURRENCY} 之间；当前为 {value}。",
                code="invalid_concurrency",
            )
        requests: list[tuple[int, dict]] = []
        for idx, raw in enumerate(items):
            if not isinstance(raw, dict) or "image" not in raw or "aspect" not in raw:
                raise FlowError(
                    f"批量清单第 {idx + 1} 项必须是 {{'image': '文件名', 'aspect': '比例'}}。",
                    code="invalid_batch",
                )
            requests.append((idx, raw))
        if not requests:
            return []
        if value == 1 or len(requests) == 1:
            return [self.convert(raw["image"], raw["aspect"], dry_run=dry_run)
                    for _idx, raw in requests]
        semaphore = threading.BoundedSemaphore(value)
        results: list[dict | None] = [None] * len(requests)

        def run_one(idx: int, raw: dict) -> tuple[int, dict]:
            with semaphore:
                return idx, self.convert(raw["image"], raw["aspect"], dry_run=dry_run)

        with ThreadPoolExecutor(max_workers=value) as pool:
            futures = [pool.submit(run_one, idx, raw) for idx, raw in requests]
            for future in as_completed(futures):
                idx, result = future.result()
                results[idx] = result
        return [r for r in results if r is not None]


def _publish_no_overwrite(part: Path, final: Path) -> None:
    """Publish a fsynced ``.part`` without ever replacing an existing file."""
    if final.exists():
        raise OutputConflictError(
            f"目标输出已存在，拒绝覆盖：{final}",
            hint="请用新的数据集名，或人工确认该文件归属。",
        )
    try:
        os.link(part, final)
    except FileExistsError as exc:
        raise OutputConflictError(f"目标输出已存在，拒绝覆盖：{final}") from exc
    except OSError:
        # Staging normally lives on the same filesystem.  If not, O_EXCL still
        # gives us an atomic, no-overwrite publish without relying on rename().
        data = part.read_bytes()
        fd = os.open(final, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        try:
            with os.fdopen(fd, "wb") as handle:
                fd = -1
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            if fd >= 0:
                os.close(fd)
            try:
                final.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    try:
        part.unlink()
    except OSError:
        pass


# ----------------------------------------------------- Chrome driver

_JS_VISIBLE = (
    "const visible = e => !!(e && e.getClientRects().length && "
    "getComputedStyle(e).visibility !== 'hidden');"
)


class ChromeAppleScriptDriver:
    """Drive the single already-logged-in Flow project tab in Google Chrome.

    Chrome 136+ disables CDP on the default profile, so the macOS path uses
    Chrome's Apple Events JavaScript bridge (View → Developer → Allow JavaScript
    from Apple Events).  It never opens extra tabs and refuses to operate when
    no tab for the configured Flow project exists.
    """

    def __init__(self, *, project_url: str = FLOW_PROJECT_URL,
                 chrome_app: str = "com.google.Chrome",
                 downloads_dir: Path | None = None):
        self.project_url = project_url.rstrip("/")
        self.project_path = FLOW_PROJECT_PATH if project_url.rstrip("/") == FLOW_PROJECT_URL.rstrip("/") \
            else _path_from_url(project_url)
        self.chrome_app = chrome_app
        self.downloads_dir = Path(downloads_dir or os.environ.get("FLOW_DOWNLOADS_DIR")
                                  or (Path.home() / "Downloads")).expanduser()
        self._ui_lock = threading.RLock()

    def session(self):
        driver = self

        class _Session:
            def __enter__(self):
                self.lock = driver._ui_lock
                self.lock.acquire()
                try:
                    driver.ensure_project_root()
                except BaseException:
                    self.lock.release()
                    raise
                return driver

            def __exit__(self, exc_type, exc, tb):
                self.lock.release()
                return False

        return _Session()

    # -- Chrome execution primitives ------------------------------------
    def _run_jxa(self, script: str, *, timeout: float = 30.0) -> str:
        if sys.platform != "darwin":
            raise BrowserUnavailableError(
                "当前 Flow Chrome driver 需要 macOS 的 Apple Events JavaScript 通道。",
                hint="请在有已登录 Google Chrome 的 macOS 主机上运行，或注入可用的浏览器 driver。",
            )
        try:
            proc = subprocess.run(
                ["osascript", "-l", "JavaScript", "-e", script],
                text=True, capture_output=True, timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise BrowserUnavailableError(f"无法执行 Chrome 自动化 bridge：{exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            if "FLOW_CHROME_NOT_RUNNING" in detail:
                raise BrowserUnavailableError(
                    "Google Chrome 没有运行，无法连接已登录的 Flow 项目。",
                    hint=("请先启动 Google Chrome、登录 Google 并打开 Flow 项目："
                          f"{self.project_url}。"),
                )
            if "FLOW_TAB_NOT_FOUND" in detail:
                raise BrowserUnavailableError(
                    "在 Google Chrome 中没有找到该 Flow 项目的标签页。",
                    hint=("请先用已登录账号打开项目标签页并保持其存在："
                          f"{self.project_url}；脚本不会另开标签页。"),
                )
            raise BrowserUnavailableError(
                f"Chrome 无法执行 Flow 页面脚本：{detail[:500]}",
                hint=("请确认 Chrome 已登录 Flow，且菜单「显示 → 开发者 → 允许来自 Apple 事件的 "
                      "JavaScript」已开启；首次设置后重新打开 Flow 项目页。"),
            )
        return proc.stdout.rstrip("\r\n")

    def _eval(self, js: str, *, timeout: float = 30.0) -> str:
        jxa = (
            f"const chrome = Application({json.dumps(self.chrome_app)});\n"
            "if (!chrome.running()) throw new Error('FLOW_CHROME_NOT_RUNNING');\n"
            f"const base = {json.dumps(self.project_url)};\n"
            "let found = null;\n"
            "for (const w of chrome.windows()) {\n"
            "  let tabs = [];\n"
            "  try { tabs = w.tabs(); } catch (e) { continue; }\n"
            "  for (const t of tabs) {\n"
            "    let u = '';\n"
            "    try { u = String(t.url() || ''); } catch (e) { continue; }\n"
            "    if (u === base || u.indexOf(base + '/') === 0 || u.indexOf(base + '?') === 0) "
            "{ found = t; break; }\n"
            "  }\n"
            "  if (found) break;\n"
            "}\n"
            "if (!found) throw new Error('FLOW_TAB_NOT_FOUND');\n"
            f"found.execute({{javascript: {json.dumps(js)}}});\n"
        )
        return self._run_jxa(jxa, timeout=timeout)

    def _eval_json(self, js: str, *, timeout: float = 30.0):
        raw = self._eval(f"JSON.stringify((() => {{ {js} }})())", timeout=timeout)
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise FlowGenerationError(f"Chrome driver 返回了无效 JSON：{raw[:200]!r}") from exc

    def _activate_project_tab(self) -> None:
        """Bring Chrome and the already-open project tab forward without opening a tab."""
        jxa = (
            f"const chrome = Application({json.dumps(self.chrome_app)});\n"
            "if (!chrome.running()) throw new Error('FLOW_CHROME_NOT_RUNNING');\n"
            f"const base = {json.dumps(self.project_url)};\n"
            "let foundWindow = null, foundIndex = 0;\n"
            "for (const w of chrome.windows()) {\n"
            "  let tabs = []; try { tabs = w.tabs(); } catch (e) { continue; }\n"
            "  for (let i = 0; i < tabs.length; i++) {\n"
            "    let u = ''; try { u = String(tabs[i].url() || ''); } catch (e) { continue; }\n"
            "    if (u === base || u.indexOf(base + '/') === 0 || u.indexOf(base + '?') === 0) "
            "{ foundWindow = w; foundIndex = i + 1; break; }\n"
            "  }\n"
            "  if (foundWindow) break;\n"
            "}\n"
            "if (!foundWindow) throw new Error('FLOW_TAB_NOT_FOUND');\n"
            "foundWindow.activeTabIndex = foundIndex;\n"
            "foundWindow.index = 1;\n"
            "chrome.activate();\n"
        )
        self._run_jxa(jxa, timeout=10.0)

    def _ensure_visible(self) -> None:
        visibility = self._eval_json("return String(document.visibilityState || '');")
        if visibility != "visible":
            self._activate_project_tab()
            time.sleep(0.25)

    def _page(self) -> dict:
        return self._eval_json(
            "return {href: location.href, path: location.pathname, ready: document.readyState, "
            "hasPrompt: !!document.querySelector('.ProseMirror')};"
        ) or {}

    def ensure_project_root(self, *, timeout: float = 30.0) -> None:
        page = self._page()
        if str(page.get("path") or "").startswith(self.project_path):
            self._ensure_visible()
        deadline = time.monotonic() + timeout
        root_path = self.project_path.rstrip("/")
        while time.monotonic() < deadline:
            page = self._page()
            path = str(page.get("path") or "")
            if path.rstrip("/") == root_path:
                if page.get("hasPrompt"):
                    # Flow hides its top filter/search bar while the gallery is
                    # scrolled down.  Stage operations start from the top so the
                    # search control is visible again.
                    self._eval_json(
                        "const c=document.querySelector('.page-container'); "
                        "if (c) { c.scrollTop=0; c.dispatchEvent(new Event('scroll')); } return true;"
                    )
                    time.sleep(0.12)
                    return
            elif path.startswith(root_path + "/"):
                # Flow opens an item detail/edit route inside this project after
                # some interactions.  Use its own back button (rather than
                # location.href, which the SPA can intercept) to return to the
                # project library; never leave the configured project.
                self._eval_json(
                    "const b=document.querySelector('button.back-button'); "
                    "if (b) { b.click(); return true; } history.back(); return true;"
                )
            else:
                raise BrowserUnavailableError(
                    f"当前 Flow 标签页不在预期项目路径：{page.get('href') or '(unknown)'}",
                    hint=f"请在已登录 Chrome 中打开 {self.project_url}。",
                )
            time.sleep(0.5)
        raise BrowserUnavailableError(
            "Flow 项目页面加载超时。",
            hint="确认 Chrome 已登录、网络可达，并且页面没有被登录/验证码提示挡住。",
        )

    def _close_overlays(self) -> None:
        for _ in range(4):
            result = self._eval_json(
                "const b=[...document.querySelectorAll('.cdk-overlay-backdrop')].pop(); "
                "if (!b) return 'none'; "
                "for (const type of ['mousedown','mouseup']) { b.dispatchEvent(new MouseEvent(type, "
                "  {bubbles:true,cancelable:true,button:0})); } b.click(); return 'closed';"
            )
            if result == "none":
                return
            time.sleep(0.12)

    def _wait_js(self, predicate_js: str, *, timeout: float, interval: float = 0.25,
                 message: str = "等待页面状态超时"):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            last = self._eval_json(predicate_js)
            if last:
                return last
            time.sleep(interval)
        raise FlowVerificationError(f"{message}（最后状态：{last!r}）")

    # -- gallery scanning -----------------------------------------------
    _COLLECT_TILES_JS = (
        _JS_VISIBLE +
        "const tiles=[]; "
        "for (const e of document.querySelectorAll('flow-grid-tile-container')) {"
        "  if (!visible(e)) continue; "
        "  const img=e.querySelector('img[data-media-id]'); "
        "  const r=e.getBoundingClientRect(); "
        "  tiles.push({id: img ? (img.getAttribute('data-media-id')||'') : '', "
        "    label: e.getAttribute('aria-label')||'', "
        "    complete: !!(img && img.complete && img.naturalWidth>0), "
        "    hasReuse: !!e.querySelector('.reuse-button'), "
        "    src: img ? (img.getAttribute('src')||'') : '', "
        "    top: r.top, left: r.left}); "
        "} return tiles;"
    )

    def _collect_at(self, position: float) -> list[dict]:
        self._eval_json(
            "const c=document.querySelector('.page-container'); "
            "if(!c) return {found:false}; "
            "c.scrollTop=Math.max(0, Math.min(" + repr(float(position)) + ", c.scrollHeight)); "
            "c.dispatchEvent(new Event('scroll')); "
            "return {found:true, st:c.scrollTop, sh:c.scrollHeight, ch:c.clientHeight};"
        )
        time.sleep(0.28)
        return self._eval_json(self._COLLECT_TILES_JS) or []

    def _scan_tiles(self) -> tuple[list[dict], dict]:
        metrics = self._eval_json(
            "const c=document.querySelector('.page-container'); "
            "if(!c) return {found:false}; c.scrollTop=0; c.dispatchEvent(new Event('scroll')); "
            "return {found:true, sh:c.scrollHeight, ch:c.clientHeight};"
        ) or {"found": False}
        if not metrics.get("found"):
            return [], metrics
        time.sleep(0.1)
        max_scroll = max(0.0, float(metrics.get("sh") or 0) - float(metrics.get("ch") or 0))
        positions = [max_scroll * i / 8 for i in range(9)] if max_scroll else [0.0]
        by_id: dict[str, dict] = {}
        ordered: list[dict] = []
        seen_without_id: set[tuple[str, float, float]] = set()
        for pos in positions:
            for tile in self._collect_at(pos):
                tid = str(tile.get("id") or "")
                if tid:
                    if tid not in by_id:
                        by_id[tid] = tile
                        ordered.append(tile)
                else:
                    key = (str(tile.get("label") or ""), float(tile.get("left") or 0),
                           round(float(tile.get("top") or 0) + pos, 1))
                    if key not in seen_without_id:
                        seen_without_id.add(key)
                        ordered.append(tile)
        return ordered, metrics

    def snapshot_media_ids(self) -> set[str]:
        self.ensure_project_root()
        self._close_overlays()
        tiles, _metrics = self._scan_tiles()
        return {str(t.get("id")) for t in tiles if t.get("id")}

    # -- source selection ------------------------------------------------
    def _clear_chips(self) -> None:
        for _ in range(12):
            removed = self._eval_json(
                "const chip=document.querySelector('flow-ingredient-bar .chip-container'); "
                "if (!chip) return {empty:true, count:0}; chip.click(); "
                "return {empty:false, count:document.querySelectorAll('flow-ingredient-bar .chip-container').length};"
            ) or {"empty": True}
            if removed.get("empty"):
                return
            time.sleep(0.25)
        count = self._eval_json(
            "return document.querySelectorAll('flow-ingredient-bar .chip-container').length;"
        )
        raise FlowVerificationError(f"无法清空提示框中的旧素材（仍有 {count} 个）。")

    def _open_search(self) -> None:
        has = self._eval_json(
            "const e=document.querySelector('input.search-input'); return !!e;"
        )
        if has:
            return
        clicked = self._eval_json(
            _JS_VISIBLE +
            "const b=[...document.querySelectorAll('button.filter-segment')].find(x => "
            "visible(x) && (((x.textContent||'').trim()==='search') || "
            "/搜索|search/i.test(x.getAttribute('aria-label')||''))); "
            "if (b) { b.click(); return true; } return false;"
        )
        if not clicked:
            raise FlowVerificationError("未找到 Flow 资源库搜索按钮。")

    def _set_search(self, value: str) -> None:
        self._open_search()
        self._eval_json(
            "const e=document.querySelector('input.search-input'); "
            "if (!e) return false; const s=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set; "
            f"s.call(e, {json.dumps(value)}); e.dispatchEvent(new Event('input', {{bubbles:true}})); return true;"
        )

    def _find_tile(self, filename: str) -> dict | None:
        return self._eval_json(
            _JS_VISIBLE +
            f"const name={json.dumps(filename)}; "
            "const tile=[...document.querySelectorAll('flow-grid-tile-container')].find(e => "
            "visible(e) && e.getAttribute('aria-label')===name); "
            "if (!tile) return null; const img=tile.querySelector('img'); const r=tile.getBoundingClientRect(); "
            "return {label:name, mediaId:img?(img.getAttribute('data-media-id')||''):'', "
            "src:img?(img.getAttribute('src')||''):'', left:r.left, top:r.top, width:r.width, height:r.height};"
        )

    def _wait_for_tile(self, filename: str, *, timeout: float) -> dict | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            tile = self._find_tile(filename)
            if tile:
                return tile
            time.sleep(0.35)
        return None

    def _upload_via_native_dialog(self, source_path: Path) -> None:
        clicked = self._eval_json(
            _JS_VISIBLE +
            "const btn=[...document.querySelectorAll('button')].find(b => visible(b) && "
            "/添加媒体菜单|Add media/i.test(b.getAttribute('aria-label')||'')); "
            "if (!btn) return false; btn.click(); return true;"
        )
        if not clicked:
            raise AssetNotFoundError("Flow 中找不到素材，也找不到顶部「添加媒体菜单」上传入口。")
        time.sleep(0.3)
        upload_clicked = self._eval_json(
            _JS_VISIBLE +
            "const item=[...document.querySelectorAll('.cdk-overlay-pane [role=menuitem]')].find(b => "
            "visible(b) && /上传|upload/i.test(b.innerText||'')); "
            "if (item) { item.click(); return true; } return false;"
        )
        if not upload_clicked:
            raise AssetNotFoundError("Flow 上传菜单中没有「上传」选项。")
        time.sleep(0.8)
        path_text = str(source_path)
        quoted = _applescript_string(path_text)
        script = (
            'tell application "Google Chrome" to activate\n'
            'delay 0.4\n'
            'tell application "System Events"\n'
            '  keystroke "g" using {command down, shift down}\n'
            '  delay 0.65\n'
            f'  keystroke {quoted}\n'
            '  delay 0.35\n'
            '  key code 36\n'
            '  delay 0.85\n'
            '  key code 36\n'
            'end tell\n'
        )
        proc = subprocess.run(["osascript", "-e", script], text=True,
                              capture_output=True, timeout=30)
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise BrowserUnavailableError(
                f"Flow 素材缺失，自动上传原生文件选择器失败：{detail[:400]}",
                hint=("确认终端/osascript 已获辅助功能权限；也可先在 Flow 项目手工上传同名原图后重试。"
                      f"源文件：{source_path}"),
            )

    def select_source(self, image: str, *, source_path: Path) -> FlowSelection:
        self.ensure_project_root()
        self._close_overlays()
        self._clear_chips()
        self._set_search(image)
        tile = self._wait_for_tile(image, timeout=20.0)
        uploaded = False
        if not tile:
            # Only a missing Flow asset triggers upload from the source folder.
            self._set_search("")
            self._upload_via_native_dialog(Path(source_path))
            uploaded = True
            self._set_search(image)
            tile = self._wait_for_tile(image, timeout=90.0)
        if not tile:
            raise AssetNotFoundError(
                f"Flow 资源库中找不到素材 {image}，源目录上传后也未出现。",
                hint=("确认 Flow 项目正确、已登录，图片在源目录存在；或先在项目中手工上传同名文件再重试。 "
                      f"源文件：{source_path}"),
            )
        target_src = str(tile.get("src") or "")
        # Let the search results finish binding their context-menu handlers.
        time.sleep(0.4)
        opened = self._eval_json(
            _JS_VISIBLE +
            f"const name={json.dumps(image)}; "
            "const e=[...document.querySelectorAll('flow-grid-tile-container')].find(x => "
            "visible(x) && x.getAttribute('aria-label')===name); if (!e) return false; "
            "const r=e.getBoundingClientRect(); e.dispatchEvent(new MouseEvent('contextmenu', "
            "{bubbles:true,cancelable:true,view:window,clientX:r.left+r.width/2,clientY:r.top+r.height/2,button:2,buttons:2})); "
            "return true;"
        )
        if not opened:
            raise FlowVerificationError(f"无法选中 Flow 素材 {image}。")
        add_js = (
            _JS_VISIBLE +
            "const item=[...document.querySelectorAll('.cdk-overlay-pane [role=menuitem]')].find(b => "
            "visible(b) && /添加到提示|add to prompt/i.test(b.innerText||'')); "
            "if (item) { item.click(); return true; } return false;"
        )
        added = False
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if self._eval_json(add_js):
                added = True
                break
            time.sleep(0.15)
        if not added:
            raise FlowVerificationError(
                f"素材 {image} 的右键菜单中没有「添加到提示」。",
                hint="Flow 页面结构可能已更新；请检查页面语言/版本并更新 driver selectors。",
            )
        chip = self._eval_json(
            _JS_VISIBLE +
            "const imgs=[...document.querySelectorAll('flow-ingredient-bar .chip-container img.chip-image')]; "
            "return {count:imgs.length, srcs:imgs.map(i => i.getAttribute('src')||'')};"
        ) or {}
        expected_base = target_src.split("=", 1)[0]
        deadline = time.monotonic() + 2.5
        srcs = chip.get("srcs") or []
        while time.monotonic() < deadline:
            srcs = (((self._eval_json(
                _JS_VISIBLE +
                "const imgs=[...document.querySelectorAll('flow-ingredient-bar .chip-container img.chip-image')]; "
                "return {count:imgs.length, srcs:imgs.map(i => i.getAttribute('src')||'')};"
            ) or {}).get("srcs")) or [])
            if len(srcs) == 1 and srcs[0].split("=", 1)[0] == expected_base:
                break
            time.sleep(0.15)
        if len(srcs) != 1 or srcs[0].split("=", 1)[0] != expected_base:
            raise FlowVerificationError(
                f"素材添加后的提示框缩略图与目标 {image} 不一致（count={len(srcs)}）。"
            )
        self._set_search("")
        self._close_overlays()
        return FlowSelection(label=image, uploaded=uploaded,
                              media_id=str(tile.get("mediaId") or ""))

    # -- settings / prompt / generation ---------------------------------
    def _open_settings(self) -> None:
        for _ in range(3):
            st = self._eval_json(
                _JS_VISIBLE +
                "const ar=document.querySelector('button.aspect-ratio-menu-trigger'); "
                "if (visible(ar)) return {open:true}; "
                "const trg=document.querySelector('button.settings-trigger-button'); "
                "if (trg && visible(trg)) { trg.click(); return {open:false, clicked:true}; } "
                "return {open:false, clicked:false};"
            ) or {}
            if st.get("open"):
                return
            time.sleep(0.25)
        raise FlowVerificationError("无法打开 Flow 图片设置面板。")

    def _settings_state(self) -> dict:
        return self._eval_json(
            _JS_VISIBLE +
            "const radios=[...document.querySelectorAll('button[role=radio]')].filter(visible)"
            ".map(b => ({text:(b.innerText||'').trim(), checked:b.getAttribute('aria-checked')==='true'})); "
            "const modelBtn=[...document.querySelectorAll('button')].find(b => visible(b) && "
            "b.getAttribute('aria-label')==='选择模型系列'); "
            "const ar=document.querySelector('button.aspect-ratio-menu-trigger'); "
            "const norm=s => (s||'').trim().split(/\\s+/)[0]; "
            "const checkedText = pred => (radios.find(r => r.checked && pred((r.text||'').replace(/\\n/g,' ')))||{}).text||''; "
            "const mode = checkedText(t => /图片|image|视频|video/i.test(t)); "
            "const res = checkedText(t => /^[124]K$/i.test(t)); "
            "const count = checkedText(t => /^x[1-4]$/i.test(t)); "
            "const think = checkedText(t => /^(低|中|高|low|medium|high)$/i.test(t)); "
            "const aspect = ar ? norm((ar.innerText||'').split('\\n')[0]) : ''; "
            "return {mode, resolution:res, outputCount:count, thinking:think, aspect, "
            "model: modelBtn ? (modelBtn.innerText||'').trim() : '', "
            "radios, aspectVisible: !!(ar && visible(ar))};"
        ) or {}

    def _verify_settings(self, expected_aspect: str) -> FlowSettings:
        self._open_settings()
        state = self._settings_state()
        mode_text = str(state.get("mode") or "")
        mode_ok = bool(re.search(r"图片|image", mode_text, re.I))
        model = str(state.get("model") or "")
        aspect = str(state.get("aspect") or "")
        resolution = str(state.get("resolution") or "").upper()
        count = str(state.get("outputCount") or "").lower()
        thinking = str(state.get("thinking") or "")
        errors = []
        if not mode_ok:
            errors.append(f"mode={mode_text!r}")
        if MODEL_NAME not in model:
            errors.append(f"model={model!r}")
        if aspect != expected_aspect:
            errors.append(f"aspect={aspect!r} (want {expected_aspect!r})")
        if resolution != RESOLUTION_NAME:
            errors.append(f"resolution={resolution!r}")
        if count != "x2":
            errors.append(f"output_count={count!r}")
        if thinking not in THINKING_LABELS:
            errors.append(f"thinking={thinking!r}")
        if errors:
            raise FlowVerificationError(
                "Flow 界面状态核对失败：" + ", ".join(errors),
                hint="未点击生成；请检查 Flow 语言/版本或设置控件是否变化。",
            )
        return FlowSettings(mode=MODE_NAME, model=MODEL_NAME, matched_aspect=aspect,
                            resolution=resolution, output_count=count, thinking=thinking)

    def _ensure_radio(self, matcher_js: str, label: str) -> None:
        self._open_settings()
        self._eval_json(
            _JS_VISIBLE +
            "const b=[...document.querySelectorAll('button[role=radio]')].filter(visible)"
            f".find(b => ({matcher_js})((b.innerText||'').trim())); "
            "if (!b) return false; if (b.getAttribute('aria-checked')!=='true') b.click(); return true;"
        )
        time.sleep(0.18)

    def _ensure_model(self) -> None:
        self._open_settings()
        state = self._settings_state()
        if MODEL_NAME in str(state.get("model") or ""):
            return
        clicked = self._eval_json(
            _JS_VISIBLE +
            "const b=[...document.querySelectorAll('button')].find(b => visible(b) && "
            "b.getAttribute('aria-label')==='选择模型系列'); if (!b) return false; b.click(); return true;"
        )
        if not clicked:
            raise FlowVerificationError("找不到 Flow 模型选择按钮。")
        time.sleep(0.25)
        picked = self._eval_json(
            _JS_VISIBLE +
            f"const name={json.dumps(MODEL_NAME)}; "
            "const item=[...document.querySelectorAll('.cdk-overlay-pane [role=menuitemradio],.cdk-overlay-pane [role=menuitem]')]"
            ".find(b => visible(b) && (b.innerText||'').includes(name)); "
            "if (!item) return false; item.click(); return true;"
        )
        if not picked:
            raise FlowVerificationError(f"Flow 模型菜单中找不到 {MODEL_NAME}。")
        time.sleep(0.35)

    def _ensure_aspect(self, aspect: str) -> None:
        self._open_settings()
        state = self._settings_state()
        if state.get("aspect") == aspect:
            return
        self._eval_json("document.querySelector('button.aspect-ratio-menu-trigger')?.click(); return true;")
        time.sleep(0.25)
        picked = self._eval_json(
            _JS_VISIBLE +
            f"const want={json.dumps(aspect)}; "
            "const opts=[...document.querySelectorAll('.cdk-overlay-pane [role=menuitemradio],.cdk-overlay-pane [role=menuitem]')]"
            ".filter(b => visible(b)); "
            "const item=opts.find(b => ((b.innerText||'').trim().split(/\\s+/)[0])===want); "
            "if (!item) return {ok:false, seen:opts.map(b => (b.innerText||'').trim().split(/\\s+/)[0])}; "
            "item.click(); return {ok:true};"
        ) or {}
        if not picked.get("ok"):
            raise FlowVerificationError(
                f"Flow 比例菜单中找不到 {aspect}；界面可见：{picked.get('seen')}",
                hint="可能 Flow 调整了支持比例；工具不会自动改用其他比例。",
            )
        time.sleep(0.3)

    def _close_settings(self) -> None:
        self._open_settings()
        self._eval_json(
            "const trg=document.querySelector('button.settings-trigger-button'); "
            "if (trg) { trg.click(); return true; } return false;"
        )
        time.sleep(0.2)
        self._close_overlays()
        self._wait_js(
            "const a=document.querySelector('button.aspect-ratio-menu-trigger'); "
            "return !a || !a.getClientRects().length;",
            timeout=2.5, interval=0.12, message="关闭 Flow 设置面板超时",
        )

    def configure(self, *, aspect: str, model: str, mode: str,
                  resolution: str, output_count: int, thinking: str) -> FlowSettings:
        self.ensure_project_root()
        self._close_overlays()
        self._open_settings()
        # Mode first: switching between image/video may reset downstream controls.
        self._ensure_radio("t => /图片|image/i.test(t) && !/视频|video/i.test(t)", "image mode")
        if model != MODEL_NAME or resolution != RESOLUTION_NAME or output_count != OUTPUT_COUNT:
            raise FlowVerificationError("Flow 转换器固定使用 Nano Banana 3 / 1K / x2，不接受其他值。")
        if thinking != THINKING_NAME:
            raise FlowVerificationError("Flow 转换器固定保持默认思考等级 medium（中）。")
        self._ensure_model()
        self._ensure_aspect(aspect)
        self._ensure_radio("t => /^1K$/i.test(t)", "1K")
        self._ensure_radio("t => /^x2$/i.test(t)", "x2")
        self._ensure_radio("t => /^(中|Medium)$/i.test(t)", "medium thinking")
        settings = self._verify_settings(aspect)
        self._close_settings()
        return settings

    def set_prompt(self, prompt: str) -> None:
        self.ensure_project_root()
        self._close_overlays()
        self._eval_json(
            _JS_VISIBLE +
            "const e=document.querySelector('.ProseMirror'); if (!e) return false; e.focus(); "
            "const r=document.createRange(); r.selectNodeContents(e); const s=getSelection(); "
            "s.removeAllRanges(); s.addRange(r); document.execCommand('delete'); "
            "return true;"
        )
        # Let ProseMirror commit the deletion before pasting; doing both in one
        # JavaScript task can lose the paste after its selection transaction.
        time.sleep(0.15)
        self._eval_json(
            _JS_VISIBLE +
            "const e=document.querySelector('.ProseMirror'); if (!e) return false; e.focus(); "
            "const r=document.createRange(); r.selectNodeContents(e); const s=getSelection(); "
            "s.removeAllRanges(); s.addRange(r); "
            "const dt=new DataTransfer(); dt.setData('text/plain', " + json.dumps(prompt) + "); "
            "e.dispatchEvent(new ClipboardEvent('paste', {clipboardData:dt, bubbles:true, cancelable:true})); "
            "return true;"
        )
        time.sleep(0.3)
        current = self._eval_json(
            "const e=document.querySelector('.ProseMirror'); "
            "return e ? (e.innerText||'').replace(/\\r\\n/g,'\\n').replace(/\\n$/,'') : null;"
        )
        if current != prompt:
            raise FlowVerificationError(
                "固定提示词粘贴后与原文不一致，未开始生成。",
                hint="Flow 可能改版了提示词编辑器；请检查 ProseMirror 输入行为。",
            )

    def generate(self, *, expected_aspect: str) -> None:
        self.ensure_project_root()
        # Verify every fixed setting immediately before enabling generation.
        self._verify_settings(expected_aspect)
        self._close_settings()
        prompt = self._eval_json(
            "const e=document.querySelector('.ProseMirror'); "
            "const chips=document.querySelectorAll('flow-ingredient-bar .chip-container').length; "
            "return {text:e ? (e.innerText||'').replace(/\\r\\n/g,'\\n').replace(/\\n$/,'') : null, chips};"
        ) or {}
        if prompt.get("text") != FIXED_PROMPT:
            raise FlowVerificationError("开始生成前固定提示词校验失败。")
        if int(prompt.get("chips") or 0) != 1:
            raise FlowVerificationError(
                f"开始生成前应只有 1 个素材，实际为 {prompt.get('chips')} 个。"
            )
        button = self._eval_json(
            _JS_VISIBLE +
            "const b=document.querySelector('button.generate-icon-button'); "
            "if (!b || !visible(b) || b.disabled) return null; "
            "return {aria:b.getAttribute('aria-label')||''};"
        )
        if not button:
            raise FlowGenerationError("开始生成按钮不可用，未启动任务。")
        # Google Flow's generate button is a form submit with user-activation
        # checks; synthetic element.click() can be ignored.  AXPress is a real
        # macOS accessibility activation of the same button and does not move
        # the pointer or click arbitrary screen coordinates.
        labels = [str(button.get("aria") or ""), "开始生成", "Generate", "Generate image"]
        labels = [label for label in dict.fromkeys(labels) if label]
        pressed = False
        last_error = ""
        for _attempt in range(3):
            try:
                self._ax_press_button(labels)
                pressed = True
                break
            except FlowGenerationError as exc:
                last_error = exc.message
                if "NOT_FOUND" not in last_error and "AXPress" not in last_error:
                    raise
                time.sleep(0.4)
        if not pressed:
            raise FlowGenerationError(
                f"无法通过 macOS 辅助功能触发「开始生成」：{last_error}",
                hint=("请在 系统设置 → 隐私与安全性 → 辅助功能 中允许终端/osascript，"
                      "并保持 Chrome 的 Flow 项目页在前台。"),
            )
        time.sleep(0.4)

    def _ax_press_button(self, labels: list[str]) -> None:
        script = (
            "const se = Application('System Events');\n"
            "const proc = se.processes.byName('Google Chrome');\n"
            f"const wanted = {json.dumps(labels)};\n"
            "let win = null; try { win = proc.windows[0]; } catch (_) {}\n"
            "if (!win) throw new Error('FLOW_AX_WINDOW_NOT_FOUND');\n"
            "let target = null;\n"
            "for (const e of win.entireContents()) {\n"
            "  let role = ''; try { role = String(e.role()); } catch (_) { continue; }\n"
            "  if (role !== 'AXButton') continue;\n"
            "  let d = '', n = '';\n"
            "  try { d = String(e.description() || ''); } catch (_) {}\n"
            "  try { n = String(e.name() || ''); } catch (_) {}\n"
            "  if (wanted.indexOf(d) >= 0 || wanted.indexOf(n) >= 0) { target = e; break; }\n"
            "}\n"
            "if (!target) throw new Error('FLOW_AX_BUTTON_NOT_FOUND');\n"
            "const press = target.actions().find(a => String(a.name()) === 'AXPress');\n"
            "if (!press) throw new Error('FLOW_AX_PRESS_UNAVAILABLE');\n"
            "press.perform();\n"
            "'pressed';\n"
        )
        try:
            proc = subprocess.run(["osascript", "-l", "JavaScript", "-e", script],
                                  text=True, capture_output=True, timeout=45)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FlowGenerationError(f"无法执行 macOS 辅助功能按键：{exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise FlowGenerationError(f"macOS AXPress 失败：{detail[-600:]}")

    def _new_result_tiles(self, baseline_ids: set[str]) -> list[dict]:
        self._eval_json(
            "const c=document.querySelector('.page-container'); "
            "if (c) { c.scrollTop=c.scrollHeight; c.dispatchEvent(new Event('scroll')); } return true;"
        )
        time.sleep(0.3)
        bottom = self._eval_json(self._COLLECT_TILES_JS) or []
        # Results normally append to the end of the library.  Also check the
        # top in case Flow changes sort order, preserving grid order by top.
        fresh: dict[str, dict] = {}
        for tile in bottom:
            tid = str(tile.get("id") or "")
            if tid and tid not in baseline_ids and tile.get("hasReuse") and tile.get("complete"):
                fresh[tid] = tile
        if len(fresh) < OUTPUT_COUNT:
            top = self._eval_json(
                "const c=document.querySelector('.page-container'); "
                "if (c) { c.scrollTop=0; c.dispatchEvent(new Event('scroll')); } return true;"
            )
            time.sleep(0.3)
            top_tiles = self._eval_json(self._COLLECT_TILES_JS) or []
            for tile in top_tiles:
                tid = str(tile.get("id") or "")
                if tid and tid not in baseline_ids and tile.get("hasReuse") and tile.get("complete"):
                    fresh.setdefault(tid, tile)
        tiles = list(fresh.values())
        tiles.sort(key=lambda t: (float(t.get("top") or 0), float(t.get("left") or 0)))
        return tiles

    def wait_for_results(self, *, baseline_ids: set[str], count: int,
                         timeout_s: float, poll_interval_s: float) -> list[FlowMedia]:
        deadline = time.monotonic() + timeout_s
        last_count = 0
        last_ids: list[str] = []
        while time.monotonic() < deadline:
            page = self._page()
            path = str(page.get("path") or "")
            if path.rstrip("/") != self.project_path:
                if path.startswith(self.project_path + "/"):
                    # If Flow opened the new result (or any item) in its edit
                    # view, go back to the library to inspect the new tiles.
                    self._eval_json(
                        "const b=document.querySelector('button.back-button'); "
                        "if (b) { b.click(); return true; } history.back(); return true;"
                    )
                    time.sleep(0.7)
                    continue
                raise BrowserUnavailableError(
                    f"等待生成时 Flow 离开了预期项目：{page.get('href') or '(unknown)'}"
                )
            if not page.get("hasPrompt"):
                time.sleep(max(0.25, poll_interval_s))
                continue
            fresh = self._new_result_tiles(baseline_ids)
            last_count = len(fresh)
            last_ids = [str(t.get("id")) for t in fresh]
            if len(fresh) > count:
                raise FlowGenerationError(
                    f"检测到 {len(fresh)} 张新结果，超过预期的 x2（{count} 张）；"
                    "为避免下载错误文件已停止。",
                    hint="检查 Flow 项目内是否同时运行了其他生成任务。",
                )
            if len(fresh) == count:
                # Require one settled re-read so thumbnails aren't still swapping.
                time.sleep(0.8)
                stable = self._new_result_tiles(baseline_ids)
                stable_ids = [str(t.get("id")) for t in stable]
                if len(stable) == count and stable_ids == last_ids:
                    return [FlowMedia(media_id=str(t.get("id")),
                                      label=str(t.get("label") or ""), order=idx)
                            for idx, t in enumerate(stable, start=1)]
            time.sleep(max(0.2, poll_interval_s))
        raise FlowGenerationTimeout(
            f"等待 Flow 生成超时（{timeout_s:.0f}s）：已观察到最后 {last_count}/{count} 张新结果"
            + (f"，media_id={last_ids}" if last_ids else "") + "。",
            hint=("已在日志记录当前错误；如果 Flow 项目里稍后出现结果，请先人工核对，"
                  "再用同一个数据集重试或换新数据集，工具不会覆盖已有文件。"),
        )

    # -- download --------------------------------------------------------
    def _find_reusable_download(self, media_id: str) -> tuple[Path, object] | None:
        """Reuse a complete earlier download of this exact Flow media id, if any.

        Chrome names Flow downloads like ``<title>_<short-media-id>.jpg``.  If a
        previous attempt downloaded a result and stopped before moving it into
        the dataset, resuming can move that same file instead of downloading a
        duplicate.  The file still goes through the same image/size checks.
        """
        if not self.downloads_dir.is_dir():
            return None
        short = str(media_id).split("-", 1)[0].lower()
        if len(short) < 6:
            return None
        candidates = sorted(
            (p for p in self.downloads_dir.iterdir()
             if p.is_file() and short in p.name.lower()
             and not p.name.endswith(".crdownload")),
            key=lambda p: p.stat().st_mtime_ns, reverse=True,
        )
        for candidate in candidates:
            try:
                info = probe_image(candidate, require_extension=False)
            except (ImageValidationError, OSError):
                continue
            if info.width * info.height <= MAX_1K_PIXELS:
                return candidate, info
        return None

    def _stage_download(self, candidate: Path, media: FlowMedia, staging_dir: Path,
                        index: int) -> FlowDownload:
        stat = candidate.stat()
        expected_digest = _sha256_file(candidate)
        try:
            info = probe_image(candidate, require_extension=False)
        except ImageValidationError as exc:
            raise DownloadError(f"Chrome 下载的新文件不是有效图片：{candidate}（{exc}）") from exc
        staging_dir.mkdir(parents=True, exist_ok=True)
        ext = FORMAT_EXTENSIONS.get(info.format, ".jpg")
        part = staging_dir / f"flow_{index:02d}{ext}.part"
        if part.exists():
            raise OutputConflictError(f"暂存 .part 已存在，拒绝覆盖：{part}")
        _move_download_to_part(candidate, part)
        digest = _sha256_file(part)
        size = part.stat().st_size
        if size != stat.st_size or digest != expected_digest:
            raise DownloadError(f"下载文件移动到暂存区后校验失败：{candidate}")
        return FlowDownload(path=part, width=info.width, height=info.height,
                            size=size, sha256=digest, format=info.format,
                            media_id=media.media_id, resolution=RESOLUTION_NAME)

    def _locate_media_tile(self, media_id: str) -> dict | None:
        self.ensure_project_root()
        self._activate_project_tab()
        self._close_overlays()
        metrics = self._eval_json(
            "const c=document.querySelector('.page-container'); "
            "if(!c) return {found:false}; return {found:true, sh:c.scrollHeight, ch:c.clientHeight};"
        ) or {"found": False}
        if not metrics.get("found"):
            return None
        max_scroll = max(0.0, float(metrics.get("sh") or 0) - float(metrics.get("ch") or 0))
        positions = [0.0, max_scroll, max_scroll * 0.5, max_scroll * 0.25,
                     max_scroll * 0.75, max_scroll * 0.125, max_scroll * 0.375,
                     max_scroll * 0.625, max_scroll * 0.875]
        locate_js = (
            _JS_VISIBLE +
            f"const id={json.dumps(media_id)}; "
            "const tile=[...document.querySelectorAll('flow-grid-tile-container')].find(e => { "
            "const i=e.querySelector('img[data-media-id]'); return i && i.getAttribute('data-media-id')===id; }); "
            "if (!tile || !visible(tile)) return null; const r=tile.getBoundingClientRect(); "
            "const ox=window.screenX+(window.outerWidth-window.innerWidth); "
            "const oy=window.screenY+(window.outerHeight-window.innerHeight); "
            "return {x:ox+r.left+r.width/2, y:oy+r.top+r.height/2, "
            "left:r.left, top:r.top, right:r.right, bottom:r.bottom, "
            "cx:r.left+r.width/2, cy:r.top+r.height/2, vw:innerWidth, vh:innerHeight};"
        )
        for pos in dict.fromkeys(positions):
            self._eval_json(
                "const c=document.querySelector('.page-container'); "
                f"if(c){{c.scrollTop={repr(float(pos))};c.dispatchEvent(new Event('scroll'));}} return true;"
            )
            time.sleep(0.24)
            found = self._eval_json(locate_js)
            if not found:
                continue
            # Center the tile and avoid the fixed prompt box overlay at the bottom.
            self._eval_json(
                _JS_VISIBLE +
                f"const id={json.dumps(media_id)}; "
                "const tile=[...document.querySelectorAll('flow-grid-tile-container')].find(e => { "
                "const i=e.querySelector('img[data-media-id]'); return i && i.getAttribute('data-media-id')===id; }); "
                "if (!tile) return false; tile.scrollIntoView({block:'center', inline:'center'}); return true;"
            )
            time.sleep(0.35)
            found = self._eval_json(locate_js)
            if (found and 8 <= float(found.get("cx") or 0) <= float(found["vw"]) - 8
                    and 70 <= float(found.get("cy") or 0) <= float(found["vh"]) - 120):
                return found
        return None

    def _menu_point(self, kind: str) -> dict:
        return self._eval_json(
            _JS_VISIBLE +
            f"const kind={json.dumps(kind)}; "
            "const buttons=[...document.querySelectorAll('.cdk-overlay-pane [role=menuitem]')].filter(visible); "
            "const labelOf=b=>{const l=b.querySelector('.label'); const t=((l?l.innerText:'')||'').trim(); "
            "  return t || ((b.innerText||'').trim().split(/\\s+/).pop()||''); }; "
            "let item=null; "
            "if (kind==='download') item=buttons.find(b => /^(下载|download)$/i.test(labelOf(b))); "
            "else item=buttons.find(b => { const t=(labelOf(b)||'').trim(); "
            "  return t==='1K' && /原始大小|original/i.test(b.innerText||''); }); "
            "if (!item) return {ok:false, seen:buttons.map(labelOf)}; "
            "const r=item.getBoundingClientRect(); "
            "const ox=window.screenX+(window.outerWidth-window.innerWidth); "
            "const oy=window.screenY+(window.outerHeight-window.innerHeight); "
            "return {ok:true, x:ox+r.left+r.width/2, y:oy+r.top+r.height/2};"
        ) or {"ok": False, "seen": []}

    def _wait_menu_point(self, kind: str, *, timeout: float = 3.5) -> dict:
        deadline = time.monotonic() + timeout
        last = {"ok": False, "seen": []}
        while time.monotonic() < deadline:
            last = self._menu_point(kind)
            if last.get("ok"):
                return last
            time.sleep(0.15)
        return last

    def _click_1k_download(self, media: FlowMedia) -> set[str]:
        """Open Flow's native context menu and click 下载 → 1K 原始大小.

        Both clicks are real CoreGraphics events so Chrome sees user activation
        for each of the x2 downloads and does not block the second one as an
        automatic background download.
        """
        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        rect = self._locate_media_tile(media.media_id)
        if not rect:
            raise DownloadError(f"下载时找不到生成结果图块 media_id={media.media_id}。")
        before = {p.name for p in self.downloads_dir.iterdir() if p.is_file()}
        _macos_mouse_click(float(rect["x"]), float(rect["y"]), button="right")
        time.sleep(0.3)
        download_item = self._wait_menu_point("download", timeout=3.5)
        if not download_item.get("ok"):
            raise DownloadError(
                "生成结果的右键菜单中没有「下载」选项。",
                hint=f"可见菜单项：{download_item.get('seen')}",
            )
        _macos_mouse_click(float(download_item["x"]), float(download_item["y"]), button="left")
        time.sleep(0.25)
        one_k = self._wait_menu_point("1k", timeout=3.5)
        if not one_k.get("ok"):
            raise DownloadError(
                "下载菜单中没有找到「1K 原始大小」选项；不会退而选择 2K/4K 重塑。",
                hint=f"可见菜单项：{one_k.get('seen')}",
            )
        _macos_mouse_click(float(one_k["x"]), float(one_k["y"]), button="left")
        time.sleep(0.2)
        return before

    def _allow_multi_download_if_needed(self) -> bool:
        """Handle Chrome's one-time flow.google.com multiple-download prompt."""
        if sys.platform != "darwin":
            return False
        script = (
            "(() => {\n"
            "const se = Application('System Events');\n"
            "const proc = se.processes.byName('Google Chrome');\n"
            "let win = null; try { win = proc.windows[0]; } catch (_) {}\n"
            "if (!win) return 'none';\n"
            "let all = []; try { all = win.entireContents(); } catch (_) { return 'none'; }\n"
            "let texts = []; let allow = null;\n"
            "for (const e of all) {\n"
            "  let role = '', d = '', n = '';\n"
            "  try { role = String(e.role()); } catch (_) { continue; }\n"
            "  try { d = String(e.description() || ''); } catch (_) {}\n"
            "  try { n = String(e.name() || ''); } catch (_) {}\n"
            "  if (role === 'AXStaticText') texts.push((d || n));\n"
            "  if (role === 'AXButton' && (d === '允许' || d === 'Allow' || n === '允许' || n === 'Allow')) allow = e;\n"
            "}\n"
            "const joined = texts.join(' ');\n"
            "if (!/(下载多个文件|multiple files)/i.test(joined) || !allow) return 'none';\n"
            "const press = allow.actions().find(a => String(a.name()) === 'AXPress');\n"
            "if (!press) return 'none'; press.perform(); return 'allowed';\n"
            "})();\n"
        )
        try:
            proc = subprocess.run(["osascript", "-l", "JavaScript", "-e", script],
                                  text=True, capture_output=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return proc.returncode == 0 and proc.stdout.strip() == "allowed"

    def download_original(self, media: FlowMedia, *, resolution: str,
                          staging_dir: Path, index: int, timeout_s: float,
                          poll_interval_s: float) -> FlowDownload:
        if resolution != RESOLUTION_NAME:
            raise DownloadError(f"只允许下载 1K 原始大小，拒绝：{resolution!r}")
        reusable = self._find_reusable_download(media.media_id)
        if reusable is not None:
            candidate, _info = reusable
            return self._stage_download(candidate, media, staging_dir, index)
        before = self._click_1k_download(media)
        deadline = time.monotonic() + timeout_s
        last_signature: tuple[str, int, int] | None = None
        prompt_checks = 0
        next_prompt_check = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            current = [p for p in self.downloads_dir.iterdir() if p.is_file()]
            crdownload = [p for p in current if p.name.endswith(".crdownload")]
            new_complete = [p for p in current
                            if p.name not in before and not p.name.endswith(".crdownload")
                            and not p.name.startswith(".")]
            if new_complete and not crdownload:
                candidate = max(new_complete, key=lambda p: p.stat().st_mtime_ns)
                stat = candidate.stat()
                sig = (str(candidate), stat.st_size, stat.st_mtime_ns)
                if sig == last_signature:
                    return self._stage_download(candidate, media, staging_dir, index)
                last_signature = sig
            if prompt_checks < 2 and time.monotonic() >= next_prompt_check:
                if prompt_checks == 0:
                    try:
                        self._activate_project_tab()
                    except FlowError:
                        pass
                self._allow_multi_download_if_needed()
                prompt_checks += 1
                next_prompt_check = time.monotonic() + 5.0
            time.sleep(max(0.2, poll_interval_s))
        raise DownloadError(
            f"等待 Chrome 下载 1K 输出超时（{timeout_s:.0f}s），下载目录：{self.downloads_dir}",
            hint=("确认 Chrome 默认下载目录与 FLOW_DOWNLOADS_DIR 一致，并且没有下载确认弹窗。"
                  "工具只查看新增文件，不依赖旧文件。"),
        )

    def capture_screenshot(self, path: Path) -> Path | None:
        if sys.platform != "darwin":
            return None
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            proc = subprocess.run(["/usr/sbin/screencapture", "-x", "-t", "jpg", str(path)],
                                  capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return path if proc.returncode == 0 and path.is_file() else None


def _path_from_url(url: str) -> str:
    from urllib.parse import urlparse
    return urlparse(url).path.rstrip("/")


def _applescript_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _macos_mouse_click(screen_x: float, screen_y: float, *, button: str = "left") -> None:
    """Post a real mouse move + click via CoreGraphics (trusted user gesture)."""
    if sys.platform != "darwin":
        raise BrowserUnavailableError("原生可信鼠标点击仅支持 macOS。")
    import ctypes

    class CGPoint(ctypes.Structure):
        _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cg.CGEventCreateMouseEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32,
                                               CGPoint, ctypes.c_uint32]
        cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
        cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        cg.CGEventPost.restype = None
    except (OSError, AttributeError) as exc:
        raise BrowserUnavailableError(f"无法加载 macOS CoreGraphics 鼠标事件：{exc}") from exc

    point = CGPoint(float(screen_x), float(screen_y))
    right = button == "right"
    button_code = 1 if right else 0
    move = cg.CGEventCreateMouseEvent(None, 5, point, 0)       # mouseMoved
    if move:
        cg.CGEventPost(0, move)
    time.sleep(0.16)
    down_type, up_type = (3, 4) if right else (1, 2)
    down = cg.CGEventCreateMouseEvent(None, down_type, point, button_code)
    up = cg.CGEventCreateMouseEvent(None, up_type, point, button_code)
    if down:
        cg.CGEventPost(0, down)
    time.sleep(0.06)
    if up:
        cg.CGEventPost(0, up)


def _move_download_to_part(downloaded: Path, part: Path) -> None:
    """Move Chrome's completed download into our staging .part path."""
    part.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(downloaded, part)
        return
    except OSError:
        pass
    # Cross-filesystem fallback: copy to .part, fsync, verify size, then remove
    # only the new Chrome download file (never a pre-existing user file).
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            with downloaded.open("rb") as source:
                shutil.copyfileobj(source, handle)
            handle.flush()
            os.fsync(handle.fileno())
        if part.stat().st_size != downloaded.stat().st_size:
            raise OSError("cross-filesystem copy size mismatch")
        downloaded.unlink()
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise


__all__ = [
    "FLOW_PROJECT_URL", "FIXED_PROMPT", "PROMPT_SHA256", "SUPPORTED_ASPECTS",
    "DEFAULT_SOURCE_DATASET", "DEFAULT_FLOW_DATASET", "MODEL_NAME",
    "MAX_CONCURRENCY", "FlowError", "UnsupportedAspectError", "BrowserUnavailableError",
    "AssetNotFoundError", "FlowVerificationError", "FlowGenerationTimeout",
    "FlowGenerationError", "DownloadError", "OutputConflictError", "OutputValidationError",
    "FlowConverter", "ChromeAppleScriptDriver", "FlowDriver", "FlowSelection",
    "FlowSettings", "FlowMedia", "FlowDownload", "normalize_aspect", "aspect_ratio",
    "validate_dataset_name", "validate_source_filename",
]
