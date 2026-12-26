"""Bootstrap, configure, prefetch models, and run Fizgig on Google Colab.

Aligned with modal-fizgig:
- Source: SurpassHR/Fizgig-MOSS-Image-Edit @ b60745b77a890e0ee566161b6f9f3664c511d76f
- Upstream already includes sample-refs and Hugging Face upload/restore endpoints;
  no runtime patches are applied by default.
- Workspace: fast local SSD (/content/fizgig)
- Persistent cache: Google Drive (/content/drive/MyDrive/fizgig_cache) when mounted,
  with graceful fallback to local cache (/content/fizgig-cache).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time

FIZGIG_SOURCE_URL = os.environ.get(
    "FIZGIG_SOURCE_URL",
    "https://github.com/SurpassHR/Fizgig-MOSS-Image-Edit.git",
)
FIZGIG_REF = os.environ.get("FIZGIG_REF", "main")
FIZGIG_COMMIT = os.environ.get(
    "FIZGIG_COMMIT",
    "b60745b77a890e0ee566161b6f9f3664c511d76f",
)
DEFAULT_FAMILIES = "moss_image"
DEFAULT_WORKSPACE = Path(os.environ.get("FIZGIG_WORKSPACE", "/content/fizgig"))
DEFAULT_SOURCE = Path(os.environ.get("FIZGIG_SOURCE_DIR", "/opt/fizgig"))
DEFAULT_DRIVE_CACHE = Path(
    os.environ.get("FIZGIG_DRIVE_CACHE_DIR", "/content/drive/MyDrive/fizgig_cache")
)
DEFAULT_LOCAL_CACHE = Path(os.environ.get("FIZGIG_LOCAL_CACHE_DIR", "/content/fizgig-cache"))
PATCH_NAMES: tuple[str, ...] = ()

TRAINING_ONLY_FETCH_SCRIPT = r'''
import sys
from fizgig.families.registry import FAMILIES as DESCRIPTIONS
from fizgig.scripts import fetch_models as fm

families = [f.strip() for f in sys.argv[1].split(",") if f.strip()]
include_tools = sys.argv[2] == "1"
include_optional = sys.argv[3] == "1"
models_dir = sys.argv[4]

def _training_allowed():
    for fam in families:
        desc = DESCRIPTIONS.get(fam)
        allowed = None
        if desc is not None:
            allowed = {
                f.pref_key
                for f in desc.model_files
                if f.required or f.role == "training_adapter"
            }
        entries = []
        for w in fm.FAMILIES.get(fam, []):
            if not isinstance(w, fm.Weight):
                continue
            caption_key = getattr(getattr(fm, "_CAPTION_TE", None), "pref_key", "")
            if allowed is None:
                if caption_key and w.pref_key == caption_key:
                    continue
            elif w.pref_key not in allowed:
                continue
            entries.append(w)
        yield fam, entries

filtered = dict(_training_allowed())
fm.FAMILIES = {**filtered, "tools": fm.FAMILIES.get("tools", [])}
if include_tools:
    families = [*families, "tools"]
else:
    families = [f for f in families if f != "tools"]
ok = fm.fetch(families, models_dir=models_dir, include_optional=include_optional)
sys.exit(0 if ok else 1)
'''
_SKIP_REQ_PKGS_IF_TORCH = frozenset({"torch", "torchvision", "torchaudio"})
_WINDOWS_ONLY_PKGS = frozenset({"pywin32", "triton-windows", "colorama", "msvc-runtime"})
_PKG_NAME_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)")


def workspace_prefs(workspace: Path, existing: dict | None = None) -> dict:
    """Add portable defaults without overwriting user preferences."""
    prefs = dict(existing or {})
    defaults = {
        "lora_output_dir": str(workspace / "output_loras"),
        "profiles_dir": str(workspace / "profiles"),
        "cache_dir": str(workspace / "cache"),
        "input_dataset_dir": str(workspace / "datasets"),
        "input_lora_dir": str(workspace / "input_loras"),
        "input_ref_dir": str(workspace / "input_refs"),
        "runpod_stop_when_done": "0",
        "lan_discovery": "0",
        "update_check": "0",
    }
    for key, value in defaults.items():
        prefs.setdefault(key, value)
    return prefs


def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def resolve_cache_roots(
    drive_cache_dir: Path | None = None,
    local_cache_dir: Path = DEFAULT_LOCAL_CACHE,
) -> tuple[Path, Path, bool]:
    """Return (models_root, hf_cache_root, using_drive)."""
    if drive_cache_dir is not None:
        drive_path = Path(drive_cache_dir)
        drive_mounted = drive_path.is_dir() or drive_path.parent.is_dir()
        if drive_mounted:
            models_root = drive_path / "models"
            for sub in (models_root, drive_path / "huggingface", drive_path / "insightface"):
                sub.mkdir(parents=True, exist_ok=True)
            return models_root, drive_path, True

    local_root = Path(local_cache_dir)
    models_root = local_root / "models"
    for sub in (models_root, local_root / "huggingface", local_root / "insightface"):
        sub.mkdir(parents=True, exist_ok=True)
    return models_root, local_root, False


def _ensure_symlink(link: Path, target: Path) -> None:
    resolved_target = target.resolve()
    resolved_target.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)

    if link.is_symlink():
        if link.resolve() == resolved_target:
            return
        link.unlink()
    elif link.exists():
        if any(link.iterdir()):
            for entry in list(link.iterdir()):
                dest = resolved_target / entry.name
                if not dest.exists():
                    shutil.move(str(entry), str(dest))
                else:
                    return
        shutil.rmtree(link, ignore_errors=True)

    link.symlink_to(resolved_target, target_is_directory=True)


def prepare_workspace(
    workspace: Path = DEFAULT_WORKSPACE,
    source: Path = DEFAULT_SOURCE,
    drive_cache_dir: Path | None = None,
    local_cache_dir: Path = DEFAULT_LOCAL_CACHE,
) -> tuple[dict, Path, Path, bool]:
    """Create fast local SSD workspace dirs and link models/ to persistent cache."""
    ws = Path(workspace)
    src = Path(source)
    for name in (
        "datasets",
        "output_loras",
        "profiles",
        "cache",
        "input_loras",
        "input_refs",
        "user_data",
    ):
        (ws / name).mkdir(parents=True, exist_ok=True)

    models_root, hf_cache_root, using_drive = resolve_cache_roots(
        drive_cache_dir=drive_cache_dir,
        local_cache_dir=local_cache_dir,
    )
    _ensure_symlink(ws / "models", models_root)
    src.mkdir(parents=True, exist_ok=True)
    _ensure_symlink(src / "user_data" / "models", models_root)

    prefs_file = ws / "user_data" / "prefs.json"
    existing: dict = {}
    if prefs_file.exists():
        try:
            loaded = json.loads(prefs_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, ValueError):
            pass
    prefs = workspace_prefs(ws, existing)
    _atomic_json(prefs_file, prefs)
    return prefs, models_root, hf_cache_root, using_drive


def runtime_env(
    workspace: Path = DEFAULT_WORKSPACE,
    source: Path = DEFAULT_SOURCE,
    hf_cache_root: Path = DEFAULT_LOCAL_CACHE,
    base: dict[str, str] | None = None,
) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    ws = Path(workspace)
    src = Path(source)
    hf_cache = Path(hf_cache_root)
    cache = ws / "cache"
    source_path = str(src / "src")
    inherited = env.get("PYTHONPATH", "")
    env.update(
        {
            "FIZGIG_HOME": str(ws),
            "FIZGIG_USER_DATA": str(ws / "user_data"),
            "FIZGIG_SOURCE_DIR": str(src),
            "PYTHONPATH": source_path + (os.pathsep + inherited if inherited else ""),
            "PYTHONUNBUFFERED": "1",
            "FIZGIG_HF_CACHE_ROOT": str(hf_cache),
            "HF_HOME": str(hf_cache / "huggingface"),
            "HUGGINGFACE_HUB_CACHE": str(hf_cache / "huggingface" / "hub"),
            "HF_HUB_CACHE": str(hf_cache / "huggingface" / "hub"),
            "INSIGHTFACE_HOME": str(hf_cache / "insightface"),
            "XDG_CACHE_HOME": str(hf_cache),
            "TORCHINDUCTOR_CACHE_DIR": str(cache / "torchinductor"),
            "TRITON_CACHE_DIR": str(cache / "triton"),
            "HF_XET_HIGH_PERFORMANCE": "1",
            "TOKENIZERS_PARALLELISM": "false",
            "ORT_DISABLE_TELEMETRY": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
        }
    )
    if (
        sys.platform != "win32"
        and not env.get("PYTORCH_CUDA_ALLOC_CONF")
        and env.get("FIZGIG_NO_EXPANDABLE") != "1"
    ):
        env["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"
    env.setdefault("KMP_BLOCKTIME", "0")
    env.setdefault("OMP_WAIT_POLICY", "PASSIVE")
    return env


def _prepare_runtime_dirs(env: dict[str, str]) -> None:
    for key in (
        "HF_HOME",
        "HUGGINGFACE_HUB_CACHE",
        "INSIGHTFACE_HOME",
        "TORCHINDUCTOR_CACHE_DIR",
        "TRITON_CACHE_DIR",
    ):
        Path(env[key]).mkdir(parents=True, exist_ok=True)


def _has_working_torch() -> bool:
    try:
        import torch  # noqa: F401

        return True
    except Exception:
        return False


def _strip_req_comment(raw: str) -> str:
    """Strip pip-style inline comments (` # ...`) without breaking URL `#egg=` fragments."""
    in_quote: str | None = None
    for idx, ch in enumerate(raw):
        if ch in ("'", '"'):
            if in_quote == ch:
                in_quote = None
            elif in_quote is None:
                in_quote = ch
        elif ch == "#" and in_quote is None:
            if idx == 0 or raw[idx - 1].isspace():
                return raw[:idx].strip()
    return raw.strip()


def _normalize_pkg_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower())


def _filter_requirements(req_file: Path, *, skip_torch: bool) -> list[str]:
    lines: list[str] = []
    for raw in req_file.read_text(encoding="utf-8").splitlines():
        line = _strip_req_comment(raw)
        if not line or line.startswith(("--", "-r", "-f")):
            continue
        if "sys_platform == 'win32'" in line or 'sys_platform == "win32"' in line:
            continue
        match = _PKG_NAME_RE.match(line)
        pkg = _normalize_pkg_name(match.group(1)) if match else ""
        if pkg in _WINDOWS_ONLY_PKGS:
            continue
        if skip_torch and pkg in _SKIP_REQ_PKGS_IF_TORCH:
            continue
        lines.append(line)
    return lines


def _apply_patch_idempotent(source: Path, patch_path: Path) -> None:
    if not patch_path.is_file():
        print(f"[fizgig-colab] patch missing (skipped): {patch_path}", flush=True)
        return
    rev = subprocess.run(
        ["git", "-C", str(source), "apply", "--reverse", "--check", str(patch_path)],
        capture_output=True,
        text=True,
    )
    if rev.returncode == 0:
        print(f"[fizgig-colab] patch already applied: {patch_path.name}", flush=True)
        return
    check = subprocess.run(
        ["git", "-C", str(source), "apply", "--check", str(patch_path)],
        capture_output=True,
        text=True,
    )
    if check.returncode != 0:
        raise RuntimeError(
            f"Patch check failed for {patch_path.name}: {(check.stderr or check.stdout).strip()}"
        )
    subprocess.run(["git", "-C", str(source), "apply", str(patch_path)], check=True)
    print(f"[fizgig-colab] applied patch: {patch_path.name}", flush=True)


def setup_fizgig(
    source: Path = DEFAULT_SOURCE,
    patches_dir: Path | None = None,
    *,
    install_deps: bool = True,
) -> None:
    src = Path(source)
    pdir = Path(patches_dir) if patches_dir is not None else Path(__file__).resolve().parent / "patches"
    if not (src / ".git").is_dir():
        src.parent.mkdir(parents=True, exist_ok=True)
        if src.exists():
            shutil.rmtree(src)
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        print(f"[fizgig-colab] cloning {FIZGIG_SOURCE_URL} ({FIZGIG_REF})", flush=True)
        subprocess.run(
            ["git", "clone", "--depth", "1", "--branch", FIZGIG_REF, FIZGIG_SOURCE_URL, str(src)],
            env=env,
            check=True,
        )
    head = subprocess.check_output(
        ["git", "-C", str(src), "rev-parse", "HEAD"], text=True
    ).strip()
    if head.lower() != FIZGIG_COMMIT.lower() and not PATCH_NAMES:
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        print(
            f"[fizgig-colab] updating HEAD={head[:12]} -> {FIZGIG_REF} ({FIZGIG_COMMIT[:12]})",
            flush=True,
        )
        subprocess.run(
            ["git", "-C", str(src), "fetch", "--depth", "1", "origin", FIZGIG_REF],
            env=env,
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(src), "reset", "--hard", "FETCH_HEAD"],
            check=True,
        )
        head = subprocess.check_output(
            ["git", "-C", str(src), "rev-parse", "HEAD"], text=True
        ).strip()
    if head.lower() != FIZGIG_COMMIT.lower():
        print(
            f"[fizgig-colab] warning: HEAD={head[:12]} differs from pinned {FIZGIG_COMMIT[:12]}",
            flush=True,
        )

    for patch_name in PATCH_NAMES:
        _apply_patch_idempotent(src, pdir / patch_name)

    if not install_deps:
        return

    req_file = src / "requirements.txt"
    skip_torch = _has_working_torch()
    pkgs: list[str] = []
    if req_file.is_file():
        pkgs = _filter_requirements(req_file, skip_torch=skip_torch)
    present_pkgs = {
        _normalize_pkg_name(m.group(1))
        for p in pkgs
        if (m := _PKG_NAME_RE.match(p))
    }
    for core in ("huggingface_hub", "safetensors", "bitsandbytes", "accelerate", "transformers", "diffusers"):
        if _normalize_pkg_name(core) not in present_pkgs:
            pkgs.append(core)
            present_pkgs.add(_normalize_pkg_name(core))

    uv = shutil.which("uv")
    if uv:
        cmd = [uv, "pip", "install", "--system", "-q", *pkgs]
    else:
        cmd = [sys.executable, "-m", "pip", "install", "-q", *pkgs]
    print(f"[fizgig-colab] installing {len(pkgs)} deps (skip_torch={skip_torch})", flush=True)
    subprocess.run(cmd, check=True)


def download_models(
    families: str,
    *,
    include_tools: bool = False,
    include_optional: bool = False,
    training_only: bool = True,
    workspace: Path = DEFAULT_WORKSPACE,
    source: Path = DEFAULT_SOURCE,
    drive_cache_dir: Path | None = None,
    local_cache_dir: Path = DEFAULT_LOCAL_CACHE,
) -> int:
    _, models_root, hf_cache_root, using_drive = prepare_workspace(
        workspace=workspace,
        source=source,
        drive_cache_dir=drive_cache_dir,
        local_cache_dir=local_cache_dir,
    )
    env = runtime_env(workspace=workspace, source=source, hf_cache_root=hf_cache_root)
    _prepare_runtime_dirs(env)
    if training_only:
        command = [
            sys.executable,
            "-c",
            TRAINING_ONLY_FETCH_SCRIPT,
            str(families or ""),
            "1" if include_tools else "0",
            "1" if include_optional else "0",
            str(models_root),
        ]
    else:
        command = [
            sys.executable,
            "-m",
            "fizgig.scripts.fetch_models",
            "--models-dir",
            str(models_root),
        ]
        for family in (item.strip() for item in families.split(",")):
            if family:
                command.extend(["--family", family])
        if include_tools:
            command.extend(["--family", "tools"])
        if include_optional:
            command.append("--include-optional")
    where = "Google Drive" if using_drive else "local SSD"
    scope = "training-required" if training_only else "all"
    print(
        f"[fizgig-colab] Downloading {scope} files ({families}) -> {models_root} [{where}]",
        flush=True,
    )
    print("[fizgig-colab] " + shlex.join(command), flush=True)
    return subprocess.run(command, cwd=source, env=env, check=False).returncode


def _stop_previous_serve(workspace: Path) -> None:
    """Stop any prior Fizgig serve python process without killing the launching shell."""
    ws = Path(workspace)
    pid_file = ws / "fizgig_server.pid"
    me = {os.getpid(), os.getppid()}
    candidates: set[int] = set()

    if pid_file.is_file():
        try:
            old_pid = int(pid_file.read_text(encoding="utf-8").strip())
            if old_pid > 1 and old_pid not in me:
                candidates.add(old_pid)
        except (OSError, ValueError):
            pass

    proc_dir = Path("/proc")
    if proc_dir.is_dir():
        for entry in proc_dir.iterdir():
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            if pid <= 1 or pid in me:
                continue
            try:
                raw = (entry / "cmdline").read_bytes()
            except OSError:
                continue
            args = [p for p in raw.decode("utf-8", errors="ignore").split("\0") if p]
            if (
                args
                and "python" in os.path.basename(args[0]).lower()
                and any(a.endswith("bootstrap.py") for a in args)
                and "serve" in args
            ):
                candidates.add(pid)

    stopped: list[int] = []
    for pid in sorted(candidates):
        try:
            os.kill(pid, signal.SIGTERM)
            stopped.append(pid)
        except OSError:
            continue

    if stopped:
        deadline = time.monotonic() + 3.0
        remaining = list(stopped)
        while remaining and time.monotonic() < deadline:
            still: list[int] = []
            for pid in remaining:
                try:
                    os.kill(pid, 0)
                    still.append(pid)
                except OSError:
                    continue
            if not still:
                break
            remaining = still
            time.sleep(0.1)
        for pid in remaining:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                continue

    pid_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = pid_file.with_name(pid_file.name + ".tmp")
    tmp.write_text(f"{os.getpid()}\n", encoding="utf-8")
    os.replace(tmp, pid_file)


def serve(
    *,
    host: str = "127.0.0.1",
    port: int = 8081,
    workspace: Path = DEFAULT_WORKSPACE,
    source: Path = DEFAULT_SOURCE,
    drive_cache_dir: Path | None = None,
    local_cache_dir: Path = DEFAULT_LOCAL_CACHE,
    replace: bool = False,
) -> None:
    if replace:
        _stop_previous_serve(workspace)
    _, models_root, hf_cache_root, using_drive = prepare_workspace(
        workspace=workspace,
        source=source,
        drive_cache_dir=drive_cache_dir,
        local_cache_dir=local_cache_dir,
    )
    env = runtime_env(workspace=workspace, source=source, hf_cache_root=hf_cache_root)
    _prepare_runtime_dirs(env)
    for name in ("FIZGIG_PASSWORD", "VNC_PASSWORD"):
        env.pop(name, None)
        os.environ.pop(name, None)

    print(f"[fizgig-colab] Starting Fizgig web UI on {host}:{port}", flush=True)
    print("[fizgig-colab] authentication: colab ssh --proxy-mode tunnel (loopback only)", flush=True)
    print(f"[fizgig-colab] Workspace (SSD): {workspace}", flush=True)
    print(
        f"[fizgig-colab] Model cache ({'Google Drive' if using_drive else 'local fallback'}): {models_root}",
        flush=True,
    )

    os.chdir(source)
    sys.path.insert(0, str(Path(source) / "src"))
    os.environ.update(env)

    from fizgig import user_data
    from fizgig.web import server

    user_data.migrate()
    server._repair_model_links()
    server.Handler._host_ok = lambda _self: True
    server.run_server(host, port, password=None, open_browser=False)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare and run Fizgig on Google Colab")
    sub = parser.add_subparsers(dest="command", required=True)

    setup_p = sub.add_parser("setup", help="Clone/update Fizgig from upstream and install deps")
    setup_p.add_argument("--source", default=str(DEFAULT_SOURCE))
    setup_p.add_argument("--patches-dir", default="")
    setup_p.add_argument("--no-install-deps", action="store_true")

    prep_p = sub.add_parser("prepare", help="Create workspace layout and link persistent cache")
    prep_p.add_argument("--workspace", default=str(DEFAULT_WORKSPACE))
    prep_p.add_argument("--source", default=str(DEFAULT_SOURCE))
    prep_p.add_argument("--drive-cache-dir", default=str(DEFAULT_DRIVE_CACHE))

    dl_p = sub.add_parser("download", help="Prefetch model weights into persistent cache")
    dl_p.add_argument("--families", default=DEFAULT_FAMILIES)
    dl_p.add_argument("--include-tools", action=argparse.BooleanOptionalAction, default=False)
    dl_p.add_argument("--include-optional", action="store_true")
    dl_p.add_argument("--training-only", action=argparse.BooleanOptionalAction, default=True)
    dl_p.add_argument("--workspace", default=str(DEFAULT_WORKSPACE))
    dl_p.add_argument("--source", default=str(DEFAULT_SOURCE))
    dl_p.add_argument("--drive-cache-dir", default=str(DEFAULT_DRIVE_CACHE))

    srv_p = sub.add_parser("serve", help="Run Fizgig web UI bound to loopback")
    srv_p.add_argument("--host", default="127.0.0.1")
    srv_p.add_argument("--port", type=int, default=8081)
    srv_p.add_argument("--workspace", default=str(DEFAULT_WORKSPACE))
    srv_p.add_argument("--source", default=str(DEFAULT_SOURCE))
    srv_p.add_argument("--drive-cache-dir", default=str(DEFAULT_DRIVE_CACHE))
    srv_p.add_argument("--replace", action="store_true", help="Stop any previous bootstrap.py serve first")

    args = parser.parse_args(argv)
    if args.command == "setup":
        setup_fizgig(
            source=Path(args.source),
            patches_dir=Path(args.patches_dir) if args.patches_dir else None,
            install_deps=not args.no_install_deps,
        )
        return 0
    if args.command == "prepare":
        drive_arg = Path(args.drive_cache_dir) if str(args.drive_cache_dir).strip() else None
        _, models_root, _, using_drive = prepare_workspace(
            workspace=Path(args.workspace),
            source=Path(args.source),
            drive_cache_dir=drive_arg,
        )
        print(
            f"[fizgig-colab] prepared {args.workspace}; models={models_root} (drive={using_drive})",
            flush=True,
        )
        return 0
    if args.command == "download":
        drive_arg = Path(args.drive_cache_dir) if str(args.drive_cache_dir).strip() else None
        return download_models(
            args.families,
            include_tools=args.include_tools,
            include_optional=args.include_optional,
            training_only=args.training_only,
            workspace=Path(args.workspace),
            source=Path(args.source),
            drive_cache_dir=drive_arg,
        )
    drive_arg = Path(args.drive_cache_dir) if str(args.drive_cache_dir).strip() else None
    serve(
        host=args.host,
        port=args.port,
        workspace=Path(args.workspace),
        source=Path(args.source),
        drive_cache_dir=drive_arg,
        replace=bool(args.replace),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
