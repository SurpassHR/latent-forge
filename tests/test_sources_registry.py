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


def _app_js() -> str:
    return (ROOT / "web" / "app.js").read_text()


def test_studio_accepts_every_registered_source():
    assert set(SOURCES) <= server_mod.VALID_SOURCES


def test_every_ui_chip_has_a_backend_source_and_default_tags():
    """The dangerous direction only: a chip the backend would reject, or one
    without default keywords. (Not every registry source needs a chip —
    rule34world is deliberately absent, its API answers 404.)"""
    js = _app_js()
    chips = re.findall(r'\{ id: "([^"]+)"', js)
    assert chips  # the form would be empty
    defaults = re.search(r"const SOURCE_DEFAULT_TAGS = \{(.*?)\};", js, re.S).group(1)
    for name in chips:
        assert name in SOURCES, f"chip {name} has no source in ldp/sources"
        assert f"{name}:" in defaults, f"chip {name} has no SOURCE_DEFAULT_TAGS entry"
