"""Tests for the google images source: all three backends, no network.

The API contracts are the documented ones (Custom Search JSON API, the
serper.dev /images endpoint); the HTTP layer is stubbed and the AppleScript
relay is replaced by a fake. The one piece that cannot run in python — the
in-page extractor — is exercised through node when node is available.
"""

import json
import shutil
import subprocess

import pytest

from ldp import fetch as fetch_mod
from ldp.fetch import fetch
from ldp.sources import chrome as chrome_mod
from ldp.sources import google as google_mod
from ldp.sources.base import HttpError
from ldp.sources.chrome import CHROME_SETUP_HINT
from ldp.sources.google import (CSE_URL, SERPER_URL, GoogleSource,
                                NO_CREDENTIALS, post_id)
from tests.test_filters import make_png

PNG = make_png()


class StubResponse:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass


class StubSession:
    def __init__(self, payload):
        self.payload = payload
        self.requests = []

    def get(self, url, timeout=60, headers=None):
        self.requests.append({"url": url, "headers": headers or {}})
        return StubResponse(self.payload)


class StubHttp:
    """Stands in for Http: records calls and replays canned JSON pages."""

    def __init__(self, pages, payload=PNG):
        self.pages = list(pages)
        self.calls = []
        self.session = StubSession(payload)

    def get_json(self, url, params=None):
        self.calls.append({"url": url, "params": params})
        return self.pages.pop(0)

    def post_json(self, url, payload=None, headers=None):
        self.calls.append({"url": url, "payload": payload, "headers": headers})
        return self.pages.pop(0)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """The backend is chosen from the environment, so no test may inherit one."""
    for var in ("GOOGLE_API_KEY", "GOOGLE_CX", "SERPER_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    # ... and the chrome relay depends on the host machine (macOS + Chrome):
    # off unless a test asks for it, so the suite behaves the same everywhere
    monkeypatch.setattr(google_mod, "chrome_available", lambda: False)


def cse_page(urls, width=1024, height=768):
    return {"items": [
        {"link": url, "mime": "image/jpeg", "title": "t",
         "image": {"width": width, "height": height,
                   "thumbnailLink": "https://encrypted-tbn0.gstatic.com/th",
                   "contextLink": "https://site.example/page"}}
        for url in urls
    ]}


def serper_page(urls, width=1024, height=768):
    return {"images": [
        {"title": "t", "imageUrl": url, "thumbnailUrl": "https://site.example/th.jpg",
         "imageWidth": width, "imageHeight": height, "link": "https://site.example/page",
         "domain": "site.example"}
        for url in urls
    ]}


def cse_source(pages, **kwargs):
    src = GoogleSource(api_key="key", cx="cx", **kwargs)
    src.http = StubHttp(pages)
    return src


def serper_source(pages, **kwargs):
    src = GoogleSource(api_key="serper-key", **kwargs)
    src.http = StubHttp(pages)
    return src


class TestCustomSearch:
    def test_parses_items_and_sends_image_params(self):
        src = cse_source([cse_page(["https://cdn.example/a.jpg"])])
        posts = src.search(["hatsune miku"], 10)
        assert len(posts) == 1
        post = posts[0]
        assert post.url == "https://cdn.example/a.jpg"
        assert post.source == "google"
        assert post.tags == ["hatsune miku"]
        assert (post.width, post.height) == (1024, 768)
        assert src.http.calls[0]["url"] == CSE_URL
        params = src.http.calls[0]["params"]
        assert params["key"] == "key" and params["cx"] == "cx"
        assert params["q"] == "hatsune miku"
        assert params["searchType"] == "image"
        assert params["start"] == 1

    def test_paginates_and_stops_on_short_page(self):
        src = cse_source([
            cse_page([f"https://cdn.example/{i}.jpg" for i in range(10)]),
            cse_page(["https://cdn.example/short.jpg"]),
        ])
        posts = src.search(["kw"], 50)
        assert len(posts) == 11
        assert [c["params"]["start"] for c in src.http.calls] == [1, 11]

    def test_stops_at_the_hundred_result_cap(self):
        # Custom Search never serves more than 100 results for one query
        src = cse_source(
            [cse_page([f"https://cdn.example/{p}_{i}.jpg" for i in range(10)])
             for p in range(12)]
        )
        posts = src.search(["kw"], 500)
        assert len(posts) == 100
        assert len(src.http.calls) == 10  # start = 1, 11, ... 91

    def test_limit_stops_early_and_urls_are_deduped(self):
        src = cse_source([cse_page(["https://cdn.example/dup.jpg",
                                    "https://cdn.example/dup.jpg",
                                    "https://cdn.example/b.jpg"])])
        posts = src.search(["kw"], 2)
        assert [p.url for p in posts] == ["https://cdn.example/dup.jpg",
                                          "https://cdn.example/b.jpg"]
        assert len(src.http.calls) == 1

    def test_safe_search_is_active_unless_turned_off(self):
        src = cse_source([cse_page(["https://cdn.example/a.jpg"])])
        src.search(["kw"], 1)
        assert src.http.calls[0]["params"]["safe"] == "active"
        off = cse_source([cse_page(["https://cdn.example/a.jpg"])], safe="off")
        off.search(["kw"], 1)
        assert off.http.calls[0]["params"]["safe"] == "off"

    def test_quota_error_surfaces_the_body(self, monkeypatch):
        src = cse_source([])

        def boom(url, params=None):
            raise HttpError('HTTP 403 for ...: \'{"error": {"errors": '
                            '[{"reason": "dailyLimitExceeded"}]}}\'')

        monkeypatch.setattr(src.http, "get_json", boom)
        with pytest.raises(HttpError, match="dailyLimitExceeded"):
            src.search(["kw"], 1)


class TestSerper:
    def test_parses_images_and_sends_the_key_header(self):
        # serper pages until an empty page (it caps a page itself, so a short
        # page is not proof the query is exhausted)
        src = serper_source([serper_page(["https://cdn.example/a.jpg"]),
                             {"images": []}])
        posts = src.search(["hatsune miku"], 10)
        assert len(posts) == 1
        assert posts[0].url == "https://cdn.example/a.jpg"
        assert posts[0].source == "google"
        assert (posts[0].width, posts[0].height) == (1024, 768)
        call = src.http.calls[0]
        assert call["url"] == SERPER_URL
        assert call["headers"]["X-API-KEY"] == "serper-key"
        assert call["payload"]["q"] == "hatsune miku"
        assert call["payload"]["page"] == 1

    def test_pages_until_an_empty_page_or_the_page_cap(self):
        src = serper_source([serper_page([f"https://cdn.example/{i}.jpg"
                                          for i in range(100)])]
                            + [{"images": []}])
        assert len(src.search(["kw"], 500)) == 100
        assert [c["payload"]["page"] for c in src.http.calls] == [1, 2]

        capped = serper_source([serper_page([f"https://cdn.example/{p}_{i}.jpg"
                                             for i in range(10)])
                                for p in range(12)])
        assert len(capped.search(["kw"], 500)) == 100
        assert len(capped.http.calls) == 10

    def test_safe_search_is_active_unless_turned_off(self):
        src = serper_source([serper_page(["https://cdn.example/a.jpg"])], safe="off")
        src.search(["kw"], 1)
        assert src.http.calls[0]["payload"]["safe"] == "off"


class TestCredentials:
    def test_missing_credentials_explain_both_routes(self):
        src = GoogleSource()
        assert src.backend == ""
        with pytest.raises(HttpError) as exc:
            src.search(["kw"], 1)
        assert exc.value.args[0] == NO_CREDENTIALS
        for token in ("GOOGLE_API_KEY", "GOOGLE_CX", "SERPER_API_KEY", "serper.dev"):
            assert token in NO_CREDENTIALS

    def test_backend_follows_the_credentials(self, monkeypatch):
        # CX present -> the official Custom Search API
        assert GoogleSource(api_key="k", user_id="cx").backend == "customsearch"
        assert GoogleSource(api_key="k", cx="cx").backend == "customsearch"
        # a lone key can only be serper
        assert GoogleSource(api_key="k").backend == "serper"

    def test_backend_from_the_environment(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_API_KEY", "gk")
        monkeypatch.setenv("GOOGLE_CX", "gcx")
        src = GoogleSource()
        assert (src.backend, src.api_key, src.cx) == ("customsearch", "gk", "gcx")

        monkeypatch.delenv("GOOGLE_CX")
        monkeypatch.setenv("SERPER_API_KEY", "sk")
        src = GoogleSource()
        assert (src.backend, src.api_key) == ("serper", "sk")

        monkeypatch.delenv("SERPER_API_KEY")
        # a Google API key on its own cannot do image search (needs a CX)
        assert GoogleSource().backend == ""

    def test_post_id_is_url_stable(self):
        assert post_id("https://a/1.jpg") == post_id("https://a/1.jpg")
        assert post_id("https://a/1.jpg") != post_id("https://a/2.jpg")


class TestFetchIntegration:
    def test_fetch_google_strips_meta_tags_and_sends_a_referer(self, monkeypatch, tmp_path):
        src = cse_source([cse_page(["https://cdn.example/miku.png"])])
        monkeypatch.setattr(fetch_mod, "get_source", lambda name, **kw: src)
        out = tmp_path / "run"
        fetch("google", ["hatsune_miku", "rating:general"], 1, out)

        # booru meta tags make no sense to a web search: rating: dropped,
        # underscores become spaces
        assert src.http.calls[0]["params"]["q"] == "hatsune miku"
        files = [p for p in out.iterdir() if p.suffix == ".png"]
        assert len(files) == 1
        assert files[0].name.startswith("google_")
        # the origin host gets the same Referer a browser would send
        assert src.http.session.requests[0]["headers"]["Referer"] == "https://www.google.com/"
        row = json.loads((out / "meta.jsonl").read_text().splitlines()[0])
        assert row["source"] == "google"
        assert row["file"] == files[0].name
        assert row["width"] == 640 and row["height"] == 600


class TestChromeRelay:
    """The macOS last resort: drive the user's own Chrome through AppleScript."""

    @pytest.fixture
    def relay(self, monkeypatch):
        monkeypatch.setattr(google_mod, "chrome_available", lambda: True)

        def install(lines):
            """lines: relay output, i.e. "url<TAB>WxH" per result."""
            calls = []

            def fake_run(script, args, timeout=None):
                calls.append({"script": script, "args": args})
                return lines

            monkeypatch.setattr(google_mod, "run_applescript", fake_run)
            return calls

        return install

    def test_relay_used_only_without_credentials(self, monkeypatch):
        monkeypatch.setattr(google_mod, "chrome_available", lambda: True)
        assert GoogleSource().backend == "chrome"
        # credentials still win: nobody wants a browser window for a key they have
        assert GoogleSource(api_key="k").backend == "serper"
        assert GoogleSource(api_key="k", cx="c").backend == "customsearch"

    def test_parses_links_dedupes_and_says_it_borrows_chrome(self, relay, capsys):
        calls = relay("\n".join([
            "https://cdn.example/a.jpg\t1024x768",
            "https://cdn.example/a.jpg\t1024x768",   # duplicate across pages
            "https://cdn.example/b.png\t640x480",
            "",                                       # blank line
            "not-a-url-without-tab",                  # tolerated: size unknown
        ]))
        posts = GoogleSource().search(["hatsune miku"], 3)
        assert [p.url for p in posts] == ["https://cdn.example/a.jpg",
                                          "https://cdn.example/b.png",
                                          "not-a-url-without-tab"]
        assert (posts[0].width, posts[0].height) == (1024, 768)
        assert (posts[1].width, posts[1].height) == (640, 480)
        assert posts[0].source == "google" and posts[0].tags == ["hatsune miku"]
        assert "borrowing the local Chrome" in capsys.readouterr().out
        url, wanted, pages = calls[0]["args"]
        assert url == "https://www.google.com/search?q=hatsune+miku&tbm=isch"
        # ask for spare links (the min-size/dhash filters eat into them), and
        # for at least one extra page (a first page can come back short)
        assert (wanted, pages) == ("60", "2")

    def test_page_budget_grows_with_the_limit(self, relay):
        calls = relay("\n".join(f"https://cdn.example/{i}.jpg\t900x900"
                                for i in range(320)))
        GoogleSource().search(["kw"], 300)
        # 320 wanted -> four pages of ~80, capped at 6
        assert calls[0]["args"][1:] == ["320", "4"]

    def test_limit_is_respected(self, relay):
        relay("\n".join(f"https://cdn.example/{i}.jpg\t900x900" for i in range(50)))
        assert len(GoogleSource().search(["kw"], 7)) == 7

    def test_empty_page_raises_a_diagnostic(self, relay):
        relay("")
        with pytest.raises(HttpError, match="no image links"):
            GoogleSource().search(["kw"], 5)

    def test_toggle_off_maps_to_the_chrome_menu_hint(self):
        # osascript's exact complaint when the switch is off
        raw = ("36:87: execution error: Google Chrome got an error: Executing "
               "JavaScript through AppleScript is turned off. To turn it on, from "
               "the menu bar, go to View > Developer > Allow JavaScript from Apple "
               "Events. (12)")
        msg = chrome_mod.applescript_error(raw)
        assert msg == CHROME_SETUP_HINT
        assert "视图 > 开发者" in msg and "Apple Events" in msg

    def test_blocked_automation_maps_to_the_privacy_setting(self):
        msg = chrome_mod.applescript_error(
            "execution error: Not authorized to send Apple events to Google Chrome. (-1743)")
        assert "自动化" in msg

    def test_script_placeholders_are_all_filled(self):
        script = google_mod._chrome_script()
        assert "@@" not in script
        # 2x count (waiting for the first payload, then after each page),
        # 3x extract (two reads of page one, one per paged result), 1x more-link
        assert script.count("execute t javascript") == 6
        assert "close w" in script  # the window is closed even on the error path


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_extractor_js_against_a_real_payload_shape(tmp_path):
    """The extractor is the one piece python cannot exercise: run it in node
    against a page shaped like google's (escaped urls, sizes, duplicates,
    thumbnails and non-image links that must not come through)."""
    page = (
        '<script>["https://cdn.example/a.jpg",1024,768],'
        '["https://cdn.example/dup.jpg",800,600],'
        '["https:\\/\\/cdn.example\\/escaped.png\\u003fsig\\u003d1",640,480],'
        '["https://encrypted-tbn0.gstatic.com/images?q=tbn:xyz",300,200],'
        '["https://cdn.example/dup.jpg",800,600],'
        '["https://cdn.example/page.html",100,100],'
        '["ftp://cdn.example/no.jpg",10,10]</script>'
        '<a href="/imgres?imgurl=https%3A%2F%2Fcdn.example%2Fanchor.webp">x</a>'
    )
    (tmp_path / "extract.js").write_text(google_mod._JS_EXTRACT)
    (tmp_path / "page.html").write_text(page)
    (tmp_path / "run.js").write_text(
        "const fs = require('fs');"
        "const html = fs.readFileSync(process.argv[2], 'utf8');"
        "const anchor = /<a href=\"([^\"]*imgurl=[^\"]*)\"/.exec(html);"
        "globalThis.document = {"
        "  documentElement: {innerHTML: html},"
        "  querySelectorAll: (sel) => sel.indexOf('imgurl') >= 0 && anchor"
        "    ? [{getAttribute: (n) => (n === 'href' ? anchor[1] : null)}] : []};"
        "process.stdout.write(eval(fs.readFileSync(process.argv[3], 'utf8')));")
    out = subprocess.run(["node", str(tmp_path / "run.js"),
                          str(tmp_path / "page.html"), str(tmp_path / "extract.js")],
                         capture_output=True, text=True, check=True).stdout
    assert [line for line in out.splitlines() if line.strip()] == [
        "https://cdn.example/a.jpg\t1024x768",
        "https://cdn.example/dup.jpg\t800x600",
        "https://cdn.example/escaped.png?sig=1\t640x480",
        "https://cdn.example/anchor.webp\t0x0",
    ]
