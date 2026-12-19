"""Launch and supervise the Modal-hosted Fizgig deployment from Studio.

The Studio does not import the Modal SDK.  It drives the user's Modal CLI in
the configured ``modal-fizgig`` checkout, then polls the authenticated Fizgig
endpoint until the GPU container is accepting requests.  A small persisted
state machine makes the launch observable in the UI and lets the global
training queue release the deployment after work has drained.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time

from pathlib import Path
from typing import Any, Callable

from .atomicio import read_json, write_private_json
from . import backend_instances
from . import gpu_catalog


CONFIG_FILE = "modal.json"
STATE_FILE = "modal_state.json"
DEFAULT_WORKSPACE_VOLUME = "modal-fizgig-workspace"
INSTANCE_PREFIX = "md"
ACTIVE_PHASES = {"preparing", "deploying", "starting_fizgig", "stopping"}
DEFAULT_PROFILE_DIRS = (
    Path.home() / "Projects/Code/jupyter-nbs/modal/modal-fizgig",
    Path.home() / "modal-fizgig",
)

MODAL_NO_PROXY_HOSTS = (
    "api.modal.com",
    "modal.com",
    ".modal.com",
    ".modal.run",
)
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
MODAL_URL_RE = re.compile(
    r"https://[A-Za-z0-9][A-Za-z0-9.-]*\.modal\.run(?::\d+)?(?:/[^\s\"'<>]*)?"
)
SECRET_RE = re.compile(r"\b(?:wk|ws|ak|as)-[A-Za-z0-9._-]+")


class ModalRuntimeError(RuntimeError):
    """A launch/stop failure that can be shown to the user."""


def _detect_project_dir() -> str:
    configured = os.environ.get("MODAL_FIZGIG_DIR", "").strip()
    if configured:
        return str(Path(configured).expanduser())
    return str(next((path for path in DEFAULT_PROFILE_DIRS if path.is_dir()), ""))


def _config_path(data_dir: Path) -> Path:
    return Path(data_dir) / CONFIG_FILE


def _state_path(data_dir: Path) -> Path:
    return Path(data_dir) / STATE_FILE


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


def _allowed_gpus(values: Any) -> list[str]:
    """Known GPU ids, cheapest first; None/[] means the default set."""
    from . import gpu_catalog

    if values in (None, "", []):
        return list(gpu_catalog.DEFAULT_ALLOWED)
    normalized = gpu_catalog.normalize_allowed(values)
    return normalized or list(gpu_catalog.DEFAULT_ALLOWED)


def _coerce_instance(raw: dict[str, Any]) -> dict[str, Any]:
    """One Modal launch instance, with the defaults the launcher relies on."""
    return {
        "project_dir": str(raw.get("project_dir") or _detect_project_dir()).strip(),
        "app_file": str(raw.get("app_file") or "app.py").strip() or "app.py",
        "cli_path": str(raw.get("cli_path") or "").strip(),
        "app_name": str(raw.get("app_name") or "modal-fizgig").strip() or "modal-fizgig",
        "workspace_volume": str(
            raw.get("workspace_volume") or os.environ.get("FIZGIG_WORKSPACE_VOLUME")
            or DEFAULT_WORKSPACE_VOLUME
        ).strip() or DEFAULT_WORKSPACE_VOLUME,
        "profile": str(raw.get("profile") or "").strip(),
        "environment": str(raw.get("environment") or "").strip(),
        "gpu": str(raw.get("gpu") or "L4").strip() or "L4",
        "allowed_gpus": _allowed_gpus(raw.get("allowed_gpus")),
        "auto_gpu": _as_bool(raw.get("auto_gpu"), True),
        "min_containers": _as_int(raw.get("min_containers"), 1, minimum=0, maximum=1),
        "scaledown_seconds": _as_int(
            raw.get("scaledown_seconds"), 300, minimum=60, maximum=3600
        ),
        "prefetch_models": _as_bool(raw.get("prefetch_models"), False),
        "auto_proxy_token": _as_bool(raw.get("auto_proxy_token"), True),
        "auto_stop": _as_bool(raw.get("auto_stop"), True),
        "stop_grace_seconds": _as_int(
            raw.get("stop_grace_seconds"), 0, minimum=0, maximum=3600
        ),
        "startup_timeout_seconds": _as_int(
            raw.get("startup_timeout_seconds"), 1200, minimum=60, maximum=7200
        ),
    }


def _document(data_dir: Path) -> dict[str, Any]:
    raw = read_json(_config_path(data_dir), {}, expected_type=dict)
    legacy = raw if not isinstance(raw.get("instances"), list) else None
    return backend_instances.document(raw, prefix=INSTANCE_PREFIX,
                                      coerce=_coerce_instance, legacy=legacy)


def _write_document(data_dir: Path, document: dict[str, Any]) -> None:
    path = _config_path(data_dir)
    payload = {"active_id": document["active_id"], "instances": document["instances"]}
    write_private_json(path, payload, indent=2)


def load_config(data_dir: Path) -> dict[str, Any]:
    """The active instance's launch preferences, applying safe defaults."""
    return backend_instances.active(_document(data_dir))


def save_config(data_dir: Path, patch: dict[str, Any]) -> dict[str, Any]:
    """Merge and persist launch preferences into the active instance."""
    document = _document(data_dir)
    config = backend_instances.active(document)
    for key in config:
        if key not in patch or patch[key] is None:
            continue
        value = patch[key]
        if key in {"project_dir", "cli_path"}:
            config[key] = str(value).strip()
        elif key == "app_file":
            config[key] = str(value).strip() or "app.py"
        elif key in {"app_name", "workspace_volume", "profile", "environment", "gpu"}:
            config[key] = str(value).strip() or config[key]
        elif key == "allowed_gpus":
            config[key] = _allowed_gpus(value)
        elif key == "auto_gpu":
            config[key] = _as_bool(value, config[key])
        elif key == "min_containers":
            config[key] = _as_int(value, config[key], minimum=0, maximum=1)
        elif key == "scaledown_seconds":
            config[key] = _as_int(value, config[key], minimum=60, maximum=3600)
        elif key == "stop_grace_seconds":
            config[key] = _as_int(value, config[key], minimum=0, maximum=3600)
        elif key == "startup_timeout_seconds":
            config[key] = _as_int(value, config[key], minimum=60, maximum=7200)
        elif key in {"prefetch_models", "auto_proxy_token", "auto_stop"}:
            config[key] = _as_bool(value, config[key])
    config["updated"] = time.time()
    _write_document(data_dir, document)
    return config


def public_instance(instance: dict[str, Any]) -> dict[str, Any]:
    return {
        **{key: value for key, value in instance.items()
           if key not in {"created", "updated"}},
        "created": instance["created"],
        "updated": instance["updated"],
    }


def public_instances(data_dir: Path) -> dict[str, Any]:
    document = _document(data_dir)
    return {
        "active_id": document["active_id"],
        "instances": [public_instance(item) for item in document["instances"]],
    }


def create_instance(data_dir: Path, values: dict[str, Any] | None = None,
                    *, name: str = "") -> dict[str, Any]:
    document = _document(data_dir)
    values = values or {}
    defaults = _coerce_instance({})
    untouched = len(document["instances"]) == 1 and all(
        document["instances"][0].get(key) == value for key, value in defaults.items())
    if untouched and _coerce_instance(values) != defaults:
        # A fresh install starts with one untouched instance; configure it in place.
        backend_instances.update(
            document, document["active_id"], coerce=_coerce_instance,
            patch={**values, "name": name or backend_instances.fallback_name(values)})
    else:
        backend_instances.create(document, prefix=INSTANCE_PREFIX,
                                 coerce=_coerce_instance, values=values, name=name)
    _write_document(data_dir, document)
    return public_instances(data_dir)


def update_instance(data_dir: Path, instance_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    document = _document(data_dir)
    backend_instances.update(document, instance_id, coerce=_coerce_instance, patch=patch)
    _write_document(data_dir, document)
    return public_instances(data_dir)


def delete_instance(data_dir: Path, instance_id: str) -> dict[str, Any]:
    document = _document(data_dir)
    backend_instances.delete(document, instance_id)
    _write_document(data_dir, document)
    return public_instances(data_dir)


def select_instance(data_dir: Path, instance_id: str) -> dict[str, Any]:
    document = _document(data_dir)
    backend_instances.select(document, instance_id)
    _write_document(data_dir, document)
    return public_instances(data_dir)


def diagnostics(data_dir: Path, instance_id: str) -> dict[str, Any]:
    """Path checks for one instance without switching the active one."""
    instance = backend_instances.require(_document(data_dir), instance_id)
    return public_config(data_dir, instance)
    return Path(raw).expanduser() if raw else Path()


def _resolve_app_file(config: dict[str, Any], project: Path) -> Path:
    raw = Path(str(config.get("app_file") or "app.py")).expanduser()
    return raw if raw.is_absolute() else project / raw


def _resolve_cli(config: dict[str, Any], project: Path) -> Path | None:
    configured = str(config.get("cli_path") or "").strip()
    configured_path = Path(configured).expanduser() if configured else None
    if configured_path is not None and not configured_path.is_absolute():
        configured_path = project / configured_path
    candidates = [
        configured_path,
        project / ".venv" / "bin" / "modal",
        Path(shutil.which("modal")) if shutil.which("modal") else None,
    ]
    for candidate in candidates:
        if candidate and candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def public_config(data_dir: Path, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Launch preferences plus the resolved local paths the UI can explain."""
    config = load_config(data_dir) if config is None else config
    raw_project = str(config.get("project_dir") or "").strip()
    project = Path(raw_project).expanduser() if raw_project else Path("")
    app_file = _resolve_app_file(config, project)
    cli = _resolve_cli(config, project)
    project_exists = bool(raw_project) and project.is_dir()
    app_file_exists = project_exists and app_file.is_file()
    return {
        **config,
        "project_dir": str(project) if raw_project else "",
        "app_file_resolved": str(app_file) if project_exists else "",
        "cli_resolved": str(cli) if cli else "",
        "cli_found": cli is not None,
        "project_exists": project_exists,
        "app_file_exists": app_file_exists,
        "configured": project_exists and app_file_exists and cli is not None,
    }


def _flag_args(config: dict[str, Any]) -> list[str]:
    args: list[str] = []
    if config.get("profile"):
        args.extend(["--profile", str(config["profile"])])
    if config.get("environment"):
        args.extend(["--env", str(config["environment"])])
    return args


def build_deploy_command(config: dict[str, Any]) -> list[str]:
    cli = str(config.get("cli_resolved") or "")
    app_file = str(config.get("app_file_resolved") or "")
    if not cli or not app_file:
        raise ModalRuntimeError("Modal CLI 或 modal-fizgig 项目路径尚未配置完整")
    return [cli, "deploy", *_flag_args(config), app_file]


def build_stop_command(config: dict[str, Any]) -> list[str]:
    cli = str(config.get("cli_resolved") or "")
    if not cli:
        raise ModalRuntimeError("Modal CLI 尚未配置")
    app_name = str(config.get("app_name") or "modal-fizgig")
    return [cli, "app", "stop", app_name, "-y", *_flag_args(config)]


def build_token_command(config: dict[str, Any]) -> list[str]:
    cli = str(config.get("cli_resolved") or "")
    if not cli:
        raise ModalRuntimeError("Modal CLI 尚未配置")
    command = [cli, "workspace", "proxy-tokens", "create",
               "--name", "latent-forge", "--json"]
    if config.get("profile"):
        command.extend(["--profile", str(config["profile"])])
    return command


def build_deploy_env(config: dict[str, Any]) -> dict[str, str]:
    env = _modal_env()
    env.update({
        "FIZGIG_APP_NAME": str(config.get("app_name") or "modal-fizgig"),
        "FIZGIG_WORKSPACE_VOLUME": str(
            config.get("workspace_volume") or DEFAULT_WORKSPACE_VOLUME
        ),
        "MODAL_GPU": str(config.get("gpu") or "L4"),
        "FIZGIG_MIN_CONTAINERS": str(int(config.get("min_containers", 1))),
        "FIZGIG_SCALEDOWN_SECONDS": str(int(config.get("scaledown_seconds", 300))),
        "FIZGIG_PREFETCH_MODELS": "1" if config.get("prefetch_models") else "0",
    })
    return env


def _modal_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Keep Modal's gRPC control-plane traffic off the local HTTP proxy.

    macOS system proxies are often consumed by the Modal CLI even when no
    ``HTTPS_PROXY`` variable is exported.  A local Clash/Surge-style proxy may
    handle ordinary HTTPS but not Modal's HTTP/2 gRPC stream, which surfaces as
    ``Could not connect to the Modal server``.  Modal endpoints are directly
    reachable here; append them to NO_PROXY while preserving user entries.
    """
    env = dict((os.environ if base is None else base))
    existing = str(env.get("NO_PROXY") or env.get("no_proxy") or "")
    parts = [part.strip() for part in existing.split(",") if part.strip()]
    if "*" not in parts:
        lowered = {part.lower() for part in parts}
        for host in MODAL_NO_PROXY_HOSTS:
            if host.lower() not in lowered:
                parts.append(host)
    value = ",".join(parts)
    env["NO_PROXY"] = value
    env["no_proxy"] = value
    return env


def _clean_line(line: str) -> str:
    line = ANSI_RE.sub("", str(line or "")).replace("\r", "").rstrip()
    return SECRET_RE.sub("[redacted]", line)


def _extract_url(text: str, app_name: str) -> str:
    urls = []
    for match in MODAL_URL_RE.findall(ANSI_RE.sub("", text or "")):
        url = match.rstrip(".,);]")
        if url not in urls:
            urls.append(url)
    preferred = [url for url in urls if app_name and app_name in url]
    return (preferred or urls or [""])[-1]


def _known_modal_url(data_dir: Path) -> str:
    """The last *.modal.run endpoint this machine used (backup or live config)."""
    for name in ("fizgig.modal.bak.json", "fizgig.json"):
        payload = read_json(data_dir / name, None, expected_type=dict)
        if payload is None:
            continue
        url = str(payload.get("url") or "")
        if ".modal.run" in url:
            return url
    return ""


def _app_web_url(config: dict[str, Any]) -> str:
    """The deployed app's *.modal.run address, from `modal app list --json`.

    `modal deploy` only prints the dashboard link for a @modal.web_server app, so
    the endpoint has to be read back from Modal instead of guessed. Any string in
    the listing that looks like a Modal endpoint will do: the JSON keys differ
    between Modal releases (web_url / url / endpoint).
    """
    cli = str(config.get("cli_resolved") or "")
    if not cli:
        return ""
    args = [cli, "app", "list", "--json", *_flag_args(config)]
    try:
        result = subprocess.run(
            args,
            cwd=Path(config["project_dir"]) if config.get("project_dir") else None,
            env=_modal_env(),
            capture_output=True,
            text=True,
            timeout=25,      # a slow CLI must not hold the launch hostage
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    text = result.stdout or ""
    try:
        data = json.loads(text)
    except ValueError:
        return _extract_url(text, str(config.get("app_name") or ""))
    found: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif isinstance(node, str) and ".modal.run" in node:
            found.append(node.strip())

    walk(data)
    app_name = str(config.get("app_name") or "").replace("-", "")
    preferred = [url for url in found if app_name and app_name in url.replace("-", "")]
    return (preferred or found or [""])[0]


def _norm_json_row(row: dict[str, Any]) -> dict[str, Any]:
    """Normalize dict keys from Modal CLI JSON (handles snake_case and Title Case)."""
    return {re.sub(r"[^a-z0-9]+", "", str(k).lower()): v for k, v in row.items()}


def _parse_int_field(value: Any, default: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return max(0, int(value))
    text = str(value).strip()
    if not text:
        return default
    match = re.search(r"\d+", text)
    return int(match.group(0)) if match else default


def inspect_app_activity(config: dict[str, Any], *, timeout: float = 20.0) -> dict[str, Any]:
    """Query Modal control plane for active containers without waking *.modal.run.

    Uses ``modal app list --json`` and ``modal container list --json`` (read-only
    control-plane RPCs that never trigger cold starts or GPU billing).  Fails
    closed (``has_active_containers=False``) when the CLI is missing or errors.
    """
    app_name = str(config.get("app_name") or "modal-fizgig").strip() or "modal-fizgig"
    raw_project = str(config.get("project_dir") or "").strip()
    cli = str(config.get("cli_resolved") or "").strip()
    if not cli:
        resolved = _resolve_cli(config, Path(raw_project).expanduser() if raw_project else Path(""))
        cli = str(resolved) if resolved else ""

    if not cli:
        return {
            "checked": False,
            "cli_found": False,
            "app_name": app_name,
            "app_id": "",
            "app_state": "",
            "tasks": 0,
            "active_containers": 0,
            "has_active_containers": False,
            "error": "未找到可执行的 Modal CLI",
            "detail": "未找到可执行的 Modal CLI，已跳过 HTTP 探测以避免唤醒 GPU",
        }

    cwd = Path(raw_project).expanduser() if raw_project and Path(raw_project).expanduser().is_dir() else None
    env = _modal_env()

    try:
        app_proc = subprocess.run(
            [cli, "app", "list", "--json", *_flag_args(config)],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        err = _clean_line(str(exc))
        return {
            "checked": False,
            "cli_found": True,
            "app_name": app_name,
            "app_id": "",
            "app_state": "",
            "tasks": 0,
            "active_containers": 0,
            "has_active_containers": False,
            "error": err,
            "detail": f"Modal 控制面查询失败（{err}），已跳过 HTTP 探测以避免唤醒 GPU",
        }

    if app_proc.returncode != 0:
        err = _clean_line((app_proc.stderr or app_proc.stdout or "").strip())[-300:] or f"exit {app_proc.returncode}"
        return {
            "checked": False,
            "cli_found": True,
            "app_name": app_name,
            "app_id": "",
            "app_state": "",
            "tasks": 0,
            "active_containers": 0,
            "has_active_containers": False,
            "error": err,
            "detail": f"Modal 控制面查询失败（{err}），已跳过 HTTP 探测以避免唤醒 GPU",
        }

    try:
        apps_raw = json.loads(app_proc.stdout or "[]")
    except ValueError as exc:
        err = _clean_line(str(exc))
        return {
            "checked": False,
            "cli_found": True,
            "app_name": app_name,
            "app_id": "",
            "app_state": "",
            "tasks": 0,
            "active_containers": 0,
            "has_active_containers": False,
            "error": f"app list JSON 解析失败: {err}",
            "detail": "Modal 控制面返回格式不可解析，已跳过 HTTP 探测以避免唤醒 GPU",
        }

    app_name_norm = re.sub(r"[^a-z0-9]+", "", app_name.lower())
    matched_apps: list[dict[str, Any]] = []
    for item in apps_raw if isinstance(apps_raw, list) else []:
        if not isinstance(item, dict):
            continue
        norm = _norm_json_row(item)
        desc = str(norm.get("description") or norm.get("name") or norm.get("appname") or "").strip()
        desc_norm = re.sub(r"[^a-z0-9]+", "", desc.lower())
        if desc and desc_norm == app_name_norm:
            matched_apps.append(norm)

    def _app_rank(row: dict[str, Any]) -> tuple[int, int, str]:
        state = str(row.get("state") or "").strip().lower()
        tasks_val = _parse_int_field(row.get("tasks"), 0)
        state_score = 2 if state in {"deployed", "ephemeral", "running"} else (1 if state and state != "stopped" else 0)
        return (1 if tasks_val > 0 else 0, state_score, str(row.get("createdat") or ""))

    app_id = ""
    app_state = "not_found"
    tasks = 0
    if matched_apps:
        best = max(matched_apps, key=_app_rank)
        app_id = str(best.get("appid") or best.get("id") or "").strip()
        app_state = str(best.get("state") or "").strip().lower() or "unknown"
        tasks = _parse_int_field(best.get("tasks"), 0)

    # Best-effort container listing (also strictly control-plane, never wakes containers)
    active_containers = 0
    try:
        cnt_proc = subprocess.run(
            [cli, "container", "list", "--json", *_flag_args(config)],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if cnt_proc.returncode == 0:
            cnt_raw = json.loads(cnt_proc.stdout or "[]")
            for item in cnt_raw if isinstance(cnt_raw, list) else []:
                if not isinstance(item, dict):
                    continue
                norm = _norm_json_row(item)
                c_app_id = str(norm.get("appid") or "").strip()
                c_app_name = str(
                    norm.get("appname") or norm.get("description") or norm.get("app") or ""
                ).strip()
                c_app_norm = re.sub(r"[^a-z0-9]+", "", c_app_name.lower())
                c_state = str(norm.get("state") or norm.get("status") or "").strip().lower()
                if c_state in {"stopped", "terminated", "failed", "exited", "dead"}:
                    continue
                if (app_id and c_app_id == app_id) or (c_app_norm and c_app_norm == app_name_norm):
                    active_containers += 1
    except (OSError, subprocess.SubprocessError, ValueError):
        active_containers = 0

    has_active = (tasks > 0) or (active_containers > 0)
    effective_count = max(tasks, active_containers)
    if has_active:
        detail = f"Modal 控制面检测到 {effective_count} 个活跃容器（状态：{app_state or 'running'}）"
    elif app_state in {"deployed", "ephemeral"}:
        detail = "Modal App 已部署，当前 0 个活跃容器（休眠待机、未计费）；已跳过 HTTP 探测以免唤醒 GPU"
    else:
        detail = "Modal App 当前未运行（0 个活跃容器）；已跳过 HTTP 探测"

    return {
        "checked": True,
        "cli_found": True,
        "app_name": app_name,
        "app_id": app_id,
        "app_state": app_state,
        "tasks": tasks,
        "active_containers": active_containers,
        "has_active_containers": has_active,
        "error": "",
        "detail": detail,
    }


def _token_from_output(output: str) -> str:
    text = ANSI_RE.sub("", output or "").strip()
    try:
        payload = json.loads(text)
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        bearer = str(payload.get("Authorization") or "").strip()
        if bearer:
            return bearer
        key = str(payload.get("Modal-Key") or "").strip()
        secret = str(payload.get("Modal-Secret") or "").strip()
        if key and secret:
            return f"Bearer {key}.{secret}"
    match = re.search(r"Authorization:\s*(Bearer\s+\S+)", text)
    if match:
        return match.group(1).strip()
    raise ModalRuntimeError("Modal 创建代理令牌后没有返回可识别的 Authorization 值")


def _looks_like_missing_app(output: str) -> bool:
    lowered = (output or "").lower()
    return "no app with name" in lowered or "not found" in lowered or "no such app" in lowered


def _device_from_detail(detail: str) -> str:
    """Fizgig 已就绪 · NVIDIA L4 -> NVIDIA L4."""
    text = str(detail or "")
    if "·" not in text:
        return ""
    return text.split("·")[-1].strip()


def _gpu_spec(value: str) -> str:
    """Compare GPU specs: case, spaces and the L4->A10G arrow do not matter."""
    text = str(value or "").replace("→", "->").replace(",", "->")
    return " ".join(text.upper().split())

def _device_matches(want: str, device: str) -> bool:
    """Does the card Fizgig reports satisfy the requested spec?

    Modal returns either "NVIDIA L4" or "NVIDIA A10" for A10G (AWS naming),
    so the names are compared loosely after the vendor prefix is dropped.
    """
    if not device:
        return True                     # unknown: never force a redeploy on a guess
    wanted = _gpu_spec(want).replace("NVIDIA", "").split("->")[0].strip()
    have = _gpu_spec(device).replace("NVIDIA", "").strip()
    if not wanted:
        return True
    if wanted == have or have.startswith(wanted) or wanted.startswith(have):
        return True
    return wanted.startswith("A10") and have.startswith("A10")


class ModalRuntime:
    """Persisted Modal/Fizgig lifecycle with a queue-aware auto stop."""

    def __init__(
        self,
        data_dir: Callable[[], Path],
        *,
        queue_summary: Callable[[], dict[str, Any]],
        fizgig_config: Callable[[], dict[str, Any]],
        save_fizgig: Callable[[dict[str, Any]], None],
        deploy: Callable[[dict[str, Any], Callable[[str], None]], tuple[int, str]] | None = None,
        stop_app: Callable[[dict[str, Any]], tuple[int, str]] | None = None,
        ensure_token: Callable[[dict[str, Any]], str] | None = None,
        probe: Callable[[str, str], tuple[bool, str]] | None = None,
        clock: Callable[[], float] = time.time,
        autostart: bool = True,
        auto_interval: float = 5.0,
        probe_interval: float = 3.0,
    ):
        self._data_dir = data_dir
        self._queue_summary = queue_summary
        self._fizgig_config = fizgig_config
        self._save_fizgig = save_fizgig
        self._deploy = deploy or self._run_deploy
        self._stop_app = stop_app or self._run_stop
        self._ensure_token = ensure_token or self._run_token
        self._probe = probe or self._probe_fizgig
        self._clock = clock
        self._autostart = autostart
        self._auto_interval = max(0.05, float(auto_interval))
        self._probe_interval = max(0.05, float(probe_interval))
        self._lock = threading.RLock()
        self._state = self._read_state()
        self._phase = str(self._state.get("phase") or "unconfigured")
        interrupted_launch = False
        if self._phase in ACTIVE_PHASES:
            interrupted_launch = self._phase in {"deploying", "starting_fizgig", "stopping"}
            self._phase = "error"
            self._state["error"] = "Studio 重启时 Modal 启动流程尚未结束；先停止并释放，再重新启动以确认资源状态"
        self._owned = bool(self._state.get("owned")) or interrupted_launch
        self._logs: list[str] = list(self._state.get("logs") or [])[-240:]
        self._error = str(self._state.get("error") or "")
        self._detail = str(self._state.get("detail") or "")
        self._started_at = self._state.get("started_at")
        self._ready_at = self._state.get("ready_at")
        self._stopped_at = self._state.get("stopped_at")
        self._idle_since = self._state.get("idle_since")
        self._saw_work = bool(self._state.get("saw_work"))
        self._auto_stopped = bool(self._state.get("auto_stopped"))
        self._device = str(self._state.get("device") or "")
        self._holds: dict[str, str] = {}
        self._thread: threading.Thread | None = None
        self._monitor: threading.Thread | None = None
        self._monitor_stop = threading.Event()
        self._cancel = threading.Event()
        self._proc: subprocess.Popen[str] | None = None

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
            "saw_work": self._saw_work,
            "auto_stopped": self._auto_stopped,
            "device": self._device,
        }
        path = _state_path(self._data_dir())
        write_private_json(path, payload, indent=1)

    def _config(self) -> dict[str, Any]:
        return public_config(self._data_dir(), load_config(self._data_dir()))

    def _log(self, line: str) -> None:
        cleaned = _clean_line(line)
        if not cleaned:
            return
        with self._lock:
            self._logs = [*self._logs[-239:], cleaned]

    # -- status ---------------------------------------------------------
    def status(self) -> dict[str, Any]:
        # Read the queue before taking the runtime lock: the training worker
        # calls ready_state() while holding its own lock, so status must not
        # create the inverse lock order.
        try:
            queue = self._queue_summary()
            jobs = list(queue.get("jobs") or [])
        except Exception:
            queue, jobs = {}, []
        fizgig = self._fizgig_config()
        config = self._config()
        with self._lock:
            phase = self._phase
            if phase == "unconfigured" and config["configured"]:
                phase = "stopped"
            pending_approval = 0
            approved_tests = {str(job.get("parent_test")) for job in jobs if job.get("parent_test")}
            approved_tests.update(str(job.get("id")) for job in jobs if job.get("approved_job"))
            for job in jobs:
                if job.get("status") != "waiting_approval":
                    continue
                if str(job.get("id")) not in approved_tests:
                    pending_approval += 1
            busy = any(job.get("status") in {"uploading", "starting", "running", "queued"}
                       for job in jobs)
            wait = None
            if self._idle_since is not None and phase == "ready":
                wait = max(0, int(float(config["stop_grace_seconds"]) -
                                  (self._clock() - float(self._idle_since))))
            detail = self._detail
            if phase == "preparing":
                detail = "正在准备 Modal 代理令牌"
            elif phase == "deploying":
                detail = "正在部署 Modal 应用（首次构建镜像可能较久）"
            elif phase == "starting_fizgig":
                detail = "正在启动 Fizgig GPU 容器"
            elif phase == "stopping":
                detail = "正在停止 Modal 应用并释放 GPU"
            elif phase == "stopped" and not detail:
                detail = "Modal 应用已停止，GPU 资源已释放"
            elif phase == "unconfigured":
                detail = "填写 modal-fizgig 项目路径和 Modal CLI 后可一键启动"
            if self._error and phase in {"error", "stopped"}:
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
                "auto_stopped": self._auto_stopped,
                "device": self._device,
                "auto_stop_wait": wait,
                "holds": [{"id": hold_id, "reason": reason}
                          for hold_id, reason in self._holds.items()],
                "fizgig_url": str(fizgig.get("url") or ""),
                "has_proxy_token": bool(fizgig.get("proxy_token")),
                "gpu_catalog": gpu_catalog.catalog_payload(),
                "gpu_price_source": gpu_catalog.PRICE_SOURCE,
                "queue": {
                    "jobs": len(jobs),
                    "busy": busy,
                    "pending_approval": pending_approval,
                    "queued": sum(1 for job in jobs if job.get("status") == "queued"),
                },
            }

    def ready_state(self) -> tuple[bool, str]:
        """Whether the queue may start a run now.

        A Studio that has never been configured keeps the legacy behaviour and
        lets an independently deployed Fizgig handle the request.  Once launch
        management is configured, a stopped app is an explicit gate.

        A saved Fizgig URL is authoritative: Modal is only one way to provide
        that backend.  Direct Fizgig deployments must not be blocked just
        because an old Modal launch profile still exists.
        """
        config = self._config()
        fizgig = self._fizgig_config()
        with self._lock:
            phase = self._phase
            error = self._error
        if str(fizgig.get("url") or "").strip():
            if phase in ACTIVE_PHASES:
                return False, "Modal/Fizgig 正在启动，训练会继续排队"
            return True, ""
        if not config["configured"]:
            return True, ""
        if phase == "ready":
            return True, ""
        if phase in ACTIVE_PHASES:
            return False, "Modal/Fizgig 正在启动，训练会继续排队"
        return False, error or "Modal 尚未启动：先在训练队列启动 Modal + Fizgig"

    # -- config ---------------------------------------------------------
    def save(self, patch: dict[str, Any]) -> dict[str, Any]:
        save_config(self._data_dir(), patch)
        config = self._config()
        with self._lock:
            if self._phase == "unconfigured" and config["configured"]:
                self._phase = "stopped"
                self._detail = ""
                self._error = ""
                self._save_state_locked()
        return self.status()

    # -- start / stop ---------------------------------------------------
    def hold_runtime(self, hold_id: str, reason: str = "") -> None:
        with self._lock:
            self._holds[str(hold_id)] = str(reason or "workflow")

    def release_runtime(self, hold_id: str) -> None:
        with self._lock:
            self._holds.pop(str(hold_id), None)

    def start(self, *, wait: bool = False) -> dict[str, Any]:
        already_running = False
        with self._lock:
            if self._phase in ACTIVE_PHASES:
                already_running = True
            else:
                config = self._config()
                if not config["configured"]:
                    raise ModalRuntimeError(
                        "Modal 启动配置不完整：检查 modal-fizgig 目录、app.py 和 Modal CLI"
                    )
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", str(config["app_name"])):
                    raise ModalRuntimeError("App 名只能包含字母、数字、点、下划线和短横线")
                self._phase = "preparing"
                self._owned = False
                self._error = ""
                self._detail = ""
                self._logs = []
                self._started_at = self._clock()
                self._ready_at = None
                self._stopped_at = None
                self._idle_since = None
                self._saw_work = False
                self._auto_stopped = False
                self._cancel.clear()
                self._save_state_locked()
                self._thread = threading.Thread(
                    target=self._start_worker, name="lds-modal-start", daemon=True
                )
                thread = self._thread
                thread.start()
                self.ensure_monitor()
        if already_running:
            return self.status()
        if wait:
            thread.join()
        return self.status()

    def _start_worker(self) -> None:
        config = self._config()
        deployed = False
        try:
            fizgig = self._fizgig_config()
            token = str(fizgig.get("proxy_token") or "")
            if not token:
                if not config["auto_proxy_token"]:
                    raise ModalRuntimeError(
                        "缺少 Modal 代理令牌；在启动配置里填写，或启用自动生成"
                    )
                with self._lock:
                    self._phase = "preparing"
                    self._save_state_locked()
                self._log("正在创建 Modal 代理令牌…")
                token = self._ensure_token(config)
                if not token:
                    raise ModalRuntimeError("Modal 没有返回代理令牌")
                self._save_fizgig({"proxy_token": token})
                self._log("Modal 代理令牌已保存到本机")

            if self._cancel.is_set():
                raise ModalRuntimeError("启动已取消")

            with self._lock:
                self._phase = "deploying"
                self._save_state_locked()
            self._log(f"部署 {config['app_name']} · GPU {config['gpu']}")
            code, output = self._deploy(config, self._log)
            if self._cancel.is_set():
                raise ModalRuntimeError("启动已取消")
            if code != 0:
                raise ModalRuntimeError(f"Modal deploy 退出码 {code}；{output.strip()[-500:]}")
            deployed = True

            joined = "\n".join([*self._logs[-80:], output])
            # `modal deploy` prints the dashboard link only. The web_server
            # endpoint comes from Modal itself, or from the last launch that
            # worked; never from the saved Fizgig url when that is a local one.
            candidates: list[str] = []
            for candidate in (
                _extract_url(joined, str(config["app_name"])),
                _app_web_url(config),
                _known_modal_url(self._data_dir()),
                str(self._fizgig_config().get("url") or ""),
            ):
                if candidate and candidate not in candidates:
                    candidates.append(candidate)
            modal_candidates = [item for item in candidates if ".modal.run" in item]
            if not modal_candidates:
                raise ModalRuntimeError(
                    "Modal 部署成功，但没有拿到 *.modal.run 地址；"
                    "请在启动配置里填写 Fizgig Web URL"
                )
            url = modal_candidates[0]
            confirmed = False
            for candidate in (modal_candidates if len(modal_candidates) > 1 else []):
                ok, detail = self._probe(candidate, token)
                if ok:
                    url = candidate
                    confirmed = True
                    break
                self._log(f"{candidate} 还没响应：{detail}")
            self._save_fizgig({"url": url})
            with self._lock:
                self._phase = "starting_fizgig"
                self._detail = "Modal 已部署，正在唤醒 Fizgig"
                self._save_state_locked()
            self._log(f"Fizgig endpoint: {url}")
            if confirmed:
                with self._lock:
                    self._phase = "ready"
                    self._owned = True
                    self._ready_at = self._clock()
                    self._error = ""
                    self._detail = "Fizgig 已就绪"
                    self._save_state_locked()
                self._log("Fizgig 已就绪")
                return

            deadline = self._clock() + int(config["startup_timeout_seconds"])
            last = "Fizgig 还没有响应"
            while not self._cancel.is_set() and self._clock() <= deadline:
                ok, detail = self._probe(url, token)
                if ok:
                    with self._lock:
                        self._phase = "ready"
                        self._owned = True
                        self._ready_at = self._clock()
                        self._error = ""
                        self._detail = detail or "Fizgig 已就绪"
                        self._save_state_locked()
                    self._device = _device_from_detail(detail)
                    self._save_state_locked()
                    self._log(f"Fizgig 已就绪：{self._detail}")
                    return
                last = detail or last
                self._log(last)
                if self._cancel.wait(self._probe_interval):
                    break
            if self._cancel.is_set():
                raise ModalRuntimeError("启动已取消")
            raise ModalRuntimeError(f"等待 Fizgig 启动超时：{last}")
        except Exception as exc:  # noqa: BLE001 - surfaced as a launch failure
            error = _clean_line(str(exc))
            # A failed launch leaves the deployment alone: Modal bills per
            # request, an idle app costs nothing, and tearing it down only
            # turns the next attempt into another cold start.
            with self._lock:
                if self._cancel.is_set():
                    # stop() owns the final state; a cancelled deploy must not
                    # overwrite the resolved stopped/error status afterwards.
                    return
                self._phase = "error"
                self._owned = deployed
                self._error = error
                self._detail = self._error
                self._save_state_locked()
            self._log(f"启动失败：{self._error}")

    def stop(self, *, wait: bool = False, auto: bool = False) -> dict[str, Any]:
        already_stopping = False
        with self._lock:
            if self._phase == "stopping":
                already_stopping = True
            else:
                self._phase = "stopping"
                self._error = ""
                self._detail = "正在停止 Modal 应用并释放 GPU"
                self._auto_stopped = auto
                self._cancel.set()
                proc = self._proc
                self._save_state_locked()
                thread = threading.Thread(
                    target=self._stop_worker, name="lds-modal-stop", daemon=True
                )
                thread.start()
        if already_stopping:
            return self.status()
        self._terminate(proc)
        if wait:
            thread.join()
        return self.status()

    def current_gpu(self) -> str:
        """The GPU this instance deploys with (a fallback chain is allowed)."""
        return str(self._config().get("gpu") or "").strip()

    def fizgig_url(self) -> str:
        """Where the queue's Fizgig client points right now."""
        return str(self._fizgig_config().get("url") or "").strip()

    def launch_config(self) -> dict[str, Any]:
        """The active launch instance, as the settings panel sees it."""
        return self._config()

    def ensure_gpu(self, gpu_id: str, *, timeout: float = 600.0) -> tuple[bool, str]:
        """Redeploy on gpu_id when needed; the app must be idle.

        Two things can be wrong: the deployment spec (wanted vs configured) or
        the card the running container actually got. Modal's scheduler does not
        wait for a better card, so a fallback list like L4->A10G almost always
        lands on A10G and stays there for the container's whole life. The spec
        is therefore compared strictly, and the device Fizgig reports decides
        whether a redeploy is needed.
        """
        wanted = str(gpu_id or "").strip()
        if not wanted:
            return True, ""
        current = self.current_gpu()
        on_modal = ".modal.run" in self.fizgig_url()
        device = self._device
        if on_modal and not device and self._phase == "ready":
            ok, detail = self._probe(self.fizgig_url(), self._token())
            if ok:
                device = _device_from_detail(detail)
                if device:
                    self._device = device
                    self._save_state_locked()
        up = self._phase in {"ready", "starting_fizgig", "deploying", "preparing"}
        if up and _gpu_spec(current) == _gpu_spec(wanted)                 and _device_matches(wanted, device):
            return True, ""
        note = f"（容器实际是 {device}）" if device else ""
        self._log(f"切换 GPU：{current or '未设置'} → {wanted}{note}")
        save_config(self._data_dir(), {"gpu": wanted})
        if self._phase in {"ready", "starting_fizgig", "deploying", "preparing"}:
            self.stop(wait=True)
        self.start()
        # Not waited on here: the queue's ready_check parks the job until the
        # new container answers, so the queue lock is never held for minutes.
        return True, f"已开始切换到 {wanted}"

    def _token(self) -> str:
        return str(self._fizgig_config().get("proxy_token") or "")

    def _stop_worker(self) -> None:
        config = self._config()
        try:
            code, output = self._stop_app(config)
            if code != 0 and not _looks_like_missing_app(output):
                raise ModalRuntimeError(f"Modal app stop 退出码 {code}；{output.strip()[-500:]}")
            with self._lock:
                self._phase = "stopped"
                self._owned = False
                self._stopped_at = self._clock()
                self._idle_since = None
                self._detail = "Modal 应用已停止，GPU 资源已释放；Volume 中的模型和产物保留"
                self._save_state_locked()
            self._log(self._detail)
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._phase = "error"
                self._error = _clean_line(str(exc))
                self._detail = self._error
                self._save_state_locked()
            self._log(f"停止失败：{self._error}")

    # -- automatic release ---------------------------------------------
    def ensure_monitor(self) -> None:
        if not self._autostart:
            return
        if self._monitor and self._monitor.is_alive():
            return
        self._monitor_stop.clear()
        self._monitor = threading.Thread(
            target=self._monitor_loop, name="lds-modal-monitor", daemon=True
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

    def auto_tick(self, *, wait: bool = False) -> None:
        try:
            jobs = list((self._queue_summary().get("jobs") or []))
        except Exception:
            return
        with self._lock:
            if self._phase != "ready":
                return
            config = self._config()
            pending = any(job.get("status") in {
                "queued", "uploading", "starting", "running", "interrupted", "paused"
            }
                          for job in jobs)
            approved_tests = {str(job.get("parent_test")) for job in jobs if job.get("parent_test")}
            approved_tests.update(str(job.get("id")) for job in jobs if job.get("approved_job"))
            for job in jobs:
                if job.get("status") == "waiting_approval" and str(job.get("id")) not in approved_tests:
                    pending = True
            if jobs and not self._saw_work:
                self._saw_work = True
                self._save_state_locked()
            if self._holds:
                pending = True
            if pending or not self._saw_work or not config["auto_stop"]:
                if self._idle_since is not None:
                    self._idle_since = None
                    self._save_state_locked()
                return
            now = self._clock()
            if self._idle_since is None:
                self._idle_since = now
                self._save_state_locked()
                return
            if now - float(self._idle_since) < float(config["stop_grace_seconds"]):
                return
        self.stop(wait=wait, auto=True)

    # -- default Modal CLI adapters -------------------------------------
    def _run_deploy(self, config: dict[str, Any], on_line: Callable[[str], None]) -> tuple[int, str]:
        command = build_deploy_command(config)
        return self._stream_command(
            command,
            cwd=Path(config["project_dir"]),
            env=build_deploy_env(config),
            on_line=on_line,
            timeout=24 * 60 * 60 if config.get("prefetch_models") else 2 * 60 * 60,
        )

    def _run_stop(self, config: dict[str, Any]) -> tuple[int, str]:
        command = build_stop_command(config)
        try:
            result = subprocess.run(
                command,
                cwd=Path(config["project_dir"]) if config.get("project_dir") else None,
                env=_modal_env(),
                capture_output=True,
                text=True,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ModalRuntimeError(f"执行 Modal stop 失败：{exc}") from exc
        return result.returncode, "\n".join(part for part in (result.stdout, result.stderr) if part)

    def _run_token(self, config: dict[str, Any]) -> str:
        command = build_token_command(config)
        try:
            result = subprocess.run(
                command,
                cwd=Path(config["project_dir"]),
                env=_modal_env(),
                capture_output=True,
                text=True,
                timeout=90,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ModalRuntimeError(f"创建 Modal 代理令牌失败：{exc}") from exc
        if result.returncode != 0:
            raise ModalRuntimeError(
                f"创建 Modal 代理令牌失败（退出码 {result.returncode}）："
                f"{(result.stderr or result.stdout).strip()[-500:]}"
            )
        return _token_from_output(result.stdout)

    def fetch_volume_file(self, remote_path: str, target: Path) -> bool:
        """Recover a Fizgig output from the Modal volume after the app stops."""
        config = self._config()
        cli = str(config.get("cli_resolved") or "")
        volume = str(config.get("workspace_volume") or "").strip()
        if not cli or not volume:
            return False
        remote = str(remote_path or "").strip()
        if remote.startswith("/mnt/fizgig/"):
            remote = remote[len("/mnt/fizgig/"):]
        elif remote.startswith("/"):
            remote = remote[1:]
        if not remote or ".." in Path(remote).parts:
            return False
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        command = [
            cli, "volume", "get", volume, remote, str(target), "--force",
            *_flag_args(config),
        ]
        try:
            result = subprocess.run(
                command,
                cwd=Path(config["project_dir"]) if config.get("project_dir") else None,
                env=_modal_env(),
                capture_output=True,
                text=True,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired):
            target.unlink(missing_ok=True)
            return False
        if result.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
            target.unlink(missing_ok=True)
            return False
        return True

    def list_volume_dir(self, remote_path: str) -> list[dict]:
        """List a Modal volume directory while the app is stopped."""
        config = self._config()
        cli = str(config.get("cli_resolved") or "")
        volume = str(config.get("workspace_volume") or "").strip()
        if not cli or not volume:
            return []
        remote = str(remote_path or "").strip()
        if remote.startswith("/mnt/fizgig/"):
            remote = remote[len("/mnt/fizgig/"):]
        elif remote.startswith("/"):
            remote = remote[1:]
        if ".." in Path(remote).parts:
            return []
        command = [cli, "volume", "ls", volume, remote, "--json", *_flag_args(config)]
        try:
            result = subprocess.run(
                command,
                cwd=Path(config["project_dir"]) if config.get("project_dir") else None,
                env=_modal_env(),
                capture_output=True,
                text=True,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        if result.returncode != 0:
            return []
        try:
            rows = json.loads(result.stdout)
        except ValueError:
            return []
        entries = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            filename = str(row.get("filename") or "").strip()
            if not filename:
                continue
            entries.append({
                "name": Path(filename).name,
                "path": "/mnt/fizgig/" + filename.lstrip("/"),
                "type": str(row.get("type") or "file"),
                "size": int(row.get("size") or 0),
                "modified": str(row.get("created_modified") or ""),
            })
        return entries

    def _probe_fizgig(self, url: str, token: str) -> tuple[bool, str]:
        from .fizgig import FizgigClient, FizgigError

        try:
            client = FizgigClient(url, token, timeout=10)
            client.schema()
            try:
                stats = client.stats()
                device = str(stats.get("device_name") or "").strip()
            except FizgigError:
                device = ""
            return True, f"Fizgig 已就绪{(' · ' + device) if device else ''}"
        except FizgigError as exc:
            return False, str(exc)

    def _stream_command(
        self,
        command: list[str],
        *,
        cwd: Path | None,
        env: dict[str, str],
        on_line: Callable[[str], None],
        timeout: float,
    ) -> tuple[int, str]:
        try:
            proc = subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
        except OSError as exc:
            raise ModalRuntimeError(f"无法运行 Modal CLI：{exc}") from exc
        with self._lock:
            self._proc = proc
        lines: list[str] = []
        deadline = time.monotonic() + timeout
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = _clean_line(raw)
                if line:
                    lines.append(line)
                    on_line(line)
                if time.monotonic() > deadline:
                    self._terminate(proc)
                    raise ModalRuntimeError("Modal 命令执行超时")
            code = proc.wait(timeout=max(1, deadline - time.monotonic()))
        finally:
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
        except (OSError, ProcessLookupError):
            try:
                proc.terminate()
            except OSError:
                return
