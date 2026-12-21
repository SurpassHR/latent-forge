"""Training queue orchestration backed by SQLite + Fizgig client integration.

The implementation lives in focused sibling modules (``training_common``,
``training_telemetry``, ``training_dataset_zip``, ``training_workers`` and
``training_hf_backup``). This module is a LIVE VIEW over those modules: every
attribute read/write is routed to the module that owns it, so existing import
sites, routers and tests that monkeypatch ``training_service.<attr>`` keep
observing the patched behavior without any call-site changes.
"""

from __future__ import annotations

import sys
import types
from typing import Any


class _TrainingServiceModule(types.ModuleType):
    """Module class that routes attribute access to the owning split module.

    ``training_service`` is kept as the single import surface for the training
    queue, but the implementation lives in ``training_common``,
    ``training_telemetry``, ``training_dataset_zip``, ``training_workers`` and
    ``training_hf_backup``. Existing call sites and tests patch attributes on
    ``training_service`` (e.g. ``_resolve_fizgig_client``, ``_POLL_INTERVAL``,
    ``FizgigClient``, ``upload_job_to_hf``); this class forwards every read and
    write to the module that owns the name, and rebinding every module that
    references the name, so the patched value is observed everywhere without
    touching a single call site.
    """

    def __getattr__(self, name: str) -> Any:
        mod = _OWNERSHIP.get(name)
        if mod is None:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        return getattr(mod, name)

    def __setattr__(self, name: str, value: Any) -> None:
        mod = _OWNERSHIP.get(name)
        if mod is None:
            mod = _MODULES[0]
        setattr(mod, name, value)
        for ref_mod in _REFERENCED_BY.get(name, ()):
            if ref_mod is not mod:
                setattr(ref_mod, name, value)

    def __dir__(self) -> list[str]:
        names: set[str] = set(super().__dir__())
        for mod in _MODULES:
            names.update(dir(mod))
        return sorted(names)


_MODULES: tuple[types.ModuleType, ...] = (
    __import__("backend.services.training_common", fromlist=["*"]),
    __import__("backend.services.training_telemetry", fromlist=["*"]),
    __import__("backend.services.training_dataset_zip", fromlist=["*"]),
    __import__("backend.services.training_workers", fromlist=["*"]),
    __import__("backend.services.training_hf_backup", fromlist=["*"]),
    __import__("backend.services.training_jobs", fromlist=["*"]),
    __import__("backend.services.training_remote", fromlist=["*"]),
    __import__("backend.services.training_schema", fromlist=["*"]),
    __import__("backend.services.training_adoption", fromlist=["*"]),
    __import__("backend.services.training_actions", fromlist=["*"]),
)

_OWNERSHIP: dict[str, types.ModuleType] = {}
for _mod in _MODULES:
    for _name in dir(_mod):
        _OWNERSHIP.setdefault(_name, _mod)

# Names that were imported (not defined) in the original module but are part of
# its historical public surface; they are owned by training_common.
_EXTRA_NAMES = (
    "FizgigClient",
    "FizgigError",
    "get_conn",
    "get_server_conn",
    "get_data_dir",
    "modal_manager",
    "colab_manager",
    "train_samples_dir",
    "modal_bridge",
)
for _name in _EXTRA_NAMES:
    _OWNERSHIP[_name] = _MODULES[0]


def _scan_references() -> dict[str, tuple[types.ModuleType, ...]]:
    """Map a module-global name to every split module whose code loads it."""
    import ast
    import inspect
    import textwrap

    refs: dict[str, list[types.ModuleType]] = {}
    for mod in _MODULES:
        try:
            source = textwrap.dedent(inspect.getsource(mod))
        except (OSError, TypeError):
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                refs.setdefault(node.id, []).append(mod)
    return {name: tuple(mods) for name, mods in refs.items()}


_REFERENCED_BY: dict[str, tuple[types.ModuleType, ...]] = _scan_references()

# Re-class this module object so __setattr__/__getattr__/__dir__ above take
# effect for ``import backend.services.training_service`` consumers.
sys.modules[__name__].__class__ = _TrainingServiceModule
