"""The last image of a long caption batch must not stay blank.

The local 8B VLM occasionally degrades after ~60 requests: the tail request
fails all in-request retries (or answers 200 with an empty completion) while a
freshly started server handles the same image fine. The stage therefore ends
with a restart-and-retry pass for whatever is still missing.
"""

import json

import pytest

import server as server_mod
from tests.test_filters import make_png


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(server_mod.manager, "jobs", {})
    monkeypatch.setattr(server_mod.manager, "server", None)
    monkeypatch.setattr(server_mod.manager, "server_refcount", 0)
    return tmp_path


def make_raw(root, names, captions=None):
    d = root / "raw" / "demo"
    d.mkdir(parents=True, exist_ok=True)
    for name in names:
        (d / name).write_bytes(make_png())
    if captions is not None:
        (d / "captions.json").write_text(json.dumps(captions))
    return d


def test_missing_captions_flags_unwritten_and_blank_entries(tmp_path, data_dir):
    d = make_raw(tmp_path, ["a.png", "b.png", "c.png"],
                 {"a.png": {"caption": "ok"}, "b.png": {"caption": "   "}})
    assert server_mod.manager._missing_captions(d) == ["b.png", "c.png"]


def test_blank_rows_are_dropped_so_a_retry_rewrites_them(tmp_path, data_dir):
    d = make_raw(tmp_path, ["a.png", "b.png"],
                 {"a.png": {"caption": "ok"}, "b.png": {"caption": ""}})
    server_mod.manager._drop_blank_captions(d)
    rows = json.loads((d / "captions.json").read_text())
    assert rows == {"a.png": {"caption": "ok"}}


def test_degraded_tail_is_recaptioned_after_a_server_restart(tmp_path, data_dir,
                                                             monkeypatch):
    d = make_raw(tmp_path, ["a.png", "b.png"])
    job = server_mod.Job("t_retry", None, kind="caption", params={"name": "demo"})
    runs = []

    def flaky_caption(raw_dir, base_url, mode="long", overwrite=False,
                      progress=None, **kw):
        runs.append(base_url)
        path = raw_dir / "captions.json"
        caps = json.loads(path.read_text()) if path.exists() and not overwrite else {}
        names = sorted(p.name for p in raw_dir.iterdir() if p.suffix == ".png")
        # the first (degraded) run loses the tail; the fresh one gets it
        for name in (names[:1] if len(runs) == 1 else names):
            caps[name] = {"caption": f"caption {name}", "mode": mode}
        path.write_text(json.dumps(caps))
        return path

    monkeypatch.setattr(server_mod, "caption_dir", flaky_caption)
    started, stopped = [], []
    monkeypatch.setattr(server_mod.manager, "ensure_server",
                        lambda emit=None: started.append(1) or "url-fresh")
    monkeypatch.setattr(server_mod.manager, "release_server",
                        lambda: stopped.append(1))

    url = server_mod.manager._caption_with_fresh_retry(
        job, d, "url-old", mode="long", scheme="style", progress=lambda ev: None)

    assert runs == ["url-old", "url-fresh"]
    assert url == "url-fresh"
    assert started and stopped            # the old process was recycled
    assert server_mod.manager._missing_captions(d) == []
    assert any("重启本地打标服务" in str(ev.get("message")) for ev in job.events)


def test_no_restart_when_the_batch_is_complete(tmp_path, data_dir, monkeypatch):
    d = make_raw(tmp_path, ["a.png"])
    job = server_mod.Job("t_ok", None, kind="caption", params={"name": "demo"})

    def caption(raw_dir, base_url, mode="long", overwrite=False, progress=None, **kw):
        path = raw_dir / "captions.json"
        path.write_text(json.dumps({"a.png": {"caption": "fine"}}))
        return path

    monkeypatch.setattr(server_mod, "caption_dir", caption)
    monkeypatch.setattr(server_mod.manager, "ensure_server",
                        lambda emit=None: pytest.fail("should not restart"))
    monkeypatch.setattr(server_mod.manager, "release_server", lambda: None)

    url = server_mod.manager._caption_with_fresh_retry(
        job, d, "url-old", mode="long", scheme="", progress=None)
    assert url == "url-old"
    assert server_mod.manager._missing_captions(d) == []


def test_reusing_a_running_server_takes_a_reference(monkeypatch, caption_stub):
    """Two jobs on one warm server: the first to finish must not stop it."""
    monkeypatch.setattr(server_mod, "DEFAULT_SERVER_URL", caption_stub.url)
    manager = server_mod.manager
    assert manager.ensure_server() == caption_stub.url
    assert manager.ensure_server() == caption_stub.url
    assert manager.server_refcount == 2
    manager.release_server()
    assert manager.server_refcount == 1


def test_retry_does_not_recycle_a_server_another_job_holds(tmp_path, data_dir,
                                                           monkeypatch):
    d = make_raw(tmp_path, ["a.png"])
    job = server_mod.Job("t_shared", None, kind="caption", params={"name": "demo"})
    runs = []

    def half_caption(raw_dir, base_url, mode="long", overwrite=False,
                     progress=None, **kw):
        runs.append(base_url)
        if len(runs) > 1:
            (raw_dir / "captions.json").write_text(
                json.dumps({"a.png": {"caption": "finally"}}))
        return raw_dir / "captions.json"

    monkeypatch.setattr(server_mod, "caption_dir", half_caption)
    monkeypatch.setattr(server_mod.manager, "server_refcount", 2)
    monkeypatch.setattr(server_mod.manager, "release_server",
                        lambda: pytest.fail("must not release a shared server"))
    monkeypatch.setattr(server_mod.manager, "ensure_server",
                        lambda emit=None: pytest.fail("must not restart"))

    url = server_mod.manager._caption_with_fresh_retry(
        job, d, "url-shared", mode="long", scheme="", progress=None)
    assert url == "url-shared"
    assert runs == ["url-shared", "url-shared"]
    assert server_mod.manager._missing_captions(d) == []
