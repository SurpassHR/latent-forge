"""The source registry must stay wired to the studio API and the UI chips.

Adding a source in ldp/sources/ is only half the job: /api/jobs validates
against server.VALID_SOURCES and the collect form renders hard-coded chips,
so a missing entry shows up as a source the UI offers and the backend refuses
(or one that exists with no way to select it).
"""

import re

from pathlib import Path

import server as server_mod
from ldp.sources import SOURCES

ROOT = Path(__file__).resolve().parent.parent


def _source_defs() -> str:
    return (ROOT / "frontend" / "src" / "api" / "sources.ts").read_text()


def test_studio_accepts_every_registered_source():
    assert set(SOURCES) <= server_mod.VALID_SOURCES


def test_every_ui_chip_has_a_backend_source_and_default_tags():
    """The dangerous direction only: a chip the backend would reject, or one
    without default keywords. (Not every registry source needs a chip —
    rule34world is deliberately absent, its API answers 404.)"""
    js = _source_defs()
    rows = re.findall(
        r"\{ id: '([^']+)', label: '[^']+', defaultTags: '([^']+)' \}",
        js,
    )
    assert rows  # the form would be empty
    for name, default in rows:
        assert name in SOURCES, f"chip {name} has no source in ldp/sources"
        assert default.strip(), f"chip {name} has no default keywords"
