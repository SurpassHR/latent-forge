"""Shared still-image format constants and validation/probing helpers.

This module is the single source of truth for the image formats accepted by
backend pipelines: JPEG (``.jpg`` / ``.jpeg``), PNG and WEBP.  Callers keep
their own thresholds, dedupe rules, filenames and response shapes; the helpers
here only perform the common suffix/format checks and optional hashing.

``ldp.sample_refs`` intentionally accepts BMP and AVIF in addition to this set
and documents that exception locally instead of widening the pipeline set.
"""

from __future__ import annotations

import hashlib
import io

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageFile

ImageFile.LOAD_TRUNCATED_IMAGES = False

#: Canonical suffix whitelist for still images in all ingest/pipeline paths.
IMAGE_EXTS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp"})
#: Compatibility alias used by the geometry/upscale/normalize stages.
IMAGE_SUFFIXES = IMAGE_EXTS
#: Pillow format names accepted alongside the suffix whitelist.
IMAGE_FORMATS: frozenset[str] = frozenset({"JPEG", "PNG", "WEBP"})
#: Extension used when a caller names a newly written copy from decoded format.
FORMAT_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
IMAGE_FORMAT_LABEL = "jpg / jpeg / png / webp"


@dataclass(frozen=True)
class ImageInfo:
    """Metadata discovered while validating one image payload."""

    width: int
    height: int
    format: str
    extension: str
    size: int
    md5: str = ""
    dhash: str = ""

    @property
    def short_side(self) -> int:
        return min(self.width, self.height)

    @property
    def canonical_extension(self) -> str:
        return FORMAT_EXTENSIONS[self.format]


class ImageValidationError(ValueError):
    """A rejected image/filename with a stable ``code`` for caller mapping."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def image_extension(name: str | Path) -> str:
    """Return a lower-case basename suffix without inventing one."""
    base = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    return Path(base).suffix.lower()


def has_image_extension(name: str | Path) -> bool:
    return image_extension(name) in IMAGE_EXTS


def dhash(img: Image.Image, size: int = 8) -> str:
    """64-bit difference hash as a 16-hex-char string."""
    gray = img.convert("L").resize((size + 1, size), Image.LANCZOS)
    px = list(gray.getdata())
    bits = 0
    idx = 0
    for row in range(size):
        for col in range(size):
            left = px[row * (size + 1) + col]
            right = px[row * (size + 1) + col + 1]
            if left > right:
                bits |= 1 << idx
            idx += 1
    return f"{bits:016x}"


def _payload_and_name(
    source: bytes | bytearray | memoryview | str | Path,
    name: str | None,
) -> tuple[bytes, str]:
    if isinstance(source, (bytes, bytearray, memoryview)):
        return bytes(source), str(name or "")
    path = Path(source)
    filename = str(name) if name is not None else path.name
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise ImageValidationError("unreadable", f"无法读取图片：{exc}") from exc
    return payload, filename


def probe_image(
    source: bytes | bytearray | memoryview | str | Path,
    *,
    name: str | None = None,
    min_bytes: int = 0,
    min_short: int = 0,
    with_md5: bool = False,
    with_dhash: bool = False,
    require_extension: bool = True,
) -> ImageInfo:
    """Validate an image payload or path and return its dimensions/format/hashes.

    ``name`` overrides the filename used for the suffix check when ``source``
    is bytes.  Unknown suffixes are rejected (never rewritten).  The actual
    Pillow format must also be JPEG, PNG or WEBP.  Corrupt/truncated payloads
    are rejected.  ``md5`` and ``dhash`` are computed only when requested.
    """
    payload, filename = _payload_and_name(source, name)
    extension = image_extension(filename) if filename else ""
    if not payload:
        raise ImageValidationError("empty", "图片为空")
    if require_extension and filename and extension not in IMAGE_EXTS:
        raise ImageValidationError(
            "unsupported_extension",
            f"不支持的文件格式：{extension or '无扩展名'}"
            f"（支持 {IMAGE_FORMAT_LABEL}）",
        )
    if min_bytes and len(payload) < min_bytes:
        raise ImageValidationError(
            "too_small_bytes",
            f"图片文件过小（{len(payload)} < {min_bytes} 字节）",
        )

    try:
        with Image.open(io.BytesIO(payload)) as probe:
            detected_format = str(probe.format or "").upper()
            if detected_format not in IMAGE_FORMATS:
                raise ImageValidationError(
                    "unsupported_format",
                    f"不支持的图片格式：{detected_format or '未知'}"
                    f"（支持 {IMAGE_FORMAT_LABEL}）",
                )
            probe.verify()
        with Image.open(io.BytesIO(payload)) as image:
            image.load()
            width, height = image.size
            hash_hex = dhash(image) if with_dhash else ""
    except ImageValidationError:
        raise
    except Exception as exc:  # noqa: BLE001 - malformed input must stay a validation error
        raise ImageValidationError(
            "invalid_image", "不是有效图片（文件损坏或内容无法识别）"
        ) from exc

    if min_short and min(width, height) < min_short:
        raise ImageValidationError(
            "too_small_px",
            f"分辨率低于 {min_short}px（{width}×{height}）",
        )
    digest = hashlib.md5(payload).hexdigest() if with_md5 else ""
    return ImageInfo(
        width=width,
        height=height,
        format=detected_format,
        extension=extension,
        size=len(payload),
        md5=digest,
        dhash=hash_hex,
    )
