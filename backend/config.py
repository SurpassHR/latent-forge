"""Path configuration for Latent Forge runtime storage (data/workspace).

Storage is organised as a multi-workspace layout:

    data/workspace/
      registry.json          <- list of workspaces (see backend/workspaces.py)
      <workspace_id>/
        workspace.sqlite3
        blobs/  .thumbs/  annotations/  exports/
        train_outputs/  train_samples/  privacy_detection/
        colab_runtime/  modal_runtime/
      backups/  migrations/  agent/   <- global, shared across workspaces

The active workspace is tracked in a context variable (set by the FastAPI
middleware from the ``X-Workspace-Id`` header). Every path helper below resolves
inside the active workspace, so routers and services keep calling ``db_path()``,
``blobs_dir()`` etc. unchanged and automatically become workspace-scoped. When
no workspace is active (e.g. early startup or unit tests) the helpers fall back
to the primary workspace, preserving the previous single-workspace behaviour.
"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def get_data_dir() -> Path:
    """Root data directory shared by all workspaces (plus global folders)."""
    override = os.environ.get("LATENT_FORGE_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return REPO_ROOT / "data" / "workspace"


def _active_workspace_root() -> Path | None:
    """Return the active workspace folder, or None when no workspace is active.

    Imported lazily to avoid a circular import (workspaces.py imports config).
    """
    try:
        from .workspaces import get_active_workspace_id, workspace_dir
    except Exception:
        return None
    ws_id = get_active_workspace_id()
    if not ws_id:
        return None
    return workspace_dir(ws_id)


def _default_workspace_root() -> Path:
    """Storage fallback only: the first registered workspace's folder.

    Workspaces are peers, so this is not a "primary" — it just gives path helpers
    a folder to resolve when no workspace is active (early startup, unit tests).
    """
    try:
        from .workspaces import get_default_workspace, workspace_dir

        default = get_default_workspace()
        if default:
            return workspace_dir(default["id"])
    except Exception:
        pass
    return get_data_dir() / "ws-default"


def _workspace_root() -> Path:
    """Active workspace folder, falling back to the first registered one."""
    return _active_workspace_root() or _default_workspace_root()


def db_path() -> Path:
    return _workspace_root() / "workspace.sqlite3"


def servers_db_path() -> Path:
    """Global server registry shared by every workspace.

    Service nodes (Fizgig/Modal/ComfyUI/Caption/Colab) are machine/account-level
    config, not per-workspace data, so they live in one SQLite file at the data
    root instead of being duplicated into each workspace's ``workspace.sqlite3``.
    """
    return get_data_dir() / "servers.sqlite3"


def blobs_dir() -> Path:
    return _workspace_root() / "blobs"


def thumbs_dir() -> Path:
    return _workspace_root() / ".thumbs"


def exports_dir() -> Path:
    return _workspace_root() / "exports"


def train_outputs_dir() -> Path:
    return _workspace_root() / "train_outputs"


def train_samples_dir() -> Path:
    return _workspace_root() / "train_samples"


def privacy_models_dir() -> Path:
    """Local cache for privacy-detection model weights (never inside data/ archives)."""
    override = os.environ.get("LATENT_FORGE_PRIVACY_MODEL_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return REPO_ROOT / "models" / "privacy_detection"


def privacy_jobs_dir() -> Path:
    """Runtime job snapshots for privacy detection (per workspace, not an archive)."""
    return _workspace_root() / "privacy_detection" / "jobs"


def privacy_device() -> str:
    return os.environ.get("LATENT_FORGE_PRIVACY_DEVICE", "").strip() or "auto"


def privacy_auto_download() -> bool:
    raw = os.environ.get("LATENT_FORGE_PRIVACY_AUTO_DOWNLOAD", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def ensure_dirs() -> Path:
    """Create the data root, global folders, and the active workspace folders."""
    root = get_data_dir()
    root.mkdir(parents=True, exist_ok=True)
    # Global (shared) folders live at the data root.
    for name in ("backups", "migrations", "agent"):
        (root / name).mkdir(parents=True, exist_ok=True)
    # Active/primary workspace folders.
    ws_root = _workspace_root()
    for d in (
        ws_root,
        blobs_dir(),
        thumbs_dir(),
        exports_dir(),
        train_outputs_dir(),
        train_samples_dir(),
        privacy_jobs_dir(),
    ):
        d.mkdir(parents=True, exist_ok=True)
    return root