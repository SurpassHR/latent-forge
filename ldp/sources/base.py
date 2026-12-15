"""Shared types and HTTP helpers for data sources."""

from __future__ import annotations

import time
import requests

from dataclasses import dataclass, field

from ..media import IMAGE_EXTS

# Honest UA for JSON APIs: danbooru/gelbooru block browser UAs on non-browser
# TLS fingerprints, but allow identified tools.
USER_AGENT = "ldp/0.1 (local LoRA dataset pipeline)"
BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

ALLOWED_EXTS = {ext.lstrip(".") for ext in IMAGE_EXTS}
VIDEO_EXTS = {"webm", "mp4", "mov", "m4v"}


@dataclass
class Post:
    """One image candidate returned by a source."""

    id: str
    url: str
    tags: list[str] = field(default_factory=list)
    rating: str = ""  # normalized: g/s/q/e, empty if unknown
    md5: str = ""
    width: int = 0
    height: int = 0
    source: str = ""

    @property
    def ext(self) -> str:
        tail = self.url.split("?", 1)[0].rsplit(".", 1)[-1].lower()
        if tail in ALLOWED_EXTS or tail in VIDEO_EXTS:
            return tail
        return "jpg"


class HttpError(RuntimeError):
    pass


class Http:
    """Polite HTTP client with retries and a per-host minimum interval."""

    def __init__(self, min_interval: float = 1.0, timeout: float = 30.0, retries: int = 3):
        self.min_interval = min_interval
        self.timeout = timeout
        self.retries = retries
        self._last_request = 0.0
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    def _pace(self):
        wait = self.min_interval - (time.monotonic() - self._last_request)
        if wait > 0:
            time.sleep(wait)

    def request(self, method: str, url: str, **kwargs) -> requests.Response:
        kwargs.setdefault("timeout", self.timeout)
        last_exc: Exception | None = None
        for attempt in range(self.retries):
            self._pace()
            self._last_request = time.monotonic()
            try:
                resp = self.session.request(method, url, **kwargs)
            except requests.RequestException as exc:
                last_exc = exc
                time.sleep(2.0 * (attempt + 1))
                continue
            if 400 <= resp.status_code < 500 and resp.status_code != 429:
                # 4xx bar 429 is final: a bad key, an account with no access or
                # a spent quota does not fix itself, and the body is where these
                # APIs say which of them it is
                raise HttpError(f"HTTP {resp.status_code} for {url}: {resp.text[:200]!r}")
            if resp.status_code >= 400:
                last_exc = HttpError(f"HTTP {resp.status_code} for {url}")
                time.sleep(2.0 * (attempt + 1))
                continue
            return resp
        raise HttpError(
            f"{method} failed after {self.retries} attempts: {url} ({last_exc})")

    def get(self, url: str, **kwargs) -> requests.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        return self.request("POST", url, **kwargs)

    def get_json(self, url: str, params: dict | None = None):
        return self._json(self.get(url, params=params), url)

    def post_json(self, url: str, payload: dict | None = None,
                  headers: dict | None = None):
        return self._json(self.post(url, json=payload, headers=headers), url)

    @staticmethod
    def _json(resp: requests.Response, url: str):
        try:
            return resp.json()
        except ValueError as exc:
            raise HttpError(f"non-JSON response from {url}: {resp.text[:200]!r}") from exc


class BaseSource:
    """A searchable image source. Subclasses implement search()."""

    name = "base"

    def __init__(self, api_key: str = "", user_id: str = "", prefer_sample: bool = False):
        self.api_key = api_key
        self.user_id = user_id
        self.prefer_sample = prefer_sample  # sources with samples may honor this
        self.http = Http()

    def search(self, tags: list[str], limit: int) -> list[Post]:
        raise NotImplementedError
