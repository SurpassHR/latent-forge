"""X (Twitter) author images, over plain HTTP only.

Two routes, neither one touches the browser UI:

1. **Logged-in session (preferred).** Read the x.com cookies Chrome already
   has, decrypt them with the macOS Keychain entry Chrome uses, and call X's
   own GraphQL endpoint with a freshly generated x-client-transaction-id.
   This returns the live timeline (2026 posts included). Chrome is only read:
   its cookie database and Keychain item are never written, and the cookies
   are only sent back to x.com. Set LDP_X_NO_SESSION=1 to opt out.
2. **Public syndication snapshot (fallback).** ``syndication.twitter.com``
   serves an embed timeline without a session. It needs no login, but as of
   2026 the payload only reaches back to 2025.

``tags`` is the target, not a keyword: a handle (``example_creator``,
``@example_creator``) or a profile URL (``https://x.com/example_creator``). A post URL
(``https://x.com/<handle>/status/<id>``) collects just that post through
``cdn.syndication.twimg.com/tweet-result``.

Photos are preferred. Videos/GIFs are skipped (their media URL is only a
poster image); retweets are skipped so the set is the author's own uploads.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

import requests

from .base import BROWSER_UA, BaseSource, HttpError, Post

try:  # optional: only the logged-in GraphQL route needs these
    import bs4
    from x_client_transaction import ClientTransaction
    from x_client_transaction.utils import get_ondemand_file_url

    _SESSION_DEPS = True
except Exception:  # pragma: no cover - exercised without the dependency
    _SESSION_DEPS = False

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    _CRYPTO = True
except Exception:  # pragma: no cover
    _CRYPTO = False

TIMELINE_URL = "https://syndication.twitter.com/srv/timeline-profile/screen-name/{handle}"
TWEET_URL = "https://cdn.syndication.twimg.com/tweet-result"
BEARER = (
    "AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D1Zv7ttfk8"
    "LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
)
FALLBACK_QUERY_IDS = {
    "UserByScreenName": "AMIBMjtxEEATh4z8V9GtRg",
    "UserTweets": "D6z-FJI2pKuwEeYYxVIGbg",
}

_PROFILE_RE = re.compile(
    r"^(?:https?://)?(?:www\.|mobile\.)?(?:x|twitter)\.com/"
    r"([A-Za-z0-9_]{1,15})(?:/status/(\d+))?",
    re.I,
)
_HANDLE_RE = re.compile(r"^@?([A-Za-z0-9_]{1,15})$")
_NEXT_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S
)
_OP_RE = re.compile(
    r'queryId:"([^"]+)",operationName:"(UserByScreenName|UserTweets)"'
)

# The syndication endpoint allows 30 requests per 15 minutes. One profile
# payload carries ~70 tweets, so a short in-process cache keeps repeated
# fetch rounds (reject + refill) from spending the budget again.
_CACHE: dict[str, tuple[float, str]] = {}
_CACHE_TTL = 900
_QUERY_CACHE: dict[str, dict[str, str]] = {}
_GRAPHQL_CACHE: dict[str, tuple[float, list[dict], str]] = {}


def parse_target(tags: list[str]) -> tuple[str, str]:
    """Tags -> (handle, status_id). Accepts a handle, @handle or a URL."""
    raw = " ".join(t for t in tags if t and t.strip()).strip()
    if not raw:
        raise HttpError("x 源需要作者：tags 传 example_creator 或 https://x.com/example_creator")
    raw = raw.split("?", 1)[0].rstrip("/")
    match = _PROFILE_RE.match(raw)
    if match:
        return match.group(1), match.group(2) or ""
    match = _HANDLE_RE.match(raw)
    if match:
        return match.group(1), ""
    raise HttpError(
        f"无法识别的 X 目标：{raw!r}。传作者名（example_creator）、@作者名或主页链接"
    )


def tweet_token(tweet_id: str) -> str:
    """The public token cdn.syndication.twimg.com expects with tweet-result."""
    number = int(tweet_id) / 1e15 * math.pi
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    whole = int(number)
    fraction = number - whole
    out = ""
    if whole == 0:
        out = "0"
    while whole:
        out = digits[whole % 36] + out
        whole //= 36
    if fraction:
        out += "."
        for _ in range(12):
            fraction *= 36
            digit = int(fraction)
            out += digits[digit]
            fraction -= digit
    return out.replace("0", "").replace(".", "")


def _media_url(item: dict) -> str:
    url = str(item.get("media_url_https") or item.get("url") or "")
    if not url:
        return ""
    base = url.split("?", 1)[0]
    return f"{base}?name=orig"


def _media_id(item: dict, url: str, index: int) -> str:
    for key in ("id_str", "media_key"):
        value = str(item.get(key) or "")
        if value:
            return value.split("_")[-1]
    match = re.search(r"/(?:media|amplify_video_thumb)/([A-Za-z0-9_-]+)", url)
    return match.group(1) if match else str(index)


def _records_from_media(media: list, handle: str, hashtags: list[str],
                        tweet_id: str = "") -> list[dict]:
    records = []
    for index, item in enumerate(media):
        if not isinstance(item, dict):
            continue
        # photo when the payload says so; tweet-result's ``photos`` entries
        # carry no type at all, while videos/GIFs always say video or
        # animated_gif
        if item.get("type") not in (None, "photo"):
            continue
        availability = (item.get("ext_media_availability") or {}).get("status")
        if availability == "Unavailable":
            continue
        url = _media_url(item)
        if not url:
            continue
        info = item.get("original_info") or {}
        records.append({
            "id": _media_id(item, url, index),
            "url": url,
            "width": int(item.get("width") or info.get("width") or 0),
            "height": int(item.get("height") or info.get("height") or 0),
            "tags": ["x", handle, *hashtags],
            "tweet_id": tweet_id,
        })
    return records


# --------------------------------------------------------------------------
# Chrome session (cookie + GraphQL): reads only, never opens or moves Chrome
# --------------------------------------------------------------------------

def _chrome_root() -> str:
    return os.path.expanduser("~/Library/Application Support/Google/Chrome")


def _keychain_password() -> bytes | None:
    try:
        proc = subprocess.run(
            ["security", "find-generic-password", "-w", "-s",
             "Chrome Safe Storage", "-a", "Chrome"],
            capture_output=True, text=True, timeout=10,
        )
    except Exception:
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    return proc.stdout.strip().encode()


def _decrypt_cookie(encrypted: bytes, host: str, key: bytes) -> str:
    """Chrome v10 cookie -> plaintext, including the 32-byte host hash."""
    if not encrypted:
        return ""
    if encrypted[:3] not in (b"v10", b"v11"):
        return ""  # v20 app-bound cookies are not supported; skip them
    decryptor = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).decryptor()
    data = decryptor.update(encrypted[3:]) + decryptor.finalize()
    pad = data[-1]
    if 0 < pad < 17:
        data = data[:-pad]
    # Chrome 127+ prefixes the real value with SHA256(host_key)
    host_hash = hashlib.sha256(host.encode()).digest()
    if len(data) > 32 and data[:32] == host_hash:
        data = data[32:]
    return data.decode("utf-8", "replace")


def load_chrome_cookies() -> dict[str, str]:
    """Read + decrypt x.com cookies from the Chrome profile. Never writes."""
    if sys.platform != "darwin" or not _CRYPTO:
        return {}
    root = _chrome_root()
    if not os.path.isdir(root):
        return {}
    profiles = []
    for name in os.listdir(root):
        path = os.path.join(root, name, "Cookies")
        if os.path.isfile(path):
            profiles.append((os.path.getmtime(path), path))
    profiles.sort(reverse=True)
    password = _keychain_password()
    if not password:
        return {}
    key = hashlib.pbkdf2_hmac("sha1", password, b"saltysalt", 1003, 16)
    for _, path in profiles:
        with tempfile.TemporaryDirectory(prefix="ldp-xcookies-") as tmp:
            copied = os.path.join(tmp, "Cookies")
            try:
                shutil.copy2(path, copied)
                for suffix in ("-journal", "-wal", "-shm"):
                    extra = path + suffix
                    if os.path.exists(extra):
                        shutil.copy2(extra, copied + suffix)
                con = sqlite3.connect(copied)
                rows = con.execute(
                    "select host_key, name, encrypted_value, value from cookies "
                    "where host_key in ('.x.com','x.com','.twitter.com','twitter.com') "
                    "and name in ('auth_token','ct0','twid','guest_id','lang','d_prefs')"
                ).fetchall()
                con.close()
            except (OSError, sqlite3.Error):
                continue
            cookies: dict[str, str] = {}
            for host, name, encrypted, plain in rows:
                value = _decrypt_cookie(bytes(encrypted or b""), host, key)
                if not value and plain:
                    value = str(plain)
                if value:
                    cookies[name] = value
            if cookies.get("auth_token") and cookies.get("ct0"):
                return cookies
    return {}


def _entry_content(entry: dict):
    content = entry.get("content") or {}
    item = content.get("itemContent")
    if not item:
        item = ((content.get("item") or {}).get("itemContent"))
    return content, item


def _entry_entries(payload: dict):
    result = (((payload.get("data") or {}).get("user") or {})
              .get("result") or {})
    timeline_root = result.get("timeline") or result.get("timeline_v2") or {}
    timeline = timeline_root.get("timeline") or timeline_root
    for instruction in timeline.get("instructions") or []:
        kind = instruction.get("type") or ""
        if "Entries" in kind:
            for entry in instruction.get("entries") or []:
                yield entry
        elif kind == "TimelineAddToModule":
            for entry in instruction.get("moduleItems") or []:
                yield entry


def _records_from_timeline(payload: dict, handle: str) -> tuple[list[dict], str]:
    records: list[dict] = []
    seen: set[str] = set()
    cursor = ""
    for entry in _entry_entries(payload):
        content, item = _entry_content(entry)
        if content.get("cursorType") == "Bottom":
            cursor = str(content.get("value") or "")
            continue
        if not item:
            continue
        tweet = (item.get("tweet_results") or {}).get("result") or {}
        legacy = tweet.get("legacy") or {}
        if not legacy or legacy.get("retweeted_status_result"):
            continue  # retweets are not the author's own uploads
        entities = legacy.get("entities") or {}
        media = ((legacy.get("extended_entities") or {}).get("media")
                 or entities.get("media") or [])
        hashtags = [str(h.get("text")) for h in (entities.get("hashtags") or [])
                    if h.get("text")][:20]
        tweet_id = str(legacy.get("id_str") or entry.get("entryId") or "")
        for record in _records_from_media(media, handle, hashtags, tweet_id):
            if record["id"] not in seen:
                seen.add(record["id"])
                records.append(record)
    return records, cursor


class _ChromeSession:
    """The user's logged-in x.com session, used over plain HTTP."""

    def __init__(self, handle: str):
        if not _SESSION_DEPS:
            raise HttpError("xclienttransaction/beautifulsoup4 未安装")
        self.handle = handle
        self.cookies = load_chrome_cookies()
        if not self.cookies.get("auth_token") or not self.cookies.get("ct0"):
            raise HttpError("Chrome 里没有可用的 x.com 登录 cookie")
        self.http = requests.Session()
        self.http.cookies.update(self.cookies)
        self.http.headers.update({
            "User-Agent": BROWSER_UA,
            "Accept-Language": "en-US,en;q=0.9",
        })
        response = self.http.get(f"https://x.com/{handle}", timeout=40)
        if response.status_code >= 400:
            raise HttpError(f"打开 x.com/{handle} 返回 HTTP {response.status_code}")
        self.soup = bs4.BeautifulSoup(response.text, "html.parser")
        if not self.soup.select_one("meta[name='twitter-site-verification']"):
            raise HttpError("x.com 页面里没有 twitter-site-verification")
        ondemand = self.http.get(get_ondemand_file_url(self.soup), timeout=40).text
        self.transaction = ClientTransaction(self.soup, ondemand)
        self.query_ids = self._query_ids()
        self.uid = ""

    def _query_ids(self) -> dict[str, str]:
        main = ""
        for script in self.soup.select("script[src]"):
            src = str(script.get("src") or "")
            if "/main." in src and src.endswith(".js"):
                main = src
                break
        if main:
            cached = _QUERY_CACHE.get(main)
            if cached:
                return dict(cached)
            try:
                bundle = self.http.get(main, timeout=60).text
                found = {op: qid for qid, op in _OP_RE.findall(bundle)}
                if {"UserByScreenName", "UserTweets"} <= set(found):
                    _QUERY_CACHE[main] = dict(found)
                    return found
            except requests.RequestException:
                pass
        return dict(FALLBACK_QUERY_IDS)

    def _gql(self, operation: str, variables: dict) -> dict:
        query_id = self.query_ids.get(operation)
        if not query_id:
            raise HttpError(f"找不到 {operation} 的 queryId")
        path = f"/i/api/graphql/{query_id}/{operation}"
        headers = {
            "authorization": "Bearer " + BEARER,
            "x-csrf-token": self.cookies.get("ct0", ""),
            "x-client-transaction-id": self.transaction.generate_transaction_id(
                "GET", path),
            "x-twitter-auth-type": "OAuth2Session",
            "x-twitter-active-user": "yes",
            "x-twitter-client-language": "en",
            "content-type": "application/json",
            "referer": f"https://x.com/{self.handle}",
            "origin": "https://x.com",
            "accept": "*/*",
        }
        response = self.http.get(
            "https://x.com" + path,
            params={
                "variables": json.dumps(variables, separators=(",", ":")),
                "features": "{}",
            },
            headers=headers, timeout=45,
        )
        if response.status_code == 401:
            raise HttpError("X 拒绝了 Chrome 会话（cookie/CSRF 可能已过期）")
        if response.status_code == 429:
            reset = response.headers.get("x-rate-limit-reset", "")
            when = (time.strftime(" %H:%M", time.localtime(int(reset)))
                    if reset.isdigit() else "")
            raise HttpError(f"X GraphQL 限流，请在{when or '稍后'} 重试")
        if response.status_code >= 400:
            raise HttpError(
                f"X GraphQL {operation} 返回 HTTP {response.status_code}: "
                f"{response.text[:160]!r}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise HttpError(f"X GraphQL {operation} 不是 JSON（{exc}）") from exc
        if payload.get("errors"):
            message = str(payload["errors"][0].get("message") or payload["errors"][0])
            raise HttpError(f"X GraphQL {operation}: {message}")
        return payload

    def user_id(self) -> str:
        if not self.uid:
            payload = self._gql("UserByScreenName", {"screen_name": self.handle})
            self.uid = str(payload["data"]["user"]["result"]["rest_id"])
        return self.uid

    def tweets_page(self, cursor: str = "") -> dict:
        variables = {
            "userId": self.user_id(),
            "count": 20,
            "includePromotedContent": True,
            "withCommunity": False,
            "withVoice": False,
        }
        if cursor:
            variables["cursor"] = cursor
        return self._gql("UserTweets", variables)


def recent_profile_records(handle: str, limit: int, log=print) -> list[dict]:
    """Latest author photos from the logged-in session, with pagination."""
    if os.environ.get("LDP_X_NO_SESSION"):
        raise HttpError("LDP_X_NO_SESSION is set")
    cached = _GRAPHQL_CACHE.get(handle)
    if cached and time.time() - cached[0] < _CACHE_TTL:
        _, records, cursor = cached
        session = None
    else:
        records, cursor = [], ""
        session = _ChromeSession(handle)
    seen = {record["id"] for record in records}
    pages = 0
    while len(records) < limit and pages < 15:
        if session is None:
            session = _ChromeSession(handle)
        payload = session.tweets_page(cursor)
        fresh, next_cursor = _records_from_timeline(payload, handle)
        for record in fresh:
            if record["id"] not in seen:
                seen.add(record["id"])
                records.append(record)
        pages += 1
        log(f"  [x] GraphQL: {len(records)}/{limit} photos (page {pages})")
        if not next_cursor or next_cursor == cursor:
            cursor = ""
            break
        cursor = next_cursor
    _GRAPHQL_CACHE[handle] = (time.time(), records, cursor)
    return records[:limit]


class XSource(BaseSource):
    name = "x"

    def search(self, tags: list[str], limit: int) -> list[Post]:
        handle, status_id = parse_target(tags)
        if status_id:
            records = self._tweet_records(handle, status_id)
            print(f"[x] syndication: post {status_id} -> {len(records)} photos")
        else:
            records = []
            try:
                records = recent_profile_records(handle, limit)
                print(f"[x] session: @{handle} -> {len(records)} photos (live)")
            except Exception as exc:  # noqa: BLE001 - the fallback is the point
                print(f"[x] session unavailable ({exc}); using the public "
                      f"snapshot instead", file=sys.stderr)
            if len(records) < limit:
                try:
                    public = self._profile_records(handle)
                except HttpError as exc:
                    print(f"[x] public snapshot unavailable ({exc})", file=sys.stderr)
                    public = []
                seen = {record["id"] for record in records}
                for record in public:
                    if record["id"] not in seen:
                        seen.add(record["id"])
                        records.append(record)
                    if len(records) >= limit:
                        break
            if records:
                print(f"[x] @{handle} -> {len(records)} photos total")
        if not records:
            raise HttpError(
                f"x: @{handle} 没有读到图片。确认账号存在且有公开图片；"
                "如果 Chrome 未登录，公开快照也可能被限流，过几分钟再试"
            )
        return [
            Post(id=str(r["id"]), url=r["url"], tags=r["tags"], rating="",
                 md5="", width=r["width"], height=r["height"], source=self.name)
            for r in records[:limit]
        ]

    def _profile_records(self, handle: str) -> list[dict]:
        cached = _CACHE.get(handle)
        if cached and time.time() - cached[0] < _CACHE_TTL:
            body = cached[1]
        else:
            body = self._get(TIMELINE_URL.format(handle=handle)).text
            _CACHE[handle] = (time.time(), body)
        match = _NEXT_RE.search(body)
        if not match:
            raise HttpError(
                "x: syndication 页面里没有 __NEXT_DATA__（X 可能改了页面结构，"
                "或返回了验证/限流页）"
            )
        try:
            data = json.loads(match.group(1))
        except ValueError as exc:
            raise HttpError(f"x: syndication 数据不是合法 JSON（{exc}）") from exc
        entries = (((data.get("props") or {}).get("pageProps") or {})
                   .get("timeline") or {}).get("entries") or []
        records: list[dict] = []
        seen: set[str] = set()
        for entry in entries:
            if entry.get("type") != "tweet":
                continue
            tweet = (entry.get("content") or {}).get("tweet") or {}
            entities = tweet.get("entities") or {}
            media = ((tweet.get("extended_entities") or {}).get("media")
                     or entities.get("media") or tweet.get("mediaDetails") or [])
            hashtags = [str(h.get("text")) for h in (entities.get("hashtags") or [])
                        if h.get("text")][:20]
            tweet_id = str(entry.get("entry_id") or "").removeprefix("tweet-")
            for record in _records_from_media(media, handle, hashtags, tweet_id):
                if record["id"] not in seen:
                    seen.add(record["id"])
                    records.append(record)
        return records

    def _tweet_records(self, handle: str, status_id: str) -> list[dict]:
        response = self._get(TWEET_URL, params={"id": status_id,
                                               "token": tweet_token(status_id)})
        try:
            data = response.json()
        except ValueError as exc:
            raise HttpError(f"x: tweet-result 不是合法 JSON（{exc}）") from exc
        if not isinstance(data, dict) or not data:
            raise HttpError(f"x: 抓不到帖子 {status_id}（可能已删除或受保护）")
        entities = data.get("entities") or {}
        hashtags = [str(h.get("text")) for h in (entities.get("hashtags") or [])
                    if h.get("text")][:20]
        media = data.get("mediaDetails") or data.get("photos") or []
        records: list[dict] = []
        seen: set[str] = set()
        for record in _records_from_media(media, handle, hashtags, status_id):
            if record["id"] not in seen:
                seen.add(record["id"])
                records.append(record)
        return records

    def _get(self, url: str, params: dict | None = None) -> requests.Response:
        headers = {
            "User-Agent": BROWSER_UA,
            "Accept": "text/html,application/json",
            "Referer": "https://x.com/",
        }
        last = ""
        for attempt in range(2):
            if attempt:
                time.sleep(2)
            try:
                response = self.http.session.get(
                    url, params=params, headers=headers, timeout=45
                )
            except requests.RequestException as exc:
                last = str(exc)
                continue
            if response.status_code == 429:
                reset = response.headers.get("x-rate-limit-reset", "")
                when = ""
                if reset.isdigit():
                    when = time.strftime(" %H:%M", time.localtime(int(reset)))
                raise HttpError(
                    "x: syndication 限流（30 次/15 分钟），"
                    f"请在{when or '几分钟后'} 之后重试"
                )
            if response.status_code >= 400:
                raise HttpError(
                    f"x: {url} 返回 HTTP {response.status_code}: {response.text[:160]!r}"
                )
            return response
        raise HttpError(
            f"x: syndication 接口限流或不可达（{last}）。X 限制未登录访问，"
            "过几分钟再试"
        )


__all__ = [
    "XSource", "load_chrome_cookies", "parse_target", "tweet_token",
    "_decrypt_cookie", "_records_from_timeline",
]
