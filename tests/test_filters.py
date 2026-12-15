"""Unit tests for dedupe / validation primitives."""

import io

import pytest
from PIL import Image

from ldp.filters import Deduper, load_image


def make_png(size=(640, 600), color=(120, 30, 200)) -> bytes:
    """Noise image: large enough for the >10KB guard and with a unique dhash."""
    img = Image.effect_noise(size, 64).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def spaced_hash(i: int) -> str:
    """64-bit hashes pairwise >4 hamming apart (5 bits, each spread over 12)."""
    h = 0
    for k in range(5):
        if (i >> k) & 1:
            h |= 0xFFF << (k * 12)
    return f"{h:016x}"


def make_image_file(tmp_path, name, size=(640, 600)) -> object:
    p = tmp_path / name
    p.write_bytes(make_png(size))
    return p


class TestDeduper:
    def test_first_image_is_not_duplicate(self):
        d = Deduper()
        assert d.is_duplicate("abc123", "0f0f0f0f0f0f0f0f") is None

    def test_md5_duplicate_detected(self):
        d = Deduper()
        d.is_duplicate("abc", "0f" * 8)
        assert d.is_duplicate("abc", "1f" * 8) == "md5 duplicate"

    def test_md5_precheck(self):
        d = Deduper()
        assert d.md5_seen("abc") is False
        d.is_duplicate("abc", "0f" * 8)
        assert d.md5_seen("abc") is True
        assert d.md5_seen("") is False  # empty md5 never matches

    def test_perceptual_duplicate_detected(self):
        d = Deduper()
        h = "0f0f0f0f0f0f0f0f"
        d.is_duplicate("m1", h)
        near = "0e0f0f0f0f0f0f0f"  # 1 bit apart
        assert d.is_duplicate("m2", near) == "perceptual duplicate"

    def test_different_image_passes(self):
        d = Deduper()
        d.is_duplicate("m1", "0f0f0f0f0f0f0f0f")
        assert d.is_duplicate("m2", "f0f0f0f0f0f0f0f0") is None

    def test_thread_safety_under_parallel_registration(self):
        import threading

        d = Deduper()
        def worker(i):
            d.is_duplicate(f"md5-{i}", spaced_hash(i))
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(32)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(d.md5s) == 32
        assert len(d.hashes) == 32


class TestLoadImage:
    def test_valid_image_passes(self, tmp_path):
        p = make_image_file(tmp_path, "a.png")
        img = load_image(str(p))
        assert img is not None and img.size == (640, 600)

    def test_rejects_too_small(self, tmp_path):
        p = make_image_file(tmp_path, "small.png", size=(200, 200))
        assert load_image(str(p), min_size=512) is None

    def test_rejects_non_image(self, tmp_path):
        p = tmp_path / "fake.jpg"
        p.write_bytes(b"<html>not an image</html>")
        assert load_image(str(p)) is None

    def test_rejects_corrupt_and_unsupported_format(self, tmp_path):
        truncated = tmp_path / "truncated.png"
        truncated.write_bytes(make_png()[:200])
        assert load_image(str(truncated)) is None

        gif_bytes = io.BytesIO()
        Image.new("RGB", (640, 600), (20, 40, 60)).save(gif_bytes, format="GIF")
        disguised = tmp_path / "animated.png"
        disguised.write_bytes(gif_bytes.getvalue())
        assert load_image(str(disguised)) is None

        as_gif = tmp_path / "animated.gif"
        as_gif.write_bytes(gif_bytes.getvalue())
        assert load_image(str(as_gif)) is None

    @pytest.mark.parametrize(("fmt", "ext"), [("JPEG", ".jpg"), ("PNG", ".png"),
                                                ("WEBP", ".webp")])
    def test_accepts_shared_supported_formats(self, tmp_path, fmt, ext):
        p = tmp_path / f"valid{ext}"
        Image.effect_noise((640, 600), 64).convert("RGB").save(p, format=fmt)
        image = load_image(str(p))
        assert image is not None and image.size == (640, 600)
        image.close()

    def test_rejects_missing(self, tmp_path):
        assert load_image(str(tmp_path / "nope.png")) is None


def test_pillow_available_version():
    import PIL
    assert PIL.__version__
