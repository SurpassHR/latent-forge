"""Tests for parallel multi-source fetching with fake sources (no network)."""

import json
import shutil
import threading
import types

import pytest

from ldp import fetch as fetch_mod
from ldp.fetch import count_images, fetch_multi
from ldp.sources.base import Post
from tests.test_filters import make_png

PNG = make_png()
ALT_PNG = make_png(color=(255, 0, 0))


class FakeResponse:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass


class FakeSession:
    def __init__(self, payload_by_url):
        self.payload_by_url = payload_by_url

    def get(self, url, timeout=60, headers=None):
        return FakeResponse(self.payload_by_url[url])


class FakeSource:
    """Mimics a BaseSource: search() returns canned posts, session serves bytes."""

    def __init__(self, name, posts, fail=False, bytes_for=None):
        self.name = name
        self.posts = posts
        self.fail = fail
        self.seen_tag_lists = []
        self._bytes_for = bytes_for or (lambda post: make_png())  # unique per post
        payload = {post.url: self._bytes_for(post) for post in posts}
        self.http = types.SimpleNamespace(session=FakeSession(payload))

    def search(self, tags, limit):
        if self.fail:
            raise RuntimeError("boom")
        self.seen_tag_lists.append(list(tags))
        return self.posts[:limit]


@pytest.fixture
def install_fake_sources(monkeypatch):
    """Patch get_source to serve from a dict of FakeSources."""

    def _install(sources: dict):
        def fake_get_source(name, **kwargs):
            return sources[name]
        monkeypatch.setattr(fetch_mod, "get_source", fake_get_source)
        return sources

    return _install


def post(source, idx, url, md5, tags=("kw",)):
    return Post(id=str(idx), url=url, tags=list(tags), rating="g",
                md5=md5, width=640, height=480, source=source)


class TestFetchMulti:
    def test_parallel_sources_split_limit(self, install_fake_sources, tmp_path):
        install_fake_sources({
            "src_a": FakeSource("src_a", [
                post("src_a", i, f"https://x/{i}.png", f"a{i}") for i in range(3)
            ]),
            "src_b": FakeSource("src_b", [
                post("src_b", i, f"https://y/{i}.png", f"b{i}") for i in range(3)
            ]),
        })
        out = tmp_path / "run"
        fetch_multi(["src_a", "src_b"], ["kw"], 4, out)
        assert count_images(out) == 4  # 2 + 2 even split

    def test_cross_source_duplicate_removed(self, install_fake_sources, tmp_path):
        # both sources serve byte-identical images with the same md5
        shared = make_png()
        install_fake_sources({
            "src_a": FakeSource("src_a", [post("src_a", 0, "https://x/same.png", "dup")],
                                bytes_for=lambda p: shared),
            "src_b": FakeSource("src_b", [post("src_b", 0, "https://y/same.png", "dup")],
                                bytes_for=lambda p: shared),
        })
        out = tmp_path / "run"
        fetch_multi(["src_a", "src_b"], ["kw"], 4, out)
        assert count_images(out) == 1  # deduped across sources

    def test_per_source_tags_map(self, install_fake_sources, tmp_path):
        src_a = FakeSource("src_a", [post("src_a", 0, "https://x/0.png", "a0")])
        src_b = FakeSource("src_b", [post("src_b", 0, "https://y/0.png", "b0")])
        install_fake_sources({"src_a": src_a, "src_b": src_b})
        fetch_multi(["src_a", "src_b"], ["shared"], 2, tmp_path / "run",
                    tags_map={"src_a": ["example_character", "rating:general"],
                              "src_b": ["example character"]})
        assert src_a.seen_tag_lists == [["example_character", "rating:general"]]
        assert src_b.seen_tag_lists == [["example character"]]

    def test_bing_meta_tags_stripped(self, install_fake_sources, tmp_path):
        fake = FakeSource("bing", [post("bing", 0, "https://z/0.png", "z0")])
        monkey_srcs = {"bing": fake}
        install_fake_sources(monkey_srcs)
        fetch_multi(["bing"], ["example_character", "rating:general"], 1, tmp_path / "run")
        assert fake.seen_tag_lists == [["example character"]]  # rating: stripped

    def test_source_failure_isolated(self, install_fake_sources, tmp_path):
        events = []
        install_fake_sources({
            "bad": FakeSource("bad", [], fail=True),
            "good": FakeSource("good", [
                post("good", i, f"https://g/{i}.png", f"g{i}") for i in range(2)
            ]),
        })
        out = tmp_path / "run"
        fetch_multi(["bad", "good"], ["kw"], 4, out, progress=events.append)
        assert count_images(out) == 2  # good source unaffected
        types_ev = [e["type"] for e in events]
        assert "fetch_source_error" in types_ev
        err = next(e for e in events if e["type"] == "fetch_source_error")
        assert err["source"] == "bad"
        # the per-source summary makes a silent zero-yield source visible
        summary = next(e for e in events if e["type"] == "fetch_sources_summary")
        assert summary["counts"] == {"bad": 0, "good": 2}
        assert summary["errors"] == {"bad": "boom"}

    def test_skip_reasons_reported(self, install_fake_sources, tmp_path):
        # rating="e" posts fail the default SFW ratings filter and are the
        # classic invisible-yield trap; fetch_done must say why
        events = []
        install_fake_sources({
            "src_a": FakeSource("src_a", [
                types.SimpleNamespace(id=str(i), url=f"https://x/{i}.png",
                                      tags=["kw"], rating="e", md5=f"e{i}",
                                      width=640, height=480, source="src_a",
                                      ext="png")
                for i in range(3)
            ]),
        })
        out = tmp_path / "run"
        fetch_multi(["src_a"], ["kw"], 2, out, ratings="g,s", progress=events.append)
        assert count_images(out) == 0
        done = next(e for e in events if e["type"] == "fetch_done")
        assert done["kept"] == 0
        assert done["skip_reasons"] == {"rating": 2}  # both candidates failed SFW

    def test_meta_jsonl_written_per_image(self, install_fake_sources, tmp_path):
        install_fake_sources({
            "src_a": FakeSource("src_a", [
                post("src_a", i, f"https://x/{i}.png", f"a{i}") for i in range(2)
            ]),
        })
        out = tmp_path / "run"
        fetch_multi(["src_a"], ["kw"], 2, out)
        rows = [json.loads(l) for l in (out / "meta.jsonl").read_text().splitlines()]
        assert len(rows) == 2
        assert all(r["source"] == "src_a" and r["md5"] for r in rows)


    def test_video_post_saved_without_image_validation(self, install_fake_sources, tmp_path):
        install_fake_sources({
            "src_a": FakeSource("src_a", [
                post("src_a", 0, "https://x/v.webm", "v0"),
                post("src_a", 1, "https://x/i.png", "i1"),
            ]),
        })
        out = tmp_path / "run"
        fetch_multi(["src_a"], ["kw"], 2, out)
        assert (out / "src_a_0.webm").exists()
        assert (out / "src_a_1.png").exists()
        rows = {json.loads(l)["file"]: json.loads(l)
                for l in (out / "meta.jsonl").read_text().splitlines()}
        assert rows["src_a_0.webm"]["media"] == "video"
        assert rows["src_a_1.png"]["media"] == "image"


class TestFaststart:
    def test_remux_moves_moov_front(self, tmp_path):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            pytest.skip("ffmpeg not installed")
        import subprocess
        src = tmp_path / "tail.mp4"
        subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error",
             "-f", "lavfi", "-i", "testsrc=duration=0.3:size=320x240:rate=10",
             "-pix_fmt", "yuv420p", str(src)],
            check=True, capture_output=True)
        assert src.read_bytes().find(b"moov") > src.stat().st_size // 2  # tail by default
        fetch_mod._faststart(src)
        assert src.read_bytes().find(b"moov") < src.stat().st_size // 2  # now front

    def test_webm_skipped(self, tmp_path):
        p = tmp_path / "v.webm"
        p.write_bytes(b"\x00" * 4096)
        fetch_mod._faststart(p)
        assert p.read_bytes() == b"\x00" * 4096  # untouched, container not remuxed


class TestFetchParallelism:
    def test_sources_run_concurrently(self, install_fake_sources, tmp_path, monkeypatch):
        """Two slow sources finish in roughly max(individual), not sum()."""
        import time

        gate = threading.Event()

        class SlowSource(FakeSource):
            def search(self, tags, limit):
                gate.wait(timeout=5)
                return super().search(tags, limit)

        install_fake_sources({
            "s1": SlowSource("s1", [post("s1", 0, "https://x/0.png", "x0")]),
            "s2": SlowSource("s2", [post("s2", 0, "https://y/0.png", "y0")]),
        })
        t = threading.Timer(1.0, gate.set)
        t.start()
        start = time.monotonic()
        fetch_multi(["s1", "s2"], ["kw"], 2, tmp_path / "run")
        elapsed = time.monotonic() - start
        assert elapsed < 3.0  # serial would be ~2s+ per source wait
        assert count_images(tmp_path / "run") == 2
