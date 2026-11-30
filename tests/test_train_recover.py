"""'Recover artifacts' must work for a plain Fizgig host, not only Modal."""

import pytest

import server as server_mod


class FakeResponse:
    def __init__(self, payload: bytes):
        self.payload = payload
        self.closed = False

    def iter_content(self, size: int):
        for start in range(0, len(self.payload), size):
            yield self.payload[start:start + size]

    def close(self):
        self.closed = True


class FakeClient:
    def __init__(self, files: dict):
        self.files = files
        self.calls: list[str] = []

    def open_download(self, path: str):
        self.calls.append(path)
        if path not in self.files:
            raise RuntimeError("HTTP 404")
        return FakeResponse(self.files[path])


def test_recovers_the_lora_from_the_fizgig_host(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    client = FakeClient({"/out/gonggong_ill_v2_4.safetensors": b"x" * 64})
    monkeypatch.setattr(server_mod, "_fizgig_client", lambda: client)
    job = {
        "id": "tq_1", "lora_name": "gonggong_ill_v2_4", "epochs": 12,
        "run": {"output_dir": "/out", "lora": "gonggong_ill_v2_4",
                "values": {"NETWORK_DIM": 32}},
    }

    artifacts = server_mod._recover_job_from_fizgig(job)

    assert len(artifacts) == 1
    path = tmp_path / artifacts[0]["path"]
    assert path.is_file() and path.stat().st_size == 64
    assert client.calls == ["/out/gonggong_ill_v2_4.safetensors"]


def test_epochs_that_do_not_exist_are_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(server_mod, "_fizgig_client", lambda: FakeClient({}))
    job = {"id": "tq_2", "epochs": 2,
           "run": {"output_dir": "/out", "lora": "missing"}}

    assert server_mod._recover_job_from_fizgig(job, include_checkpoints=True) == []
