"""start.sh 的测试：那条「记不住」的命令现在是一个脚本。

这里不 mock：直接跑脚本（帮助、MCP 自检、端口占用、真起一次 Web 服务）。
"""

import json
import os
import signal
import socket
import subprocess
import time
import urllib.error
import urllib.request

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "start.sh"


def run(args, *, timeout=60, env=None):
    return subprocess.run(["bash", str(SCRIPT), *args], cwd=ROOT,
                          capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, **(env or {})})


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(url: str, timeout: float = 2.0) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.read().decode()


@pytest.fixture
def occupied_port():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    try:
        yield srv.getsockname()[1]
    finally:
        srv.close()


def test_script_is_there_and_executable():
    assert SCRIPT.is_file(), "start.sh 不见了"
    assert os.access(SCRIPT, os.X_OK), "start.sh 没有可执行位（chmod +x）"


def test_help_lists_every_command():
    result = run(["help"])
    assert result.returncode == 0, result.stderr
    for command in ("web", "dev", "caption", "mcp", "cli", "test", "status", "setup"):
        assert command in result.stdout, f"帮助里没有 {command}"


def test_unknown_command_fails_loudly():
    result = run(["nope"])
    assert result.returncode != 0
    assert "nope" in (result.stdout + result.stderr)


def test_mcp_self_check_speaks_the_real_protocol():
    """`./start.sh mcp` 真跑一次 stdio 握手并列出工具（不是复述文档）。"""
    result = run(["mcp"], timeout=60)
    assert result.returncode == 0, result.stderr
    assert "ldp_fetch" in result.stdout and "ldp_upscale" in result.stdout
    assert "MCP" in result.stdout


def test_a_busy_port_is_reported_instead_of_crashing(occupied_port):
    result = run(["web"], timeout=60, env={"PORT": str(occupied_port)})
    assert result.returncode == 0, result.stderr
    assert "已在运行" in result.stdout
    assert str(occupied_port) in result.stdout


def test_web_command_serves_the_ui():
    port = free_port()
    proc = subprocess.Popen(["bash", str(SCRIPT), "web"], cwd=ROOT,
                            env={**os.environ, "PORT": str(port)},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, start_new_session=True)
    try:
        deadline = time.time() + 40
        version = ""
        while time.time() < deadline:
            try:
                version = json.loads(get(f"http://127.0.0.1:{port}/api/version"))["version"]
                break
            except (urllib.error.URLError, OSError, ValueError):
                if proc.poll() is not None:
                    break
                time.sleep(0.4)
        assert version, f"服务没起来：{(proc.stdout.read() if proc.poll() is not None else 'still starting')}"
        page = get(f"http://127.0.0.1:{port}/")
        assert "<html" in page.lower() and "LoRA" in page
        assert "Latent Forge" in page
    finally:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            proc.wait(timeout=10)


def test_status_reports_without_starting_anything():
    result = run(["status"], timeout=60, env={"PORT": str(free_port())})
    assert result.returncode == 0, result.stderr
    assert "Web" in result.stdout
    assert "打标" in result.stdout


def test_an_ambient_port_zero_falls_back_to_8000():
    """这台机器的环境里就有 PORT=0（会被 uvicorn 当成「随机端口」），
    而 0 显然不是「用户想换端口」的意思。"""
    result = run(["status"], timeout=60, env={"PORT": "0"})
    assert result.returncode == 0, result.stderr
    assert "8000" in result.stdout
    assert "端口 0" not in result.stdout


def test_a_bogus_port_is_refused(occupied_port):
    result = run(["status"], timeout=60, env={"PORT": "80o0"})
    assert result.returncode != 0
    assert "80o0" in (result.stdout + result.stderr)
