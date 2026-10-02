"""The gelbooru family without an API key: the chrome-relay route.

The relay is python-orchestrated (one osascript call per page, JSON parsed in
python), so the tests stub run_applescript and assert the orchestration: which
pages get opened in which order, how listing pagination advances, what happens
with CAPTCHA pages, and how posts map onto the Post shape.
"""

import json

import pytest

from ldp.sources import chrome as chrome_mod
from ldp.sources import gelbooru as gelbooru_mod
from ldp.sources.gelbooru import GelbooruSource, Rule34xxxSource
from ldp.sources.base import HttpError


@pytest.fixture
def relay_pages(monkeypatch):
    """Feed canned relay responses; record every (url, js-kind) call."""
    calls = []

    def install(listings, post_rows):
        listing_iter = iter(listings)
        post_iter = iter(post_rows)

        def fake_run(script, args, timeout=None):
            if len(args) < 2:  # the window-close call: no data, just record
                calls.append({"kind": "close", "url": args[0]})
                return ""
            url = args[1]
            kind = "post" if "s=view" in url else "list"
            calls.append({"kind": kind, "url": url})
            if kind == "list":
                return json.dumps(next(listing_iter, []))  # [] = no more results
            return json.dumps(next(post_iter))

        monkeypatch.setattr(chrome_mod, "run_applescript", fake_run)
        monkeypatch.setattr(gelbooru_mod, "run_applescript", fake_run)
        # the conftest fixture disables the relay for every test; re-enable it
        monkeypatch.setattr(gelbooru_mod, "chrome_available", lambda: True)
        return calls

    return install


def listing(*ids):
    """A listing page's post links as the relay's LIST js would report."""
    return [f"https://gelbooru.com/index.php?page=post&s=view&id={i}" for i in ids]


def post_row(post_id, url="https://img4.gelbooru.com/images/aa/bb/x.jpg",
             rating="General", tags=("1girl", "solo"), cf=0):
    return {"url": url, "rating": rating, "tags": list(tags), "cf": cf}


class TestRelayRoute:
    def test_relay_only_without_a_key(self, monkeypatch, relay_pages):
        calls = relay_pages([listing(1)], [post_row(1)])
        # no key -> relay (a "list" call means the chrome route ran)
        GelbooruSource(base_url="https://gelbooru.com").search(["t"], 1)
        assert calls[0]["kind"] == "list"
        # a key wins: nobody wants a browser window for credentials they have
        calls.clear()
        src = GelbooruSource(base_url="https://gelbooru.com", api_key="k",
                             user_id="u")
        monkeypatch.setattr(src.http, "get_json",
                            lambda url, params=None: {"post": []})
        src.search(["t"], 1)
        assert calls == []  # no browser involved

    def test_listing_pagination_and_post_visits(self, relay_pages):
        calls = relay_pages(
            [listing(1, 2), listing(3)],           # two listing pages, then done
            [post_row(i) for i in (1, 2, 3)],
        )
        posts = GelbooruSource(base_url="https://gelbooru.com").search(
            ["landscape"], 3)
        assert [p.id for p in posts] == ["1", "2", "3"]
        kinds = [c["kind"] for c in calls]
        # three listing reads (the third answers "no more results"), one visit
        # per post, and the window is closed at the end
        assert kinds == ["list", "list", "list", "post", "post", "post", "close"]
        # the listing pages walk pid 0 -> 42, posts are visited one by one
        assert "&pid=0" in calls[0]["url"] and "&pid=42" in calls[1]["url"]
        assert "tags=landscape" in calls[0]["url"]
        # every real step happens on the source's own site (the close call
        # records just the prefix)
        steps = [c["url"] for c in calls if c["kind"] != "close"]
        assert all(u.startswith("https://gelbooru.com/") for u in steps)

    def test_post_shape_url_rating_tags(self, relay_pages):
        relay_pages(
            [listing(7)],
            [post_row(7, url="https://img4.gelbooru.com/images/a/b/y.jpeg",
                      rating="Explicit", tags=("hello world", "tag (2)"))],
        )
        posts = GelbooruSource(base_url="https://gelbooru.com").search(["t"], 1)
        assert len(posts) == 1
        assert posts[0].url.endswith(".jpeg")
        assert posts[0].rating == "e"  # normalized to the booru letter
        assert posts[0].tags == ["hello_world", "tag"]  # spaced, count stripped
        assert posts[0].source == "gelbooru"
        assert posts[0].md5 == ""  # computed at download time

    def test_stop_when_a_listing_page_repeats(self, relay_pages):
        # the last page of a short query returns the same links again; the
        # relay must not walk on forever
        calls = relay_pages(
            [listing(1), listing(1)],
            [post_row(1)],
        )
        posts = GelbooruSource(base_url="https://gelbooru.com").search(["t"], 5)
        assert [p.id for p in posts] == ["1"]
        # second listing repeats page one -> stop; then one visit + close
        kinds = [c["kind"] for c in calls]
        assert kinds == ["list", "list", "post", "close"]

    def test_captcha_pages_are_skipped_and_error_when_all_of_them(self, relay_pages):
        calls = relay_pages(
            [listing(1, 2)],
            [post_row(1, cf=1), post_row(2, cf=1)],
        )
        with pytest.raises(HttpError, match="CAPTCHA"):
            GelbooruSource(base_url="https://gelbooru.com").search(["t"], 2)

    def test_broken_post_pages_are_skipped_results_still_flow(self, relay_pages):
        # a transient relay failure on one page costs nothing if later pages work
        relay_pages(
            [listing(1, 2)],
            [{"url": "", "rating": "", "tags": [], "cf": 0}, post_row(2)],
        )
        posts = GelbooruSource(base_url="https://gelbooru.com").search(["t"], 2)
        assert [p.id for p in posts] == ["2"]

    def test_captcha_mixed_with_results(self, relay_pages):
        relay_pages(
            [listing(1, 2)],
            [post_row(1, cf=1), post_row(2)],
        )
        posts = GelbooruSource(base_url="https://rule34.xxx").search(["t"], 2)
        assert [p.id for p in posts] == ["2"]  # the CAPTCHA'd page just skipped

    def test_video_posts_come_through(self, relay_pages):
        relay_pages(
            [listing(5)],
            [post_row(5, url="https://api-cdn-us-mp4.rule34.xxx//images/1/x.mp4?5")],
        )
        posts = Rule34xxxSource().search(["t"], 1)
        assert posts[0].ext == "mp4"

    def test_window_closed_even_when_the_relay_fails(self, monkeypatch):
        closed = []

        def fake_run(script, args, timeout=None):
            if len(args) > 1:  # a step call: (base_url, action_url)
                raise HttpError("boom")
            closed.append(args[0])  # the close script takes only the prefix
            return ""

        monkeypatch.setattr(gelbooru_mod, "run_applescript", fake_run)
        monkeypatch.setattr(gelbooru_mod, "chrome_available", lambda: True)
        with pytest.raises(HttpError, match="boom"):
            GelbooruSource(base_url="https://gelbooru.com").search(["t"], 2)
        assert closed == ["https://gelbooru.com"]

    def test_step_template_carries_one_js_and_window_reuse(self):
        script = GelbooruSource._STEP_TEMPLATE
        filled = chrome_mod.fill_script(script, {"JS": GelbooruSource._JS_LIST})
        assert "@@" not in filled
        assert filled.count("execute t javascript") == 1
        # window reuse: matched by prefix, no new window when one matches
        assert "starts with baseURL" in filled
        assert "make new window" in filled
        close_filled = chrome_mod.fill_script(GelbooruSource._CLOSE_TEMPLATE, {})
        assert "close aWindow" in close_filled


class TestCleanTags:
    def test_counts_spaces_and_duplicates(self):
        clean = GelbooruSource._clean_tags
        assert clean(["hello world (12)", "solo", "solo (3)", "", "1girl"]) == \
            ["hello_world", "solo", "1girl"]
        assert clean([]) == []
        assert clean(["x" * 100]) == []  # junk-length entries dropped
        assert clean(["?", "—"]) == []   # UI noise: no alphanumeric content
