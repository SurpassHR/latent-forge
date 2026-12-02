"""The log stream must not wake a Modal container that has nothing to do."""

import pytest
from fastapi.testclient import TestClient

import server as server_mod


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(server_mod, "_FIZGIG_PAYLOAD_CACHE",
                        {"at": 0.0, "url": "", "payload": None})
    return TestClient(server_mod.app)


def test_idle_run_stream_never_calls_fizgig(client, monkeypatch):
    def boom():
        raise AssertionError("idle polling must not touch Fizgig")

    monkeypatch.setattr(server_mod, "_fizgig_client", boom)

    response = client.get("/api/fizgig/run?since=0")

    assert response.status_code == 200
    assert response.json() == {"run": None, "logs": [], "next": 0}


def test_payload_cache_avoids_a_second_fan_out(client, monkeypatch):
    calls = []

    class FakeClient:
        def schema(self):
            calls.append("schema")
            return {"families": []}

        def stats(self):
            return {"device_name": "NVIDIA L4"}

        def run(self):
            return {"state": "idle"}

        def datasets(self):
            return {"datasets": []}

        def outputs(self):
            return {"runs": []}

    monkeypatch.setattr(server_mod, "_fizgig_client", lambda: FakeClient())
    server_mod.save_config(server_mod.DATA_DIR, {"url": "https://x--modal-fizgig.modal.run"})

    first = client.get("/api/fizgig")
    second = client.get("/api/fizgig")

    assert first.status_code == 200 and second.status_code == 200
    assert calls == ["schema"]          # the second read came from the 20s cache
