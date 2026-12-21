"""Privacy-region detection service with seg-first inference and bbox fallback.

Model weights live in a local cache (``models/privacy_detection`` by default, or
``LATENT_FORGE_PRIVACY_MODEL_DIR``), never in ``data/`` archives or git. The two
bbox fallback weights are pinned to a Hugging Face commit and verified by size
and SHA-256 before an atomic rename into the cache.

The implementation lives in focused sibling modules (``privacy_common``,
``privacy_geometry``, ``privacy_inference``, ``privacy_model_paths``,
``privacy_model_registry``, ``privacy_model_download``, ``privacy_jobs`` and
``privacy_annotations``). This module is a LIVE VIEW over those modules: every
attribute read/write is routed to the module that owns it, so existing import
sites, routers and tests that monkeypatch ``privacy_detection_service.<attr>``
keep observing the patched behavior without any call-site changes.
"""

from __future__ import annotations

import sys
import types
from typing import Any


class _PrivacyDetectionServiceModule(types.ModuleType):
    """Module class that routes attribute access to the owning split module.

    ``privacy_detection_service`` is kept as the single import surface for
    privacy detection, but the implementation lives in ``privacy_common``,
    ``privacy_geometry``, ``privacy_inference``, ``privacy_model_paths``,
    ``privacy_model_registry``, ``privacy_model_download``, ``privacy_jobs``
    and ``privacy_annotations``. Existing call sites and tests patch attributes
    on ``privacy_detection_service`` (e.g. ``BBOX_MODEL_SPECS``, ``_http_get``,
    ``create_backend``); this class forwards every read and write to the module
    that owns the name, and rebinding every module that references the name, so
    the patched value is observed everywhere without touching a single call
    site.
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
    __import__("backend.services.privacy_common", fromlist=["*"]),
    __import__("backend.services.privacy_geometry", fromlist=["*"]),
    __import__("backend.services.privacy_inference", fromlist=["*"]),
    __import__("backend.services.privacy_model_paths", fromlist=["*"]),
    __import__("backend.services.privacy_model_registry", fromlist=["*"]),
    __import__("backend.services.privacy_model_download", fromlist=["*"]),
    __import__("backend.services.privacy_jobs", fromlist=["*"]),
    __import__("backend.services.privacy_annotations", fromlist=["*"]),
)

_OWNERSHIP: dict[str, types.ModuleType] = {}
for _mod in _MODULES:
    for _name in dir(_mod):
        _OWNERSHIP.setdefault(_name, _mod)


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
# effect for ``import backend.services.privacy_detection_service`` consumers.
sys.modules[__name__].__class__ = _PrivacyDetectionServiceModule
