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


def privacy_models_dir() -> Path:
    """Local cache for privacy-detection model weights (never inside data/ archives)."""
    override = os.environ.get("LATENT_FORGE_PRIVACY_MODEL_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return REPO_ROOT / "models" / "privacy_detection"


def privacy_jobs_dir() -> Path:
    """Runtime job snapshots for privacy detection (not an archive)."""
    return get_data_dir() / "privacy_detection" / "jobs"


def privacy_device() -> str:
    return os.environ.get("LATENT_FORGE_PRIVACY_DEVICE", "").strip() or "auto"


def privacy_auto_download() -> bool:
    raw = os.environ.get("LATENT_FORGE_PRIVACY_AUTO_DOWNLOAD", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def ensure_dirs() -> Path:
    root = get_data_dir()
    for d in (
        root,
        blobs_dir(),
        thumbs_dir(),
        exports_dir(),
        train_outputs_dir(),
        train_samples_dir(),
        privacy_jobs_dir(),
    ):
        d.mkdir(parents=True, exist_ok=True)
    return root
