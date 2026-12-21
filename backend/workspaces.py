"""Multi-workspace registry and active-workspace context.

A *workspace* is the top-level data domain: it owns its own SQLite database and
blob/thumb/export storage. This module provides:

- a JSON registry (``data/workspace/registry.json``) that lists every workspace
  so the app can enumerate them even if one workspace DB is corrupted;
- a :class:`contextvars`-based "active workspace" pointer that the FastAPI
  middleware sets from the ``X-Workspace-Id`` request header, so every path
  helper in :mod:`backend.config` resolves inside the active workspace without
  each router/service having to thread a workspace id through by hand;
- a one-time migration that moves a legacy flat ``data/workspace/`` layout
  (``workspace.sqlite3`` + ``blobs/`` + ...) into the primary workspace folder.
"""

from __future__ import annotations

import contextvars
import json
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from .config import REPO_ROOT, get_data_dir

REGISTRY_FILENAME = "registry.json"
PRIMARY_WORKSPACE_ID = "ws-default"

# Directories that belong to a single workspace and therefore live inside it.
WORKSPACE_SUBDIRS = (
    "blobs",
    ".thumbs",
    "annotations",
    "exports",
    "train_outputs",
    "train_samples",
    "privacy_detection",
    "colab_runtime",
    "modal_runtime",
)

# Directories that are global to the whole installation (shared across
# workspaces) and therefore stay at the data root.
GLOBAL_SUBDIRS = ("backups", "migrations", "agent")

_REGISTRY_LOCK = threading.RLock()

_active_workspace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "latent_forge_active_workspace", default=None
)


def set_active_workspace(workspace_id: str | None):
    return _active_workspace_id.set(workspace_id)


def get_active_workspace_id() -> str | None:
    return _active_workspace_id.get()


def _registry_path() -> Path:
    return get_data_dir() / REGISTRY_FILENAME


def _read_registry_raw() -> dict[str, Any]:
    path = _registry_path()
    if not path.exists():
        return {"workspaces": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"workspaces": []}
    if not isinstance(data, dict):
        return {"workspaces": []}
    if not isinstance(data.get("workspaces"), list):
        data["workspaces"] = []
    return data


def _write_registry_raw(data: dict[str, Any]) -> None:
    path = _registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.part")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def workspace_dir(workspace_id: str) -> Path:
    """Absolute path of a workspace's data folder (created on demand)."""
    return get_data_dir() / workspace_id


def _normalize_entry(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    ws_id = entry.get("id")
    name = entry.get("name")
    if not isinstance(ws_id, str) or not ws_id.strip():
        return None
    if not isinstance(name, str) or not name.strip():
        return None
    return {
        "id": ws_id.strip(),
        "name": name.strip(),
        "pinned": bool(entry.get("pinned", False)),
        "createdAt": int(entry.get("createdAt") or time.time() * 1000),
    }


def list_workspaces() -> list[dict[str, Any]]:
    """Return all registered workspaces, oldest first.

    Workspaces are peers: there is no primary/secondary hierarchy, so ordering
    is purely by creation time.
    """
    with _REGISTRY_LOCK:
        data = _read_registry_raw()
    entries = [e for e in (_normalize_entry(x) for x in data["workspaces"]) if e]
    entries.sort(key=lambda e: e["createdAt"])
    return entries


def get_workspace(workspace_id: str) -> dict[str, Any] | None:
    for entry in list_workspaces():
        if entry["id"] == workspace_id:
            return entry
    return None


def get_default_workspace() -> dict[str, Any] | None:
    """Return the first registered workspace, used only as a storage fallback.

    This is NOT a hierarchy: it exists so path helpers can resolve a folder when
    no workspace is active (early startup, unit tests). Every workspace is an
    equal peer; none of them is "the" workspace.
    """
    entries = list_workspaces()
    return entries[0] if entries else None


def add_workspace(name: str, *, workspace_id: str | None = None) -> dict[str, Any]:
    """Register a new empty workspace and create its data folder."""
    clean_name = (name or "").strip() or "未命名工作区"
    ws_id = (workspace_id or "").strip() or _generate_workspace_id(clean_name)
    with _REGISTRY_LOCK:
        data = _read_registry_raw()
        if any(
            isinstance(x, dict) and str(x.get("id")) == ws_id for x in data["workspaces"]
        ):
            raise ValueError(f"工作区 id 已存在：{ws_id}")
        entry = {
            "id": ws_id,
            "name": clean_name,
            "pinned": False,
            "createdAt": int(time.time() * 1000),
        }
        data["workspaces"].append(entry)
        _write_registry_raw(data)
    ensure_workspace_dirs(ws_id)
    return entry


def rename_workspace(workspace_id: str, name: str) -> dict[str, Any] | None:
    clean_name = (name or "").strip()
    if not clean_name:
        return None
    with _REGISTRY_LOCK:
        data = _read_registry_raw()
        updated = None
        for entry in data["workspaces"]:
            if isinstance(entry, dict) and str(entry.get("id")) == workspace_id:
                entry["name"] = clean_name
                updated = _normalize_entry(entry)
        if updated is not None:
            _write_registry_raw(data)
        return updated


def remove_workspace(workspace_id: str, *, delete_files: bool = True) -> bool:
    """Remove a workspace from the registry (and optionally its files)."""
    with _REGISTRY_LOCK:
        data = _read_registry_raw()
        before = len(data["workspaces"])
        data["workspaces"] = [
            x
            for x in data["workspaces"]
            if not (isinstance(x, dict) and str(x.get("id")) == workspace_id)
        ]
        if len(data["workspaces"]) == before:
            return False
        _write_registry_raw(data)
    if delete_files:
        shutil.rmtree(workspace_dir(workspace_id), ignore_errors=True)
    return True


def _generate_workspace_id(name: str) -> str:
    import re
    import uuid

    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "workspace"
    return f"ws-{slug}-{uuid.uuid4().hex[:6]}"


def ensure_workspace_dirs(workspace_id: str) -> Path:
    """Create the per-workspace folder structure (idempotent)."""
    root = workspace_dir(workspace_id)
    for sub in WORKSPACE_SUBDIRS:
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


def ensure_registry_and_migration() -> None:
    """Ensure a registry exists and migrate a legacy flat layout once.

    Safe to call on every startup. If a legacy flat ``data/workspace/`` layout
    is detected (a root-level ``workspace.sqlite3`` or ``blobs/``) and no
    registry exists yet, the legacy data is moved into the primary workspace
    folder so existing installs keep working.
    """
    get_data_dir().mkdir(parents=True, exist_ok=True)
    registry_path = _registry_path()
    if registry_path.exists():
        # Registry present: make sure every registered workspace has its dirs.
        for entry in list_workspaces():
            ensure_workspace_dirs(entry["id"])
        return

    data_root = get_data_dir()
    legacy_db = data_root / "workspace.sqlite3"
    legacy_blobs = data_root / "blobs"
    has_legacy = legacy_db.exists() or legacy_blobs.exists()

    # The first workspace seeded on a fresh install. It is an ordinary peer like
    # any other — PRIMARY_WORKSPACE_ID only names its storage folder.
    seed = {
        "id": PRIMARY_WORKSPACE_ID,
        "name": "Latent Forge 工作区",
        "pinned": True,
        "createdAt": int(time.time() * 1000),
    }

    with _REGISTRY_LOCK:
        data = {"workspaces": [seed]}
        _write_registry_raw(data)

    seed_dir = workspace_dir(PRIMARY_WORKSPACE_ID)
    for sub in WORKSPACE_SUBDIRS:
        (seed_dir / sub).mkdir(parents=True, exist_ok=True)

    if not has_legacy:
        return

    # Move legacy workspace-owned files/folders into the seed workspace dir.
    # When the destination already exists (e.g. an empty DB stub created by an
    # early init_db call), prefer the larger legacy copy so real data wins.
    for name in list(WORKSPACE_SUBDIRS) + [
        "workspace.sqlite3",
        "workspace.sqlite3-wal",
        "workspace.sqlite3-shm",
    ]:
        src = data_root / name
        if not src.exists():
            continue
        dst = seed_dir / name
        if dst.exists():
            src_size = src.stat().st_size if src.is_file() else _dir_size(src)
            dst_size = dst.stat().st_size if dst.is_file() else _dir_size(dst)
            if dst.is_dir() and any(dst.iterdir()) and dst_size >= src_size:
                continue
            if dst.is_file() and dst_size >= src_size and src_size > 0:
                continue
            shutil.rmtree(dst, ignore_errors=True) if dst.is_dir() else dst.unlink(missing_ok=True)
        shutil.move(str(src), str(dst))


def _dir_size(path: Path) -> int:
    total = 0
    try:
        for child in path.rglob("*"):
            if child.is_file():
                try:
                    total += child.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def resolve_active_workspace_id(*, allow_fallback: bool = True) -> str | None:
    """Resolve the workspace id for the current request/context.

    Returns ``None`` when no workspace is selected and ``allow_fallback`` is
    false: the home page lists workspaces without being *inside* one, so it must
    not silently inherit some other domain. Storage-level callers keep the
    fallback so a request without the header still resolves a folder.
    """
    active = _active_workspace_id.get()
    if active:
        entry = get_workspace(active)
        if entry:
            return entry["id"]
    if not allow_fallback:
        return None
    default = get_default_workspace()
    return default["id"] if default else None


__all__ = [
    "PRIMARY_WORKSPACE_ID",
    "REGISTRY_FILENAME",
    "WORKSPACE_SUBDIRS",
    "add_workspace",
    "ensure_registry_and_migration",
    "ensure_workspace_dirs",
    "get_active_workspace_id",
    "get_default_workspace",
    "get_workspace",
    "list_workspaces",
    "remove_workspace",
    "rename_workspace",
    "resolve_active_workspace_id",
    "set_active_workspace",
    "workspace_dir",
]