"""Path configuration for Latent Forge runtime storage (data/workspace)."""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    override = os.environ.get("LATENT_FORGE_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return REPO_ROOT / "data" / "workspace"


def db_path() -> Path:
    return get_data_dir() / "workspace.sqlite3"


def blobs_dir() -> Path:
    return get_data_dir() / "blobs"


def thumbs_dir() -> Path:
    return get_data_dir() / ".thumbs"


def exports_dir() -> Path:
    return get_data_dir() / "exports"


def train_outputs_dir() -> Path:
    return get_data_dir() / "train_outputs"


def train_samples_dir() -> Path:
    return get_data_dir() / "train_samples"


def ensure_dirs() -> Path:
    root = get_data_dir()
    for d in (
        root,
        blobs_dir(),
        thumbs_dir(),
        exports_dir(),
        train_outputs_dir(),
        train_samples_dir(),
    ):
        d.mkdir(parents=True, exist_ok=True)
    return root
