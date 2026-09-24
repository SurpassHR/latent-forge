"""Bing Images scraper (best-effort, no API key).

Uses the images/async lazy-load endpoint, which returns stable result
fragments. Requests MUST carry an Accept-Language header matching the
browser UA — without it Bing intermittently serves unrelated fallback
content (observed: an anime query returning trending comic art).
Safe search is best-effort via the `adlt` parameter.
"""

from __future__ import annotations

import html
import json
import re

from .base import BaseSource, Http, Post, BROWSER_UA

ASYNC = "https://www.bing.com/images/async"

_M_RE = re.compile(r'm="({[^"]+})"')


class BingSource(BaseSource):
    name = "bing"

    def __init__(self, safe: str = "strict", **kwargs):
        super().__init__(**kwargs)
        self.safe = safe  # strict | moderate | off
        self.http = Http(min_interval=1.5)
        self.http.session.headers.update({
            "User-Agent": BROWSER_UA,
            "Accept-Language": "en-US,en;q=0.9",
        })

    def search(self, tags: list[str], limit: int) -> list[Post]:
        query = " ".join(tags)
        posts: list[Post] = []
        seen: set[str] = set()
        first = 0
        while len(posts) < limit:
            params = {
                "q": query,
                "first": first,
                "count": 35,
                "mmasync": 1,
                "adlt": self.safe,
            }
            resp = self.http.get(ASYNC, params=params)
            resp.encoding = "utf-8"
            found = 0
            for match in _M_RE.finditer(resp.text):
                try:
                    meta = json.loads(html.unescape(match.group(1)))
                except ValueError:
                    continue
                url = meta.get("murl", "")
                if not url or url in seen:
                    continue
                seen.add(url)
                found += 1
                posts.append(
                    Post(
                        id=f"bing_{len(posts):06d}",
                        url=url,
                        tags=list(tags),
                        rating="",
                        md5="",
                        source=self.name,
                    )
                )
                if len(posts) >= limit:
                    break
            if found == 0:
                break  # no more results
            first += 35
        return posts[:limit]
