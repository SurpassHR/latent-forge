"""Google Images source.

Google no longer serves image search to plain HTTP clients, so there is no
classic scraper here: google.com/search returns a JS-only shell with zero
results to requests (checked: tbm=isch, udm=2, gbv=1, the legacy images/async
XHR), and a browser driven over DevTools — headless *or* headful, even one
launched against a copy of the user's own Chrome profile — gets sent straight
to the /sorry bot wall (navigator.webdriver gives it away). Three backends
remain, chosen from what the machine has:

- ``customsearch`` (api_key + cx): Google's own Custom Search JSON API. Google
  closed it to new customers and retires it on 2027-01-01, so this works only
  with a Programmable Search engine created earlier. Never returns more than
  100 results per query.
- ``serper`` (api_key only): the google.serper.dev image endpoint, a Google
  results proxy — the route still handing out new keys.
- ``chrome`` (nothing but macOS + Google Chrome): borrows the user's own
  browser through AppleScript, which carries their real profile and none of
  the automation fingerprint. Opens a Chrome window for the search, scrolls
  it, reads the image links out, closes it again. Needs Chrome's
  View > Developer > Allow JavaScript from Apple Events switch once.

Credentials come from the constructor, the CLI (--api-key/--cx) or the
environment (GOOGLE_API_KEY + GOOGLE_CX, SERPER_API_KEY). Backend order: a CX
means Custom Search, a bare key means Serper, no credentials at all means the
Chrome relay (where available).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import urllib.parse

from .base import BaseSource, Http, HttpError, Post

CSE_URL = "https://customsearch.googleapis.com/customsearch/v1"
SERPER_URL = "https://google.serper.dev/images"
CSE_PAGE = 10  # Custom Search accepts at most 10 per request ...
CSE_MAX_START = 91  # ... and never serves more than 100 results per query
SERPER_PAGE = 100
SERPER_MAX_PAGES = 10

CHROME_APP = "/Applications/Google Chrome.app"
CHROME_TIMEOUT = 180  # a slow first paint plus every scroll, generously

_SAFE_OFF = {"off", "none", "0"}

NO_CREDENTIALS = (
    "google source needs credentials: Google's Custom Search JSON API is closed "
    "to new customers (retired 2027-01-01), so a new key has to come from "
    "serper.dev. Set GOOGLE_API_KEY + GOOGLE_CX for an existing Programmable "
    "Search engine, or SERPER_API_KEY for Serper — or pass --api-key/--cx. "
    "(On macOS with Google Chrome installed this source would borrow that "
    "browser instead, no key needed.)"
)

CHROME_SETUP_HINT = (
    "the chrome backend needs one switch flipped in Chrome: View > Developer > "
    "Allow JavaScript from Apple Events（Chrome 菜单：视图 > 开发者 > "
    "允许 Apple 事件中的 JavaScript），然后重试"
)

# JavaScript runs inside the user's own tab. Current google images markup keeps
# almost nothing in the DOM: result tiles are <a> elements without href whose
# click handler fetches the details, and only a rare /imgres?imgurl= anchor is
# left (a full page of results had 652 <img> and 3 such anchors). The original
# URLs live in the page's inline result payload as ["<url>", <width>, <height>]
# entries — JSON-escaped (\u0026 for &) — so that is what the extractor reads,
# with the anchors kept as a fallback for layouts that still ship them.
# Scrolling loads more tiles but no more payload, so depth comes from following
# the page's own "更多结果" link instead (it carries the tokens google expects;
# a hand-built &start= is answered with an empty result page).
_JS_EXTRACT = (
    "(function(){var h=document.documentElement.innerHTML,out=[],seen={};"
    "var re=/\\[\"(https?:[^\"]{6,600}?)\",(\\d{1,5}),(\\d{1,5})\\]/gi;var m;"
    "while((m=re.exec(h))!==null){var u=m[1];"
    "try{u=JSON.parse('\"'+u+'\"');}catch(e){}"
    "if(u.indexOf('http')!==0)continue;"
    "if(!/\\.(jpg|jpeg|png|webp)([?#]|$)/i.test(u))continue;"
    "if(u.indexOf('encrypted-tbn')>=0||u.indexOf('gstatic.com')>=0"
    "||u.indexOf('googleusercontent.com')>=0)continue;"
    "if(seen[u])continue;seen[u]=1;"
    "out.push(u+'\\t'+(parseInt(m[2],10)||0)+'x'+(parseInt(m[3],10)||0));}"
    "var as=document.querySelectorAll('a[href*=imgurl]');"
    "for(var i=0;i<as.length;i++){"
    "var mm=/[?&]imgurl=([^&]+)/.exec(as[i].getAttribute('href')||'');"
    "if(!mm)continue;var d=decodeURIComponent(mm[1]);"
    "if(d.indexOf('http')!==0||seen[d])continue;seen[d]=1;out.push(d+'\\t0x0');}"
    "return out.join('\\n');})()")

_JS_MORE = ("(function(){var as=document.querySelectorAll('a');"
            "for(var i=0;i<as.length;i++){var t=(as[i].innerText||'').trim();"
            "if(/更多结果|更多图片|more results/i.test(t)){"
            "var h=as[i].getAttribute('href')||'';if(h)return h;}}"
            "return '';})()")

# "how many usable results are on this page" is just the extractor's line count:
# sharing the one snippet keeps the pagination loop from drifting away from what
# is actually collected
_JS_COUNT = ("(function(){var s=" + _JS_EXTRACT + ";"
             "return String(s?s.split('\\n').length:0);})()")

_CHROME_SCRIPT = r'''
on run argv
	set theURL to item 1 of argv
	set wanted to (item 2 of argv) as integer
	set maxPages to (item 3 of argv) as integer
	tell application "Google Chrome"
		set w to make new window
		set bounds of w to {80, 80, 1180, 920}
		set t to active tab of w
		set URL of t to theURL
		repeat 60 times
			delay 0.5
			if not (loading of t) then exit repeat
		end repeat
		try
			set n to 0
			repeat 30 times
				delay 0.5
				set n to (execute t javascript @@COUNT@@) as integer
				if n > 0 then exit repeat
			end repeat
			delay 1.5
			set out to execute t javascript @@EXTRACT@@
			-- the payload can still be filling in: take the richer of two reads
			delay 1.5
			set again to execute t javascript @@EXTRACT@@
			if (length of again) > (length of out) then set out to again
			repeat (maxPages - 1) times
				if n >= wanted then exit repeat
				set hub to execute t javascript @@MORE@@
				if hub is "" then exit repeat
				set URL of t to ("https://www.google.com" & hub)
				repeat 60 times
					delay 0.5
					if not (loading of t) then exit repeat
				end repeat
				set n to 0
				repeat 30 times
					delay 0.5
					set n to (execute t javascript @@COUNT@@) as integer
					if n > 0 then exit repeat
				end repeat
				delay 1.5
				set out to out & "\n" & (execute t javascript @@EXTRACT@@)
			end repeat
		on error errMsg number errNum
			close w
			error errMsg number errNum
		end try
		close w
		return out
	end tell
end run
'''


def chrome_available() -> bool:
    """macOS + Google Chrome + osascript: the borrow-the-user's-browser route."""
    return (sys.platform == "darwin" and bool(shutil.which("osascript"))
            and os.path.isdir(CHROME_APP))


def _applescript_literal(js: str) -> str:
    """Quote a JS snippet for an AppleScript string literal."""
    return '"' + js.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _relay_line(line: str) -> tuple[str, int, int] | None:
    """Parse one "url<TAB>WxH" line of the chrome relay's output."""
    line = line.strip()
    if not line:
        return None
    link, _, size = line.rpartition("\t")
    if not link:
        link, size = line, ""  # older relay output, no size
    if "x" not in size:
        return link, 0, 0
    width, _, height = size.partition("x")
    return (link,
            int(width) if width.isdigit() else 0,
            int(height) if height.isdigit() else 0)


def _chrome_script() -> str:
    script = _CHROME_SCRIPT
    for token, js in (("@@COUNT@@", _JS_COUNT), ("@@MORE@@", _JS_MORE),
                      ("@@EXTRACT@@", _JS_EXTRACT)):
        script = script.replace(token, _applescript_literal(js))
    return script


def _run_applescript(script: str, args: list[str]) -> str:
    try:
        proc = subprocess.run(["osascript", "-e", script, *args],
                              capture_output=True, text=True, timeout=CHROME_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise HttpError(f"chrome backend timed out after {CHROME_TIMEOUT}s") from exc
    if proc.returncode != 0:
        raise HttpError(_applescript_error(proc.stderr))
    return proc.stdout.strip()


def _applescript_error(stderr: str) -> str:
    text = " ".join(stderr.split())
    if "turned off" in text:
        return CHROME_SETUP_HINT
    if "-1743" in text or "not authorized" in text.lower():
        return ("macOS blocked controlling Chrome; allow the app that runs this "
                "pipeline to control Google Chrome in 系统设置 > 隐私与安全性 > 自动化")
    return f"chrome backend failed: {text[-300:]}"


class GoogleSource(BaseSource):
    name = "google"

    def __init__(self, api_key: str = "", user_id: str = "", cx: str = "",
                 safe: str = "strict", **kwargs):
        # the CX rides in the user_id slot: that is the second credential field
        # fetch()/the CLI already carry for every source
        cx = cx or user_id or os.environ.get("GOOGLE_CX", "")
        google_key = os.environ.get("GOOGLE_API_KEY", "")
        serper_key = os.environ.get("SERPER_API_KEY", "")
        if api_key:
            backend, key = ("customsearch", api_key) if cx else ("serper", api_key)
        elif google_key and cx:
            backend, key = "customsearch", google_key
        elif serper_key:
            backend, key = "serper", serper_key
        elif chrome_available():
            backend, key = "chrome", ""
        else:
            backend, key = "", api_key
        super().__init__(api_key=key, user_id=cx, **kwargs)
        self.cx = cx
        self.backend = backend
        self.safe = safe  # Custom Search documents "active"/"off"; Serper's
        #                   own safe parameter is best-effort like bing's adlt
        self.http = Http()

    @property
    def _safe_param(self) -> str:
        return "off" if self.safe in _SAFE_OFF else "active"

    def search(self, tags: list[str], limit: int) -> list[Post]:
        if not self.backend:
            raise HttpError(NO_CREDENTIALS)
        query = " ".join(tags)
        if self.backend == "customsearch":
            return self._search_cse(query, tags, limit)
        if self.backend == "serper":
            return self._search_serper(query, tags, limit)
        print("[google] no API credentials: borrowing the local Chrome for this "
              "search (a browser window opens and closes)")
        return self._search_chrome(query, tags, limit)

    def _search_chrome(self, query: str, tags: list[str], limit: int) -> list[Post]:
        """Drive the user's own Chrome through AppleScript.

        A window opens, the query loads, the image links are read out of the
        page's result payload, and — while the harvest is short of what was
        asked for — the page's own "更多结果" link is followed for another
        batch; then the window closes.
        """
        wanted = max(60, limit + 20)  # min-size/dhash filters eat into these
        # a page holds anywhere from a handful to ~170 results, so ask for at
        # least one extra page when the first one comes back short
        max_pages = max(2, min(6, -(-wanted // 80)))
        url = ("https://www.google.com/search?q="
               + urllib.parse.quote_plus(query) + "&tbm=isch")
        raw = _run_applescript(_chrome_script(), [url, str(wanted), str(max_pages)])

        posts: list[Post] = []
        seen: set[str] = set()
        for line in raw.splitlines():
            entry = _relay_line(line)
            if entry is None:
                continue
            link, width, height = entry
            if link in seen:
                continue
            seen.add(link)
            posts.append(Post(id=post_id(link), url=link, tags=list(tags), rating="",
                              md5="", width=width, height=height, source="google"))
            if len(posts) >= limit:
                break
        if not posts:
            raise HttpError(
                "chrome loaded the google images page but found no image links: "
                "Google may have shown a consent/bot page or changed its markup "
                "— open the same query in Chrome to see what it serves")
        return posts

    def _search_cse(self, query: str, tags: list[str], limit: int) -> list[Post]:
        posts: list[Post] = []
        seen: set[str] = set()
        start = 1
        while len(posts) < limit and start <= CSE_MAX_START:
            data = self.http.get_json(CSE_URL, params={
                "key": self.api_key,
                "cx": self.cx,
                "q": query,
                "searchType": "image",
                "num": CSE_PAGE,
                "start": start,
                "safe": self._safe_param,
            })
            rows = data.get("items") or []
            _extend(posts, seen, rows, _cse_post, tags, limit)
            if len(rows) < CSE_PAGE:
                break  # short page: the query is exhausted
            start += CSE_PAGE
        return posts[:limit]

    def _search_serper(self, query: str, tags: list[str], limit: int) -> list[Post]:
        posts: list[Post] = []
        seen: set[str] = set()
        page = 1
        while len(posts) < limit and page <= SERPER_MAX_PAGES:
            data = self.http.post_json(
                SERPER_URL,
                payload={"q": query, "page": page, "num": SERPER_PAGE,
                         "safe": self._safe_param},
                headers={"X-API-KEY": self.api_key},
            )
            rows = data.get("images") or []
            _extend(posts, seen, rows, _serper_post, tags, limit)
            if not rows:
                break
            page += 1
        return posts[:limit]


def _extend(posts: list[Post], seen: set[str], rows, extract, tags: list[str],
            limit: int) -> None:
    for row in rows:
        post = extract(row, tags)
        if post is None or post.url in seen:
            continue
        seen.add(post.url)
        posts.append(post)
        if len(posts) >= limit:
            return


def _cse_post(item: dict, tags: list[str]) -> Post | None:
    url = item.get("link") or ""
    if not url:
        return None
    size = item.get("image") or {}
    return Post(id=post_id(url), url=url, tags=list(tags), rating="", md5="",
                width=_int(size.get("width")), height=_int(size.get("height")),
                source="google")


def _serper_post(item: dict, tags: list[str]) -> Post | None:
    url = item.get("imageUrl") or ""
    if not url:
        return None
    return Post(id=post_id(url), url=url, tags=list(tags), rating="", md5="",
                width=_int(item.get("imageWidth")),
                height=_int(item.get("imageHeight")),
                source="google")


def post_id(url: str) -> str:
    """Stable id for one image URL.

    Google hands out no post id, and a positional one (bing's scheme) shifts
    between searches as results reorder — which would silently break the
    resume bookkeeping that meta.jsonl keys on post_id. The URL does not shift.
    """
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]


def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
