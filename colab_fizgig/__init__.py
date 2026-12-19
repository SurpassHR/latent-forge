"""Bundled Google Colab runtime bootstrap and patches for Fizgig."""

from __future__ import annotations

from pathlib import Path


def package_dir() -> Path:
    return Path(__file__).resolve().parent


def bootstrap_file() -> Path:
    return package_dir() / "bootstrap.py"


def patch_files(*, modal_project_dir: str = "") -> tuple[Path, Path]:
    """Return (sample_refs_patch, hf_upload_patch), preferring modal_project_dir if valid."""
    names = ("fizgig-sample-refs.patch", "fizgig-hf-upload.patch")
    raw = str(modal_project_dir or "").strip()
    if raw:
        ext_dir = Path(raw).expanduser() / "patches"
        ext_paths = tuple(ext_dir / name for name in names)
        if all(p.is_file() for p in ext_paths):
            return ext_paths  # type: ignore[return-value]
    local_dir = package_dir() / "patches"
    return (local_dir / names[0], local_dir / names[1])
