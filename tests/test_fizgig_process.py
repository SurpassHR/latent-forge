import time

from ldp.fizgig_process import (
    FizgigProcessError,
    FizgigProcessRuntime,
    _argv,
    load_config,
    save_config,
)


def test_config_defaults_and_round_trip(tmp_path):
    config = load_config(tmp_path)
    assert config["host"] == ""
    assert config["startup_timeout_seconds"] == 600
    save_config(tmp_path, {
        "host": "myhost",
        "workdir": "/opt/fizgig",
        "start_command": "bash start.sh",
        "stop_command": "pkill -f fizgig",
        "startup_timeout_seconds": 120,
    })
    saved = load_config(tmp_path)
    assert saved["host"] == "myhost"
    assert saved["startup_timeout_seconds"] == 120
    assert (tmp_path / "fizgig_process.json").stat().st_mode & 0o777 == 0o600


def test_ssh_command_wraps_workdir_and_command():
    argv = _argv({"host": "myhost", "workdir": "/opt/fizgig"}, "bash start.sh")
    assert argv[:5] == ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10"]
    assert argv[5] == "myhost"
    assert argv[6] == "cd /opt/fizgig && bash start.sh"


def test_local_command_uses_shell():
    argv = _argv({"host": "", "workdir": ""}, "echo hi")
    assert argv == ["/bin/sh", "-lc", "echo hi"]


def _wait_for(predicate, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("condition not reached")


def test_start_and_stop_local_process(tmp_path):
    healthy = {"ok": True}

    def health():
        return healthy["ok"], "ready" if healthy["ok"] else "down"

    runtime = FizgigProcessRuntime(
        lambda: tmp_path,
        health,
    )
    save_config(tmp_path, {
        "start_command": "sleep 10",
        "stop_command": "true",
        "startup_timeout_seconds": 5,
        "stop_timeout_seconds": 5,
    })
    runtime.start()
    _wait_for(lambda: runtime.status()["phase"] == "ready")
    assert runtime.status()["pid"]
    healthy["ok"] = False
    runtime.stop()
    _wait_for(lambda: runtime.status()["phase"] == "stopped")


def test_start_requires_command(tmp_path):
    runtime = FizgigProcessRuntime(lambda: tmp_path, lambda: (False, "down"))
    try:
        runtime.start()
    except FizgigProcessError as exc:
        assert "启动命令" in str(exc)
    else:
        raise AssertionError("expected FizgigProcessError")

