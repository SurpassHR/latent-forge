import json
import sys
import threading

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from tests.test_filters import make_png


class CaptionStub:
    """A minimal OpenAI-compatible caption server (answers GET /v1/models)."""

    def __init__(self, model: str = "joycaption-stub"):
        self.model = model
        self.requests: list[str] = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                stub.requests.append(self.path)
                body = {"data": [{"id": stub.model}]} if self.path.endswith("/models") else {}
                raw = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture(autouse=True)
def no_chrome_relay(monkeypatch):
    """The chrome relay opens real browser windows on macOS — no test may do
    that by accident. Tests of the relay itself re-enable it explicitly."""
    from ldp.sources import chrome, gelbooru, google

    monkeypatch.setattr(chrome, "chrome_available", lambda: False)
    monkeypatch.setattr(google, "chrome_available", lambda: False)
    monkeypatch.setattr(gelbooru, "chrome_available", lambda: False)


@pytest.fixture(autouse=True)
def reset_db_caches():
    """Reset the workspace + global-server DB init caches around every test so
    a test that repoints ``LATENT_FORGE_DATA_DIR`` re-initializes cleanly."""
    from backend import db

    db._INITIALIZED_PATH = None
    db._SERVERS_INITIALIZED_PATH = None
    yield
    db._INITIALIZED_PATH = None
    db._SERVERS_INITIALIZED_PATH = None


@pytest.fixture
def caption_stub():
    stub = CaptionStub()
    try:
        yield stub
    finally:
        stub.close()


@pytest.fixture
def dataset(tmp_path):
    """An existing dataset with 2 items (one captioned, one not)."""
    ds = tmp_path / "dataset" / "demo"
    ds.mkdir(parents=True)
    (ds / "0000.jpg").write_bytes(make_png(color=(10, 20, 30)))
    (ds / "0000.txt").write_text("miku, 1girl, hatsune miku, A teal haired girl.\n")
    (ds / "0001.png").write_bytes(make_png(color=(90, 90, 90)))
    (ds / "0001.txt").write_text("miku, sunset\n")
    (ds / "dataset_info.json").write_text(json.dumps(
        {"images": 2, "trigger": "miku", "captioned": 1, "uncaptioned": 1,
         "from": str(tmp_path / "raw_demo"),
         "cfg": {"name": "demo", "mode": "long", "limit": 4, "ratings": "g,s",
                 "min_size": 512, "trigger": "miku",
                 "safe": "strict",
                 "sources": [{"name": "danbooru",
                              "tags": "hatsune_miku rating:general"}]}}))
    (ds / "items.json").write_text(json.dumps([
        {"file": "0000.jpg", "src": "danbooru_1.jpg",
         "tags": ["1girl", "hatsune miku"], "caption": "A teal haired girl.",
         "captioned": True},
        {"file": "0001.png", "src": "bing_2.png",
         "tags": ["sunset"], "caption": "", "captioned": False},
    ]))
    return ds
