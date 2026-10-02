"""Gelbooru-compatible sources sharing the `page=dapi&s=post` JSON API.

Covers gelbooru.com and clones such as rule34.xxx / rule34.world. Without an
API key a macOS machine can still search through the user's own Chrome
(see the chrome relay): the JSON API demands an account, but opening the
listing and post pages in a browser works anonymously.
"""

from __future__ import annotations

import json
import re
import urllib.parse

from .base import BaseSource, Http, HttpError, Post
from .chrome import chrome_available, fill_script, run_applescript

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
        # no API key on a machine that has Chrome: open the site the way a user
        # would instead of failing (the API path below stays the default when a
        # key is present or no browser is available)
        if not self.api_key and chrome_available():
            print(f"[{self.name}] no API key: searching through the local Chrome "
                  "(a browser window opens and closes)")
            return self._search_chrome(tags, limit)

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

    # ---------------- chrome relay (no API key) ----------------
    #
    # The listing page only carries thumbnails and post links, so the post page
    # is where the original file URL, rating and tags live. In-page fetch() of
    # post pages works on gelbooru but gets a Cloudflare CAPTCHA on
    # rule34.xxx from the second request on, while real tab navigation passes
    # (checked live on both). So python orchestrates the relay one osascript
    # call per page: each call reuses the window it opened before (matched by
    # the tab URL's prefix), navigates the tab, waits for the load and runs one
    # JS snippet — JSON parsing stays in python and every visited page shows up
    # in the log.

    _JS_LIST = (
        "(function(){var as=document.querySelectorAll('a');var posts=[];"
        "for(var i=0;i<as.length;i++){var h=as[i].getAttribute('href')||'';"
        "if(h.indexOf('s=view')>=0&&h.indexOf('id=')>=0){"
        "try{posts.push(new URL(h,location.href).href.split('&tags=')[0]);}catch(e){}}}"
        "return JSON.stringify(posts);})()")

    # read from the currently open post page. Priority: the "Original image"
    # link (an /images/ anchor) over the #image element — the latter shows the
    # downsampled sample when the original is large — then the video sources.
    _JS_POST = (
        "(function(){var doc=document;"
        "var cf=/just a moment|please enter the captcha|enable javascript and "
        "cookies/i.test(doc.body?doc.body.textContent.slice(0,600):'');"
        "var orig='';"
        "var as=doc.querySelectorAll('a');"
        "for(var i=0;i<as.length&&!orig;i++){var h=as[i].getAttribute('href')||'';"
        "if(h.indexOf('/images/')>=0)orig=h;}"
        "var v=doc.querySelector('video[src],video source[src]');"
        "if(v)orig=v.getAttribute('src')||'';"
        "var im=doc.getElementById('image');"
        "if(!orig&&im)orig=im.getAttribute('src')||'';"
        "if(orig&&!/^https?:/.test(orig))orig=new URL(orig,location.href).href;"
        "var txt=doc.body?doc.body.textContent:'';"
        "var rm=/Rating:\\s*([A-Za-z]+)/.exec(txt);"
        "var rating=rm?rm[1].toLowerCase().charAt(0):'';"
        "var tags=[],tl=doc.querySelectorAll('#tag-sidebar a, .tag-list a');"
        "for(var i=0;i<tl.length&&tags.length<200;i++){"
        "var t=(tl[i].textContent||'').trim();"
        "if(t&&t.length<64&&tags.indexOf(t)<0)tags.push(t);}"
        "return JSON.stringify({url:orig,rating:rating,tags:tags,cf:cf?1:0});})()")

    # one navigation+read step; the window is matched by the tab URL's prefix so
    # consecutive calls land in the same tab (and concurrent sources, which use
    # different prefixes, cannot collide)
    _STEP_TEMPLATE = r'''
on tabReady(theTab)
	try
		return not (loading of theTab)
	on error
		return false
	end try
end tabReady

on run argv
	set baseURL to item 1 of argv
	set actionURL to item 2 of argv
	tell application "Google Chrome"
		set w to missing value
		repeat with aWindow in windows
			try
				if URL of active tab of aWindow starts with baseURL then
					set w to aWindow
					exit repeat
				end if
			end try
		end repeat
		if w is missing value then
			set w to make new window
			set bounds of w to {80, 80, 1180, 920}
			set URL of active tab of w to actionURL
		else if URL of active tab of w is not actionURL then
			set URL of active tab of w to actionURL
		end if
		set t to active tab of w
		repeat 80 times
			delay 0.5
			if my tabReady(t) then exit repeat
		end repeat
		delay 1.5
		try
			return execute t javascript @@JS@@
		on error errMsg number errNum
			close w
			error errMsg number errNum
		end try
	end tell
end run
'''

    _CLOSE_TEMPLATE = r'''
on run argv
	set baseURL to item 1 of argv
	tell application "Google Chrome"
		repeat with aWindow in windows
			try
				if URL of active tab of aWindow starts with baseURL then
					close aWindow
					exit repeat
				end if
			end try
		end repeat
	end tell
end run
'''

    LIST_PAGE = 42  # both gelbooru and rule34.xxx paginate the listing by 42

    @staticmethod
    def _clean_tags(raw: list) -> list[str]:
        """Tag sidebar text -> booru tags: drop the "(12)" counts gelbooru
        renders after each tag, join multi-word displays with underscores,
        drop UI noise that contains no alphanumeric character at all."""
        out: list[str] = []
        for item in raw:
            tag = re.sub(r"\s*\(\d+\)$", "", str(item).strip())
            tag = re.sub(r"\s+", "_", tag)
            if not tag or len(tag) >= 64 or not re.search(r"[a-z0-9]", tag, re.I):
                continue
            if tag not in out:
                out.append(tag)
        return out

    def _relay_step_retry(self, url: str, js: str) -> str:
        """One retry per page: the relay occasionally trips over a transient
        AppleScript hiccup, but a second failure is a real problem."""
        try:
            return self._relay_step(url, js)
        except HttpError:
            return self._relay_step(url, js)

    def _relay_step(self, url: str, js: str) -> str:
        script = fill_script(self._STEP_TEMPLATE, {"JS": js})
        return run_applescript(script, [self.base_url, url], timeout=240)

    def _relay_close(self) -> None:
        try:
            run_applescript(self._CLOSE_TEMPLATE, [self.base_url], timeout=60)
        except HttpError:
            pass  # the window is cosmetic; never fail a fetch over closing it

    def _search_chrome(self, tags: list[str], limit: int) -> list[Post]:
        listing_url = f"{self.base_url}/index.php?" + urllib.parse.urlencode(
            {"page": "post", "s": "list", "tags": " ".join(tags)})
        want = limit + min(10, limit // 3)  # spare for the min-size/dhash filters

        post_links: list[str] = []
        try:
            pid = 0
            while len(post_links) < want and pid <= self.LIST_PAGE * 9:
                # a listing failure (twice) is fatal: it is also where the
                # setup-hint errors surface
                data = json.loads(self._relay_step_retry(
                    f"{listing_url}&pid={pid}", self._JS_LIST) or "[]")
                fresh = [link for link in data if link not in post_links]
                if not fresh:
                    break
                post_links.extend(fresh)
                print(f"  [{self.name}] relay: {len(post_links)} posts listed")
                pid += self.LIST_PAGE

            posts: list[Post] = []
            cf_pages = 0
            skipped = 0
            for i, link in enumerate(post_links[:want]):
                id_match = re.search(r"[?&]id=(\d+)", link)
                if not id_match:
                    continue
                try:
                    row = json.loads(self._relay_step_retry(link, self._JS_POST) or "{}")
                except HttpError:
                    skipped += 1  # one broken page must not sink the search
                    continue
                if row.get("cf"):
                    cf_pages += 1
                    continue
                url = row.get("url") or ""
                if not url:
                    continue
                posts.append(Post(
                    id=id_match.group(1),
                    url=url,
                    tags=self._clean_tags(row.get("tags") or []),
                    rating=_RATING_MAP.get(str(row.get("rating", "")).lower(), ""),
                    md5="",  # the download computes it; the page has it but
                    #          hashing on our side keeps meta.jsonl consistent
                    width=0, height=0,
                    source=self.name,
                ))
                print(f"  [{self.name}] relay: read {i + 1}/{min(len(post_links), want)} post pages")
            if not posts and (cf_pages or skipped):
                raise HttpError(
                    f"{self.name}: every post page failed (CAPTCHA on {cf_pages}, "
                    f"broken on {skipped}). If Chrome showed a verification page, "
                    f"open {self.base_url} once, solve it, and retry")
            return posts[:limit]
        finally:
            self._relay_close()


class Rule34xxxSource(GelbooruSource):
    name = "rule34xxx"

    def __init__(self, **kwargs):
        super().__init__(base_url="https://rule34.xxx", min_interval=1.5, **kwargs)


class Rule34WorldSource(GelbooruSource):
    name = "rule34world"

    def __init__(self, **kwargs):
        super().__init__(base_url="https://rule34.world", min_interval=1.5, **kwargs)
