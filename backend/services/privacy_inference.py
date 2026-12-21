"""Ultralytics inference backend and per-image detection for privacy detection.

Extracted from ``privacy_detection_service.py`` without behavior changes.
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from ..config import privacy_device
from .privacy_common import (
    BBOX_REPO_ID,
    BBOX_REVISION,
    LoadedModel,
    PrivacyDetectionCanceled,
    PrivacyDetectionError,
    PrivacyModelUnavailableError,
    RawDetection,
    UnsupportedPrivacyModelError,
    sha256_file,
)
from .privacy_geometry import _extract_mask_polygons, _to_numpy


class UltralyticsBackend:
    """Lazy Ultralytics YOLO loader/inferencer (optional dependency)."""

    def __init__(self) -> None:
        self._yolo_cls: Any = None

    def _yolo(self) -> Any:
        if self._yolo_cls is None:
            try:
                from ultralytics import YOLO
            except ImportError as exc:
                raise PrivacyModelUnavailableError(
                    '隐私检测推理依赖未安装：请执行 `pip install "ultralytics>=8.3"`'
                    "（会自动安装 torch）。"
                ) from exc
            self._yolo_cls = YOLO
        return self._yolo_cls

    def resolve_device(self, requested: str | None) -> str:
        wanted = (requested or privacy_device() or "auto").strip().lower()
        if not wanted:
            wanted = "auto"
        if wanted != "auto":
            if not re.fullmatch(r"(cpu|mps|cuda(:\d+)?)", wanted):
                raise ValueError(
                    f"不支持的设备：{requested}（可选 auto / cpu / mps / cuda:0）"
                )
            return wanted
        try:
            import torch
        except ImportError:
            return "cpu"
        if torch.cuda.is_available():
            return "cuda:0"
        mps = getattr(torch.backends, "mps", None)
        if mps is not None and mps.is_available():
            return "mps"
        return "cpu"

    def load(
        self,
        path: Path,
        *,
        kind: str,
        device: str,
        label: str = "",
    ) -> LoadedModel:
        yolo_cls = self._yolo()
        try:
            model = yolo_cls(str(path))
        except Exception as exc:
            raise PrivacyModelUnavailableError(
                f"模型加载失败（{path.name}）：{exc}"
            ) from exc
        task = str(getattr(model, "task", "") or "").lower()
        if kind == "seg" and task != "segment":
            raise UnsupportedPrivacyModelError(
                f"模型 {path.name} 不支持实例分割（task={task or 'unknown'}）"
            )
        raw_names = getattr(model, "names", None)
        names: dict[int, str] = {}
        if isinstance(raw_names, dict):
            names = {int(key): str(value) for key, value in raw_names.items()}
        elif isinstance(raw_names, (list, tuple)):
            names = {index: str(value) for index, value in enumerate(raw_names)}
        digest = sha256_file(path)[:12]
        if kind == "seg":
            version = f"local:{path.name}@{digest}"
        else:
            version = f"{BBOX_REPO_ID}@{BBOX_REVISION}#{path.name}@{digest}"
        return LoadedModel(
            kind=kind,
            path=path,
            version=version,
            device=device,
            label=label,
            raw=model,
            names=names,
        )

    def predict(
        self,
        loaded: LoadedModel,
        image: Image.Image,
        *,
        confidence: float,
    ) -> list[RawDetection]:
        model = loaded.raw
        try:
            results = model.predict(
                source=image,
                conf=float(confidence),
                device=loaded.device,
                verbose=False,
            )
        except Exception as exc:
            raise PrivacyDetectionError(
                f"推理失败（{loaded.path.name}）：{exc}"
            ) from exc
        detections: list[RawDetection] = []
        for result in results or []:
            boxes = getattr(result, "boxes", None)
            if boxes is None or len(boxes) == 0:
                continue
            xyxy = _to_numpy(getattr(boxes, "xyxy", None))
            confs = _to_numpy(getattr(boxes, "conf", None))
            clss = _to_numpy(getattr(boxes, "cls", None))
            if xyxy is None or confs is None:
                continue
            polygons = _extract_mask_polygons(
                getattr(result, "masks", None), image.size
            )
            result_names = getattr(result, "names", None) or loaded.names
            for index in range(len(xyxy)):
                cls_index = (
                    int(clss[index])
                    if clss is not None and index < len(clss)
                    else 0
                )
                if isinstance(result_names, dict):
                    label_value = result_names.get(
                        cls_index, result_names.get(str(cls_index))
                    )
                    label = str(
                        label_value
                        if label_value is not None
                        else (loaded.label or cls_index)
                    )
                elif isinstance(result_names, (list, tuple)) and cls_index < len(
                    result_names
                ):
                    label = str(result_names[cls_index])
                else:
                    label = str(loaded.label or cls_index)
                box = xyxy[index]
                polygon = (
                    polygons[index]
                    if polygons is not None and index < len(polygons)
                    else None
                )
                detections.append(
                    RawDetection(
                        label=label,
                        confidence=float(confs[index]),
                        bbox=(
                            float(box[0]),
                            float(box[1]),
                            float(box[2]),
                            float(box[3]),
                        ),
                        mask=polygon,
                    )
                )
        return detections


def create_backend() -> UltralyticsBackend:
    """Patchable factory for the inference backend."""
    return UltralyticsBackend()


def _clamp01(value: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if number != number:
        return 0.0
    return max(0.0, min(1.0, number))


def _round6(value: float) -> float:
    return round(_clamp01(value), 6)


def _normalize_raw_detection(
    raw: RawDetection,
    width: int,
    height: int,
    *,
    model_version: str,
    allow_mask: bool = True,
) -> dict[str, Any] | None:
    if width <= 0 or height <= 0:
        return None
    mask = raw.mask if allow_mask else None
    if mask and len(mask) >= 3:
        points = [
            [_round6(x / width), _round6(y / height)] for x, y in mask
        ]
        if len(points) >= 3:
            xs = [point[0] for point in points]
            ys = [point[1] for point in points]
            bbox = {
                "x": round(min(xs), 6),
                "y": round(min(ys), 6),
                "width": round(max(0.0, max(xs) - min(xs)), 6),
                "height": round(max(0.0, max(ys) - min(ys)), 6),
            }
            return {
                "label": str(raw.label),
                "confidence": round(_clamp01(raw.confidence), 4),
                "kind": "seg",
                "geometry": {"kind": "seg", "points": points},
                "bbox": bbox,
                "model": model_version,
            }
    x1, y1, x2, y2 = raw.bbox
    x1n, x2n = sorted((_round6(x1 / width), _round6(x2 / width)))
    y1n, y2n = sorted((_round6(y1 / height), _round6(y2 / height)))
    bbox = {
        "x": x1n,
        "y": y1n,
        "width": round(max(0.0, x2n - x1n), 6),
        "height": round(max(0.0, y2n - y1n), 6),
    }
    return {
        "label": str(raw.label),
        "confidence": round(_clamp01(raw.confidence), 4),
        "kind": "bbox",
        "geometry": {"kind": "bbox", **bbox},
        "bbox": bbox,
        "model": model_version,
    }


def _detect_image(
    backend: Any,
    *,
    seg_model: LoadedModel | None,
    bbox_models: list[tuple[dict[str, Any], LoadedModel]],
    image_path: Path,
    confidence: float,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    result: dict[str, Any] = {
        "status": "error",
        "detections": [],
        "error": None,
        "width": None,
        "height": None,
        "durationMs": 0,
        "engine": None,
        "fallbackReason": "",
    }
    if cancel_event is not None and cancel_event.is_set():
        raise PrivacyDetectionCanceled("任务已取消")
    try:
        with Image.open(image_path) as image:
            image.load()
            width, height = image.size
            rgb = image.convert("RGB")
    except FileNotFoundError:
        result["error"] = f"图片不存在：{image_path}"
        result["durationMs"] = int((time.monotonic() - started) * 1000)
        return result
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        result["error"] = f"图片无法解码：{exc}"
        result["durationMs"] = int((time.monotonic() - started) * 1000)
        return result
    result["width"] = width
    result["height"] = height

    detections: list[dict[str, Any]] = []
    engine_used: str | None = None
    fallback_reason = ""
    any_model_ok = False
    model_errors: list[str] = []

    seg_box_candidates: list[dict[str, Any]] = []
    if seg_model is not None:
        try:
            raws = backend.predict(seg_model, rgb, confidence=confidence)
            any_model_ok = True
        except PrivacyDetectionCanceled:
            raise
        except Exception as exc:
            fallback_reason = f"分割模型推理失败：{exc}"
            model_errors.append(f"分割模型：{exc}")
            raws = []
        for raw in raws:
            if raw.mask and len(raw.mask) >= 3:
                detection = _normalize_raw_detection(
                    raw,
                    width,
                    height,
                    model_version=seg_model.version,
                    allow_mask=True,
                )
                if detection and detection["kind"] == "seg":
                    detections.append(detection)
            else:
                detection = _normalize_raw_detection(
                    raw,
                    width,
                    height,
                    model_version=seg_model.version,
                    allow_mask=False,
                )
                if detection:
                    seg_box_candidates.append(detection)
        if detections:
            engine_used = "seg"
        elif not fallback_reason:
            fallback_reason = "分割模型未返回 polygon"

    if not detections:
        bbox_detections: list[dict[str, Any]] = []
        for entry, model in bbox_models:
            if cancel_event is not None and cancel_event.is_set():
                raise PrivacyDetectionCanceled("任务已取消")
            try:
                raws = backend.predict(model, rgb, confidence=confidence)
                any_model_ok = True
            except PrivacyDetectionCanceled:
                raise
            except Exception as exc:
                model_errors.append(f"{entry.get('name', 'bbox')}：{exc}")
                continue
            for raw in raws:
                detection = _normalize_raw_detection(
                    raw,
                    width,
                    height,
                    model_version=model.version,
                    allow_mask=False,
                )
                if detection:
                    bbox_detections.append(detection)
        if bbox_detections:
            detections.extend(bbox_detections)
            engine_used = "bbox"
        elif seg_box_candidates:
            detections.extend(seg_box_candidates)
            engine_used = "seg"
        elif model_errors and not any_model_ok:
            result["error"] = "；".join(model_errors)

    result["detections"] = detections
    result["engine"] = engine_used
    result["fallbackReason"] = fallback_reason if engine_used == "bbox" else ""
    if result["error"] is None:
        result["status"] = "ok" if detections else "empty"
    result["durationMs"] = int((time.monotonic() - started) * 1000)
    return result
