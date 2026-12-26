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


def test_colab_runtime_adopts_orphan_assignment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    import sys

    cli = tmp_path / "colab"
    cli.write_text(f"#!{sys.executable}\nimport sys\nsys.exit(0)\n", encoding="utf-8")
    cli.chmod(0o755)
    state_dir = tmp_path / "rt"
    state_dir.mkdir()
    cfg = {
        "cli_path": str(cli),
        "session_name": "latent-forge",
        "accelerator": "L4",
        "auth_mode": "oauth2",
        "startup_timeout_seconds": 60,
        "auto_stop": True,
        "idle_timeout_minutes": 60,
    }
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(
            cmd,
            0,
            'LATENT_FORGE_COLAB_ADOPT:{"ok": true, "endpoint": "gpu-l4-s-abc", "name": "latent-forge", "accelerator": "L4"}\n',
            "",
        )

    monkeypatch.setattr(colab_runtime.subprocess, "run", fake_run)
    rt = colab_runtime.ColabRuntime(
        lambda: state_dir,
        config_getter=lambda: cfg,
        autostart=False,
    )
    monkeypatch.setattr(rt, "refresh_sessions", lambda: {"active_sessions": []})
    res = rt.adopt_session("gpu-l4-s-abc")
    assert res == {
        "ok": True,
        "endpoint": "gpu-l4-s-abc",
        "name": "latent-forge",
        "accelerator": "L4",
    }
    assert len(calls) == 1
    assert calls[0][0] == sys.executable
    assert calls[0][1] == "-c"
    assert "gpu-l4-s-abc" in calls[0]
    assert "latent-forge" in calls[0]

    with pytest.raises(colab_runtime.ColabRuntimeError):
        rt.adopt_session("../not-valid")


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


def test_legacy_colab_fizgig_migrates_to_standalone_fizgig_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend import db
    from backend.services import colab_manager, server_service

    monkeypatch.setenv("LATENT_FORGE_DATA_DIR", str(tmp_path / "data"))
    db._INITIALIZED_PATH = None
    db._SERVERS_INITIALIZED_PATH = None
    db.init_db(force=True)
    db.init_servers_db(force=True)
    try:
        # Simulate a legacy Colab server row with fizgig_enabled=true in the
        # global server registry (servers are workspace-shared now).
        with db.get_server_conn() as conn:
            conn.execute(
                """
                INSERT INTO servers (
                    id, kind, name, url, status, active, gpu, auto_stop_idle,
                    token_set, config_json, created_at
                ) VALUES (?, 'colab', ?, ?, 'offline', 0, 'A100-40GB', 1, 0, ?, 1000)
                """,
                (
                    "srv-colab-legacy1",
                    "My Colab A100",
                    "http://127.0.0.1:18099",
                    json.dumps(
                        {
                            "session_name": "fz-a100",
                            "accelerator": "A100-40GB",
                            "fizgig_enabled": True,
                            "local_port": 18099,
                            "remote_port": 8081,
                            "drive_mount": True,
                            "drive_cache_dir": "/content/drive/MyDrive/my_cache",
                            "model_families": "moss_image",
                        }
                    ),
                ),
            )

        # Re-run the servers migration -> idempotent split of Colab Fizgig into
        # a standalone fizgig row (servers live in the global registry now).
        db.init_servers_db(force=True)
        servers = server_service.list_servers()
        colab_row = next(s for s in servers if s["id"] == "srv-colab-legacy1")
        assert colab_row["config"]["fizgig_enabled"] is False

        linked_fz = [
            s
            for s in servers
            if s["kind"] == "fizgig"
            and (s.get("config") or {}).get("colab_fizgig", {}).get("colab_server_id")
            == "srv-colab-legacy1"
        ]
        assert len(linked_fz) == 1
        fz = linked_fz[0]
        assert fz["url"] == "http://127.0.0.1:18099"
        assert fz["config"]["launcher_mode"] == "colab"
        assert fz["config"]["colab_fizgig"]["drive_cache_dir"] == "/content/drive/MyDrive/my_cache"
        assert fz["runtime"]["colabServerId"] == "srv-colab-legacy1"
        assert fz["runtime"]["fizgigEnabled"] is True

        # Training lookup resolves linked Colab compute row from standalone Fizgig ID
        resolved = colab_manager.find_colab_server_for_training(fz["id"])
        assert resolved is not None and resolved["id"] == "srv-colab-legacy1"
        resolved_cfg = colab_manager.resolve_colab_config(resolved)
        assert resolved_cfg["fizgig_enabled"] is True
        assert resolved_cfg["local_port"] == 18099
        assert resolved_cfg["drive_cache_dir"] == "/content/drive/MyDrive/my_cache"

        # Running the migration again must not duplicate the migrated Fizgig entry
        db.init_servers_db(force=True)
        linked_fz_after = [
            s
            for s in server_service.list_servers()
            if s["kind"] == "fizgig"
            and (s.get("config") or {}).get("colab_fizgig", {}).get("colab_server_id")
            == "srv-colab-legacy1"
        ]
        assert len(linked_fz_after) == 1
    finally:
        db._INITIALIZED_PATH = None
        db._SERVERS_INITIALIZED_PATH = None


def test_filter_requirements_strips_inline_comments_and_normalizes(tmp_path: Path) -> None:
    req = tmp_path / "requirements.txt"
    req.write_text(
        "\n".join(
            [
                "# full line comment",
                "huggingface-hub==0.34.3",
                "hf_xet>=1.0 # Xet-backed repos transfer much faster",
                "packaging==25.0 # Explicit — used for Version parsing",
                "psutil>=5.9\t# system-RAM checks",
                "nvidia-ml-py>=12.0 # fast GPU VRAM reads",
                "colorama; sys_platform == 'win32' # windows only",
                "torch>=2.5 # should skip when torch present",
                "git+https://example.com/pkg.git#egg=mypkg # keep egg fragment",
                "--extra-index-url https://example.com/simple",
            ]
        ),
        encoding="utf-8",
    )
    pkgs = bootstrap._filter_requirements(req, skip_torch=True)
    assert pkgs == [
        "huggingface-hub==0.34.3",
        "hf_xet>=1.0",
        "packaging==25.0",
        "psutil>=5.9",
        "nvidia-ml-py>=12.0",
        "git+https://example.com/pkg.git#egg=mypkg",
    ]
    # Also ensure no '#' comment leaks into any requirement line
    for item in pkgs[:-1]:
        assert "#" not in item


def test_setup_fizgig_pulls_upstream_without_patches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    assert bootstrap.PATCH_NAMES == ()
    assert bootstrap.FIZGIG_COMMIT == "b60745b77a890e0ee566161b6f9f3664c511d76f"

    origin = tmp_path / "origin"
    origin.mkdir()
    git_env = {
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "HOME": str(tmp_path),
    }

    def git(cwd: Path, *args: str) -> str:
        return subprocess.check_output(
            ["git", *args], cwd=cwd, env=git_env, text=True
        ).strip()

    git(origin, "init", "-b", "main")
    (origin / "server.py").write_text("v1\n", encoding="utf-8")
    git(origin, "add", ".")
    git(origin, "commit", "-m", "v1")

    clone = tmp_path / "clone"
    git(tmp_path, "clone", "--depth", "1", f"file://{origin}", str(clone))
    # Simulate an old locally patched clone (modified tracked file + untracked added file)
    (clone / "server.py").write_text("v1-patched\n", encoding="utf-8")
    (clone / "hf_upload.py").write_text("old-untracked\n", encoding="utf-8")
    (clone / "user_data").mkdir()
    (clone / "user_data" / "keep.txt").write_text("keep\n", encoding="utf-8")

    # Upstream advances with the merged patches
    (origin / "server.py").write_text("v2\n", encoding="utf-8")
    (origin / "hf_upload.py").write_text("v2-upstream\n", encoding="utf-8")
    git(origin, "add", ".")
    git(origin, "commit", "-m", "v2")
    new_head = git(origin, "rev-parse", "HEAD")

    monkeypatch.setattr(bootstrap, "FIZGIG_COMMIT", new_head)
    monkeypatch.setattr(bootstrap, "FIZGIG_REF", "main")
    bootstrap.setup_fizgig(source=clone, install_deps=False)

    assert git(clone, "rev-parse", "HEAD") == new_head
    assert (clone / "server.py").read_text(encoding="utf-8") == "v2\n"
    assert (clone / "hf_upload.py").read_text(encoding="utf-8") == "v2-upstream\n"
    assert (clone / "user_data" / "keep.txt").read_text(encoding="utf-8") == "keep\n"


def test_start_fizgig_service_uses_replace_without_pkill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    captured: list[list[str]] = []
    cli = _make_fake_cli(tmp_path)
    cfg = {
        "cli_resolved": str(cli),
        "session_name": "lf-fz",
        "auth_mode": "oauth2",
        "remote_port": 8081,
        "local_port": 18082,
        "drive_mount": True,
        "drive_cache_dir": "/content/drive/MyDrive/fizgig_cache",
    }
    rt = colab_runtime.ColabRuntime(lambda: tmp_path, config_getter=lambda: cfg, autostart=False)
    monkeypatch.setattr(
        rt,
        "_stream_command",
        lambda cmd, on_line, timeout=60: (captured.append(cmd), (0, "FIZGIG_LAUNCHED"))[1],
    )

    code, out = rt._run_start_fizgig_service(cfg, lambda _msg: None)
    assert code == 0 and out == "FIZGIG_LAUNCHED"
    assert len(captured) == 1
    remote_cmd = captured[0][-1]
    assert "pkill" not in remote_cmd
    assert "--replace" in remote_cmd
    assert "close_fds=True" in remote_cmd
    assert "start_new_session=True" in remote_cmd

    ws = tmp_path / "ws"
    ws.mkdir()
    bootstrap._stop_previous_serve(ws)
    assert (ws / "fizgig_server.pid").read_text(encoding="utf-8").strip() == str(os.getpid())


def test_stream_command_times_out_when_stdout_silent(tmp_path: Path) -> None:
    import sys

    rt = colab_runtime.ColabRuntime(lambda: tmp_path, config_getter=lambda: {}, autostart=False)
    lines: list[str] = []
    with pytest.raises(colab_runtime.ColabRuntimeError, match="超时"):
        rt._stream_command(
            [sys.executable, "-c", "import time; print('LAUNCHED', flush=True); time.sleep(10)"],
            on_line=lines.append,
            timeout=0.6,
        )
    assert lines == ["LAUNCHED"]


def test_stop_worker_refreshes_active_sessions(tmp_path: Path) -> None:
    cli = _make_fake_cli(tmp_path)
    state_dir = tmp_path / "rt"
    state_dir.mkdir()
    cfg = {
        "cli_resolved": str(cli),
        "session_name": "lf-fz",
        "accelerator": "L4",
        "auth_mode": "oauth2",
    }
    listed = {"calls": 0}
    rt = colab_runtime.ColabRuntime(
        lambda: state_dir,
        config_getter=lambda: cfg,
        stop_session=lambda c: (0, "stopped"),
        list_sessions=lambda c: (listed.__setitem__("calls", listed["calls"] + 1), (0, "No active sessions"))[1],
        get_usage=lambda c: (0, "Current balance: 198.00 compute units\nUsage rate: 0.00/hr\nActive assignments: 0"),
        autostart=False,
    )
    rt._active_sessions = ["[lf-fz] gpu-l4 | Hardware: L4"]
    rt._stop_worker()
    st = rt.status()
    assert listed["calls"] == 1
    assert st["active_sessions"] == []
    assert st["usage_info"]["active_assignments"] == 0


def test_stream_command_waits_for_drive_auth_confirmation(tmp_path: Path) -> None:
    import sys
    import threading

    rt = colab_runtime.ColabRuntime(lambda: tmp_path, config_getter=lambda: {}, autostart=False)
    lines: list[str] = []
    prompted = threading.Event()

    def _on_prompt() -> None:
        rt._drive_auth_waiting = True
        prompted.set()

    def _confirm_later() -> None:
        assert prompted.wait(timeout=3.0)
        assert rt.confirm_drive_auth() is True

    script = (
        "import sys; "
        "sys.stdout.write('Press Enter after you have granted access... '); "
        "sys.stdout.flush(); "
        "sys.stdin.readline(); "
        "print('DRIVE_AUTH_RESUMED', flush=True)"
    )
    t = threading.Thread(target=_confirm_later, daemon=True)
    t.start()
    code, out = rt._stream_command(
        [sys.executable, "-c", script],
        on_line=lines.append,
        timeout=5.0,
        stdin_pipe=True,
        interactive_prompt="press enter after you have granted access",
        on_prompt=_on_prompt,
    )
    t.join(timeout=2.0)
    assert code == 0
    assert "DRIVE_AUTH_RESUMED" in out
    assert rt._drive_auth_waiting is False


def test_resolve_hf_token_safe_uses_studio_token(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.services import colab_manager, training_service

    monkeypatch.setattr(
        training_service,
        "get_hf_download_token",
        lambda: "  hf_test_token_dummy_12345  ",
    )
    assert colab_manager._resolve_hf_token_safe() == "hf_test_token_dummy_12345"


def test_colab_runtime_keepalive_blocks_idle_auto_stop_and_persists(tmp_path: Path) -> None:
    cli = _make_fake_cli(tmp_path)
    state_dir = tmp_path / "rt"
    state_dir.mkdir()
    now = [3000.0]
    stops: list[str] = []
    probe_payload = {
        "device": "NVIDIA L4",
        "gpu_name": "NVIDIA L4",
        "vram_total_mb": 23034,
        "vram_used_mb": 512,
    }
    cfg = {
        "cli_resolved": str(cli),
        "session_name": "lf-keepalive",
        "accelerator": "L4",
        "auth_mode": "oauth2",
        "auto_stop": True,
        "idle_timeout_minutes": 5,
        "startup_timeout_seconds": 60,
        "fizgig_enabled": False,
    }

    def make_runtime() -> colab_runtime.ColabRuntime:
        return colab_runtime.ColabRuntime(
            lambda: state_dir,
            config_getter=lambda: cfg,
            create_session=lambda c, on_line: (0, "ok"),
            probe_session=lambda c: (
                0,
                "LATENT_FORGE_COLAB_PROBE:" + json.dumps(probe_payload),
            ),
            get_url=lambda c: (0, "https://colab.research.google.com/notebooks/empty.ipynb"),
            get_usage=lambda c: (
                0,
                "Current balance: 10.00 compute units\nUsage rate: 0.00/hr\nActive assignments: 1",
            ),
            stop_session=lambda c: (stops.append("stop"), (0, "stopped"))[1],
            clock=lambda: now[0],
            autostart=False,
            probe_interval=0.02,
        )

    rt = make_runtime()
    rt.start(wait=True)
    assert rt.status()["phase"] == "ready"

    st = rt.set_keepalive(True, "手动停止任务后保留 Colab")
    assert st["keepalive"] is True
    assert st["auto_release_blocked"] is True
    assert st["auto_stop_wait"] is None
    persisted = json.loads((state_dir / colab_runtime.STATE_FILE).read_text(encoding="utf-8"))
    assert persisted["keepalive"] is True

    now[0] += 600.0
    rt.auto_tick(wait=True)
    assert rt.status()["phase"] == "ready"
    assert stops == []

    # A fresh runtime instance must still honour the persisted keepalive flag.
    rt2 = make_runtime()
    assert rt2.status()["keepalive"] is True
    now[0] += 600.0
    rt2.auto_tick(wait=True)
    assert rt2.status()["phase"] == "ready"
    assert stops == []

    rt2.set_keepalive(False)
    rt2.auto_tick(wait=True)
    assert rt2.status()["phase"] == "stopped"
    assert stops == ["stop"]


def test_download_models_training_only_skips_krea2_tools_and_caption_clip(
    tmp_path: Path,
) -> None:
    import json as _json

    assert bootstrap.DEFAULT_FAMILIES == "moss_image"
    assert colab_runtime.DEFAULT_MODEL_FAMILIES == "moss_image"
    src = tmp_path / "src"
    (src / "src" / "fizgig" / "families").mkdir(parents=True)
    (src / "src" / "fizgig" / "scripts").mkdir(parents=True)
    (src / "src" / "fizgig" / "__init__.py").write_text("", encoding="utf-8")
    (src / "src" / "fizgig" / "families" / "__init__.py").write_text("", encoding="utf-8")
    (src / "src" / "fizgig" / "scripts" / "__init__.py").write_text("", encoding="utf-8")
    (src / "src" / "fizgig" / "families" / "registry.py").write_text(
        "\n".join(
            [
                "from types import SimpleNamespace",
                "class MF:",
                "    def __init__(self, pref_key, required=True, role=''):",
                "        self.pref_key = pref_key",
                "        self.required = required",
                "        self.role = role",
                "FAMILIES = {",
                "    'moss_image': SimpleNamespace(model_files=(",
                "        MF('moss_image_dit', True, 'dit'),",
                "        MF('moss_image_vae', True, 'vae'),",
                "        MF('moss_image_text_encoder', True, 'text_encoder'),",
                "        MF('moss_image_sft_dit', True, 'preview_dit'),",
                "        MF('moss_image_turbo_lora', False, 'speed_lora'),",
                "        MF('moss_image_sft_look_lora', False, 'look_lora'),",
                "    )),",
                "}",
            ]
        ),
        encoding="utf-8",
    )
    (src / "src" / "fizgig" / "scripts" / "fetch_models.py").write_text(
        "\n".join(
            [
                "import json, os",
                "class Weight:",
                "    def __init__(self, pref_key, filename):",
                "        self.pref_key = pref_key",
                "        self.filename = filename",
                "class Strangers:",
                "    pass",
                "_CAPTION_TE = Weight('krea2_text_encoder', 'qwen3vl_4b_fp8_scaled.safetensors')",
                "FAMILIES = {",
                "    'moss_image': [",
                "        Weight('moss_image_dit', 'moss_image_base_bf16.safetensors'),",
                "        Weight('moss_image_vae', 'flux2-vae_small.safetensors'),",
                "        Weight('moss_image_text_encoder', 'qwen3.5_9b_bf16.safetensors'),",
                "        Weight('moss_image_sft_dit', 'moss_image_sft_int8_convrot.safetensors'),",
                "        Weight('moss_image_turbo_lora', '8-steps-dmd-lora.safetensors'),",
                "        Weight('moss_image_sft_look_lora', 'moss_image_sft_look_lora.safetensors'),",
                "        Weight('krea2_text_encoder', 'qwen3vl_4b_fp8_scaled.safetensors'),",
                "        Strangers(),",
                "    ],",
                "    'krea2': [Weight('krea2_text_encoder', 'qwen3vl_4b_fp8_scaled.safetensors')],",
                "    'tools': [],",
                "}",
                "def fetch(families, models_dir=None, include_optional=False):",
                "    picked = []",
                "    for fam in families:",
                "        if fam == 'tools':",
                "            picked.append('TOOLS')",
                "            continue",
                "        for w in FAMILIES.get(fam, []):",
                "            if isinstance(w, Strangers):",
                "                picked.append('STRANGERS')",
                "            else:",
                "                picked.append(w.filename)",
                "    with open(os.path.join(models_dir, 'picked.json'), 'w', encoding='utf-8') as fh:",
                "        json.dump({'families': families, 'files': picked}, fh)",
                "    return True",
            ]
        ),
        encoding="utf-8",
    )
    ws = tmp_path / "ws"
    code = bootstrap.download_models(
        "moss_image",
        workspace=ws,
        source=src,
        drive_cache_dir=None,
        local_cache_dir=tmp_path / "cache",
    )
    assert code == 0
    picked = _json.loads((ws / "models" / "picked.json").read_text(encoding="utf-8"))
    assert picked["families"] == ["moss_image"]
    assert set(picked["files"]) == {
        "moss_image_base_bf16.safetensors",
        "flux2-vae_small.safetensors",
        "qwen3.5_9b_bf16.safetensors",
        "moss_image_sft_int8_convrot.safetensors",
    }
    assert "qwen3vl_4b_fp8_scaled.safetensors" not in picked["files"]
    assert "8-steps-dmd-lora.safetensors" not in picked["files"]
    assert "moss_image_sft_look_lora.safetensors" not in picked["files"]
    assert "STRANGERS" not in picked["files"]
    assert "TOOLS" not in picked["files"]


def test_legacy_colab_model_families_default_migrates_to_moss_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend import db

    monkeypatch.setenv("LATENT_FORGE_DATA_DIR", str(tmp_path / "data"))
    db._INITIALIZED_PATH = None
    db._SERVERS_INITIALIZED_PATH = None
    db.init_db(force=True)
    db.init_servers_db(force=True)
    try:
        with db.get_server_conn() as conn:
            conn.execute(
                """
                INSERT INTO servers (
                    id, kind, name, url, status, active, gpu, auto_stop_idle,
                    token_set, config_json, created_at
                ) VALUES (?, 'fizgig', ?, ?, 'offline', 0, 'L4', 1, 0, ?, 1000)
                """,
                (
                    "srv-legacy-famas",
                    "Legacy Colab Fizgig",
                    "http://127.0.0.1:18082",
                    json.dumps(
                        {
                            "launcher_mode": "colab",
                            "colab_fizgig": {
                                "colab_server_id": "srv-colab",
                                "model_families": "moss_image,krea2",
                            },
                        }
                    ),
                ),
            )
            conn.execute(
                """
                INSERT INTO servers (
                    id, kind, name, url, status, active, gpu, auto_stop_idle,
                    token_set, config_json, created_at
                ) VALUES (?, 'colab', ?, ?, 'offline', 0, 'L4', 1, 0, ?, 1001)
                """,
                (
                    "srv-legacy-colab-famas",
                    "Legacy Colab",
                    "https://colab.research.google.com",
                    json.dumps(
                        {
                            "session_name": "legacy",
                            "model_families": "moss_image,krea2",
                        }
                    ),
                ),
            )
            conn.execute("PRAGMA user_version = 0")
            conn.commit()

        db.init_servers_db(force=True)
        with db.get_server_conn() as conn:
            fizgig_row = conn.execute(
                "SELECT config_json FROM servers WHERE id = 'srv-legacy-famas'"
            ).fetchone()
            colab_row = conn.execute(
                "SELECT config_json FROM servers WHERE id = 'srv-legacy-colab-famas'"
            ).fetchone()
        assert json.loads(fizgig_row["config_json"])["colab_fizgig"]["model_families"] == "moss_image"
        assert json.loads(colab_row["config_json"])["model_families"] == "moss_image"
    finally:
        db._INITIALIZED_PATH = None
        db._SERVERS_INITIALIZED_PATH = None
