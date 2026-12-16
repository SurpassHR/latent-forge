"""Recover Fizgig previews and LoRA files from a stopped Modal volume."""

from __future__ import annotations

from pathlib import Path
import json
import struct

import server as server_mod


def write_safetensors_stub(path: Path, rank: int = 16, epoch: int = 24):
    header = json.dumps({"__metadata__": {
        "ss_network_dim": str(rank), "ss_epoch": str(epoch),
    }}).encode()
    path.write_bytes(struct.pack("<Q", len(header)) + header)


class FakeModalVolume:
    def __init__(self):
        self.fetched: list[tuple[str, Path]] = []
        self.files = {
            "/mnt/fizgig/output_loras": [
                {"name": "demo.safetensors", "path": "/mnt/fizgig/output_loras/demo.safetensors",
                 "type": "file", "size": 120, "modified": "2026-11-24 02:00"},
                {"name": "demo-000012.safetensors", "path": "/mnt/fizgig/output_loras/demo-000012.safetensors",
                 "type": "file", "size": 120, "modified": "2026-11-24 01:59"},
                {"name": "demo-000011.safetensors", "path": "/mnt/fizgig/output_loras/demo-000011.safetensors",
                 "type": "file", "size": 120, "modified": "2026-11-24 01:55"},
                {"name": "other.safetensors", "path": "/mnt/fizgig/output_loras/other.safetensors",
                 "type": "file", "size": 99, "modified": "2026-11-24 01:54"},
            ],
            "/mnt/fizgig/output_loras/sample": [
                {"name": "demo_e000012_00_20261124020000_1234.png",
                 "path": "/mnt/fizgig/output_loras/sample/demo_e000012_00_20261124020000_1234.png",
                 "type": "file", "size": 50, "modified": "2026-11-24 02:00"},
                {"name": "demo_e000011_00_20261124015500_1234.png",
                 "path": "/mnt/fizgig/output_loras/sample/demo_e000011_00_20261124015500_1234.png",
                 "type": "file", "size": 50, "modified": "2026-11-24 01:55"},
                {"name": "demo_test_e000002_00_x.png",
                 "path": "/mnt/fizgig/output_loras/sample/demo_test_e000002_00_x.png",
                 "type": "file", "size": 50, "modified": "2026-11-24 01:50"},
                {"name": ".previews_demo.json",
                 "path": "/mnt/fizgig/output_loras/sample/.previews_demo.json",
                 "type": "file", "size": 5, "modified": "2026-11-24 02:00"},
            ],
        }

    def list_volume_dir(self, path: str) -> list[dict]:
        return self.files.get(path, [])

    def fetch_volume_file(self, remote: str, target: Path) -> bool:
        self.fetched.append((remote, target))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"artifact")
        return True


def test_recovers_samples_and_final_lora_from_the_volume(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(server_mod, "modal_runtime", FakeModalVolume())
    job = {
        "id": "tq_demo",
        "status": "completed",
        "lora_name": "demo",
        "sample_prompt": "demo, smiling",
        "run": {"output_dir": "/mnt/fizgig/output_loras", "lora": "demo"},
    }
    samples, artifacts = server_mod._recover_job_from_volume(job)
    assert [item["epoch"] for item in samples] == [12, 11]
    assert all(item["path"].startswith("/mnt/fizgig/output_loras/sample/demo_e") for item in samples)
    assert all(Path(tmp_path / "train_samples" / "tq_demo" / item["local"]).is_file() for item in samples)
    assert [item["name"] for item in artifacts] == ["demo.safetensors"]
    assert artifacts[0]["url"] == "/data/train_outputs/tq_demo/demo.safetensors"
    assert (tmp_path / "train_outputs" / "tq_demo" / "demo.safetensors").is_file()


def test_recovery_can_include_checkpoints(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(server_mod, "modal_runtime", FakeModalVolume())
    job = {
        "id": "tq_demo",
        "status": "completed",
        "lora_name": "demo",
        "run": {"output_dir": "/mnt/fizgig/output_loras", "lora": "demo"},
    }
    _samples, artifacts = server_mod._recover_job_from_volume(
        job, include_samples=False, include_checkpoints=True,
    )
    assert [item["name"] for item in artifacts] == [
        "demo.safetensors", "demo-000012.safetensors", "demo-000011.safetensors",
    ]


def test_remove_local_job_outputs_frees_the_job_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    cache = tmp_path / "train_outputs" / "tq_demo"
    cache.mkdir(parents=True)
    (cache / "demo.safetensors").write_bytes(b"artifact")
    assert server_mod._remove_local_job_outputs("tq_demo") == 8
    assert not cache.exists()


def test_recovery_does_not_take_samples_from_a_later_continuation(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(server_mod, "modal_runtime", FakeModalVolume())
    job = {
        "id": "tq_demo",
        "status": "completed",
        "lora_name": "demo",
        "epochs": 11,
        "run": {"output_dir": "/mnt/fizgig/output_loras", "lora": "demo"},
    }
    samples, _artifacts = server_mod._recover_job_from_volume(job)
    assert [item["epoch"] for item in samples] == [11]


def test_artifact_name_includes_rank_and_epoch(tmp_path):
    final = tmp_path / "miku.safetensors"
    write_safetensors_stub(final, rank=16, epoch=24)
    job = {
        "run": {"lora": "miku", "values": {"NETWORK_DIM": "16"}},
        "progress": {"epoch": 24}, "epochs": 24,
    }
    assert server_mod._artifact_filename(final.name, final, job) == "miku_r16_e24.safetensors"
    checkpoint = tmp_path / "miku-000024.safetensors"
    write_safetensors_stub(checkpoint, rank=16, epoch=24)
    assert server_mod._artifact_filename(checkpoint.name, checkpoint, job) == "miku-000024_r16.safetensors"
    assert server_mod._artifact_filename("miku_r16_e24.safetensors", final, job) == "miku_r16_e24.safetensors"


def test_migrate_existing_artifacts_renames_and_updates_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(server_mod, "DATA_DIR", tmp_path)
    artifact = tmp_path / "train_outputs" / "job" / "miku.safetensors"
    artifact.parent.mkdir(parents=True)
    write_safetensors_stub(artifact, rank=16, epoch=12)
    job = {
        "id": "job",
        "run": {"lora": "miku", "values": {"NETWORK_DIM": "16"}},
        "epochs": 12,
        "artifacts": [{
            "name": "miku.safetensors",
            "path": "train_outputs/job/miku.safetensors",
            "size": artifact.stat().st_size,
            "url": "/data/train_outputs/job/miku.safetensors",
        }],
    }
    assert server_mod._migrate_job_artifacts(job) is True
    assert not artifact.exists()
    assert (artifact.parent / "miku_r16_e12.safetensors").is_file()
    assert job["artifacts"][0]["name"] == "miku_r16_e12.safetensors"
    assert job["artifacts"][0]["path"] == "train_outputs/job/miku_r16_e12.safetensors"
