"""Back up finished training runs to the Hugging Face Hub.

Fizgig has no Hub integration: it keeps every epoch's .safetensors, every
state folder and its previews under output_loras/ forever (14 GB after a
handful of runs). This module takes one finished run, uploads the chosen
files to a model repo, checks the size of what landed, and only then lets
Fizgig delete the run's local files.

The token comes from HF_TOKEN / HUGGINGFACE_TOKEN, else ~/.huggingface/token
(never from this repo's config).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import tempfile
import threading

from pathlib import Path

from .fizgig import FizgigClient, FizgigError

CONFIG_NAME = "hf_backup.json"
TOKEN_FILE_NAME = "hf_token"
_VERSION_SUFFIX_RE = re.compile(r"^(?P<base>.+?)[_-](?P<ver>v\d+)$", re.IGNORECASE)
DEFAULTS = {
    "enabled": False,
    "repo": "",
    "path": "{version}",
    "private": True,
    "ssh_host": "",
    "modal_secret_name": "",
    "include": {"loras": True, "samples": True, "states": False, "dataset": True},
    "delete_after_upload": False,
}


def load(data_dir: Path) -> dict:
    path = Path(data_dir) / CONFIG_NAME
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        raw = {}
    cfg = {**DEFAULTS, **{k: v for k, v in raw.items() if k in DEFAULTS}}
    cfg["include"] = {**DEFAULTS["include"], **(raw.get("include") or {})}
    return cfg


def save(data_dir: Path, patch: dict) -> dict:
    path = Path(data_dir) / CONFIG_NAME
    cfg = load(data_dir)
    for key, value in (patch or {}).items():
        if key == "include" and isinstance(value, dict):
            cfg["include"].update(value)
        elif key in DEFAULTS:
            cfg[key] = value
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
    return cfg


def _read_studio_token(data_dir: Path | None) -> str:
    if data_dir is None:
        return ""
    path = Path(data_dir) / TOKEN_FILE_NAME
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def save_token(data_dir: Path, raw_token: str) -> None:
    """Persist a write-only HF token inside data_dir with 0600 permissions."""
    cleaned = str(raw_token or "").strip()
    path = Path(data_dir) / TOKEN_FILE_NAME
    if not cleaned:
        clear_token(data_dir)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{TOKEN_FILE_NAME}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(cleaned)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def clear_token(data_dir: Path) -> None:
    path = Path(data_dir) / TOKEN_FILE_NAME
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def token_source(data_dir: Path | None = None) -> str:
    if _read_studio_token(data_dir):
        return "studio"
    for key in ("HF_TOKEN", "HUGGINGFACE_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        value = os.environ.get(key)
        if value and value.strip():
            return "env"
    path = Path.home() / ".huggingface" / "token"
    try:
        if path.read_text(encoding="utf-8").strip():
            return "local"
    except OSError:
        pass
    return ""


def token(data_dir: Path | None = None) -> str:
    studio_tok = _read_studio_token(data_dir)
    if studio_tok:
        return studio_tok
    for key in ("HF_TOKEN", "HUGGINGFACE_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
        value = os.environ.get(key)
        if value and value.strip():
            return value.strip()
    path = Path.home() / ".huggingface" / "token"
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _run_for(client: FizgigClient, lora: str) -> dict:
    run = next((r for r in client.outputs().get("runs", [])
                if str(r.get("name")) == lora), None)
    if run is None:
        raise ValueError(f"Fizgig 上找不到 run {lora!r}")
    return run


def collect(client: FizgigClient, lora: str, cfg: dict) -> list[dict]:
    """The files of one finished run, in upload order."""
    run = _run_for(client, lora)
    files = []
    if cfg["include"].get("loras", True):
        for item in run.get("files") or []:
            if item.get("kind") == "lora" and item.get("path"):
                files.append({"kind": "lora", "name": item["name"],
                              "path": item["path"], "size": item.get("size")})
    if cfg["include"].get("samples", True):
        try:
            payload = client.samples(str(Path(run["folder"]) / "sample"), lora)
        except FizgigError:
            payload = {}
        for item in payload.get("items") or []:
            if item.get("path"):
                files.append({"kind": "sample", "name": item["name"],
                              "path": item["path"], "size": item.get("size")})
    if cfg["include"].get("states") and cfg.get("ssh_host"):
        for name in state_dirs(cfg["ssh_host"], str(run.get("folder") or ""), lora):
            files.append({"kind": "state", "name": f"{name}.tar.gz",
                          "path": name, "size": None})
    return files


def _ssh(host: str, command: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, command],
        capture_output=True, text=True, timeout=120,
    )


def state_dirs(host: str, folder: str, lora: str) -> list[str]:
    """The run's resumable state folders on the Fizgig host (via SSH).

    Fizgig's own /api/download serves .safetensors files only, so the state
    folders (optimizer.pt included) have no HTTP route: they are tarred over
    SSH. Empty ssh_host turns this off.
    """
    if not host or not folder:
        return []
    quoted = f"{shlex.quote(folder)}"
    cmd = (f"cd {quoted} 2>/dev/null && "
           f"ls -d {shlex.quote(lora)}-state {shlex.quote(lora)}-*-state 2>/dev/null")
    try:
        proc = _ssh(host, cmd)
    except (OSError, subprocess.SubprocessError):
        return []
    names = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    return [n for n in names if n.startswith(lora) and n.endswith("-state")]


def _fetch_state(host: str, folder: str, name: str, target: Path) -> int:
    """tar czf - one state folder from the Fizgig host, streamed to target."""
    cmd = f"cd {shlex.quote(folder)} && tar czf - {shlex.quote(name)}"
    with target.open("wb") as out:
        proc = subprocess.Popen(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host, cmd],
            stdout=out, stderr=subprocess.PIPE,
        )
        _, err = proc.communicate(timeout=1800)
    if proc.returncode != 0:
        raise OSError(f"ssh tar {name} 失败：{(err or b'').decode(errors='replace')[:200]}")
    return target.stat().st_size


def _download(client: FizgigClient, item: dict, target: Path) -> int:
    if item.get("kind") == "state":
        return -1   # filled in by upload_run, which knows the host and folder
    # previews live behind /api/media; /api/download only serves checkpoints
    opener = client.media if item.get("kind") == "sample" else client.open_download
    response = opener(item["path"])
    try:
        response.raise_for_status()
        written = 0
        with target.open("wb") as out:
            for chunk in response.iter_content(1 << 20):
                if chunk:
                    out.write(chunk)
                    written += len(chunk)
    finally:
        response.close()
    return written


def split_target_and_version(lora: str, target: str = "") -> tuple[str, str]:
    """Split a run name like rmstyle_v1 into (target='rmstyle', version='v1')."""
    clean_lora = str(lora or "").strip()
    clean_target = str(target or "").strip()
    if clean_target:
        if not clean_lora or clean_lora.lower() == clean_target.lower():
            return clean_target, "v1"
        for sep in ("_", "-"):
            prefix = f"{clean_target}{sep}"
            if clean_lora.lower().startswith(prefix.lower()) and len(clean_lora) > len(prefix):
                return clean_target, clean_lora[len(prefix):]
        m = _VERSION_SUFFIX_RE.match(clean_lora)
        if m:
            return clean_target, m.group("ver").lower()
        return clean_target, clean_lora
    m = _VERSION_SUFFIX_RE.match(clean_lora)
    if m:
        return m.group("base"), m.group("ver").lower()
    return clean_lora or "lora", "v1"


def repo_and_prefix(cfg: dict, *, dataset: str = "", lora: str = "",
                    target: str = "", version: str = "") -> tuple[str, str]:
    """Where this run lands: one repo per LoRA ({target}), one folder per version ({version})."""
    auto_target, auto_version = split_target_and_version(lora, target)
    final_target = str(target or auto_target or lora).strip()
    final_version = str(version or auto_version or "v1").strip()
    fields = {
        "dataset": dataset or "datasets",
        "lora": lora,
        "target": final_target,
        "version": final_version,
    }
    repo = str(cfg["repo"]).format(**fields).strip()
    prefix = str(cfg.get("path") or "{version}").format(**fields).strip("/")
    return repo, prefix


def upload_run(client: FizgigClient, lora: str, cfg: dict, *,
               dataset: str = "", target: str = "", history_id: str = "",
               delete: bool | None = None, api=None, progress=None) -> dict:
    """Upload one run; delete it locally only when every file verified."""
    if not cfg.get("repo"):
        raise ValueError("没有配置 Hugging Face 仓库（hf_backup.json 的 repo）")
    files = collect(client, lora, cfg)
    if not files:
        raise ValueError(f"{lora} 没有可上传的文件")
    repo, prefix = repo_and_prefix(cfg, dataset=dataset, lora=lora, target=target)
    if api is None:
        from huggingface_hub import HfApi
        api = HfApi(token=token() or None)
    api.create_repo(repo, repo_type="model", private=bool(cfg.get("private", True)),
                    exist_ok=True)
    folder = str(_run_for(client, lora).get("folder") or "")

    uploaded = []
    skipped: list[str] = []
    total = 0
    def repo_path_of(item: dict) -> str:
        bucket = {"sample": "samples", "state": "states"}.get(item["kind"], "loras")
        return f"{prefix}/{bucket}/{item['name']}"
    try:
        known = api.get_paths_info(repo, [repo_path_of(item) for item in files],
                                   repo_type="model")
        landed_before = {str(getattr(info, "path", "")): int(getattr(info, "size", 0) or 0)
                         for info in known}
    except Exception:  # noqa: BLE001 - a fresh repo has no paths yet
        landed_before = {}
    with tempfile.TemporaryDirectory(prefix="hf-backup-") as tmp:
        for index, item in enumerate(files, 1):
            repo_path = repo_path_of(item)
            expected = int(item.get("size") or 0)
            if expected and landed_before.get(repo_path) == expected:
                uploaded.append({"name": repo_path, "size": expected})
                total += expected
                if progress:
                    progress({"done": index, "total": len(files),
                              "file": item["name"], "skipped": True})
                continue
            local = Path(tmp) / item["name"]
            if item.get("kind") == "state":
                try:
                    size = _fetch_state(str(cfg.get("ssh_host") or ""), folder,
                                        str(item["path"]), local)
                except OSError as exc:
                    skipped.append(f"{item['name']}: {exc}")
                    continue
            else:
                size = _download(client, item, local)
            api.upload_file(path_or_fileobj=str(local), path_in_repo=repo_path,
                            repo_id=repo, repo_type="model")
            uploaded.append({"name": repo_path, "size": size})
            total += size
            if progress:
                progress({"done": index, "total": len(files), "file": item["name"]})
            local.unlink(missing_ok=True)

    infos = api.get_paths_info(repo, [f["name"] for f in uploaded],
                               repo_type="model")
    landed = {str(getattr(info, "path", "")): int(getattr(info, "size", 0) or 0)
              for info in infos}
    missing = [f for f in uploaded
               if landed.get(f["name"], -1) != int(f["size"])]
    if cfg["include"].get("states") and not any(
            item["kind"] == "state" for item in files):
        skipped.append(
            "states：没有拿到可续训的 state 目录（Fizgig 只在 SSH 主机上打包；"
            "Modal 运行时它们在 Volume 里）")
    result = {
        "ok": not missing,
        "repo": repo,
        "prefix": prefix,
        "files": len(uploaded),
        "bytes": total,
        "missing": [f["name"] for f in missing],
        "paths": [f["name"] for f in uploaded],
        "skipped": skipped,
        "deleted": False,
    }
    if missing:
        return result

    if delete is None:
        delete = bool(cfg.get("delete_after_upload"))
    if delete and history_id:
        client.delete_run(history_id)
        result["deleted"] = True
    return result


def spawn(client: FizgigClient, job: dict, data_dir: Path, on_done=None,
          *, delete: bool = False) -> None:
    """Run a backup in the background and record its state on the queue job."""
    cfg = load(data_dir)
    if not cfg.get("enabled") or not cfg.get("repo"):
        return
    lora = str((job.get("run") or {}).get("lora") or job.get("lora_name") or "")
    if not lora:
        return
    target = str(job.get("target_lora") or "").strip() or lora
    repo = str(cfg["repo"]).format(dataset=str(job.get("name") or "datasets"),
                                   lora=lora, target=target)

    def work():
        job["backup"] = {"state": "running", "repo": repo}
        if on_done:
            on_done(job)
        try:
            result = upload_run(
                client, lora, cfg,
                dataset=str(job.get("name") or ""),
                target=target,
                history_id=str((job.get("run") or {}).get("history_id") or ""),
                delete=delete,
            )
            job["backup"] = {"state": "done" if result["ok"] else "partial", **result}
        except Exception as exc:  # noqa: BLE001 - a backup must never kill the queue
            job["backup"] = {"state": "error", "error": str(exc)}
        if on_done:
            on_done(job)

    threading.Thread(target=work, name=f"hf-backup-{lora}", daemon=True).start()
