"""Unit tests for colab_fizgig bootstrap and ColabRuntime Fizgig lifecycle."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import colab_fizgig
from colab_fizgig import bootstrap
from ldp import colab_runtime


def _make_fake_cli(tmp_path: Path, name: str = "colab") -> Path:
    cli = tmp_path / name
    cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    cli.chmod(0o755)
    return cli


def test_bundled_patches_exist() -> None:
    p_refs, p_hf = colab_fizgig.patch_files()
    assert p_refs.is_file() and p_refs.stat().st_size > 100
    assert p_hf.is_file() and p_hf.stat().st_size > 100
    assert colab_fizgig.bootstrap_file().is_file()


def test_resolve_cache_roots_drive_and_local_fallback(tmp_path: Path) -> None:
    local_cache = tmp_path / "local-cache"
    missing_drive = tmp_path / "unmounted" / "MyDrive" / "fizgig_cache"

    models_fb, hf_fb, using_drive_fb = bootstrap.resolve_cache_roots(
        drive_cache_dir=missing_drive,
        local_cache_dir=local_cache,
    )
    assert using_drive_fb is False
    assert models_fb == local_cache / "models"
    assert hf_fb == local_cache
    assert (local_cache / "huggingface").is_dir()
    assert (local_cache / "insightface").is_dir()

    my_drive = tmp_path / "drive" / "MyDrive"
    my_drive.mkdir(parents=True)
    drive_cache = my_drive / "fizgig_cache"
    models_drv, hf_drv, using_drive = bootstrap.resolve_cache_roots(
        drive_cache_dir=drive_cache,
        local_cache_dir=local_cache,
    )
    assert using_drive is True
    assert models_drv == drive_cache / "models"
    assert hf_drv == drive_cache
    assert (drive_cache / "models").is_dir()
    assert (drive_cache / "huggingface").is_dir()


def test_prepare_workspace_and_runtime_env(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    src = tmp_path / "src"
    my_drive = tmp_path / "drive" / "MyDrive"
    my_drive.mkdir(parents=True)
    drive_cache = my_drive / "fizgig_cache"
    local_cache = tmp_path / "local-cache"

    prefs, models_root, hf_root, using_drive = bootstrap.prepare_workspace(
        workspace=ws,
        source=src,
        drive_cache_dir=drive_cache,
        local_cache_dir=local_cache,
    )
    assert using_drive is True
    assert models_root == drive_cache / "models"
    assert (ws / "models").is_symlink()
    assert (ws / "models").resolve() == models_root.resolve()
    assert (src / "user_data" / "models").is_symlink()
    assert (src / "user_data" / "models").resolve() == models_root.resolve()
    assert prefs["lora_output_dir"] == str(ws / "output_loras")
    assert prefs["input_dataset_dir"] == str(ws / "datasets")
    assert (ws / "user_data" / "prefs.json").is_file()

    env = bootstrap.runtime_env(workspace=ws, source=src, hf_cache_root=hf_root, base={})
    assert env["HF_HOME"] == str(drive_cache / "huggingface")
    assert env["HF_HUB_CACHE"] == str(drive_cache / "huggingface" / "hub")
    assert env["INSIGHTFACE_HOME"] == str(drive_cache / "insightface")
    assert env["TORCHINDUCTOR_CACHE_DIR"] == str(ws / "cache" / "torchinductor")
    assert env["TRITON_CACHE_DIR"] == str(ws / "cache" / "triton")
    assert env["FIZGIG_HOME"] == str(ws)


def test_command_builders_drive_and_ssh_tunnel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli = _make_fake_cli(tmp_path)
    key = tmp_path / "id_ed25519"
    key.write_text("DUMMY-KEY\n", encoding="utf-8")

    cfg = {
        "cli_resolved": str(cli),
        "session_name": "fz-colab",
        "auth_mode": "oauth2",
        "local_port": 18082,
        "remote_port": 8081,
        "ssh_identity": str(key),
    }

    assert colab_runtime.build_drivemount_command(cfg) == [
        str(cli), "--auth", "oauth2", "drivemount", "-s", "fz-colab", "/content/drive"
    ]
    assert colab_runtime.build_upload_command(cfg, "/tmp/a.py", "/opt/a.py") == [
        str(cli), "--auth", "oauth2", "upload", "-s", "fz-colab", "/tmp/a.py", "/opt/a.py"
    ]

    monkeypatch.setattr(colab_runtime.shutil, "which", lambda name: "/usr/bin/ssh" if name == "ssh" else None)
    tunnel = colab_runtime.build_ssh_tunnel_command(cfg)
    assert tunnel[0] == "/usr/bin/ssh"
    assert "127.0.0.1:18082:127.0.0.1:8081" in tunnel
    assert any("ProxyCommand=" in part and "--proxy-mode" in part for part in tunnel)
    assert "root@colab-runtime" in tunnel

    with pytest.raises(colab_runtime.ColabRuntimeError):
        colab_runtime.build_ssh_tunnel_command({**cfg, "ssh_identity": str(tmp_path / "missing")})


def test_colab_runtime_fizgig_lifecycle_and_queue_hold(tmp_path: Path) -> None:
    cli = _make_fake_cli(tmp_path)
    state_dir = tmp_path / "rt"
    state_dir.mkdir()
    now = [2000.0]
    steps: list[str] = []
    queue_state = {"busy": True}

    class DummyTunnel:
        def __init__(self) -> None:
            self.terminated = False

        def poll(self):
            return 0 if self.terminated else None

        def terminate(self) -> None:
            self.terminated = True

    tunnel = DummyTunnel()
    probe_payload = {
        "device": "NVIDIA L4",
        "gpu_name": "NVIDIA L4",
        "vram_total_mb": 23034,
        "vram_used_mb": 512,
        "ram_total_mb": 53000,
        "ram_used_mb": 1200,
    }
    cfg = {
        "cli_resolved": str(cli),
        "session_name": "lf-fz",
        "accelerator": "L4",
        "auth_mode": "oauth2",
        "auto_stop": True,
        "idle_timeout_minutes": 5,
        "startup_timeout_seconds": 60,
        "fizgig_enabled": True,
        "local_port": 18082,
        "remote_port": 8081,
        "drive_mount": True,
        "drive_cache_dir": "/content/drive/MyDrive/fizgig_cache",
    }

    rt = colab_runtime.ColabRuntime(
        lambda: state_dir,
        config_getter=lambda: cfg,
        queue_summary=lambda: {"jobs": [{"id": "j1", "status": "running"}]} if queue_state["busy"] else {"jobs": []},
        hf_token_getter=lambda: "hf_supersecret_token_value_12345",
        create_session=lambda c, on_line: (steps.append("new"), (0, "ok"))[1],
        probe_session=lambda c: (steps.append("probe"), (0, "LATENT_FORGE_COLAB_PROBE:" + json.dumps(probe_payload)))[1],
        mount_drive=lambda c, on_line: (steps.append("drive"), (0, "mounted"))[1],
        bootstrap_fizgig=lambda c, on_line: (steps.append("bootstrap"), (0, "ok"))[1],
        sync_hf_token=lambda c, tok: (steps.append("hf_tok"), (0, "ok"))[1],
        start_fizgig_service=lambda c, on_line: (steps.append("serve"), (0, "launched"))[1],
        open_tunnel=lambda c, on_line: (steps.append("tunnel"), tunnel)[1],
        probe_fizgig=lambda url: (steps.append("probe_fz"), (True, "ok"))[1],
        stop_session=lambda c: (steps.append("stop"), (0, "stopped"))[1],
        get_usage=lambda c: (0, "Current balance: 99.00 compute units\nUsage rate: 1.71/hr\nActive assignments: 1"),
        get_url=lambda c: (0, "https://colab.research.google.com/notebooks/empty.ipynb"),
        clock=lambda: now[0],
        autostart=False,
        probe_interval=0.02,
    )

    rt.start(wait=True)
    st = rt.status()
    assert st["phase"] == "ready"
    assert st["fizgig_enabled"] is True
    assert st["fizgig_ready"] is True
    assert st["fizgig_url"] == "http://127.0.0.1:18082"
    assert st["drive_mounted"] is True
    assert steps == ["new", "probe", "drive", "bootstrap", "hf_tok", "serve", "tunnel", "probe_fz"]
    assert "hf_supersecret_token_value_12345" not in json.dumps(st)

    # Queue busy prevents auto-stop even after idle timeout passes
    now[0] += 600.0
    rt.auto_tick(wait=True)
    assert rt.status()["phase"] == "ready"

    # Once queue drains and idle window passes, auto-stop tears down tunnel + stops Colab
    queue_state["busy"] = False
    now[0] += 600.0
    rt.auto_tick(wait=True)
    st_done = rt.status()
    assert st_done["phase"] == "stopped"
    assert st_done["fizgig_ready"] is False
    assert st_done["fizgig_url"] == ""
    assert st_done["drive_mounted"] is False
    assert tunnel.terminated is True
    assert "stop" in steps
