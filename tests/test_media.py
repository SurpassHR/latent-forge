"""Shared backend image constants and probe validation."""

from __future__ import annotations

import hashlib
import io

import pytest
from PIL import Image

from ldp import media, sample_refs
from ldp.filters import dhash as filter_dhash
from ldp.media import (FORMAT_EXTENSIONS, IMAGE_EXTS, IMAGE_FORMATS,
                       IMAGE_SUFFIXES, ImageValidationError,
                       has_image_extension, image_extension, probe_image)


def encode(fmt: str = "PNG", size=(320, 240)) -> bytes:
    img = Image.effect_noise(size, 64).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def test_shared_constants_and_compatibility_alias():
    assert IMAGE_EXTS == {".jpg", ".jpeg", ".png", ".webp"}
    assert IMAGE_SUFFIXES is IMAGE_EXTS
    assert media.IMAGE_SUFFIXES is media.IMAGE_EXTS
    assert IMAGE_FORMATS == {"JPEG", "PNG", "WEBP"}
    assert FORMAT_EXTENSIONS == {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


def test_extension_helpers_are_case_insensitive_and_never_invent():
    assert image_extension("photo.PNG") == ".png"
    assert image_extension("/tmp/photo.JPEG") == ".jpeg"
    assert image_extension(r"C:\tmp\clip.GIF") == ".gif"
    assert image_extension("no-extension") == ""
    assert has_image_extension("photo.webp")
    assert has_image_extension("photo.JPG")
    assert not has_image_extension("anim.gif")
    assert not has_image_extension("no-extension")


@pytest.mark.parametrize(
    ("fmt", "ext"),
    [("PNG", ".png"), ("JPEG", ".jpg"), ("JPEG", ".jpeg"), ("WEBP", ".webp")],
)
def test_probe_recognizes_real_formats_and_optional_hashes(fmt, ext):
    payload = encode(fmt)
    info = probe_image(
        payload,
        name=f"sample{ext}",
        with_md5=True,
        with_dhash=True,
    )

    assert info.format == fmt
    assert info.canonical_extension == FORMAT_EXTENSIONS[fmt]
    assert info.extension == ext
    assert (info.width, info.height, info.short_side) == (320, 240, 240)
    assert info.size == len(payload)
    assert info.md5 == hashlib.md5(payload).hexdigest()
    with Image.open(io.BytesIO(payload)) as image:
        assert info.dhash == filter_dhash(image)


def test_probe_hashes_are_opt_in():
    info = probe_image(encode("PNG"), name="sample.png")
    assert info.md5 == ""
    assert info.dhash == ""


def test_probe_uses_real_format_even_when_allowed_suffix_differs():
    info = probe_image(encode("PNG"), name="mislabelled.jpg")
    assert info.format == "PNG"


def test_probe_rejects_unknown_extension_without_renaming():
    with pytest.raises(ImageValidationError) as caught:
        probe_image(encode("PNG"), name="clip.gif")
    assert caught.value.code == "unsupported_extension"
    assert ".gif" in str(caught.value)
    assert "不支持" in str(caught.value)


def test_probe_rejects_unsupported_real_format_even_with_allowed_suffix():
    with pytest.raises(ImageValidationError) as caught:
        probe_image(encode("GIF"), name="clip.jpg")
    assert caught.value.code == "unsupported_format"
    assert "GIF" in str(caught.value)


def test_probe_rejects_corrupt_and_truncated_payloads():
    with pytest.raises(ImageValidationError) as junk:
        probe_image(b"<html>not an image</html>", name="fake.png")
    assert junk.value.code == "invalid_image"

    png = encode("PNG")
    with pytest.raises(ImageValidationError) as truncated:
        probe_image(png[: max(64, len(png) // 3)], name="truncated.png")
    assert truncated.value.code == "invalid_image"


def test_probe_enforces_min_bytes_and_min_short():
    payload = encode("PNG", size=(320, 240))
    with pytest.raises(ImageValidationError) as small_bytes:
        probe_image(payload, name="a.png", min_bytes=len(payload) + 1)
    assert small_bytes.value.code == "too_small_bytes"

    with pytest.raises(ImageValidationError) as small_px:
        probe_image(payload, name="a.png", min_short=241)
    assert small_px.value.code == "too_small_px"
    assert "241px" in str(small_px.value)

    info = probe_image(
        payload,
        name="a.png",
        min_bytes=len(payload),
        min_short=240,
    )
    assert (info.width, info.height) == (320, 240)


def test_probe_handles_empty_and_unreadable_files(tmp_path):
    with pytest.raises(ImageValidationError) as empty:
        probe_image(b"", name="empty.png")
    assert empty.value.code == "empty"

    with pytest.raises(ImageValidationError) as missing:
        probe_image(tmp_path / "missing.png")
    assert missing.value.code == "unreadable"

    path = tmp_path / "real.png"
    path.write_bytes(encode("PNG"))
    assert probe_image(path).width == 320


def test_sample_refs_keeps_its_explicit_bmp_avif_exception():
    assert sample_refs.SAMPLE_REFERENCE_EXTS == IMAGE_EXTS | {".bmp", ".avif"}
    assert sample_refs.IMAGE_EXTS is IMAGE_EXTS
    assert ".bmp" not in IMAGE_EXTS and ".avif" not in IMAGE_EXTS
