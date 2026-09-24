"""Gelbooru-compatible sources sharing the `page=dapi&s=post` JSON API.

Covers gelbooru.com and clones such as rule34.xxx / rule34.world.
"""

from __future__ import annotations

from .base import BaseSource, Http, HttpError, Post

_RATING_MAP = {
    "g": "g", "general": "g",
    "s": "s", "sensitive": "s",
    "q": "q", "questionable": "q",
    "e": "e", "explicit": "e",
}


class GelbooruSource(BaseSource):
    name = "gelbooru"

    def __init__(self, base_url: str, min_interval: float = 1.0, **kwargs):
        super().__init__(**kwargs)
        self.base_url = base_url.rstrip("/")
        self.http = Http(min_interval=min_interval)

    def search(self, tags: list[str], limit: int) -> list[Post]:
        posts: list[Post] = []
        pid = 0
        while len(posts) < limit:
            per_page = min(100, limit - len(posts))
            params = {
                "page": "dapi",
                "s": "post",
                "q": "index",
                "json": "1",
                "tags": " ".join(tags),
                "limit": per_page,
                "pid": pid,
            }
            if self.api_key:
                params["api_key"] = self.api_key
                params["user_id"] = self.user_id
            try:
                data = self.http.get_json(f"{self.base_url}/index.php", params=params)
            except HttpError as exc:
                if "401" in str(exc):
                    raise HttpError(
                        f"{self.name} requires API credentials: get api_key + user_id "
                        f"from your account page on {self.base_url}, then pass "
                        "--api-key/--user-id"
                    ) from exc
                raise
            if not isinstance(data, dict) or "Missing authentication" in str(data):
                raise HttpError(
                    f"{self.name} requires API credentials: pass --api-key/--user-id "
                    f"(get them from your account page on {self.base_url})"
                )
            rows = data.get("post") if isinstance(data, dict) else None
            if not rows:
                break
            for row in rows:
                url = row.get("sample_url") or row.get("file_url") or ""
                if not url:
                    continue
                rating = _RATING_MAP.get(str(row.get("rating", "")).lower(), "")
                posts.append(
                    Post(
                        id=str(row.get("id", "")),
                        url=url,
                        tags=[t for t in str(row.get("tags", "")).split() if t],
                        rating=rating,
                        md5=row.get("md5", "") or "",
                        width=int(row.get("width") or 0),
                        height=int(row.get("height") or 0),
                        source=self.name,
                    )
                )
            if len(rows) < per_page:
                break
            pid += 1
        return posts[:limit]


class Rule34xxxSource(GelbooruSource):
    name = "rule34xxx"

    def __init__(self, **kwargs):
        super().__init__(base_url="https://rule34.xxx", min_interval=1.5, **kwargs)


class Rule34WorldSource(GelbooruSource):
    name = "rule34world"

    def __init__(self, **kwargs):
        super().__init__(base_url="https://rule34.world", min_interval=1.5, **kwargs)
