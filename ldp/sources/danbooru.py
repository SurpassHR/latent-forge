"""Danbooru source (https://danbooru.donmai.us).

Anonymous users may query at most 2 tags per request; pass login/api_key for more.
"""

from __future__ import annotations

from .base import BaseSource, Post

API = "https://danbooru.donmai.us"


class DanbooruSource(BaseSource):
    name = "danbooru"

    def search(self, tags: list[str], limit: int) -> list[Post]:
        if len(tags) > 2 and not self.api_key:
            raise ValueError(
                "danbooru anonymous queries allow at most 2 tags; "
                "use fewer tags or provide --api-key/--user-id"
            )
        posts: list[Post] = []
        page = 1
        while len(posts) < limit:
            per_page = min(200, limit - len(posts))
            params = {
                "tags": " ".join(tags),
                "limit": per_page,
                "page": page,
            }
            if self.api_key:
                params["login"] = self.api_key
                params["api_key"] = self.user_id
            batch = self.http.get_json(f"{API}/posts.json", params=params)
            if not batch:
                break
            for row in batch:
                first, second = (
                    ("large_file_url", "file_url") if self.prefer_sample
                    else ("file_url", "large_file_url")
                )
                url = row.get(first) or row.get(second) or ""
                if not url:
                    continue  # banned/deleted post
                posts.append(
                    Post(
                        id=str(row["id"]),
                        url=url,
                        tags=[t for t in row.get("tag_string", "").split() if t],
                        rating=row.get("rating", "") or "",
                        md5=row.get("md5", "") or "",
                        width=int(row.get("image_width") or 0),
                        height=int(row.get("image_height") or 0),
                        source=self.name,
                    )
                )
            if len(batch) < per_page:
                break
            page += 1
        return posts[:limit]
