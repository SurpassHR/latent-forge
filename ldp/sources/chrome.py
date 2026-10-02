"""Borrowing the user's own Chrome for sites that only serve a real browser.

Two sources use this: `google` (image search — plain HTTP gets a JS shell, and
a DevTools-driven browser gets the /sorry wall) and the gelbooru family (post
pages, which need no account when a browser opens them, while the JSON API
wants an API key). Driving the user's own Chrome over AppleScript keeps their
real profile and none of the CDP/webdriver fingerprint, and unlike a headless
scraper it can be watched while it works.

macOS + Google Chrome only, and Chrome needs one switch on: View > Developer >
Allow JavaScript from Apple Events. The first run also asks for the macOS
automation permission ("允许控制 Google Chrome").
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from .base import HttpError

CHROME_APP = "/Applications/Google Chrome.app"
DEFAULT_TIMEOUT = 180  # a slow first paint plus a few poll rounds, generously

CHROME_SETUP_HINT = (
    "the chrome relay needs one switch flipped in Chrome: View > Developer > "
    "Allow JavaScript from Apple Events（Chrome 菜单：视图 > 开发者 > "
    "允许 Apple 事件中的 JavaScript），然后重试"
)


def chrome_available() -> bool:
    """macOS + Google Chrome + osascript: the borrow-the-user's-browser route."""
    return (sys.platform == "darwin" and bool(shutil.which("osascript"))
            and os.path.isdir(CHROME_APP))


def applescript_literal(js: str) -> str:
    """Quote a JS snippet for an AppleScript string literal."""
    return '"' + js.replace("\\", "\\\\").replace('"', '\\"') + '"'


def fill_script(template: str, snippets: dict[str, str]) -> str:
    """Substitute @@NAME@@ placeholders with quoted JS literals."""
    script = template
    for token, js in snippets.items():
        script = script.replace(f"@@{token}@@", applescript_literal(js))
    return script


def run_applescript(script: str, args: list[str],
                    timeout: float = DEFAULT_TIMEOUT) -> str:
    try:
        proc = subprocess.run(["osascript", "-e", script, *args],
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise HttpError(f"chrome relay timed out after {int(timeout)}s") from exc
    if proc.returncode != 0:
        raise HttpError(applescript_error(proc.stderr))
    return proc.stdout.strip()


def applescript_error(stderr: str) -> str:
    text = " ".join(stderr.split())
    if "turned off" in text:
        return CHROME_SETUP_HINT
    if "-1743" in text or "not authorized" in text.lower():
        return ("macOS blocked controlling Chrome; allow the app that runs this "
                "pipeline to control Google Chrome in 系统设置 > 隐私与安全性 > 自动化")
    return f"chrome relay failed: {text[-300:]}"
