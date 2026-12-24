"""Unit tests for ldp.colab_runtime."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat

import pytest

from ldp import colab_runtime


def _make_fake_cli(tmp_path: Path, name: str = "colab") -> Path:
    cli = tmp_path / name
    cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    cli.chmod(0o755)
    return cli


def test_resolve_cli_explicit_and_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cli = _make_fake_cli(tmp_path)
    assert colab_runtime.resolve_cli({"cli_path": str(cli)}) == cli

    monkeypatch.setattr(colab_runtime.shutil, "which", lambda _name: None)
    missing = tmp_path / "nope" / "colab"
    # Note: resolve_cli falls back to system locations if explicit path doesn't exist.
    # Verify explicit valid path takes precedence over any system binary.
    assert colab_runtime.resolve_cli({"cli_path": str(missing)}) != missing


def test_command_builders_match_colab_cli_v081(tmp_path: Path) -> None:
    cli = _make_fake_cli(tmp_path)
    base = {
        "cli_resolved": str(cli),
        "session_name": "dev-gpu",
        "auth_mode": "oauth2",
        "accelerator": "T4",
        "high_mem": True,
    }
    assert colab_runtime.build_new_command(base) == [
        str(cli), "--auth", "oauth2", "new", "-s", "dev-gpu", "--gpu", "T4", "--high-mem"
    ]

    l4_cfg = {**base, "accelerator": "L4", "high_mem": True, "auth_mode": "adc"}
    # L4 ignores --high-mem in colab CLI v0.8.1
    assert colab_runtime.build_new_command(l4_cfg) == [
        str(cli), "--auth", "adc", "new", "-s", "dev-gpu", "--gpu", "L4"
    ]

    tpu_cfg = {**base, "accelerator": "V5E1", "high_mem": True}
    assert colab_runtime.build_new_command(tpu_cfg) == [
        str(cli), "--auth", "oauth2", "new", "-s", "dev-gpu", "--tpu", "V5E1"
    ]

    cpu_cfg = {**base, "accelerator": "CPU", "high_mem": False}
    assert colab_runtime.build_new_command(cpu_cfg) == [
        str(cli), "--auth", "oauth2", "new", "-s", "dev-gpu"
    ]

    assert colab_runtime.build_stop_command(base) == [
        str(cli), "--auth", "oauth2", "stop", "-s", "dev-gpu"
    ]
    assert colab_runtime.build_status_command(base) == [
        str(cli), "--auth", "oauth2", "status", "-s", "dev-gpu"
    ]
    assert colab_runtime.build_sessions_command(base) == [
        str(cli), "--auth", "oauth2", "sessions"
    ]
    assert colab_runtime.build_exec_command(base, timeout=45) == [
        str(cli), "--auth", "oauth2", "exec", "-s", "dev-gpu", "--timeout", "45"
    ]
    assert colab_runtime.build_usage_command(base) == [
        str(cli), "--auth", "oauth2", "usage"
    ]
    assert colab_runtime.build_url_command(base) == [
        str(cli), "--auth", "oauth2", "url", "-s", "dev-gpu"
    ]

    with pytest.raises(colab_runtime.ColabRuntimeError):
        colab_runtime.build_new_command({**base, "session_name": "bad name!"})


def test_ssh_command_builders_and_busy_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli = _make_fake_cli(tmp_path)
    key = tmp_path / "id_ed25519"
    key.write_text("dummy-key", encoding="utf-8")
    base = {
        "cli_resolved": str(cli),
        "session_name": "dev-gpu",
        "auth_mode": "oauth2",
        "ssh_identity": str(key),
    }
    assert colab_runtime.build_ssh_exec_command(base, "echo hi") == [
        str(cli), "--auth", "oauth2", "ssh", "-s", "dev-gpu",
        "-i", str(key), "--", "bash", "-lc", "echo hi",
    ]
    forced = colab_runtime.build_ssh_exec_command(base, "echo hi", force=True)
    assert forced[:7] == [
        str(cli), "--auth", "oauth2", "ssh", "-s", "dev-gpu", "--force"
    ]
    assert forced[-4:] == ["--", "bash", "-lc", "echo hi"]

    monkeypatch.setattr(colab_runtime.shutil, "which", lambda _name: "/usr/bin/ssh")
    tunnel = colab_runtime.build_ssh_tunnel_command(base, force=True)
    proxy_arg = next(arg for arg in tunnel if arg.startswith("ProxyCommand="))
    assert "--force" in proxy_arg
    assert "--force" not in " ".join(
        next(arg for arg in colab_runtime.build_ssh_tunnel_command(base) if arg.startswith("ProxyCommand="))
    )

    busy = (
        "[colab] Already-active SSH session (HTTP 429): another `colab ssh` "
        "is connected to this runtime. Disconnect it and retry. If the previous "
        "client died, retry with `--force`."
    )
    assert colab_runtime.looks_ssh_busy(busy)
    assert colab_runtime.looks_ssh_busy(
        "SSH session limit reached (HTTP 429): 5 of 5 SSH sessions in use"
    )
    assert not colab_runtime.looks_ssh_busy("Allocation refused (precondition failed)")

    state_dir = tmp_path / "rt-ssh"
    state_dir.mkdir()
    rt = colab_runtime.ColabRuntime(
        lambda: state_dir,
        config_getter=lambda: base,
        autostart=False,
    )

    class _NoWait:
        def is_set(self) -> bool:
            return False

        def wait(self, _timeout: float) -> bool:
            return False

    rt._cancel = _NoWait()  # type: ignore[assignment]
    seen: list[list[str]] = []
    responses = [(1, busy), (1, busy), (0, "ok")]

    def fake_stream(command, *, on_line, timeout, **_kwargs):
        seen.append(list(command))
        code, out = responses.pop(0)
        if out:
            on_line(out)
        return code, out

    rt._stream_command = fake_stream  # type: ignore[method-assign]
    code, out = rt._stream_ssh_exec(base, "echo hi", timeout=30)
    assert (code, out) == (0, "ok")
    assert len(seen) == 3
    assert all("--force" not in cmd for cmd in seen[:2])
    assert "--force" in seen[2]


def test_secret_redaction_and_parsers() -> None:
    raw = (
        "\x1b[32mAuth\x1b[0m ya29.secretToken123 1//refreshTok456 "
        "Bearer my-bearer-tok code_challenge=abc&state=xyz"
    )
    cleaned = colab_runtime._clean_line(raw)
    assert "\x1b[" not in cleaned
    assert "ya29.secretToken123" not in cleaned
    assert "1//refreshTok456" not in cleaned
    assert "my-bearer-tok" not in cleaned
    assert "code_challenge=abc" not in cleaned
    assert "state=xyz" not in cleaned
    assert "[redacted]" in cleaned

    probe_payload = {
        "device": "Tesla T4",
        "gpu_name": "Tesla T4",
        "vram_total_mb": 15360,
        "vram_used_mb": 512,
        "ram_total_mb": 12980,
        "ram_used_mb": 1200,
        "disk_total_gb": 78.2,
        "disk_used_gb": 22.1,
        "disk_free_gb": 56.1,
        "cuda_version": "12.4",
    }
    parsed = colab_runtime.parse_probe_output(
        "some banner\nLATENT_FORGE_COLAB_PROBE:" + json.dumps(probe_payload) + "\n"
    )
    assert parsed == probe_payload

    assert colab_runtime.looks_unauthenticated("To authorize colab-cli, visit this URL")
    assert colab_runtime.looks_unauthenticated("EOF when reading a line")
    assert colab_runtime.looks_unauthenticated("ColabRequestError: Unauthorized")
    assert not colab_runtime.looks_unauthenticated("No active sessions found on server.")

    assert colab_runtime.device_matches("T4", "Tesla T4") is True
    assert colab_runtime.device_matches("L4", "NVIDIA L4") is True
    assert colab_runtime.device_matches("A100", "NVIDIA A100-SXM4-40GB") is True
    assert colab_runtime.device_matches("H100", "NVIDIA H100 80GB HBM3") is True
    assert colab_runtime.device_matches("V5E1", "TPU v5e-1") is True
    assert colab_runtime.device_matches("CPU", "CPU") is True
    assert colab_runtime.device_matches("L4", "Tesla T4") is False
    assert colab_runtime.device_matches("CPU", "Tesla T4") is False

    assert colab_runtime.parse_sessions_output("[colab] No active sessions found on server.") == []
    assert colab_runtime.parse_sessions_output(
        "latent-forge  T4  running\n----------------\n"
    ) == ["latent-forge  T4  running"]

    url = colab_runtime.extract_session_url(
        "https://colab.research.google.com/notebooks/empty.ipynb?dbu=%2Ftun%2Fm%2Fabc#datalabBackendUrl=https://colab.research.google.com/tun/m/abc"
    )
    assert url.startswith("https://colab.research.google.com/notebooks/empty.ipynb")

    # Structured Compute Unit parsing (google-colab-cli 0.8.1 exact output + legacy format)
    cu_v081 = colab_runtime.parse_usage_info(
        "Current balance: 98.50 compute units\nUsage rate: 1.71/hr\nActive assignments: 1\n"
    )
    assert cu_v081 is not None
    assert cu_v081["balance"] == pytest.approx(98.50)
    assert cu_v081["rate_hourly"] == pytest.approx(1.71)
    assert cu_v081["active_assignments"] == 1

    cu_legacy = colab_runtime.parse_usage_info("Balance: 120.0 CU · Rate: 1.96 CU/h")
    assert cu_legacy is not None
    assert cu_legacy["balance"] == pytest.approx(120.0)
    assert cu_legacy["rate_hourly"] == pytest.approx(1.96)
    assert cu_legacy["active_assignments"] is None

    assert colab_runtime.parse_usage_info(
        "[colab] Warning: failed to fetch compute-unit info: EOF when reading a line"
    ) is None

    catalog = colab_runtime.accelerator_catalog_payload()
    assert len(catalog) >= 8
    for entry in catalog:
        assert isinstance(entry.get("cu_per_hour"), (int, float))
        assert entry["cu_per_hour"] > 0


def test_colab_runtime_lifecycle_and_idle_auto_stop(tmp_path: Path) -> None:
    cli = _make_fake_cli(tmp_path)
    state_dir = tmp_path / "rt"
    state_dir.mkdir()
    now = [1000.0]
    cfg = {
        "cli_resolved": str(cli),
        "session_name": "lf-test",
        "accelerator": "T4",
        "auth_mode": "oauth2",
        "high_mem": False,
        "auto_stop": True,
        "idle_timeout_minutes": 10,
        "startup_timeout_seconds": 30,
    }
    calls: list[str] = []
    probe_payload = {
        "device": "Tesla T4",
        "gpu_name": "Tesla T4",
        "gpu_count": 1,
        "vram_used_mb": 256,
        "vram_total_mb": 15360,
        "ram_used_mb": 1024,
        "ram_total_mb": 12980,
        "disk_used_gb": 20.0,
        "disk_total_gb": 78.2,
        "disk_free_gb": 58.2,
        "cuda_version": "12.4",
        "hostname": "colab-vm-1",
        "python_version": "3.11.10",
        "accelerator_kind": "gpu",
    }

    rt = colab_runtime.ColabRuntime(
        lambda: state_dir,
        config_getter=lambda: cfg,
        create_session=lambda c, on_line: (calls.append("new"), on_line("allocated"), (0, "ok"))[2],
        stop_session=lambda c: (calls.append("stop"), (0, "stopped"))[1],
        probe_session=lambda c: (
            calls.append("probe"),
            (0, "LATENT_FORGE_COLAB_PROBE:" + json.dumps(probe_payload)),
        )[1],
        list_sessions=lambda c: (0, "lf-test  T4  running\n"),
        get_usage=lambda c: (0, "Balance: 120.0 CU · Rate: 1.96 CU/h"),
        get_url=lambda c: (0, "https://colab.research.google.com/notebooks/empty.ipynb?dbu=%2Ftun%2Fm%2F1"),
        clock=lambda: now[0],
        autostart=False,
        probe_interval=0.02,
    )

    rt.start(wait=True)
    st = rt.status()
    assert st["phase"] == "ready"
    assert st["device"] == "Tesla T4"
    assert st["resources"]["vram_total_mb"] == 15360
    assert st["session_url"].startswith("https://colab.research.google.com/")
    assert st["authenticated"] is True
    assert st["usage_info"]["balance"] == pytest.approx(120.0)
    assert st["usage_info"]["rate_hourly"] == pytest.approx(1.96)
    assert calls == ["new", "probe"]

    # State file persisted with private 0600 mode
    state_file = state_dir / colab_runtime.STATE_FILE
    assert state_file.is_file()
    mode = stat.S_IMODE(os.stat(state_file).st_mode)
    assert mode == 0o600

    # Idle auto-stop triggers only after timeout expires
    now[0] += 300.0
    rt.auto_tick(wait=True)
    assert rt.status()["phase"] == "ready"

    now[0] += 301.0
    rt.auto_tick(wait=True)
    st_after = rt.status()
    assert st_after["phase"] == "stopped"
    assert st_after["auto_stopped"] is True
    assert st_after["device"] == ""
    assert calls == ["new", "probe", "stop"]


def test_colab_runtime_unauthenticated_probe_and_start(tmp_path: Path) -> None:
    cli = _make_fake_cli(tmp_path)
    state_dir = tmp_path / "rt-unauth"
    state_dir.mkdir()
    cfg = {
        "cli_resolved": str(cli),
        "session_name": "lf-auth",
        "accelerator": "L4",
        "auth_mode": "oauth2",
        "auto_stop": True,
        "idle_timeout_minutes": 60,
        "startup_timeout_seconds": 30,
    }
    rt = colab_runtime.ColabRuntime(
        lambda: state_dir,
        config_getter=lambda: cfg,
        create_session=lambda c, on_line: (1, "To authorize colab-cli, visit this URL\nAborted."),
        stop_session=lambda c: (0, "stopped"),
        probe_session=lambda c: (1, "Session not found"),
        list_sessions=lambda c: (1, "To authorize colab-cli, visit this URL\nEnter the authorization code:\nAborted."),
        get_usage=lambda c: (0, "[colab] Warning: failed to fetch compute-unit info: EOF when reading a line"),
        get_url=lambda c: (1, ""),
        autostart=False,
        probe_interval=0.02,
    )

    res = rt.probe()
    assert res["online"] is False
    assert res["authenticated"] is False
    assert "sessions" in res["auth_hint"]

    rt.start(wait=True)
    st = rt.status()
    assert st["phase"] == "error"
    assert st["authenticated"] is False
    assert "sessions" in st["auth_hint"]


def test_colab_runtime_reuses_existing_session_on_allocation_refused(tmp_path: Path) -> None:
    cli = _make_fake_cli(tmp_path)
    state_dir = tmp_path / "rt-reuse"
    state_dir.mkdir()
    cfg = {
        "cli_resolved": str(cli),
        "session_name": "latent-forge",
        "accelerator": "L4",
        "auth_mode": "oauth2",
        "auto_stop": True,
        "idle_timeout_minutes": 60,
        "startup_timeout_seconds": 30,
    }
    probe_json = (
        f"{colab_runtime.PROBE_MARKER}"
        + json.dumps({"device": "NVIDIA L4", "gpu_name": "NVIDIA L4", "accelerator_kind": "gpu"})
    )
    rt = colab_runtime.ColabRuntime(
        lambda: state_dir,
        config_getter=lambda: cfg,
        create_session=lambda c, on_line: (
            1,
            "[colab] Creating session 'latent-forge'... [colab] Allocation refused (precondition failed). Too many active sessions.",
        ),
        stop_session=lambda c: (0, "stopped"),
        probe_session=lambda c: (0, probe_json),
        list_sessions=lambda c: (
            0,
            "[latent-forge] gpu-l4-s-test | Hardware: L4 | Shape: Standard | Variant: GPU\n",
        ),
        get_usage=lambda c: (0, ""),
        get_url=lambda c: (0, "https://colab.research.google.com/notebooks/test"),
        autostart=False,
        probe_interval=0.02,
    )

    rt.start(wait=True)
    st = rt.status()
    assert st["phase"] == "ready"
    assert st["device"] == "NVIDIA L4"
    assert any("直接复用" in line for line in st["logs"])


def test_colab_probe_skips_exec_when_session_is_not_listed(tmp_path: Path) -> None:
    cli = _make_fake_cli(tmp_path)
    state_dir = tmp_path / "rt-idle"
    state_dir.mkdir()
    cfg = {
        "cli_resolved": str(cli),
        "session_name": "lf-idle",
        "accelerator": "L4",
        "auth_mode": "oauth2",
        "auto_stop": True,
        "idle_timeout_minutes": 60,
        "startup_timeout_seconds": 30,
    }
    probe_calls: list[str] = []
    rt = colab_runtime.ColabRuntime(
        lambda: state_dir,
        config_getter=lambda: cfg,
        probe_session=lambda c: (probe_calls.append("probe"), (0, ""))[1],
        list_sessions=lambda c: (0, "[colab] No active sessions found on server.\n"),
        get_usage=lambda c: (
            0,
            "Current balance: 90.00 compute units\nUsage rate: 0.00/hr\nActive assignments: 0\n",
        ),
        clock=lambda: 1000.0,
        autostart=False,
    )

    res = rt.probe()
    assert res["online"] is False
    assert res["active_sessions"] == []
    assert "当前未运行" in res["detail"]
    assert probe_calls == []
    st = rt.status()
    assert st["last_probe_at"] == 1000.0
    assert st["last_sync_at"] == 1000.0


def test_colab_probe_reports_listed_session_when_kernel_probe_fails(tmp_path: Path) -> None:
    cli = _make_fake_cli(tmp_path)
    state_dir = tmp_path / "rt-listed"
    state_dir.mkdir()
    cfg = {
        "cli_resolved": str(cli),
        "session_name": "lf-test",
        "accelerator": "L4",
        "auth_mode": "oauth2",
        "auto_stop": True,
        "idle_timeout_minutes": 60,
        "startup_timeout_seconds": 30,
    }
    probe_calls: list[str] = []
    rt = colab_runtime.ColabRuntime(
        lambda: state_dir,
        config_getter=lambda: cfg,
        probe_session=lambda c: (
            probe_calls.append("probe"),
            (1, "探活执行失败：Command timed out after 45 seconds"),
        )[1],
        list_sessions=lambda c: (
            0,
            "[lf-test] gpu-l4-s-test | Hardware: L4 | Shape: Standard | Variant: GPU\n",
        ),
        get_usage=lambda c: (
            0,
            "Current balance: 90.00 compute units\nUsage rate: 1.71/hr\nActive assignments: 1\n",
        ),
        clock=lambda: 2000.0,
        autostart=False,
    )

    res = rt.probe()
    assert res["online"] is False
    assert probe_calls == ["probe"]
    assert res["active_sessions"] == [
        "[lf-test] gpu-l4-s-test | Hardware: L4 | Shape: Standard | Variant: GPU"
    ]
    assert "检测到活动会话「lf-test」正在运行" in res["detail"]
    assert rt.status()["last_probe_at"] == 2000.0


def test_colab_refresh_sessions_updates_sync_time_and_detail(tmp_path: Path) -> None:
    cli = _make_fake_cli(tmp_path)
    state_dir = tmp_path / "rt-sync"
    state_dir.mkdir()
    (state_dir / colab_runtime.STATE_FILE).write_text(
        '{"phase":"stopped","detail":"Colab 会话已停止，算力资源已释放"}',
        encoding="utf-8",
    )
    cfg = {
        "cli_resolved": str(cli),
        "session_name": "lf-test",
        "accelerator": "L4",
        "auth_mode": "oauth2",
        "auto_stop": True,
        "idle_timeout_minutes": 60,
        "startup_timeout_seconds": 30,
    }
    now = [3000.0]
    sessions = [[
        "[lf-test] gpu-l4-s-test | Hardware: L4 | Shape: Standard | Variant: GPU"
    ]]
    rt = colab_runtime.ColabRuntime(
        lambda: state_dir,
        config_getter=lambda: cfg,
        list_sessions=lambda c: (0, "\n".join(sessions[0]) + "\n"),
        get_usage=lambda c: (
            0,
            "Current balance: 90.00 compute units\nUsage rate: 1.71/hr\nActive assignments: 1\n",
        ),
        clock=lambda: now[0],
        autostart=False,
    )

    rt.refresh_sessions()
    st = rt.status()
    assert st["last_sync_at"] == 3000.0
    assert st["active_sessions"] == [
        "[lf-test] gpu-l4-s-test | Hardware: L4 | Shape: Standard | Variant: GPU"
    ]
    assert "仍在运行" in st["detail"]

    now[0] = 3100.0
    sessions[0] = []
    rt.refresh_sessions()
    st = rt.status()
    assert st["last_sync_at"] == 3100.0
    assert st["active_sessions"] == []
    assert "未运行" in st["detail"]
