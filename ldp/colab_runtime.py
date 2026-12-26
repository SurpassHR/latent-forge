"""Launch and supervise Google Colab runtimes via google-colab-cli.

Latent Forge drives the installed ``colab`` CLI (``google-colab-cli``) without
importing internal CLI modules.  All non-interactive probes pass
``stdin=subprocess.DEVNULL`` and bounded timeouts so an unauthenticated state
returns cleanly with an actionable terminal login hint instead of blocking.
"""

from __future__ import annotations

import codecs
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable

from .atomicio import read_json, write_private_json


STATE_FILE = "colab_state.json"
DEFAULT_COLAB_URL = "https://colab.research.google.com"
DEFAULT_SESSION_NAME = "latent-forge"
DEFAULT_ACCELERATOR = "T4"
DEFAULT_AUTH_MODE = "oauth2"
VALID_AUTH_MODES = ("oauth2", "adc")
ACTIVE_PHASES = {
    "provisioning",
    "probing",
    "mounting_drive",
    "bootstrapping_fizgig",
    "starting_fizgig",
    "opening_tunnel",
    "stopping",
}
DEFAULT_DRIVE_CACHE_DIR = "/content/drive/MyDrive/fizgig_cache"
DEFAULT_LOCAL_PORT = 18082
DEFAULT_REMOTE_PORT = 8081
DEFAULT_MODEL_FAMILIES = "moss_image"
REMOTE_FIZGIG_BUNDLE_DIR = "/opt/colab-fizgig"
REMOTE_FIZGIG_WORKSPACE = "/content/fizgig"
REMOTE_FIZGIG_SOURCE = "/opt/fizgig"
PROBE_MARKER = "LATENT_FORGE_COLAB_PROBE:"
SESSION_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
SECRET_RES = (
    re.compile(r"\bya29\.[A-Za-z0-9._-]+"),
    re.compile(r"\b1//[A-Za-z0-9._-]+"),
    re.compile(r"\bhf_[A-Za-z0-9]{16,}"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)(code_challenge|state|authorization_code|refresh_token|access_token)=[^&\s\"']+"),
)
URL_RE = re.compile(r"https://[A-Za-z0-9.-]*colab[^\s\"'<>]*")

# Matches `google-colab-cli` v0.8.1 `colab new --help`:
#   --gpu: T4, L4, G4, H100, A100
#   --tpu: V5E1, V6E1
#   omitted: CPU
# Compute unit (CU/h) values are approximate community/runtime reference rates;
# live consumption rate comes from `colab usage` (GET /tun/m/ccu-info).
COLAB_ACCELERATORS: tuple[dict[str, Any], ...] = (
    {
        "id": "T4",
        "label": "NVIDIA T4",
        "kind": "gpu",
        "vram_gb": 16,
        "cli_flag": "--gpu",
        "cli_value": "T4",
        "tier_hint": "Free / Pro",
        "cu_per_hour": 1.17,
        "cu_per_hour_high_mem": 1.27,
        "cu_rate_note": "~1.07–1.27 CU/h",
    },
    {
        "id": "L4",
        "label": "NVIDIA L4",
        "kind": "gpu",
        "vram_gb": 24,
        "cli_flag": "--gpu",
        "cli_value": "L4",
        "tier_hint": "Pro",
        "cu_per_hour": 1.71,
        "cu_per_hour_high_mem": None,
        "cu_rate_note": "~1.54–1.71 CU/h",
    },
    {
        "id": "G4",
        "label": "NVIDIA G4 (RTX PRO 6000)",
        "kind": "gpu",
        "vram_gb": 96,
        "cli_flag": "--gpu",
        "cli_value": "G4",
        "tier_hint": "Pro / Pro+",
        "cu_per_hour": 6.71,
        "cu_per_hour_high_mem": None,
        "cu_rate_note": "~6.4–6.7 CU/h",
    },
    {
        "id": "A100",
        "label": "NVIDIA A100",
        "kind": "gpu",
        "vram_gb": 40,
        "cli_flag": "--gpu",
        "cli_value": "A100",
        "tier_hint": "Pro / Pro+",
        "cu_per_hour": 5.40,
        "cu_per_hour_high_mem": 6.77,
        "cu_rate_note": "~5.3–7.5 CU/h",
    },
    {
        "id": "H100",
        "label": "NVIDIA H100",
        "kind": "gpu",
        "vram_gb": 80,
        "cli_flag": "--gpu",
        "cli_value": "H100",
        "tier_hint": "Pro+",
        "cu_per_hour": 18.05,
        "cu_per_hour_high_mem": None,
        "cu_rate_note": "~18.05 CU/h",
    },
    {
        "id": "V5E1",
        "label": "TPU v5e-1",
        "kind": "tpu",
        "vram_gb": 16,
        "cli_flag": "--tpu",
        "cli_value": "V5E1",
        "tier_hint": "Pro / Pro+",
        "cu_per_hour": 2.92,
        "cu_per_hour_high_mem": None,
        "cu_rate_note": "~2.92 CU/h",
    },
    {
        "id": "V6E1",
        "label": "TPU v6e-1",
        "kind": "tpu",
        "vram_gb": 32,
        "cli_flag": "--tpu",
        "cli_value": "V6E1",
        "tier_hint": "Pro+",
        "cu_per_hour": 4.08,
        "cu_per_hour_high_mem": None,
        "cu_rate_note": "~4.08 CU/h",
    },
    {
        "id": "CPU",
        "label": "CPU Runtime",
        "kind": "cpu",
        "vram_gb": None,
        "cli_flag": "",
        "cli_value": "",
        "tier_hint": "Free / Pro",
        "cu_per_hour": 0.08,
        "cu_per_hour_high_mem": 0.14,
        "cu_rate_note": "免费层不扣费，付费/高内存 ~0.08–0.14 CU/h",
    },
)

_ACCEL_BY_ID: dict[str, dict[str, Any]] = {
    entry["id"].upper(): entry for entry in COLAB_ACCELERATORS
}

PROBE_SCRIPT = r"""
import json, os, platform, shutil, socket, subprocess

info = {
    "device": "",
    "gpu_name": "",
    "gpu_count": 0,
    "vram_used_mb": None,
    "vram_total_mb": None,
    "ram_used_mb": None,
    "ram_total_mb": None,
    "disk_used_gb": None,
    "disk_total_gb": None,
    "disk_free_gb": None,
    "cuda_version": "",
    "hostname": socket.gethostname(),
    "python_version": platform.python_version(),
    "accelerator_kind": "cpu",
}

try:
    out = subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.used,memory.total",
            "--format=csv,noheader,nounits",
        ],
        text=True,
        stderr=subprocess.DEVNULL,
        timeout=5,
    ).strip()
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    if lines:
        parts = [p.strip() for p in lines[0].split(",")]
        info["gpu_name"] = parts[0] if parts else ""
        info["gpu_count"] = len(lines)
        if len(parts) >= 3:
            try:
                info["vram_used_mb"] = int(float(parts[1]))
                info["vram_total_mb"] = int(float(parts[2]))
            except ValueError:
                pass
        info["device"] = info["gpu_name"]
        info["accelerator_kind"] = "gpu"
except Exception:
    pass

try:
    smi = subprocess.check_output(
        ["nvidia-smi"],
        text=True,
        stderr=subprocess.DEVNULL,
        timeout=5,
    )
    for ln in smi.splitlines():
        if "CUDA Version:" in ln:
            info["cuda_version"] = ln.split("CUDA Version:", 1)[1].strip().split()[0]
            break
except Exception:
    pass

if not info["device"]:
    try:
        import torch
        if torch.cuda.is_available():
            info["gpu_name"] = torch.cuda.get_device_name(0)
            info["gpu_count"] = int(torch.cuda.device_count())
            info["device"] = info["gpu_name"]
            info["accelerator_kind"] = "gpu"
            if not info["cuda_version"] and getattr(torch.version, "cuda", None):
                info["cuda_version"] = str(torch.version.cuda)
            try:
                free_b, total_b = torch.cuda.mem_get_info(0)
                info["vram_total_mb"] = int(total_b // (1024 * 1024))
                info["vram_used_mb"] = int((total_b - free_b) // (1024 * 1024))
            except Exception:
                pass
    except Exception:
        pass

if not info["device"]:
    tpu_chip = (
        os.environ.get("TPU_ACCELERATOR_TYPE")
        or os.environ.get("TPU_CHIPS_PER_HOST_BOUNDS")
        or os.environ.get("COLAB_TPU_ADDR")
        or ""
    ).strip()
    if tpu_chip:
        info["device"] = f"TPU {tpu_chip}"
        info["accelerator_kind"] = "tpu"
    else:
        info["device"] = "CPU"
        info["accelerator_kind"] = "cpu"

try:
    mem = {}
    with open("/proc/meminfo", "r", encoding="utf-8") as fh:
        for ln in fh:
            if ":" in ln:
                k, v = ln.split(":", 1)
                toks = v.strip().split()
                if toks and toks[0].isdigit():
                    mem[k.strip()] = int(toks[0])
    total_kb = mem.get("MemTotal")
    avail_kb = mem.get("MemAvailable")
    if total_kb:
        info["ram_total_mb"] = int(total_kb // 1024)
        if avail_kb is not None:
            info["ram_used_mb"] = int(max(0, total_kb - avail_kb) // 1024)
except Exception:
    pass

try:
    du = shutil.disk_usage("/")
    gib = 1024 ** 3
    info["disk_total_gb"] = round(du.total / gib, 1)
    info["disk_used_gb"] = round(du.used / gib, 1)
    info["disk_free_gb"] = round(du.free / gib, 1)
except Exception:
    pass

print("LATENT_FORGE_COLAB_PROBE:" + json.dumps(info, ensure_ascii=False))
""".strip() + "\n"


class ColabRuntimeError(RuntimeError):
    """A Colab provisioning, connectivity, or stop failure shown to the user."""


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raw = str(value).strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


def _as_int(value: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        number = default if value is None or value == "" else int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def accelerator_catalog_payload() -> list[dict[str, Any]]:
    return [dict(item) for item in COLAB_ACCELERATORS]


def normalize_accelerator_id(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return DEFAULT_ACCELERATOR
    head = raw.split("(")[0].strip()
    token = head.split()[0].strip().upper() if head else DEFAULT_ACCELERATOR
    token = token.replace("-", "")
    if token.startswith("NVIDIA") and len(token) > 6:
        token = token[6:].strip()
    if token in _ACCEL_BY_ID:
        return _ACCEL_BY_ID[token]["id"]
    if "TPU" in raw.upper():
        if "V6" in token:
            return "V6E1"
        if "V5" in token:
            return "V5E1"
    if token.startswith("A100"):
        return "A100"
    if token.startswith("H100"):
        return "H100"
    if token.startswith("T4"):
        return "T4"
    if token.startswith("L4"):
        return "L4"
    if token.startswith("G4"):
        return "G4"
    if token == "CPU":
        return "CPU"
    return DEFAULT_ACCELERATOR


def format_accelerator_display(value: Any) -> str:
    accel_id = normalize_accelerator_id(value)
    entry = _ACCEL_BY_ID.get(accel_id.upper())
    if not entry:
        return accel_id
    if entry.get("vram_gb"):
        return f"{entry['id']} ({entry['vram_gb']}GB)"
    return entry["id"]


def normalize_auth_mode(value: Any) -> str:
    raw = str(value or "").strip().lower()
    return raw if raw in VALID_AUTH_MODES else DEFAULT_AUTH_MODE


def validate_session_name(value: Any) -> str:
    name = str(value or "").strip()
    if not name:
        return ""
    if not SESSION_NAME_RE.fullmatch(name):
        raise ColabRuntimeError(
            "Colab 会话名只能包含字母、数字、点、下划线和短横线，且须以字母或数字开头（1-64 字符）"
        )
    return name


def auth_login_hint(auth_mode: str = DEFAULT_AUTH_MODE, cli_path: str = "colab") -> str:
    mode = normalize_auth_mode(auth_mode)
    exe = cli_path.strip() or "colab"
    if mode == "adc":
        return (
            "ADC 未授权 Colab scope，请在终端执行："
            "gcloud auth application-default login "
            "--scopes=openid,https://www.googleapis.com/auth/cloud-platform,"
            "https://www.googleapis.com/auth/userinfo.email,"
            "https://www.googleapis.com/auth/colaboratory"
        )
    return f"尚未完成 OAuth 登录，请在终端执行：{exe} sessions"


def _clean_line(line: str) -> str:
    text = ANSI_RE.sub("", str(line or "")).replace("\r", "").rstrip()
    for pat in SECRET_RES:
        if pat.pattern.startswith("(?i)(Bearer"):
            text = pat.sub(r"\1[redacted]", text)
        elif "=" in pat.pattern:
            text = pat.sub(r"\1=[redacted]", text)
        else:
            text = pat.sub("[redacted]", text)
    return text


def _state_path(data_dir: Path) -> Path:
    return Path(data_dir) / STATE_FILE


def _colab_env() -> dict[str, str]:
    """Preserve user proxy environment variables (required by Google APIs for many hosts)."""
    env = dict(os.environ)
    env.setdefault("NO_COLOR", "1")
    env.setdefault("TERM", "dumb")
    return env


def resolve_cli(config: dict[str, Any] | None = None) -> Path | None:
    cfg = config if isinstance(config, dict) else {}
    configured = str(cfg.get("cli_path") or "").strip()
    which_colab = shutil.which("colab")
    candidates: list[Path | None] = [
        Path(configured).expanduser() if configured else None,
        Path(which_colab) if which_colab else None,
        Path(sys.executable).parent / "colab",
        Path.home() / ".local" / "bin" / "colab",
        Path("/opt/homebrew/bin/colab"),
        Path("/usr/local/bin/colab"),
    ]
    for candidate in candidates:
        if candidate and candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def detect_cli_version(cli_path: Path | str | None, timeout: float = 5.0) -> str:
    if not cli_path:
        return ""
    try:
        result = subprocess.run(
            [str(cli_path), "version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=_colab_env(),
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    combined = _clean_line((result.stdout or "") + " " + (result.stderr or "")).strip()
    if result.returncode != 0 or not combined:
        return ""
    match = re.search(r"(?:Version:\s*)?(\d+\.\d+(?:\.\d+)*)", combined)
    return match.group(1) if match else combined[:64]


def _cli_prefix(config: dict[str, Any]) -> list[str]:
    cli = str(config.get("cli_resolved") or "")
    if not cli:
        resolved = resolve_cli(config)
        cli = str(resolved) if resolved else ""
    if not cli:
        raise ColabRuntimeError("未找到可执行的 Colab CLI（请安装 google-colab-cli 或填写 cli_path）")
    auth_mode = normalize_auth_mode(config.get("auth_mode"))
    return [cli, "--auth", auth_mode]


def _session_name_or_raise(config: dict[str, Any]) -> str:
    name = validate_session_name(config.get("session_name"))
    if not name:
        raise ColabRuntimeError("请先填写 Colab 会话名 (session_name)")
    return name


def build_new_command(config: dict[str, Any]) -> list[str]:
    cmd = [*_cli_prefix(config), "new", "-s", _session_name_or_raise(config)]
    accel_id = normalize_accelerator_id(config.get("accelerator"))
    entry = _ACCEL_BY_ID.get(accel_id.upper())
    if entry and entry.get("cli_flag") and entry.get("cli_value"):
        cmd.extend([str(entry["cli_flag"]), str(entry["cli_value"])])
    if _as_bool(config.get("high_mem"), False) and accel_id not in {"L4", "V5E1", "V6E1"}:
        cmd.append("--high-mem")
    return cmd


def build_stop_command(config: dict[str, Any]) -> list[str]:
    return [*_cli_prefix(config), "stop", "-s", _session_name_or_raise(config)]


def build_stop_session_command(config: dict[str, Any], endpoint: str) -> list[str]:
    target = str(endpoint or "").strip()
    if not target:
        raise ColabRuntimeError("未指定要停止的 Colab 会话 ID")
    return [*_cli_prefix(config), "stop", "-s", target]


ADOPT_SESSION_MARKER = "LATENT_FORGE_COLAB_ADOPT:"
ADOPT_SESSION_SCRIPT = r"""
import json, os, sys
from colab_cli.auth import AuthProvider, get_credentials
from colab_cli.client import Client, Prod
from colab_cli.state import SessionState, StateStore, SettingsStore

endpoint, name, auth_mode = sys.argv[1], sys.argv[2], sys.argv[3]
provider = AuthProvider.ADC if auth_mode == "adc" else AuthProvider.OAUTH2
try:
    creds = get_credentials(
        os.path.expanduser("~/.colab-cli-oauth-config.json"), provider=provider
    )
    client = Client(Prod(), creds, use_public_api=False, settings_store=SettingsStore())
    assignment = next(
        (a for a in client.list_assignments() if str(a.endpoint) == endpoint),
        None,
    )
    if assignment is None:
        print("LATENT_FORGE_COLAB_ADOPT:" + json.dumps({
            "ok": False,
            "error": f"找不到 Colab 会话：{endpoint}",
        }, ensure_ascii=False))
        raise SystemExit(2)
    info = assignment.runtime_proxy_info
    state = SessionState(
        name=name,
        token=info.token,
        url=info.url,
        endpoint=assignment.endpoint,
        token_expires_at=info.expires_at(),
        variant=getattr(assignment.variant, "name", str(assignment.variant)),
        accelerator=getattr(assignment.accelerator, "value", str(assignment.accelerator)),
        machine_shape=getattr(assignment.machine_shape, "name", str(assignment.machine_shape)),
    )
    StateStore().add(state)
    print("LATENT_FORGE_COLAB_ADOPT:" + json.dumps({
        "ok": True,
        "name": name,
        "endpoint": assignment.endpoint,
        "accelerator": state.accelerator,
    }, ensure_ascii=False))
except SystemExit:
    raise
except Exception as exc:
    print("LATENT_FORGE_COLAB_ADOPT:" + json.dumps({
        "ok": False,
        "error": str(exc),
    }, ensure_ascii=False))
    raise SystemExit(1)
""".strip() + "\n"


def _cli_python(cli_path: str) -> str:
    """Resolve the Python interpreter behind the Colab CLI launcher script."""
    path = Path(str(cli_path or "")).expanduser()
    try:
        with path.open("r", encoding="utf-8") as handle:
            first = handle.readline().strip()
        if first.startswith("#!"):
            parts = shlex.split(first[2:].strip())
            if parts and parts[0] != "/usr/bin/env":
                candidate = Path(parts[0])
                if candidate.is_file():
                    return str(candidate)
            elif parts and len(parts) >= 2:
                found = shutil.which(parts[1])
                if found:
                    return found
    except OSError:
        pass
    return str(path)


def build_status_command(config: dict[str, Any]) -> list[str]:
    return [*_cli_prefix(config), "status", "-s", _session_name_or_raise(config)]


def build_sessions_command(config: dict[str, Any]) -> list[str]:
    return [*_cli_prefix(config), "sessions"]


def build_exec_command(config: dict[str, Any], *, timeout: int = 30) -> list[str]:
    return [
        *_cli_prefix(config),
        "exec",
        "-s",
        _session_name_or_raise(config),
        "--timeout",
        str(max(5, int(timeout))),
    ]


def build_usage_command(config: dict[str, Any]) -> list[str]:
    return [*_cli_prefix(config), "usage"]


def build_url_command(config: dict[str, Any]) -> list[str]:
    return [*_cli_prefix(config), "url", "-s", _session_name_or_raise(config)]


def resolve_ssh_identity(configured: str = "") -> Path | None:
    """Resolve an ed25519 or ecdsa SSH key for `colab ssh` (RSA is rejected by Colab)."""
    raw = str(configured or "").strip()
    if raw:
        cand = Path(raw).expanduser()
        return cand if cand.is_file() else None
    ssh_dir = Path.home() / ".ssh"
    for name in ("id_ed25519", "id_ecdsa"):
        cand = ssh_dir / name
        if cand.is_file():
            return cand
    return None


def build_drivemount_command(
    config: dict[str, Any], mount_path: str = "/content/drive"
) -> list[str]:
    return [*_cli_prefix(config), "drivemount", "-s", _session_name_or_raise(config), mount_path]


def build_upload_command(
    config: dict[str, Any], local_path: str, remote_path: str
) -> list[str]:
    return [
        *_cli_prefix(config),
        "upload",
        "-s",
        _session_name_or_raise(config),
        str(local_path),
        str(remote_path),
    ]


def build_ssh_exec_command(
    config: dict[str, Any], remote_cmd: str, *, force: bool = False
) -> list[str]:
    identity = resolve_ssh_identity(str(config.get("ssh_identity") or ""))
    cmd = [*_cli_prefix(config), "ssh", "-s", _session_name_or_raise(config)]
    if force:
        cmd.append("--force")
    if identity is not None:
        cmd.extend(["-i", str(identity)])
    cmd.extend(["--", "bash", "-lc", remote_cmd])
    return cmd


def build_ssh_tunnel_command(config: dict[str, Any], *, force: bool = False) -> list[str]:
    """Build local OpenSSH port-forward command via `colab ssh --proxy-mode`."""
    ssh_bin = shutil.which("ssh")
    if not ssh_bin:
        raise ColabRuntimeError("未找到本机 ssh 命令，无法建立 Colab Fizgig 本地隧道")
    identity = resolve_ssh_identity(str(config.get("ssh_identity") or ""))
    if identity is None:
        raise ColabRuntimeError(
            "未找到可用的 SSH 私钥（Colab 不支持 RSA，请执行 `ssh-keygen -t ed25519` 或填写 ssh_identity）"
        )
    local_port = _as_int(config.get("local_port"), DEFAULT_LOCAL_PORT, minimum=1024, maximum=65535)
    remote_port = _as_int(config.get("remote_port"), DEFAULT_REMOTE_PORT, minimum=1024, maximum=65535)
    proxy_parts = [
        *_cli_prefix(config),
        "ssh",
        "-s",
        _session_name_or_raise(config),
        *(["--force"] if force else []),
        "--proxy-mode",
        "-i",
        str(identity),
    ]
    proxy_cmd = shlex.join(proxy_parts)
    return [
        ssh_bin,
        "-N",
        "-T",
        "-o", "ExitOnForwardFailure=yes",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ServerAliveInterval=30",
        "-o", "ServerAliveCountMax=3",
        "-o", f"ProxyCommand={proxy_cmd}",
        "-i", str(identity),
        "-L", f"127.0.0.1:{local_port}:127.0.0.1:{remote_port}",
        "root@colab-runtime",
    ]


def looks_unauthenticated(output: str) -> bool:
    lowered = ANSI_RE.sub("", output or "").lower()
    patterns = (
        "to authorize colab-cli",
        "enter the authorization code",
        "eof when reading a line",
        "unauthorized",
        "invalid_grant",
        "credentials were not found",
        "application default credentials",
        "reauthentication is needed",
        "no credentials",
        "unauthenticated",
        "401",
    )
    return any(p in lowered for p in patterns)


def looks_ssh_busy(output: str) -> bool:
    lowered = ANSI_RE.sub("", output or "").lower()
    return (
        "already-active ssh session" in lowered
        or "ssh session limit reached" in lowered
    )


def looks_session_missing(output: str) -> bool:
    lowered = ANSI_RE.sub("", output or "").lower()
    patterns = (
        "no active session",
        "session not found",
        "no such session",
        "not found",
        "unknown session",
        "does not exist",
        "is not running",
        "no session named",
    )
    return any(p in lowered for p in patterns)


def looks_session_exists(output: str) -> bool:
    lowered = ANSI_RE.sub("", output or "").lower()
    return (
        "already exists" in lowered
        or "session already" in lowered
        or "already running" in lowered
    )


def looks_allocation_refused(output: str) -> bool:
    lowered = ANSI_RE.sub("", output or "").lower()
    return (
        "allocation refused" in lowered
        or "too many active sessions" in lowered
        or "precondition failed" in lowered
    )


def _session_in_list(session_name: str, rows: list[str]) -> bool:
    target = session_name.strip().lower()
    if not target:
        return False
    bracket = f"[{target}]"
    for row in rows:
        low = row.strip().lower()
        if low.startswith(bracket) or re.match(rf"^{re.escape(target)}(?:\s|$|\|)", low):
            return True
    return False


def parse_probe_output(text: str) -> dict[str, Any] | None:
    cleaned = ANSI_RE.sub("", text or "")
    for line in reversed(cleaned.splitlines()):
        if PROBE_MARKER in line:
            raw_json = line.split(PROBE_MARKER, 1)[1].strip()
            try:
                data = json.loads(raw_json)
            except ValueError:
                continue
            if isinstance(data, dict):
                return data
    return None


def parse_sessions_output(output: str) -> list[str]:
    cleaned = ANSI_RE.sub("", output or "")
    rows: list[str] = []
    for raw in cleaned.splitlines():
        line = raw.strip()
        if not line:
            continue
        low = line.lower()
        if "no active sessions" in low:
            return []
        if set(line) <= {"-", "=", "─", "━", "│", "┌", "┐", "└", "┘", "┼", "├", "┤", "┬", "┴", "+"}:
            continue
        if low.startswith("[colab]"):
            continue
        rows.append(_clean_line(line))
    return rows


_SESSION_ENDPOINT_RE = re.compile(r"^\s*(?:\[[^\]]+\]\s*)?([^\s|]+)")


def parse_session_endpoint(row: str) -> str:
    """Extract session name or endpoint id from a `colab sessions` output row."""
    m = _SESSION_ENDPOINT_RE.match(str(row or "").strip())
    return m.group(1).strip() if m else ""


def parse_usage_output(output: str) -> str:
    cleaned = ANSI_RE.sub("", output or "")
    if looks_unauthenticated(cleaned):
        return ""
    lines: list[str] = []
    for raw in cleaned.splitlines():
        line = _clean_line(raw).strip()
        if not line:
            continue
        if line.lower().startswith("to authorize"):
            return ""
        lines.append(line)
    return " · ".join(lines[:3])[:240]


def parse_usage_info(output: str) -> dict[str, Any] | None:
    """Parse structured Compute Unit metrics from `colab usage` output."""
    cleaned = ANSI_RE.sub("", output or "").strip()
    if not cleaned or looks_unauthenticated(cleaned):
        return None
    raw = parse_usage_output(cleaned)
    if not raw:
        return None

    bal_match = re.search(r"(?i)(?:current\s+)?balance\s*:\s*([0-9]+(?:\.[0-9]+)?)", cleaned)
    rate_match = re.search(r"(?i)(?:usage\s+)?rate\s*:\s*([0-9]+(?:\.[0-9]+)?)", cleaned)
    cnt_match = re.search(r"(?i)active\s+assignments?\s*:\s*(\d+)", cleaned)

    balance = float(bal_match.group(1)) if bal_match else None
    rate_hourly = float(rate_match.group(1)) if rate_match else None
    active_assignments = int(cnt_match.group(1)) if cnt_match else None

    return {
        "balance": balance,
        "rate_hourly": rate_hourly,
        "active_assignments": active_assignments,
        "raw": raw,
    }


def extract_session_url(output: str) -> str:
    cleaned = ANSI_RE.sub("", output or "")
    for line in cleaned.splitlines():
        match = URL_RE.search(line)
        if match:
            url = match.group(0).strip().rstrip(".,);]")
            if url.startswith("https://"):
                return url
    return ""


def _spec_norm(value: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "", str(value or "").upper())


def device_matches(want: str, device: str) -> bool:
    """Compare requested accelerator ID against the device reported by remote probe."""
    if not device:
        return True
    wanted = normalize_accelerator_id(want).upper()
    have_raw = str(device or "").upper()
    have_norm = _spec_norm(have_raw)
    if wanted == "CPU":
        return "CPU" in have_raw and not any(
            tok in have_raw for tok in ("NVIDIA", "TESLA", "TPU", "A100", "H100", "L4", "T4", "G4")
        )
    if wanted == "V5E1":
        return "TPU" in have_raw and ("V5E" in have_norm or "V5" in have_norm)
    if wanted == "V6E1":
        return "TPU" in have_raw and ("V6E" in have_norm or "V6" in have_norm)
    if wanted == "G4":
        return "G4" in have_norm or "RTXPRO6000" in have_norm or "BLACKWELL" in have_norm
    if wanted in {"T4", "L4", "A100", "H100"}:
        return wanted in have_norm
    return _spec_norm(wanted) in have_norm


def _format_probe_detail(device: str, resources: dict[str, Any] | None) -> str:
    res = resources if isinstance(resources, dict) else {}
    parts: list[str] = ["Colab 已就绪"]
    if device:
        parts.append(device)
    vram_total = res.get("vram_total_mb")
    ram_total = res.get("ram_total_mb")
    if isinstance(vram_total, (int, float)) and vram_total > 0:
        parts.append(f"VRAM {vram_total / 1024:.1f}GB")
    if isinstance(ram_total, (int, float)) and ram_total > 0:
        parts.append(f"RAM {ram_total / 1024:.1f}GB")
    return " · ".join(parts)


class ColabRuntime:
    """Persisted Google Colab CLI session lifecycle with idle auto-stop."""

    def __init__(
        self,
        data_dir: Callable[[], Path],
        *,
        config_getter: Callable[[], dict[str, Any]],
        create_session: Callable[[dict[str, Any], Callable[[str], None]], tuple[int, str]] | None = None,
        stop_session: Callable[[dict[str, Any]], tuple[int, str]] | None = None,
        probe_session: Callable[[dict[str, Any]], tuple[int, str]] | None = None,
        list_sessions: Callable[[dict[str, Any]], tuple[int, str]] | None = None,
        get_usage: Callable[[dict[str, Any]], tuple[int, str]] | None = None,
        get_url: Callable[[dict[str, Any]], tuple[int, str]] | None = None,
        queue_summary: Callable[[], dict[str, Any]] | None = None,
        hf_token_getter: Callable[[], str] | None = None,
        mount_drive: Callable[[dict[str, Any], Callable[[str], None]], tuple[int, str]] | None = None,
        bootstrap_fizgig: Callable[[dict[str, Any], Callable[[str], None]], tuple[int, str]] | None = None,
        start_fizgig_service: Callable[[dict[str, Any], Callable[[str], None]], tuple[int, str]] | None = None,
        open_tunnel: Callable[[dict[str, Any], Callable[[str], None]], Any] | None = None,
        probe_fizgig: Callable[[str], tuple[bool, str]] | None = None,
        sync_hf_token: Callable[[dict[str, Any], str], tuple[int, str]] | None = None,
        clock: Callable[[], float] = time.time,
        autostart: bool = True,
        auto_interval: float = 5.0,
        probe_interval: float = 3.0,
    ):
        self._data_dir = data_dir
        self._config_getter = config_getter
        self._create_session = create_session or self._run_create_session
        self._stop_session = stop_session or self._run_stop_session
        self._probe_session = probe_session or self._run_probe_session
        self._list_sessions = list_sessions or self._run_list_sessions
        self._get_usage = get_usage or self._run_get_usage
        self._get_url = get_url or self._run_get_url
        self._queue_summary = queue_summary
        self._hf_token_getter = hf_token_getter
        self._mount_drive = mount_drive or self._run_mount_drive
        self._bootstrap_fizgig = bootstrap_fizgig or self._run_bootstrap_fizgig
        self._start_fizgig_service = start_fizgig_service or self._run_start_fizgig_service
        self._open_tunnel = open_tunnel or self._run_open_tunnel
        self._probe_fizgig = probe_fizgig or self._run_probe_fizgig
        self._sync_hf_token_fn = sync_hf_token or self._run_sync_hf_token
        self._clock = clock
        self._autostart = autostart
        self._auto_interval = max(0.05, float(auto_interval))
        self._probe_interval = max(0.02, float(probe_interval))

        self._lock = threading.RLock()
        self._state = self._read_state()
        self._phase = str(self._state.get("phase") or "unconfigured")
        interrupted = False
        if self._phase in ACTIVE_PHASES:
            interrupted = self._phase in ACTIVE_PHASES
            self._phase = "error"
            self._state["error"] = (
                "Studio 重启时 Colab 生命周期流程尚未结束；请先「检测」或「停止释放」确认会话状态"
            )
        self._owned = bool(self._state.get("owned")) or interrupted
        self._logs: list[str] = list(self._state.get("logs") or [])[-240:]
        self._last_log_save_at: float = 0.0
        self._error = str(self._state.get("error") or "")
        self._detail = str(self._state.get("detail") or "")
        self._started_at = self._state.get("started_at")
        self._ready_at = self._state.get("ready_at")
        self._stopped_at = self._state.get("stopped_at")
        self._idle_since = self._state.get("idle_since")
        self._last_activity_at = self._state.get("last_activity_at")
        self._auto_stopped = bool(self._state.get("auto_stopped"))
        self._keepalive = bool(self._state.get("keepalive"))
        self._keepalive_reason = str(self._state.get("keepalive_reason") or "")
        self._keepalive_at = (
            float(self._state["keepalive_at"])
            if self._state.get("keepalive_at") is not None
            else None
        )
        self._device = str(self._state.get("device") or "")
        self._resources: dict[str, Any] = (
            dict(self._state.get("resources") or {})
            if isinstance(self._state.get("resources"), dict)
            else {}
        )
        self._session_url = str(self._state.get("session_url") or "")
        self._authenticated: bool | None = self._state.get("authenticated")
        self._auth_hint = str(self._state.get("auth_hint") or "")
        self._usage = str(self._state.get("usage") or "")
        self._usage_info: dict[str, Any] | None = (
            dict(self._state["usage_info"])
            if isinstance(self._state.get("usage_info"), dict)
            else None
        )
        self._active_sessions: list[str] = list(self._state.get("active_sessions") or [])
        self._last_sync_at: float | None = (
            float(self._state["last_sync_at"]) if self._state.get("last_sync_at") else None
        )
        self._last_probe_at: float | None = (
            float(self._state["last_probe_at"]) if self._state.get("last_probe_at") else None
        )
        self._fizgig_ready = bool(self._state.get("fizgig_ready"))
        self._fizgig_url = str(self._state.get("fizgig_url") or "")
        self._drive_mounted = bool(self._state.get("drive_mounted"))
        self._drive_auth_waiting = False
        self._holds: dict[str, str] = {}
        self._thread: threading.Thread | None = None
        self._monitor: threading.Thread | None = None
        self._monitor_stop = threading.Event()
        self._cancel = threading.Event()
        self._proc: subprocess.Popen[str] | None = None
        self._tunnel_proc: subprocess.Popen[str] | None = None

    # -- persistence ----------------------------------------------------
    def _read_state(self) -> dict[str, Any]:
        return read_json(_state_path(self._data_dir()), {}, expected_type=dict)

    def _save_state_locked(self) -> None:
        payload = {
            "phase": self._phase,
            "owned": self._owned,
            "error": self._error,
            "detail": self._detail,
            "logs": self._logs[-240:],
            "started_at": self._started_at,
            "ready_at": self._ready_at,
            "stopped_at": self._stopped_at,
            "idle_since": self._idle_since,
            "last_activity_at": self._last_activity_at,
            "auto_stopped": self._auto_stopped,
            "keepalive": self._keepalive,
            "keepalive_reason": self._keepalive_reason,
            "keepalive_at": self._keepalive_at,
            "device": self._device,
            "resources": self._resources,
            "session_url": self._session_url,
            "authenticated": self._authenticated,
            "auth_hint": self._auth_hint,
            "usage": self._usage,
            "usage_info": self._usage_info,
            "active_sessions": self._active_sessions,
            "last_sync_at": self._last_sync_at,
            "last_probe_at": self._last_probe_at,
            "fizgig_ready": self._fizgig_ready,
            "fizgig_url": self._fizgig_url,
            "drive_mounted": self._drive_mounted,
        }
        write_private_json(_state_path(self._data_dir()), payload, indent=1)

    def _config(self) -> dict[str, Any]:
        raw = dict(self._config_getter() or {})
        cli = raw.get("cli_resolved") or ""
        if not cli:
            resolved = resolve_cli(raw)
            cli = str(resolved) if resolved else ""
        session_name = str(raw.get("session_name") or "").strip()
        session_valid = bool(session_name and SESSION_NAME_RE.fullmatch(session_name))
        configured = bool(cli) and session_valid
        raw["cli_resolved"] = cli
        raw["cli_found"] = bool(cli)
        raw["session_name"] = session_name
        raw["accelerator"] = normalize_accelerator_id(raw.get("accelerator"))
        raw["auth_mode"] = normalize_auth_mode(raw.get("auth_mode"))
        raw["high_mem"] = _as_bool(raw.get("high_mem"), False)
        raw["auto_stop"] = _as_bool(raw.get("auto_stop"), True)
        raw["idle_timeout_minutes"] = _as_int(
            raw.get("idle_timeout_minutes"), 60, minimum=0, maximum=1440
        )
        raw["startup_timeout_seconds"] = _as_int(
            raw.get("startup_timeout_seconds"), 300, minimum=30, maximum=1800
        )
        raw["fizgig_enabled"] = _as_bool(raw.get("fizgig_enabled"), False)
        raw["local_port"] = _as_int(raw.get("local_port"), DEFAULT_LOCAL_PORT, minimum=1024, maximum=65535)
        raw["remote_port"] = _as_int(raw.get("remote_port"), DEFAULT_REMOTE_PORT, minimum=1024, maximum=65535)
        raw["drive_mount"] = _as_bool(raw.get("drive_mount"), False)
        raw["drive_cache_dir"] = str(raw.get("drive_cache_dir") or DEFAULT_DRIVE_CACHE_DIR).strip() or DEFAULT_DRIVE_CACHE_DIR
        raw["model_families"] = str(raw.get("model_families") or DEFAULT_MODEL_FAMILIES).strip() or DEFAULT_MODEL_FAMILIES
        raw["prefetch_models"] = _as_bool(raw.get("prefetch_models"), False)
        raw["ssh_identity"] = str(raw.get("ssh_identity") or "").strip()
        raw["auto_stop_after_train"] = _as_bool(raw.get("auto_stop_after_train"), True)
        raw["modal_project_dir"] = str(raw.get("modal_project_dir") or "").strip()
        raw["configured"] = configured
        return raw

    def _log(self, line: str, *, flush_state: bool = False) -> None:
        cleaned = _clean_line(line)
        if not cleaned:
            return
        now = self._clock()
        with self._lock:
            self._logs = [*self._logs[-239:], cleaned]
            if flush_state or (now - self._last_log_save_at) >= 0.8:
                self._last_log_save_at = now
                self._save_state_locked()

    # -- status ---------------------------------------------------------
    def status(self) -> dict[str, Any]:
        config = self._config()
        with self._lock:
            phase = self._phase
            if phase == "unconfigured" and config["configured"]:
                phase = "stopped"
            wait: int | None = None
            idle_mins = int(config["idle_timeout_minutes"])
            if (
                phase == "ready"
                and config["auto_stop"]
                and idle_mins > 0
                and not self._keepalive
            ):
                anchor = self._last_activity_at or self._ready_at or self._idle_since
                if anchor is not None:
                    wait = max(0, int(idle_mins * 60 - (self._clock() - float(anchor))))
            detail = self._detail
            if phase == "provisioning":
                detail = f"正在申请 Colab 会话（{config['accelerator']}）…"
            elif phase == "probing":
                detail = "正在连接远程内核并探测 GPU / 内存 / 磁盘…"
            elif phase == "mounting_drive":
                detail = "正在挂载 Google Drive 模型缓存…"
            elif phase == "bootstrapping_fizgig":
                detail = "正在 Colab 上拉取 Fizgig 源码并安装依赖…"
            elif phase == "starting_fizgig":
                detail = "正在启动 Fizgig 训练服务…"
            elif phase == "opening_tunnel":
                detail = f"正在建立 SSH 本地隧道（127.0.0.1:{config['local_port']}）并等待就绪…"
            elif phase == "stopping":
                detail = "正在停止 Colab 会话并释放算力…"
            elif phase == "stopped" and not detail:
                detail = "Colab 会话未运行，资源已释放"
            elif phase == "unconfigured" and not detail:
                detail = "请先安装 google-colab-cli 并填写会话名"
            if self._error and phase == "error":
                detail = self._error
            return {
                **config,
                "phase": phase,
                "detail": detail,
                "error": self._error,
                "owned": self._owned,
                "logs": list(self._logs),
                "started_at": self._started_at,
                "ready_at": self._ready_at,
                "stopped_at": self._stopped_at,
                "last_sync_at": self._last_sync_at,
                "last_probe_at": self._last_probe_at,
                "auto_stopped": self._auto_stopped,
                "keepalive": bool(self._keepalive),
                "keepalive_reason": self._keepalive_reason,
                "keepalive_at": self._keepalive_at,
                "auto_release_blocked": bool(self._keepalive),
                "device": self._device,
                "resources": dict(self._resources),
                "session_url": self._session_url,
                "authenticated": self._authenticated,
                "auth_hint": self._auth_hint,
                "usage": self._usage,
                "usage_info": dict(self._usage_info) if isinstance(self._usage_info, dict) else None,
                "active_sessions": list(self._active_sessions),
                "fizgig_enabled": bool(config["fizgig_enabled"]),
                "fizgig_ready": bool(self._fizgig_ready),
                "fizgig_url": self._fizgig_url,
                "tunnel_active": bool(self._tunnel_proc is not None and self._tunnel_proc.poll() is None) if self._tunnel_proc is not None else bool(self._fizgig_ready),
                "drive_mounted": bool(self._drive_mounted),
                "drive_auth_waiting": bool(self._drive_auth_waiting),
                "drive_cache_dir": str(config["drive_cache_dir"]),
                "auto_stop_wait": wait,
                "holds": [
                    {"id": hold_id, "reason": reason}
                    for hold_id, reason in self._holds.items()
                ],
            }

    def set_keepalive(self, enabled: bool, reason: str = "") -> dict[str, Any]:
        """Persistently keep the Colab VM alive across idle and post-train auto-release."""
        with self._lock:
            self._keepalive = bool(enabled)
            self._keepalive_reason = str(reason or "") if enabled else ""
            self._keepalive_at = self._clock() if enabled else None
            if enabled:
                now = self._clock()
                self._idle_since = now
                self._last_activity_at = now
            self._save_state_locked()
        return self.status()

    def hold_runtime(self, hold_id: str, reason: str = "") -> None:
        with self._lock:
            self._holds[str(hold_id)] = str(reason or "task")

    def release_runtime(self, hold_id: str) -> None:
        with self._lock:
            self._holds.pop(str(hold_id), None)

    def touch_activity(self) -> None:
        with self._lock:
            self._last_activity_at = self._clock()
            self._idle_since = self._last_activity_at
            self._save_state_locked()

    # -- lifecycle ------------------------------------------------------
    def start(self, *, wait: bool = False) -> dict[str, Any]:
        already_running = False
        thread: threading.Thread | None = None
        with self._lock:
            if self._phase in ACTIVE_PHASES:
                already_running = True
            else:
                config = self._config()
                if not config["cli_resolved"]:
                    raise ColabRuntimeError(
                        "未找到可执行的 Colab CLI（请安装 google-colab-cli 或配置 cli_path）"
                    )
                validate_session_name(config["session_name"])
                if not config["session_name"]:
                    raise ColabRuntimeError("Colab 启动配置不完整：请先填写会话名 (session_name)")
                self._phase = "provisioning"
                self._owned = False
                self._error = ""
                self._detail = f"正在申请 Colab 会话（{config['accelerator']}）…"
                self._auth_hint = ""
                self._logs = []
                self._device = ""
                self._resources = {}
                self._session_url = ""
                self._fizgig_ready = False
                self._fizgig_url = ""
                self._drive_mounted = False
                self._drive_auth_waiting = False
                self._started_at = self._clock()
                self._ready_at = None
                self._stopped_at = None
                self._idle_since = None
                self._last_activity_at = None
                self._auto_stopped = False
                self._keepalive = False
                self._keepalive_reason = ""
                self._keepalive_at = None
                self._cancel.clear()
                self._save_state_locked()
                thread = threading.Thread(
                    target=self._start_worker,
                    name=f"lf-colab-start-{config['session_name']}",
                    daemon=True,
                )
                self._thread = thread
                thread.start()
                self.ensure_monitor()
        if already_running:
            return self.status()
        if wait and thread is not None:
            thread.join()
        return self.status()

    def _start_worker(self) -> None:
        config = self._config()
        session_name = config["session_name"]
        accel = config["accelerator"]
        try:
            self._log(
                f"申请 Colab 会话 {session_name} · 算力 {accel}"
                f"{' · High-Mem' if config['high_mem'] else ''} · 认证 {config['auth_mode']}"
            )
            code, output = self._create_session(config, self._log)
            if self._cancel.is_set():
                return
            if code != 0:
                if looks_unauthenticated(output):
                    hint = auth_login_hint(config["auth_mode"], config["cli_resolved"])
                    with self._lock:
                        self._authenticated = False
                        self._auth_hint = hint
                        self._save_state_locked()
                    raise ColabRuntimeError(f"Colab 认证未完成：{hint}")
                if looks_session_exists(output):
                    self._log(f"会话 {session_name} 已存在，直接进入远端探活")
                elif looks_allocation_refused(output):
                    reused = False
                    active_rows: list[str] = []
                    try:
                        s_code, s_out = self._list_sessions(config)
                        if s_code == 0:
                            active_rows = parse_sessions_output(s_out)
                            if _session_in_list(session_name, active_rows):
                                self._log(f"检测到会话 {session_name} 已在运行中，直接复用并继续部署")
                                reused = True
                    except Exception:
                        active_rows = []
                    if not reused:
                        try:
                            p_code, p_out = self._probe_session(config)
                            if p_code == 0 and parse_probe_output(p_out) is not None:
                                self._log(f"探活成功，复用现有会话 {session_name} 并继续部署")
                                reused = True
                        except Exception:
                            pass
                    if not reused:
                        tail = _clean_line(output).strip()[-500:]
                        extra = ""
                        if active_rows:
                            extra = f"；当前活跃会话：{'、'.join(active_rows[:3])}"
                        raise ColabRuntimeError(
                            f"colab new 退出码 {code}{extra}" + (f"；{tail}" if tail else "")
                        )
                else:
                    tail = _clean_line(output).strip()[-500:]
                    raise ColabRuntimeError(
                        f"colab new 退出码 {code}" + (f"；{tail}" if tail else "")
                    )

            with self._lock:
                self._authenticated = True
                self._auth_hint = ""
                self._phase = "probing"
                self._detail = "会话已分配，正在探测远程硬件资源…"
                self._save_state_locked()

            deadline = self._clock() + int(config["startup_timeout_seconds"])
            last_err = "远程内核尚未响应"
            parsed: dict[str, Any] | None = None
            while not self._cancel.is_set() and self._clock() <= deadline:
                p_code, p_out = self._probe_session(config)
                if self._cancel.is_set():
                    return
                if p_code == 0:
                    parsed = parse_probe_output(p_out)
                    if parsed is not None:
                        break
                    last_err = "探针脚本已执行但未返回有效 JSON"
                else:
                    if looks_unauthenticated(p_out):
                        hint = auth_login_hint(config["auth_mode"], config["cli_resolved"])
                        with self._lock:
                            self._authenticated = False
                            self._auth_hint = hint
                            self._save_state_locked()
                        raise ColabRuntimeError(f"Colab 认证已失效：{hint}")
                    last_err = _clean_line(p_out).strip()[-240:] or last_err
                self._log(f"等待内核探活：{last_err}")
                if self._cancel.wait(self._probe_interval):
                    return

            if self._cancel.is_set():
                return
            if parsed is None:
                raise ColabRuntimeError(f"等待 Colab 探活超时：{last_err}")

            session_url = ""
            try:
                u_code, u_out = self._get_url(config)
                if u_code == 0:
                    session_url = extract_session_url(u_out)
            except Exception:
                session_url = ""

            device = str(parsed.get("device") or parsed.get("gpu_name") or "").strip()
            detail = _format_probe_detail(device, parsed)
            fizgig_url = ""
            fizgig_ready = False
            drive_mounted = False

            if config.get("fizgig_enabled"):
                if config.get("drive_mount", False):
                    with self._lock:
                        self._phase = "mounting_drive"
                        self._detail = "正在挂载 Google Drive 模型缓存…"
                        self._save_state_locked()
                    self._log(f"挂载 Google Drive 缓存目录：{config['drive_cache_dir']}")
                    dm_code, dm_out = self._mount_drive(config, self._log)
                    if self._cancel.is_set():
                        return
                    if dm_code == 0:
                        drive_mounted = True
                        self._log("Google Drive 已挂载", flush_state=True)
                    else:
                        dm_clean = _clean_line(dm_out).strip()
                        if "could not be propagated" in dm_clean.lower():
                            dm_hint = "HTTP 400（授权尚未完成或选错 Google 账号）"
                        else:
                            dm_hint = dm_clean[-240:]
                        self._log(
                            f"Google Drive 挂载未完成（将回退到本地 SSD 缓存）：{dm_hint}",
                            flush_state=True,
                        )
                    with self._lock:
                        self._drive_auth_waiting = False
                else:
                    self._log("已关闭 Google Drive 挂载，模型缓存使用本地 SSD（Hugging Face 直拉）", flush_state=True)

                with self._lock:
                    self._drive_mounted = drive_mounted
                    self._phase = "bootstrapping_fizgig"
                    self._detail = "正在拉取 Fizgig 源码并安装依赖…"
                    self._save_state_locked()
                bs_code, bs_out = self._bootstrap_fizgig(config, self._log)
                if self._cancel.is_set():
                    return
                if bs_code != 0:
                    tail = _clean_line(bs_out).strip()[-500:]
                    raise ColabRuntimeError(
                        f"Colab Fizgig 部署失败（退出码 {bs_code}）" + (f"；{tail}" if tail else "")
                    )

                # Sync Hugging Face token securely (0600 file, never logged or in argv)
                if callable(self._hf_token_getter):
                    try:
                        hf_tok = str(self._hf_token_getter() or "").strip()
                        if hf_tok:
                            self._log("正在同步 Hugging Face 令牌至 Colab VM (0600)…", flush_state=True)
                            tok_code, tok_out = self._sync_hf_token_fn(config, hf_tok)
                            if tok_code == 0:
                                self._log("已同步 Hugging Face 令牌至 Colab VM (0600)", flush_state=True)
                            else:
                                self._log(f"HF 令牌同步警告：{_clean_line(tok_out).strip()[-180:]}", flush_state=True)
                        else:
                            self._log("未配置 Hugging Face 令牌，跳过同步", flush_state=True)
                    except Exception as exc:  # noqa: BLE001
                        self._log(f"HF 令牌同步跳过：{_clean_line(str(exc))}", flush_state=True)

                with self._lock:
                    self._phase = "starting_fizgig"
                    self._detail = "正在启动 Fizgig 训练服务…"
                    self._save_state_locked()
                self._log(f"准备通过 SSH 启动远端 Fizgig 服务 (127.0.0.1:{int(config['remote_port'])})…", flush_state=True)
                sv_code, sv_out = self._start_fizgig_service(config, self._log)
                if self._cancel.is_set():
                    return
                if sv_code != 0:
                    tail = _clean_line(sv_out).strip()[-500:]
                    raise ColabRuntimeError(
                        f"启动 Fizgig 服务失败（退出码 {sv_code}）" + (f"；{tail}" if tail else "")
                    )

                local_port = int(config["local_port"])
                fizgig_url = f"http://127.0.0.1:{local_port}"
                with self._lock:
                    self._phase = "opening_tunnel"
                    self._detail = f"正在建立 SSH 本地隧道 ({fizgig_url})…"
                    self._save_state_locked()
                tunnel_proc = self._open_tunnel(config, self._log)
                if self._cancel.is_set():
                    self._terminate(tunnel_proc)
                    return
                with self._lock:
                    self._tunnel_proc = tunnel_proc

                fz_deadline = self._clock() + max(60, int(config["startup_timeout_seconds"]))
                last_fz = "Fizgig 隧道尚未就绪"
                while not self._cancel.is_set() and self._clock() <= fz_deadline:
                    if isinstance(tunnel_proc, subprocess.Popen) and tunnel_proc.poll() is not None:
                        raise ColabRuntimeError(
                            f"SSH 隧道进程意外退出（exit {tunnel_proc.returncode}）"
                        )
                    ok, fz_detail = self._probe_fizgig(fizgig_url)
                    if ok:
                        fizgig_ready = True
                        detail = f"Colab Fizgig 已就绪 · {device or config['accelerator']} · {fizgig_url}"
                        break
                    last_fz = fz_detail or last_fz
                    if self._cancel.wait(self._probe_interval):
                        return
                if self._cancel.is_set():
                    return
                if not fizgig_ready:
                    raise ColabRuntimeError(f"等待 Colab Fizgig 就绪超时：{last_fz}")

            usage_text, usage_info = self._refresh_usage(config)

            now = self._clock()
            with self._lock:
                if self._cancel.is_set():
                    return
                self._phase = "ready"
                self._owned = True
                self._ready_at = now
                self._idle_since = now
                self._last_activity_at = now
                self._error = ""
                self._detail = detail
                self._device = device
                self._resources = parsed
                self._session_url = session_url
                self._fizgig_ready = fizgig_ready
                self._fizgig_url = fizgig_url if fizgig_ready else ""
                self._drive_mounted = drive_mounted
                self._authenticated = True
                self._auth_hint = ""
                if usage_text:
                    self._usage = usage_text
                if usage_info is not None:
                    self._usage_info = usage_info
                self._save_state_locked()
            self._log(detail)
        except Exception as exc:  # noqa: BLE001
            error = _clean_line(str(exc))
            with self._lock:
                if self._cancel.is_set():
                    return
                self._phase = "error"
                self._error = error
                self._detail = error
                self._save_state_locked()
            self._log(f"启动失败：{error}")

    def stop(self, *, wait: bool = False, auto: bool = False) -> dict[str, Any]:
        already_stopping = False
        thread: threading.Thread | None = None
        proc: subprocess.Popen[str] | None = None
        tunnel_proc: subprocess.Popen[str] | None = None
        with self._lock:
            if self._phase == "stopping":
                already_stopping = True
            elif auto and self._keepalive:
                already_stopping = True
            else:
                self._phase = "stopping"
                self._error = ""
                self._detail = "正在停止 Colab 会话并释放算力…"
                self._auto_stopped = auto
                self._cancel.set()
                proc = self._proc
                tunnel_proc = self._tunnel_proc
                self._tunnel_proc = None
                self._save_state_locked()
                thread = threading.Thread(
                    target=self._stop_worker,
                    name="lf-colab-stop",
                    daemon=True,
                )
                thread.start()
        if already_stopping:
            return self.status()
        self._terminate(proc)
        self._terminate(tunnel_proc)
        if wait and thread is not None:
            thread.join()
        return self.status()

    def _stop_worker(self) -> None:
        config = self._config()
        try:
            code, output = self._stop_session(config)
            if code != 0 and not looks_session_missing(output):
                if looks_unauthenticated(output):
                    hint = auth_login_hint(config["auth_mode"], config["cli_resolved"])
                    with self._lock:
                        self._authenticated = False
                        self._auth_hint = hint
                        self._save_state_locked()
                    raise ColabRuntimeError(f"Colab 认证未完成，无法停止远端会话：{hint}")
                tail = _clean_line(output).strip()[-500:]
                raise ColabRuntimeError(
                    f"colab stop 退出码 {code}" + (f"；{tail}" if tail else "")
                )
            usage_text, usage_info = self._refresh_usage(config)
            active_sessions: list[str] = []
            try:
                s_code, s_out = self._list_sessions(config)
                if s_code == 0 and not looks_unauthenticated(s_out):
                    active_sessions = parse_sessions_output(s_out)
            except Exception:  # noqa: BLE001
                active_sessions = []
            with self._lock:
                self._phase = "stopped"
                self._owned = False
                self._stopped_at = self._clock()
                self._idle_since = None
                self._last_activity_at = None
                self._device = ""
                self._resources = {}
                self._session_url = ""
                self._fizgig_ready = False
                self._fizgig_url = ""
                self._drive_mounted = False
                self._active_sessions = active_sessions
                self._keepalive = False
                self._keepalive_reason = ""
                self._keepalive_at = None
                if usage_text:
                    self._usage = usage_text
                if usage_info is not None:
                    self._usage_info = usage_info
                self._detail = (
                    "Colab 会话已因空闲超时自动停止并释放"
                    if self._auto_stopped
                    else "Colab 会话已停止，算力资源已释放"
                )
                self._save_state_locked()
            self._log(self._detail, flush_state=True)
        except Exception as exc:  # noqa: BLE001
            error = _clean_line(str(exc))
            with self._lock:
                self._phase = "error"
                self._error = error
                self._detail = error
                self._save_state_locked()
            self._log(f"停止失败：{error}")

    def _refresh_usage(self, config: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
        try:
            u_code, u_out = self._get_usage(config)
            if u_code == 0:
                info = parse_usage_info(u_out)
                raw = info["raw"] if info else parse_usage_output(u_out)
                return raw, info
        except Exception:
            pass
        return "", None

    def probe(self) -> dict[str, Any]:
        """Synchronously inspect CLI, auth status, active sessions, usage, and target VM."""
        t0 = time.perf_counter()
        with self._lock:
            self._last_probe_at = self._clock()
            self._save_state_locked()
        config = self._config()
        if not config["cli_resolved"]:
            msg = "未找到可执行的 Colab CLI（请安装 google-colab-cli 或配置 cli_path）"
            with self._lock:
                self._authenticated = None
                self._auth_hint = ""
                self._detail = msg
                self._device = ""
                self._resources = {}
                if self._phase == "ready":
                    self._phase = "unconfigured"
                self._save_state_locked()
            return {
                "online": False,
                "latency_ms": None,
                "device": "",
                "detail": msg,
                "resources": {},
                "authenticated": None,
                "auth_hint": "",
                "usage": "",
                "active_sessions": [],
                "session_url": "",
            }

        try:
            s_code, s_out = self._list_sessions(config)
        except Exception as exc:  # noqa: BLE001
            msg = _clean_line(str(exc))
            return {
                "online": False,
                "latency_ms": None,
                "device": "",
                "detail": msg,
                "resources": {},
                "authenticated": None,
                "auth_hint": "",
                "usage": "",
                "active_sessions": [],
                "session_url": "",
            }

        if looks_unauthenticated(s_out):
            hint = auth_login_hint(config["auth_mode"], config["cli_resolved"])
            detail = f"未登录 Colab：{hint}"
            with self._lock:
                self._authenticated = False
                self._auth_hint = hint
                self._device = ""
                self._resources = {}
                self._session_url = ""
                self._active_sessions = []
                if self._phase == "ready":
                    self._phase = "stopped"
                self._detail = detail
                self._save_state_locked()
            return {
                "online": False,
                "latency_ms": None,
                "device": "",
                "detail": detail,
                "resources": {},
                "authenticated": False,
                "auth_hint": hint,
                "usage": "",
                "active_sessions": [],
                "session_url": "",
            }

        if s_code != 0:
            detail = _clean_line(s_out).strip()[-300:] or f"colab sessions 退出码 {s_code}"
            with self._lock:
                self._detail = detail
                self._last_sync_at = self._clock()
                self._save_state_locked()
            return {
                "online": False,
                "latency_ms": None,
                "device": "",
                "detail": detail,
                "resources": {},
                "authenticated": None,
                "auth_hint": "",
                "usage": "",
                "active_sessions": list(self._active_sessions),
                "session_url": "",
            }

        active_sessions = parse_sessions_output(s_out)
        usage, usage_info = self._refresh_usage(config)

        # Probe target session if session_name is valid
        session_name = config["session_name"]
        if not session_name:
            detail = "已认证；请填写会话名 (session_name) 后申请或探测算力"
            with self._lock:
                self._authenticated = True
                self._auth_hint = ""
                self._usage = usage
                self._usage_info = usage_info
                self._active_sessions = active_sessions
                self._detail = detail
                self._save_state_locked()
            return {
                "online": False,
                "latency_ms": max(1, int(round((time.perf_counter() - t0) * 1000))),
                "device": "",
                "detail": detail,
                "resources": {},
                "authenticated": True,
                "auth_hint": "",
                "usage": usage,
                "usage_info": usage_info,
                "active_sessions": active_sessions,
                "session_url": "",
            }

        session_exists = _session_in_list(session_name, active_sessions)
        if not session_exists:
            detail = (
                f"已认证，会话「{session_name}」当前未运行（可点击「唤醒启动」申请 {config['accelerator']}）"
            )
            elapsed = max(1, int(round((time.perf_counter() - t0) * 1000)))
            now = self._clock()
            with self._lock:
                self._authenticated = True
                self._auth_hint = ""
                self._usage = usage
                self._usage_info = usage_info
                self._active_sessions = active_sessions
                self._device = ""
                self._resources = {}
                self._session_url = ""
                self._fizgig_ready = False
                self._fizgig_url = ""
                if self._phase == "ready":
                    self._phase = "stopped"
                if self._phase == "stopped":
                    self._keepalive = False
                    self._keepalive_reason = ""
                    self._keepalive_at = None
                self._error = ""
                self._detail = detail
                self._last_sync_at = now
                self._save_state_locked()
            return {
                "online": False,
                "latency_ms": elapsed,
                "device": "",
                "detail": detail,
                "resources": {},
                "authenticated": True,
                "auth_hint": "",
                "usage": usage,
                "usage_info": usage_info,
                "active_sessions": active_sessions,
                "session_url": "",
            }

        p_code, p_out = self._probe_session(config)
        elapsed = max(1, int(round((time.perf_counter() - t0) * 1000)))
        if p_code == 0:
            parsed = parse_probe_output(p_out) or {}
            device = str(parsed.get("device") or parsed.get("gpu_name") or "").strip()
            detail = _format_probe_detail(device, parsed)
            session_url = ""
            try:
                url_code, url_out = self._get_url(config)
                if url_code == 0:
                    session_url = extract_session_url(url_out)
            except Exception:
                session_url = ""
            fizgig_ready = False
            fizgig_url = ""
            if config.get("fizgig_enabled"):
                cand_url = f"http://127.0.0.1:{int(config['local_port'])}"
                fz_ok, _ = self._probe_fizgig(cand_url)
                if fz_ok:
                    fizgig_ready = True
                    fizgig_url = cand_url
            now = self._clock()
            with self._lock:
                self._authenticated = True
                self._auth_hint = ""
                self._usage = usage
                self._usage_info = usage_info
                self._active_sessions = active_sessions
                self._device = device
                self._resources = parsed
                self._session_url = session_url
                self._fizgig_ready = fizgig_ready
                self._fizgig_url = fizgig_url
                self._detail = detail
                self._error = ""
                if self._phase not in ACTIVE_PHASES:
                    self._phase = "ready"
                    self._ready_at = self._ready_at or now
                    self._last_activity_at = now
                    self._idle_since = now
                self._last_sync_at = now
                self._save_state_locked()
            return {
                "online": True,
                "latency_ms": elapsed,
                "device": device,
                "detail": detail,
                "resources": parsed,
                "authenticated": True,
                "auth_hint": "",
                "usage": usage,
                "usage_info": usage_info,
                "active_sessions": active_sessions,
                "session_url": session_url,
                "fizgig_ready": fizgig_ready,
                "fizgig_url": fizgig_url,
                "drive_mounted": bool(self._drive_mounted),
            }

        if looks_unauthenticated(p_out):
            hint = auth_login_hint(config["auth_mode"], config["cli_resolved"])
            detail = f"未登录 Colab：{hint}"
            with self._lock:
                self._authenticated = False
                self._auth_hint = hint
                self._device = ""
                self._resources = {}
                self._session_url = ""
                self._usage = ""
                self._usage_info = None
                self._active_sessions = active_sessions
                if self._phase == "ready":
                    self._phase = "stopped"
                self._detail = detail
                self._last_sync_at = self._clock()
                self._save_state_locked()
            return {
                "online": False,
                "latency_ms": None,
                "device": "",
                "detail": detail,
                "resources": {},
                "authenticated": False,
                "auth_hint": hint,
                "usage": "",
                "usage_info": None,
                "active_sessions": active_sessions,
                "session_url": "",
            }

        # Authenticated, but target session is not currently ready
        if session_exists:
            detail = (
                f"检测到活动会话「{session_name}」正在运行（内核探测未就绪：{_clean_line(p_out).strip()[-180:]})"
            )
        elif looks_session_missing(p_out):
            detail = (
                f"已认证，会话「{session_name}」当前未运行（可点击「唤醒启动」申请 {config['accelerator']}）"
            )
        else:
            detail = f"已认证，会话「{session_name}」未就绪：{_clean_line(p_out).strip()[-200:]}"
        with self._lock:
            self._authenticated = True
            self._auth_hint = ""
            self._usage = usage
            self._usage_info = usage_info
            self._active_sessions = active_sessions
            self._device = ""
            self._resources = {}
            self._session_url = ""
            if self._phase == "ready":
                self._phase = "stopped"
            self._detail = detail
            self._last_sync_at = self._clock()
            self._save_state_locked()
        return {
            "online": False,
            "latency_ms": None,
            "device": "",
            "detail": detail,
            "resources": {},
            "authenticated": True,
            "auth_hint": "",
            "usage": usage,
            "usage_info": usage_info,
            "active_sessions": active_sessions,
            "session_url": "",
        }

    def refresh_sessions(self) -> dict[str, Any]:
        """Query `colab sessions` and `colab usage` and update persisted runtime state."""
        config = self._config()
        s_code, s_out = self._list_sessions(config)
        if looks_unauthenticated(s_out):
            raise ColabRuntimeError(build_auth_hint(config))
        if s_code != 0:
            detail = _clean_line(s_out).strip()[-300:] or f"colab sessions 退出码 {s_code}"
            raise ColabRuntimeError(detail)
        active_sessions = parse_sessions_output(s_out)
        usage, usage_info = self._refresh_usage(config)
        session_name = str(config.get("session_name") or "").strip()
        matching_active = (
            _session_in_list(session_name, active_sessions)
            if session_name
            else bool(active_sessions)
        )
        now = self._clock()
        with self._lock:
            self._active_sessions = active_sessions
            self._authenticated = True
            self._last_sync_at = now
            if usage:
                self._usage = usage
            if usage_info is not None:
                self._usage_info = usage_info
            if self._phase == "ready" and not matching_active:
                self._phase = "stopped"
                self._keepalive = False
                self._keepalive_reason = ""
                self._keepalive_at = None
                self._device = ""
                self._resources = {}
                self._session_url = ""
                self._fizgig_ready = False
                self._fizgig_url = ""
                self._detail = (
                    f"Colab 会话「{session_name}」已不在活动会话列表中，已标记停止"
                    if session_name
                    else "Colab 会话已不在活动会话列表中，已标记停止"
                )
            elif self._phase == "stopped":
                if matching_active:
                    self._detail = (
                        f"检测到远端 Colab 会话「{session_name}」仍在运行（自动同步；"
                        "可点击检测确认内核与 GPU 状态）"
                    )
                elif "仍在运行" in self._detail:
                    self._detail = "Colab 会话未运行，算力资源已释放"
            self._save_state_locked()
        return {
            "active_sessions": active_sessions,
            "usage": usage,
            "usage_info": usage_info,
        }

    def stop_remote_session(self, endpoint: str) -> dict[str, Any]:
        """Terminate a specific Colab session/endpoint via `colab stop -s <endpoint>`."""
        config = self._config()
        target = str(endpoint or "").strip()
        if not target:
            raise ColabRuntimeError("未指定要终止的 Colab 会话")
        command = build_stop_session_command(config, target)
        try:
            result = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                env=_colab_env(),
                capture_output=True,
                text=True,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ColabRuntimeError(f"终止 Colab 会话失败：{exc}") from exc
        combined = "\n".join(part for part in (result.stdout, result.stderr) if part)
        if looks_unauthenticated(combined):
            raise ColabRuntimeError(build_auth_hint(config))
        if result.returncode != 0:
            detail = _clean_line(combined).strip()[-300:] or f"colab stop 退出码 {result.returncode}"
            raise ColabRuntimeError(detail)
        self._log(f"已终止远端 Colab 会话：{target}", flush_state=True)
        return self.refresh_sessions()

    def adopt_session(self, endpoint: str) -> dict[str, Any]:
        """Adopt a server-side Colab assignment (e.g. requested in the web UI)
        into the local CLI session store under the configured session name."""
        config = self._config()
        target = str(endpoint or "").strip()
        if not target or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", target):
            raise ColabRuntimeError("无效的 Colab 会话 ID")
        name = _session_name_or_raise(config)
        cli_path = resolve_cli(config)
        if not cli_path:
            raise ColabRuntimeError("未找到可执行的 Colab CLI（请安装 google-colab-cli 或填写 cli_path）")
        python_bin = _cli_python(str(cli_path))
        try:
            proc = subprocess.run(
                [
                    python_bin,
                    "-c",
                    ADOPT_SESSION_SCRIPT,
                    target,
                    name,
                    normalize_auth_mode(config.get("auth_mode")),
                ],
                stdin=subprocess.DEVNULL,
                env=_colab_env(),
                capture_output=True,
                text=True,
                timeout=60,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ColabRuntimeError(f"接管 Colab 会话失败：{exc}") from exc
        combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part).strip()
        if looks_unauthenticated(combined):
            raise ColabRuntimeError(build_auth_hint(config))
        parsed: dict[str, Any] | None = None
        for raw in (proc.stdout or "").splitlines():
            line = raw.strip()
            if line.startswith(ADOPT_SESSION_MARKER):
                try:
                    payload = json.loads(line[len(ADOPT_SESSION_MARKER):])
                except ValueError:
                    continue
                if isinstance(payload, dict):
                    parsed = payload
        if proc.returncode != 0 or not parsed or not parsed.get("ok"):
            detail = (
                str((parsed or {}).get("error") or "")
                or _clean_line(combined).strip()[-300:]
                or f"接管 Colab 会话退出码 {proc.returncode}"
            )
            raise ColabRuntimeError(detail)
        self._log(f"已接管 Colab 会话 {target} → 本地会话名 {name}", flush_state=True)
        self.refresh_sessions()
        return {
            "ok": True,
            "endpoint": target,
            "name": name,
            "accelerator": str(parsed.get("accelerator") or ""),
        }

    # -- idle auto-stop -------------------------------------------------
    def ensure_monitor(self) -> None:
        if not self._autostart:
            return
        if self._monitor and self._monitor.is_alive():
            return
        self._monitor_stop.clear()
        self._monitor = threading.Thread(
            target=self._monitor_loop,
            name="lf-colab-monitor",
            daemon=True,
        )
        self._monitor.start()

    def stop_monitor(self) -> None:
        self._monitor_stop.set()

    def _monitor_loop(self) -> None:
        while not self._monitor_stop.is_set():
            try:
                self.auto_tick()
            except Exception:
                pass
            self._monitor_stop.wait(self._auto_interval)

    def sync_hf_token(self, token: str) -> dict[str, Any]:
        clean = str(token or "").strip()
        if not clean:
            raise ColabRuntimeError("HF Token 为空")
        config = self._config()
        if not config["configured"]:
            raise ColabRuntimeError("Colab 配置不完整，无法同步 HF Token")
        code, output = self._sync_hf_token_fn(config, clean)
        if code != 0:
            raise ColabRuntimeError(f"同步 HF Token 到 Colab 失败：{_clean_line(output).strip()[-240:]}")
        self._log("已同步 Hugging Face 令牌至 Colab VM (0600)")
        return {"ok": True, "sessionName": config["session_name"]}

    def auto_tick(self, *, wait: bool = False) -> None:
        queue_busy = False
        if callable(self._queue_summary):
            try:
                jobs = list((self._queue_summary() or {}).get("jobs") or [])
                queue_busy = any(
                    job.get("status") in {"queued", "uploading", "starting", "running"}
                    for job in jobs
                )
            except Exception:
                queue_busy = True
        with self._lock:
            if self._phase != "ready":
                return
            config = self._config()
            idle_mins = int(config["idle_timeout_minutes"])
            if queue_busy:
                now = self._clock()
                self._idle_since = now
                self._last_activity_at = now
                self._save_state_locked()
                return
            if self._keepalive:
                return
            if not config["auto_stop"] or idle_mins <= 0 or self._holds:
                return
            anchor = self._last_activity_at or self._ready_at or self._idle_since
            if anchor is None:
                self._idle_since = self._clock()
                self._last_activity_at = self._idle_since
                self._save_state_locked()
                return
            if self._clock() - float(anchor) < idle_mins * 60:
                return
        self.stop(wait=wait, auto=True)

    def confirm_drive_auth(self) -> bool:
        """Send Enter to a waiting `colab drivemount` stdin after browser consent."""
        with self._lock:
            proc = self._proc
            waiting = self._drive_auth_waiting
            if proc is None or proc.poll() is not None or proc.stdin is None:
                self._drive_auth_waiting = False
                self._save_state_locked()
                return False
            try:
                proc.stdin.write(b"\n")
                proc.stdin.flush()
            except OSError:
                self._drive_auth_waiting = False
                self._save_state_locked()
                return False
            self._drive_auth_waiting = False
            self._detail = "已确认授权，正在向 Colab VM 传递 Google Drive 凭证…"
            self._save_state_locked()
        self._log("已确认 Google Drive 授权，继续挂载…", flush_state=True)
        return waiting or True

    # -- default Fizgig / Drive / SSH tunnel adapters -------------------
    def _check_drive_mounted_dir(
        self, config: dict[str, Any], on_line: Callable[[str], None] | None = None
    ) -> bool | None:
        """Check whether /content/drive/MyDrive exists without crashing on slow kernels."""
        try:
            ssh_code, ssh_out = self._stream_ssh_exec(
                config,
                "test -d /content/drive/MyDrive && echo DRIVE_OK || echo DRIVE_NO",
                timeout=20,
            )
            if ssh_code == 0:
                if "DRIVE_OK" in ssh_out:
                    return True
                if "DRIVE_NO" in ssh_out:
                    return False
        except (subprocess.TimeoutExpired, OSError, ColabRuntimeError) as exc:
            if on_line is not None:
                on_line(f"SSH 检测 Drive 挂载状态超时/跳过：{exc}")

        try:
            exec_res = subprocess.run(
                build_exec_command(config, timeout=15),
                input="import os; print('DRIVE_OK' if os.path.isdir('/content/drive/MyDrive') else 'DRIVE_NO')\n",
                env=_colab_env(),
                capture_output=True,
                text=True,
                timeout=25,
            )
            if exec_res.returncode == 0:
                out = exec_res.stdout or ""
                if "DRIVE_OK" in out:
                    return True
                if "DRIVE_NO" in out:
                    return False
        except (subprocess.TimeoutExpired, OSError) as exc:
            if on_line is not None:
                on_line(f"内核检测 Drive 挂载状态超时/跳过：{exc}")
        return None

    def _run_mount_drive(
        self, config: dict[str, Any], on_line: Callable[[str], None]
    ) -> tuple[int, str]:
        if self._check_drive_mounted_dir(config, on_line=on_line) is True:
            on_line("检测到 Google Drive 已挂载 (/content/drive/MyDrive)")
            return 0, "already mounted"

        def _on_drive_prompt() -> None:
            with self._lock:
                self._drive_auth_waiting = True
                self._detail = (
                    "请在浏览器完成 Google Drive 授权（选择与 colab whoami 相同的账号），"
                    "完成后点击「我已授权，继续挂载」"
                )
                self._save_state_locked()
            self._log(
                "等待你在浏览器中完成 Google Drive 授权，完成后请点击卡片上的「我已授权，继续挂载」按钮",
                flush_state=True,
            )

        code, out = self._stream_command(
            build_drivemount_command(config, "/content/drive"),
            on_line=on_line,
            timeout=600,
            stdin_pipe=True,
            interactive_prompt="press enter after you have granted access",
            on_prompt=_on_drive_prompt,
        )
        lowered = _clean_line(out).lower()
        if code != 0 or "mount failed" in lowered or "could not be propagated" in lowered:
            return (code or 1), out
        verified = self._check_drive_mounted_dir(config, on_line=on_line)
        if verified is False:
            return 1, out or "Drive mount directory /content/drive/MyDrive not found"
        return 0, out

    def _run_bootstrap_fizgig(
        self, config: dict[str, Any], on_line: Callable[[str], None]
    ) -> tuple[int, str]:
        import colab_fizgig
        from colab_fizgig import bootstrap as colab_bootstrap

        bs_path = colab_fizgig.bootstrap_file()
        patch_names = tuple(getattr(colab_bootstrap, "PATCH_NAMES", ()))
        uploads: list[tuple[Path, str]] = [
            (bs_path, f"{REMOTE_FIZGIG_BUNDLE_DIR}/bootstrap.py"),
        ]
        prep_cmd = f"mkdir -p {REMOTE_FIZGIG_BUNDLE_DIR}"
        if patch_names:
            p_refs, p_hf = colab_fizgig.patch_files(
                modal_project_dir=str(config.get("modal_project_dir") or "")
            )
            prep_cmd = f"mkdir -p {REMOTE_FIZGIG_BUNDLE_DIR}/patches"
            by_name = {p_refs.name: p_refs, p_hf.name: p_hf}
            for name in patch_names:
                patch_path = by_name.get(name)
                if patch_path is not None and patch_path.is_file():
                    uploads.append(
                        (patch_path, f"{REMOTE_FIZGIG_BUNDLE_DIR}/patches/{name}")
                    )

        mk_code, mk_out = self._stream_ssh_exec(
            config, prep_cmd, on_line=on_line, timeout=60
        )
        if mk_code != 0:
            return mk_code, mk_out

        for local_f, remote_f in uploads:
            if not local_f.is_file():
                continue
            on_line(f"上传 {local_f.name} -> {remote_f}")
            up = subprocess.run(
                build_upload_command(config, str(local_f), remote_f),
                stdin=subprocess.DEVNULL,
                env=_colab_env(),
                capture_output=True,
                text=True,
                timeout=120,
            )
            if up.returncode != 0:
                return up.returncode, (up.stderr or up.stdout or "")

        setup_cmd = (
            f"python3 {REMOTE_FIZGIG_BUNDLE_DIR}/bootstrap.py setup "
            f"--source {shlex.quote(REMOTE_FIZGIG_SOURCE)}"
        )
        if patch_names:
            setup_cmd += f" --patches-dir {REMOTE_FIZGIG_BUNDLE_DIR}/patches"
        code, out = self._stream_ssh_exec(
            config, setup_cmd, on_line=on_line, timeout=600
        )
        if code != 0:
            return code, out

        if config.get("prefetch_models") and config.get("model_families"):
            dl_drive_dir = (
                str(config.get("drive_cache_dir") or DEFAULT_DRIVE_CACHE_DIR)
                if config.get("drive_mount", False)
                else ""
            )
            dl_cmd = (
                f"python3 {REMOTE_FIZGIG_BUNDLE_DIR}/bootstrap.py download "
                f"--families {shlex.quote(str(config['model_families']))} "
                f"--training-only --no-include-tools "
                f"--workspace {shlex.quote(REMOTE_FIZGIG_WORKSPACE)} "
                f"--source {shlex.quote(REMOTE_FIZGIG_SOURCE)} "
                f"--drive-cache-dir {shlex.quote(dl_drive_dir)}"
            )
            on_line(f"预拉取模型族至缓存：{config['model_families']}")
            dl_code, dl_out = self._stream_ssh_exec(
                config, dl_cmd, on_line=on_line, timeout=3600
            )
            if dl_code != 0:
                return dl_code, dl_out
        return 0, out

    def _run_start_fizgig_service(
        self, config: dict[str, Any], on_line: Callable[[str], None]
    ) -> tuple[int, str]:
        remote_port = int(config["remote_port"])
        drive_dir = str(config.get("drive_cache_dir") or DEFAULT_DRIVE_CACHE_DIR) if config.get("drive_mount", False) else ""
        log_path = f"{REMOTE_FIZGIG_WORKSPACE}/fizgig_server.log"
        serve_argv = [
            "python3",
            f"{REMOTE_FIZGIG_BUNDLE_DIR}/bootstrap.py",
            "serve",
            "--replace",
            "--host",
            "127.0.0.1",
            "--port",
            str(remote_port),
            "--workspace",
            REMOTE_FIZGIG_WORKSPACE,
            "--source",
            REMOTE_FIZGIG_SOURCE,
            "--drive-cache-dir",
            drive_dir,
        ]
        launcher_code = (
            "import os, subprocess, sys; "
            "os.makedirs(os.path.dirname(sys.argv[1]), exist_ok=True); "
            "log = open(sys.argv[1], 'ab', buffering=0); "
            "p = subprocess.Popen(sys.argv[2:], stdin=subprocess.DEVNULL, stdout=log, "
            "stderr=subprocess.STDOUT, start_new_session=True, close_fds=True); "
            "log.close(); "
            "print(f'FIZGIG_LAUNCHED pid={p.pid}', flush=True)"
        )
        remote_cmd = shlex.join(["python3", "-c", launcher_code, log_path, *serve_argv])
        on_line(f"启动远端 Fizgig 服务 (127.0.0.1:{remote_port})")
        code, out = self._stream_ssh_exec(
            config, remote_cmd, on_line=on_line, timeout=60
        )
        if code != 0:
            on_line(f"远端启动命令退出码 {code}")
        return code, out

    def _run_open_tunnel(
        self, config: dict[str, Any], on_line: Callable[[str], None]
    ) -> subprocess.Popen[str]:
        cmd = build_ssh_tunnel_command(config, force=True)
        on_line(f"建立 SSH 隧道 127.0.0.1:{config['local_port']} -> Colab:127.0.0.1:{config['remote_port']}")
        try:
            return subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                env=_colab_env(),
                text=True,
                start_new_session=True,
            )
        except OSError as exc:
            raise ColabRuntimeError(f"启动 SSH 隧道失败：{exc}") from exc

    def _run_probe_fizgig(self, url: str) -> tuple[bool, str]:
        from .fizgig import FizgigClient, FizgigError

        try:
            client = FizgigClient(url, proxy_token="", timeout=6.0)
            client.schema()
            return True, "Fizgig 已就绪"
        except FizgigError as exc:
            return False, str(exc)

    def _run_sync_hf_token(self, config: dict[str, Any], token: str) -> tuple[int, str]:
        tmp_path: str | None = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix="lf-hf-tok-")
            os.chmod(tmp_path, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(token.strip() + "\n")
            mk_code, mk_out = self._stream_ssh_exec(
                config,
                "mkdir -p /root/.huggingface && chmod 700 /root/.huggingface",
                timeout=30,
            )
            if mk_code != 0:
                return mk_code, mk_out
            up = subprocess.run(
                build_upload_command(config, tmp_path, "/root/.huggingface/token"),
                stdin=subprocess.DEVNULL,
                env=_colab_env(),
                capture_output=True,
                text=True,
                timeout=30,
            )
            if up.returncode != 0:
                return up.returncode, (up.stderr or up.stdout or "")
            ch_code, ch_out = self._stream_ssh_exec(
                config, "chmod 600 /root/.huggingface/token", timeout=30
            )
            return ch_code, ch_out
        finally:
            if tmp_path:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    # -- default CLI adapters -------------------------------------------
    def _run_create_session(
        self, config: dict[str, Any], on_line: Callable[[str], None]
    ) -> tuple[int, str]:
        command = build_new_command(config)
        timeout = max(60, int(config["startup_timeout_seconds"]))
        return self._stream_command(command, on_line=on_line, timeout=timeout)

    def _run_stop_session(self, config: dict[str, Any]) -> tuple[int, str]:
        command = build_stop_command(config)
        try:
            result = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                env=_colab_env(),
                capture_output=True,
                text=True,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ColabRuntimeError(f"执行 colab stop 失败：{exc}") from exc
        return result.returncode, "\n".join(
            part for part in (result.stdout, result.stderr) if part
        )

    def _run_probe_session(self, config: dict[str, Any]) -> tuple[int, str]:
        command = build_exec_command(config, timeout=30)
        try:
            result = subprocess.run(
                command,
                input=PROBE_SCRIPT,
                env=_colab_env(),
                capture_output=True,
                text=True,
                timeout=45,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 1, f"探活执行失败：{exc}"
        return result.returncode, "\n".join(
            part for part in (result.stdout, result.stderr) if part
        )

    def _run_list_sessions(self, config: dict[str, Any]) -> tuple[int, str]:
        command = build_sessions_command(config)
        try:
            result = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                env=_colab_env(),
                capture_output=True,
                text=True,
                timeout=20,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ColabRuntimeError(f"执行 colab sessions 失败：{exc}") from exc
        return result.returncode, "\n".join(
            part for part in (result.stdout, result.stderr) if part
        )

    def _run_get_usage(self, config: dict[str, Any]) -> tuple[int, str]:
        command = build_usage_command(config)
        try:
            result = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                env=_colab_env(),
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            return 1, ""
        return result.returncode, "\n".join(
            part for part in (result.stdout, result.stderr) if part
        )

    def _run_get_url(self, config: dict[str, Any]) -> tuple[int, str]:
        command = build_url_command(config)
        try:
            result = subprocess.run(
                command,
                stdin=subprocess.DEVNULL,
                env=_colab_env(),
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            return 1, ""
        return result.returncode, "\n".join(
            part for part in (result.stdout, result.stderr) if part
        )

    def _stream_ssh_exec(
        self,
        config: dict[str, Any],
        remote_cmd: str,
        *,
        on_line: Callable[[str], None] | None = None,
        timeout: float,
    ) -> tuple[int, str]:
        """Run a remote command over `colab ssh`, recovering from stale sessions."""
        sink = on_line or (lambda _line: None)
        code, out = self._stream_command(
            build_ssh_exec_command(config, remote_cmd),
            on_line=sink,
            timeout=timeout,
        )
        if code == 0 or not looks_ssh_busy(out):
            return code, out
        sink("检测到 Colab SSH 会话占用，等待后重试…")
        if self._cancel.wait(1.0):
            return code, out
        code, out = self._stream_command(
            build_ssh_exec_command(config, remote_cmd),
            on_line=sink,
            timeout=timeout,
        )
        if code == 0 or not looks_ssh_busy(out):
            return code, out
        sink("清理残留 SSH 会话后重试…")
        return self._stream_command(
            build_ssh_exec_command(config, remote_cmd, force=True),
            on_line=sink,
            timeout=timeout,
        )

    def _stream_command(
        self,
        command: list[str],
        *,
        on_line: Callable[[str], None],
        timeout: float,
        stdin_pipe: bool = False,
        interactive_prompt: str = "",
        on_prompt: Callable[[], None] | None = None,
    ) -> tuple[int, str]:
        try:
            proc = subprocess.Popen(
                command,
                stdin=subprocess.PIPE if stdin_pipe else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=_colab_env(),
                text=False,
                bufsize=0,
                start_new_session=True,
            )
        except OSError as exc:
            raise ColabRuntimeError(f"无法运行 Colab CLI：{exc}") from exc
        with self._lock:
            self._proc = proc
        lines: list[str] = []
        deadline = time.monotonic() + timeout
        sel = selectors.DefaultSelector()
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        buf = ""
        prompted = False
        prompt_needle = interactive_prompt.lower().strip()
        try:
            assert proc.stdout is not None
            fd = proc.stdout.fileno()
            sel.register(fd, selectors.EVENT_READ)
            while True:
                if self._cancel.is_set():
                    self._terminate(proc)
                    return -1, "\n".join(lines)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._terminate(proc)
                    raise ColabRuntimeError("Colab 命令执行超时")
                events = sel.select(timeout=min(0.5, remaining))
                if not events:
                    if proc.poll() is not None:
                        break
                    continue
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                buf += decoder.decode(chunk)
                while "\n" in buf or "\r" in buf:
                    nl_idx = buf.find("\n")
                    cr_idx = buf.find("\r")
                    if nl_idx == -1:
                        sep = cr_idx
                    elif cr_idx == -1:
                        sep = nl_idx
                    else:
                        sep = min(nl_idx, cr_idx)
                    raw_line = buf[:sep]
                    buf = buf[sep + 1 :]
                    line = _clean_line(raw_line)
                    if line:
                        lines.append(line)
                        on_line(line)
                if (
                    prompt_needle
                    and not prompted
                    and prompt_needle in buf.lower()
                ):
                    prompted = True
                    line = _clean_line(buf)
                    if line:
                        lines.append(line)
                        on_line(line)
                    buf = ""
                    if on_prompt is not None:
                        on_prompt()
            tail = _clean_line(buf + decoder.decode(b"", final=True))
            if tail:
                lines.append(tail)
                on_line(tail)
            code = proc.wait(timeout=max(1, deadline - time.monotonic()))
        finally:
            try:
                sel.close()
            except Exception:  # noqa: BLE001
                pass
            if stdin_pipe and proc.stdin is not None:
                try:
                    proc.stdin.close()
                except Exception:  # noqa: BLE001
                    pass
            with self._lock:
                if self._proc is proc:
                    self._proc = None
        return code, "\n".join(lines)

    @staticmethod
    def _terminate(proc: subprocess.Popen[str] | None) -> None:
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (AttributeError, OSError, ProcessLookupError):
            try:
                proc.terminate()
            except OSError:
                return
