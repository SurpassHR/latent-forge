"""Image validation and duplicate detection (md5 + dhash, no heavy deps)."""

from __future__ import annotations

import threading

from PIL import Image, ImageFile

ImageFile.LOAD_TRUNCATED_IMAGES = False

MIN_SIZE_DEFAULT = 512
DHASH_THRESHOLD = 4  # hamming distance under which two images count as near-duplicates


def load_image(path: str, min_size: int = MIN_SIZE_DEFAULT) -> Image.Image | None:
    """Open and fully validate an image file; returns None if unusable/too small."""
    try:
        with Image.open(path) as probe:
            probe.verify()  # catches truncated/HTML-error-page files
        img = Image.open(path)
        img.load()
    except Exception:
        return None
    if img.width < min_size or img.height < min_size:
        return None
    if img.format not in ("JPEG", "PNG", "WEBP"):
        return None
    return img


def dhash(img: Image.Image, size: int = 8) -> str:
    """64-bit difference hash as 16-hex-char string."""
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


def hamming(h1: str, h2: str) -> int:
    return bin(int(h1, 16) ^ int(h2, 16)).count("1")


class Deduper:
    """Tracks md5s and dhashes seen so far. Thread-safe for parallel sources."""

    def __init__(self, threshold: int = DHASH_THRESHOLD):
        self.threshold = threshold
        self.md5s: set[str] = set()
        self.hashes: list[str] = []
        self._lock = threading.Lock()

    def md5_seen(self, md5: str) -> bool:
        """Pre-download check: has this exact md5 been saved already?"""
        with self._lock:
            return bool(md5) and md5 in self.md5s

    def is_duplicate(self, md5: str, dhash_hex: str) -> str | None:
        """Return a reason string if duplicate, else None. Registers the image.

        `dhash_hex` may be empty (videos / extracted frames): only the md5
        check applies then."""
        with self._lock:
            if md5 and md5 in self.md5s:
                return "md5 duplicate"
            if dhash_hex:
                for seen in self.hashes:
                    if hamming(seen, dhash_hex) <= self.threshold:
                        return "perceptual duplicate"
            if md5:
                self.md5s.add(md5)
            if dhash_hex:
                self.hashes.append(dhash_hex)
            return None

    def register(self, md5: str, dhash_hex: str) -> None:
        """Seed from already-kept images so a later fetch round on the same
        directory still dedupes against them (meta.jsonl has md5 + dhash)."""
        with self._lock:
            if md5:
                self.md5s.add(md5)
            if dhash_hex and dhash_hex not in self.hashes:
                self.hashes.append(dhash_hex)
