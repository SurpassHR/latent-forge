"""Empty t2i datasets: create first, then collect or import inside the dataset."""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import server as server_mod


def png(width=800, height=1000, color=(30, 60, 90)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    return TestClient(server_mod.app)


def test_create_empty_t2i_then_import_into_it(client):
    r = client.post("/api/datasets", json={"name": "fresh", "type": "t2i", "trigger": "miku"})
    assert r.status_code == 200, r.text
    created = r.json()
    assert created["type"] == "t2i" and created["empty"] is True
    assert (server_mod.DATA_DIR / "raw" / "fresh" / "t2i.json").is_file()

    cards = client.get("/api/datasets").json()
    card = next(item for item in cards if item["name"] == "fresh")
    assert card["type"] == "t2i" and card["empty"] is True

    files = [
        ("files", ("0000.png", png(), "image/png")),
        ("files", ("0000.txt", b"miku, a girl\n", "text/plain")),
    ]
    r = client.post("/api/datasets/fresh/import/upload", files=files)
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 1

    detail = client.get("/api/datasets/fresh").json()
    assert detail["type"] == "t2i"
    assert detail["built"] is True
    assert len(detail["items"]) == 1
    assert detail["items"][0]["captioned"] is True


def test_create_empty_t2i_rejects_duplicate(client):
    assert client.post("/api/datasets", json={"name": "fresh", "type": "t2i"}).status_code == 200
    assert client.post("/api/datasets", json={"name": "fresh", "type": "t2i"}).status_code == 409


def test_delete_empty_t2i(client):
    assert client.post("/api/datasets", json={"name": "fresh", "type": "t2i"}).status_code == 200
    r = client.delete("/api/datasets/fresh")
    assert r.status_code == 200, r.text
    assert not (server_mod.DATA_DIR / "raw" / "fresh").exists()
