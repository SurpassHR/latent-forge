from __future__ import annotations

"""Hugging Face backup config, token sync, job upload/download resolution and
job deletion. Extracted from ``training_service.py`` without behavior changes.
"""

import contextvars
import json
import re
import threading
import time
from typing import Any

from ldp import hf_backup as _hf_backup
from ldp.fizgig import FizgigError

from ..config import get_data_dir
from ..db import (
    fetch_collection_names,
    get_conn,
    get_server_conn,
    serialize_training_job,
)
from ..events import event_bus
from . import colab_manager, modal_manager
from .dataset_service import _ascii_slug
from .training_common import (
    _ACTIVE_STOP_EVENTS,
    _DISPATCH_LOCK,
    _ENABLE_LIVE_DISPATCH,
    _POLL_INTERVAL,
    _maybe_shutdown_linux_host_after_train,
    _pick_training_server,
    _release_colab_if_idle,
    _release_modal_if_idle,
    _resolve_fizgig_client,
    _SAFE_SSH_HOST_RE,
    _read_hf_token_sync_status,
    _write_hf_token_sync_status,
)
from .training_dataset_zip import _update_job

def _poll_fizgig_hf_upload(
    job_id: str,
    client: Any,
    *,
    lora: str,
    run_id: str,
    resolved_repo: str,
    initial_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Poll Fizgig host HF upload status until completion or timeout."""
    deadline = time.monotonic() + 1800.0
    final_status = initial_status or {"state": "running"}
    while str(final_status.get("state") or "") in {"running", "idle"} and time.monotonic() < deadline:
        time.sleep(min(2.5, max(0.02, _POLL_INTERVAL)))
        try:
            polled = client.hf_status(lora=lora, run_id=run_id)
        except FizgigError:
            continue
        if isinstance(polled, dict) and polled.get("state") and polled.get("state") != "idle":
            final_status = polled
            _update_job(job_id, {"hf_backup_json": json.dumps(final_status, ensure_ascii=False)})
            if final_status.get("state") in {"done", "partial", "error"}:
                break
    if final_status.get("state") == "done":
        event_bus.publish(
            "toast",
            {"message": f"训练机已直传 {lora} 至 HF：{final_status.get('repo', resolved_repo)}"},
        )
    elif final_status.get("state") in {"partial", "error"}:
        event_bus.publish(
            "toast",
            {"message": f"训练机 HF 上传异常：{final_status.get('error') or '未知错误'}"},
        )
    return final_status

def reconcile_stale_hf_uploads_on_startup() -> int:
    """Reconcile hf_backup_json left in 'running' by a server restart/hot-reload.

    For Fizgig-host direct uploads, query the remote training server first and
    resume polling if the upload is still running on the remote host.
    """
    reconciled = 0
    now_ms = int(time.time() * 1000)
    stale_updates: list[tuple[str, str]] = []
    resume_pollers: list[tuple[str, Any, str, str, str, dict[str, Any]]] = []

    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM training_jobs WHERE hf_backup_json IS NOT NULL AND hf_backup_json != ''"
        ).fetchall()
        for row in rows:
            try:
                data = json.loads(row["hf_backup_json"] or "{}")
            except (TypeError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            cur_state = str(data.get("state") or "").lower()
            executor = str(data.get("executor") or "")
            cur_err = str(data.get("error") or "")
            is_prev_restart_err = (
                cur_state == "error"
                and executor == "fizgig-host"
                and "中断了上传进程" in cur_err
            )
            if cur_state != "running" and not is_prev_restart_err:
                continue

            jid = str(row["id"])
            if executor == "fizgig-host" and _ENABLE_LIVE_DISPATCH:
                srv = _pick_training_server(conn, row["server_id"])
                lora = str(row["lora_name"] or _ascii_slug(row["dataset_name"]) or "lora").strip()
                run_id = str(row["fizgig_run_id"] or "").strip()
                resolved_repo = str(data.get("repo") or "")
                if srv and str(srv["status"]) == "online":
                    try:
                        client = _resolve_fizgig_client(srv, timeout=8.0, reason="reconcile_hf")
                        polled = client.hf_status(lora=lora, run_id=run_id)
                        remote_state = str(polled.get("state") or "").lower() if isinstance(polled, dict) else ""
                        if remote_state in {"done", "partial", "error"}:
                            stale_updates.append((jid, json.dumps(polled, ensure_ascii=False)))
                            continue
                        if remote_state == "running":
                            stale_updates.append((jid, json.dumps(polled, ensure_ascii=False)))
                            resume_pollers.append((jid, client, lora, run_id, resolved_repo, polled))
                            continue
                    except FizgigError:
                        pass

            if is_prev_restart_err:
                continue

            data.update({
                "ok": False,
                "state": "error",
                "error": "后端重启或热重载中断了上传进程，请点击「重新上传 HF」续传（已上传文件会自动跳过）",
                "updatedAt": now_ms,
            })
            stale_updates.append((jid, json.dumps(data, ensure_ascii=False)))

        for jid, payload in stale_updates:
            conn.execute(
                "UPDATE training_jobs SET hf_backup_json = ? WHERE id = ?",
                (payload, jid),
            )
            reconciled += 1

    for jid, _ in stale_updates:
        with get_conn() as conn:
            row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (jid,)).fetchone()
            names = fetch_collection_names(conn) if row else {}
        if row:
            event_bus.publish("training.updated", {"job": serialize_training_job(row, collection_names=names)})

    for jid, client, lora, run_id, resolved_repo, polled in resume_pollers:
        ctx = contextvars.copy_context()
        threading.Thread(
            target=ctx.run,
            args=(_poll_fizgig_hf_upload,),
            kwargs={
                "job_id": jid,
                "client": client,
                "lora": lora,
                "run_id": run_id,
                "resolved_repo": resolved_repo,
                "initial_status": polled,
            },
            name=f"hf-upload-resume-{jid}",
            daemon=True,
        ).start()

    return reconciled

def sync_active_runs_on_startup() -> None:
    """Reconcile stale HF upload flags, then adopt live Fizgig runs once at startup."""
    from .training_workers import _list_unique_online_training_servers  # local import
    from .training_remote import get_remote_runs  # local import: avoids a cycle

    try:
        reconcile_stale_hf_uploads_on_startup()
    except Exception:  # noqa: BLE001
        pass
    if not _ENABLE_LIVE_DISPATCH:
        return
    servers = _list_unique_online_training_servers(None)
    do_remote_sync = bool(servers)

    def _runner() -> None:
        from .. import workspaces as ws_registry
        from .training_workers import _recover_stuck_uploading_jobs  # local import

        entries = ws_registry.list_workspaces()
        workspace_ids = [str(e.get("id") or "").strip() for e in entries if isinstance(e, dict)]
        workspace_ids = [wid for wid in workspace_ids if wid] or [None]
        for wid in workspace_ids:
            token = ws_registry.set_active_workspace(wid) if wid else None
            try:
                if do_remote_sync:
                    try:
                        get_remote_runs(include_history=False, adopt=True, manual=False)
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    _recover_stuck_uploading_jobs()
                except Exception:  # noqa: BLE001
                    pass
            finally:
                if wid:
                    ws_registry._active_workspace_id.reset(token)

    threading.Thread(target=_runner, name="train-startup-sync", daemon=True).start()

def get_hf_backup_config() -> dict[str, Any]:
    data_dir = get_data_dir()
    cfg = _hf_backup.load(data_dir)
    src = _hf_backup.token_source(data_dir)
    return {
        "enabled": bool(cfg.get("enabled")),
        "repo": str(cfg.get("repo") or ""),
        "path": str(cfg.get("path") or "{dataset}/{lora}"),
        "private": bool(cfg.get("private", True)),
        "modal_secret_name": str(cfg.get("modal_secret_name") or ""),
        "include": dict(
            cfg.get("include")
            or {"loras": True, "samples": True, "states": False, "dataset": True}
        ),
        "delete_after_upload": bool(cfg.get("delete_after_upload")),
        "tokenSet": bool(src),
        "tokenSource": src,
        "localTokenDetected": bool(src),
        "tokenSync": _read_hf_token_sync_status(),
    }


def get_hf_download_token() -> str:
    """Return the configured HF token for clipboard download commands."""
    return (_hf_backup.token(get_data_dir()) or "").strip()


def update_hf_backup_config(patch: dict[str, Any]) -> dict[str, Any]:
    data_dir = get_data_dir()
    clean_patch = dict(patch or {})
    raw_token = clean_patch.pop("token", None)
    clear_tok = bool(clean_patch.pop("clearToken", False))
    if clear_tok:
        _hf_backup.clear_token(data_dir)
    elif isinstance(raw_token, str) and raw_token.strip():
        _hf_backup.save_token(data_dir, raw_token.strip())
    _hf_backup.save(data_dir, clean_patch)
    return get_hf_backup_config()

def sync_hf_token_to_host(
    *,
    server_id: str | None = None,
    ssh_host: str | None = None,
) -> dict[str, Any]:
    """Push Studio's HF token to a self-hosted Fizgig machine over SSH stdin (0600)."""
    import subprocess

    data_dir = get_data_dir()
    tok = _hf_backup.token(data_dir)
    if not tok:
        raise ValueError("Studio 尚未配置 HF Token，请先填写并保存")

    resolved_server_id = str(server_id or "").strip()
    resolved_server_name = ""
    host = str(ssh_host or "").strip()
    with get_server_conn() as sconn:
        srv_row = None
        if resolved_server_id:
            srv_row = sconn.execute("SELECT * FROM servers WHERE id = ?", (resolved_server_id,)).fetchone()
        elif not host:
            srv_row = next(
                (
                    r
                    for r in sconn.execute("SELECT * FROM servers WHERE kind = 'fizgig' ORDER BY active DESC, created_at ASC").fetchall()
                    if ".modal.run" not in str(r["url"] or "").lower()
                ),
                None,
            )
        if srv_row is not None:
            resolved_server_id = str(srv_row["id"])
            resolved_server_name = str(srv_row["name"] or "")
            if ".modal.run" in str(srv_row["url"] or "").lower() or str(srv_row["kind"] or "").lower() == "modal":
                raise ValueError("Modal 节点自动使用环境变量/Secret，无需 SSH 同步 Token")
            linked_colab = colab_manager.find_colab_server_for_training(resolved_server_id)
            if linked_colab is not None:
                colab_id = str(linked_colab["id"])
                res = colab_manager.sync_hf_token_to_colab(colab_id, tok)
                now_ms = int(time.time() * 1000)
                record = {
                    "serverId": resolved_server_id,
                    "serverName": resolved_server_name or str(linked_colab.get("name") or "Colab"),
                    "host": f"colab:{res.get('sessionName', '')}",
                    "mode": "600",
                    "size": len(tok),
                    "syncedAt": now_ms,
                    "ok": True,
                    "error": "",
                }
                _write_hf_token_sync_status(record)
                return record
            if not host:
                try:
                    cfg = json.loads(srv_row["config_json"] or "{}")
                except (TypeError, ValueError):
                    cfg = {}
                launcher = cfg.get("launcher") if isinstance(cfg, dict) and isinstance(cfg.get("launcher"), dict) else {}
                host = str(launcher.get("host") or "").strip() or resolved_server_name

    if not host or host.startswith("-") or not _SAFE_SSH_HOST_RE.match(host):
        raise ValueError(f"无效的 SSH 主机名：{host or '未配置'}")

    remote_cmd = (
        "mkdir -p ~/.huggingface && chmod 700 ~/.huggingface && "
        "umask 077 && cat > ~/.huggingface/token && "
        "chmod 600 ~/.huggingface/token && stat -c '%a %s' ~/.huggingface/token"
    )
    now_ms = int(time.time() * 1000)
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", host, remote_cmd],
            input=tok + "\n",
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception as exc:  # noqa: BLE001
        err_msg = f"SSH 同步至 {host} 失败：{exc}"
        _write_hf_token_sync_status({
            "serverId": resolved_server_id,
            "serverName": resolved_server_name or host,
            "host": host,
            "syncedAt": now_ms,
            "ok": False,
            "error": err_msg,
        })
        raise RuntimeError(err_msg) from exc

    if proc.returncode != 0:
        detail = ((proc.stderr or proc.stdout or "").strip().splitlines() or [f"exit {proc.returncode}"])[-1]
        err_msg = f"SSH 同步至 {host} 失败：{detail}"
        _write_hf_token_sync_status({
            "serverId": resolved_server_id,
            "serverName": resolved_server_name or host,
            "host": host,
            "syncedAt": now_ms,
            "ok": False,
            "error": err_msg,
        })
        raise RuntimeError(err_msg)

    parts = (proc.stdout or "").strip().split()
    mode = parts[0] if len(parts) >= 1 else "600"
    size = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else len(tok)
    record = {
        "serverId": resolved_server_id,
        "serverName": resolved_server_name or host,
        "host": host,
        "mode": mode,
        "size": size,
        "syncedAt": now_ms,
        "ok": True,
        "error": "",
    }
    _write_hf_token_sync_status(record)
    return record

def _build_hf_job_context(job_row: Any, sample_cfg: dict[str, Any]) -> dict[str, Any]:
    """Collect the Studio-side provenance that the HF model card should record.

    Only whitelisted, non-secret fields: the upload crosses to another machine,
    so tokens and local absolute paths stay behind.
    """
    def _text(key: str) -> str:
        try:
            return str(job_row[key] or "").strip()
        except (KeyError, IndexError, TypeError):
            return ""

    overrides = sample_cfg.get("overrides")
    overrides = dict(overrides) if isinstance(overrides, dict) else {}
    prompts = sample_cfg.get("samplePrompts")
    if not isinstance(prompts, list):
        prompts = []
    sampling = {
        "验证集": str(sample_cfg.get("valCollectionName") or ""),
        "配对方式": str(sample_cfg.get("pairing") or ""),
        "每 N epoch 出图": sample_cfg.get("everyNEpochs"),
        "最大输出数": sample_cfg.get("maxOutputs"),
        "首次出图": sample_cfg.get("sampleAtFirst"),
        "远端数据集": str(sample_cfg.get("remoteDatasetPath") or ""),
        "远端控制目录": str(sample_cfg.get("remoteControlPath") or ""),
        "远端参考图目录": str(sample_cfg.get("remoteRefsDir") or ""),
    }
    context: dict[str, Any] = {
        "jobId": _text("id"),
        "loraName": _text("lora_name"),
        "datasetName": _text("dataset_name"),
        "trainMode": _text("train_mode"),
        "family": _text("family"),
        "rank": job_row["rank"] if "rank" in job_row.keys() else "",
        "epochs": job_row["epochs"] if "epochs" in job_row.keys() else "",
        "lr": _text("lr"),
        "megapixels": str(sample_cfg.get("megapixels") or ""),
        "serverName": _text("server_name"),
        "gpu": _text("gpu"),
        "overrides": overrides,
        "samplePrompts": [str(item) for item in prompts if str(item).strip()],
        "sampling": {k: v for k, v in sampling.items() if str(v).strip() not in {"", "None"}},
    }
    return {k: v for k, v in context.items() if v not in ("", None, [], {})}


def upload_job_to_hf(
    job_id: str,
    *,
    executor: str = "auto",
    delete_after_upload: bool | None = None,
    target_lora: str | None = None,
) -> dict[str, Any]:
    """Trigger training-side upload to Hugging Face (Modal CPU container or Fizgig host)."""
    with get_conn() as conn:
        job_row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not job_row:
            raise KeyError(f"Training job not found: {job_id}")
        srv = _pick_training_server(conn, job_row["server_id"])

    data_dir = get_data_dir()
    cfg = _hf_backup.load(data_dir)
    hf_tok = _hf_backup.token(data_dir)
    modal_secret_name = str(cfg.get("modal_secret_name") or "").strip()
    repo_tmpl = str(cfg.get("repo") or "").strip()
    if not repo_tmpl:
        raise ValueError("请先在「HF 归档配置」填写 Hugging Face 仓库模板（如 owner/{target}）")

    lora = str(job_row["lora_name"] or _ascii_slug(job_row["dataset_name"]) or "lora").strip()
    dataset = _ascii_slug(str(job_row["dataset_name"] or lora))
    explicit_target = (target_lora or "").strip() if target_lora is not None else ""
    stored_target = str(job_row["target_lora"] or "").strip() if "target_lora" in job_row.keys() else ""
    target, version = _hf_backup.split_target_and_version(lora, explicit_target or stored_target)
    run_id = str(job_row["fizgig_run_id"] or "").strip()
    try:
        sample_cfg = json.loads(job_row["sample_config_json"] or "{}")
    except (TypeError, ValueError):
        sample_cfg = {}
    if not isinstance(sample_cfg, dict):
        sample_cfg = {}
    remote_dataset_dir = str(sample_cfg.get("remoteDatasetPath") or "").strip()
    remote_edit_dir = str(sample_cfg.get("remoteControlPath") or "").strip()
    remote_ref_dir = str(sample_cfg.get("remoteRefsDir") or "").strip()
    path_tmpl = str(cfg.get("path") or "{version}").strip()
    private = bool(cfg.get("private", True))
    include = dict(
        cfg.get("include")
        or {"loras": True, "samples": True, "states": False, "dataset": True}
    )
    do_delete = bool(cfg.get("delete_after_upload")) if delete_after_upload is None else bool(delete_after_upload)

    # Studio-side context for the HF model card. The weights already carry
    # Fizgig's own metadata; this is everything else a reader of the repo needs
    # and nothing in the weights records: which job, which overrides were
    # submitted, and how sampling was planned.
    job_context = _build_hf_job_context(job_row, sample_cfg)

    modal_srv = modal_manager.find_modal_server_for_training(job_row["server_id"])
    if executor == "modal-cpu":
        if not modal_srv:
            raise ValueError("未找到可用的 Modal 训练项目配置（需配置 modal-fizgig 路径）")
        chosen_executor = "modal-cpu"
    elif executor == "fizgig-host":
        chosen_executor = "fizgig-host"
    else:
        chosen_executor = "modal-cpu" if modal_srv else "fizgig-host"

    if chosen_executor == "fizgig-host" and (not srv or str(srv["status"]) != "online"):
        raise ValueError("目标训练机当前离线，无法从训练机直接上传 HF")

    resolved_repo, resolved_prefix = _hf_backup.repo_and_prefix(
        {**cfg, "path": path_tmpl}, dataset=dataset, lora=lora, target=target, version=version
    )
    running_state = {
        "state": "running",
        "executor": chosen_executor,
        "repo": resolved_repo,
        "prefix": resolved_prefix,
        "done": 0,
        "total": 0,
        "files": [],
        "error": "",
        "updatedAt": int(time.time() * 1000),
    }
    upd_fields: dict[str, Any] = {"hf_backup_json": json.dumps(running_state, ensure_ascii=False)}
    if explicit_target:
        upd_fields["target_lora"] = explicit_target
    updated = _update_job(job_id, upd_fields)

    def _worker() -> None:
        try:
            if chosen_executor == "modal-cpu" and modal_srv is not None:
                result = modal_manager.run_modal_hf_upload(
                    modal_srv,
                    lora=lora,
                    repo=resolved_repo,
                    path_template=resolved_prefix,
                    dataset=dataset,
                    target=target,
                    private=private,
                    include=include,
                    delete_after_upload=do_delete,
                    run_id=run_id,
                    dataset_dir=remote_dataset_dir,
                    edit_dir=remote_edit_dir,
                    sample_ref_dir=remote_ref_dir,
                    hf_token=hf_tok,
                    modal_secret_name=modal_secret_name,
                    job_context=job_context,
                )
                _update_job(job_id, {"hf_backup_json": json.dumps(result, ensure_ascii=False)})
                if result.get("ok"):
                    event_bus.publish("toast", {"message": f"Modal CPU 已归档 {lora} 至 HF：{result.get('repo', resolved_repo)}"})
                else:
                    event_bus.publish("toast", {"message": f"Modal HF 上传异常：{result.get('error') or '未知错误'}"})
                _release_modal_if_idle(job_row["server_id"])
                _maybe_shutdown_linux_host_after_train(job_id, job_row["server_id"])
                return

            if not srv:
                raise ValueError("未找到目标 Fizgig 训练服务器")
            client = _resolve_fizgig_client(srv, timeout=15.0, reason="upload_hf")
            try:
                start_res = client.upload_hf({
                    "lora": lora,
                    "run_id": run_id,
                    "repo": resolved_repo,
                    "path": resolved_prefix,
                    "dataset": dataset,
                    "target": target,
                    "private": private,
                    "include": include,
                    "dataset_dir": remote_dataset_dir,
                    "edit_dir": remote_edit_dir,
                    "sample_ref_dir": remote_ref_dir,
                    "delete_after_upload": do_delete,
                    "executor": "fizgig-host",
                    "job": job_context,
                })
            except FizgigError as exc:
                err_txt = str(exc)
                if "404" in err_txt:
                    raise RuntimeError(
                        "训练机 Fizgig 尚未更新到包含 HF 直传接口的版本（>= b60745b），无法从训练机直传 HF"
                    ) from exc
                raise

            _update_job(job_id, {"hf_backup_json": json.dumps(start_res, ensure_ascii=False)})
            _poll_fizgig_hf_upload(
                job_id,
                client,
                lora=lora,
                run_id=run_id,
                resolved_repo=resolved_repo,
                initial_status=start_res,
            )
            _release_colab_if_idle(job_row["server_id"], job_id)
            _maybe_shutdown_linux_host_after_train(job_id, job_row["server_id"])
        except Exception as exc:  # noqa: BLE001
            err_state = {
                **running_state,
                "state": "error",
                "error": str(exc),
                "updatedAt": int(time.time() * 1000),
            }
            _update_job(job_id, {"hf_backup_json": json.dumps(err_state, ensure_ascii=False)})
            event_bus.publish("toast", {"message": f"HF 上传失败：{exc}"})
            _release_colab_if_idle(job_row["server_id"], job_id)
            _maybe_shutdown_linux_host_after_train(job_id, job_row["server_id"])

    ctx = contextvars.copy_context()
    threading.Thread(target=ctx.run, args=(_worker,), name=f"hf-upload-{job_id}", daemon=True).start()
    return updated or {}

def resolve_job_download(job_id: str) -> tuple[str | None, tuple[Any, str, str, int | None] | None]:
    """Return either a direct Hugging Face download URL or a streaming Fizgig file response."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise KeyError(f"Training job not found: {job_id}")
        srv = _pick_training_server(conn, row["server_id"])

    try:
        hf_backup = json.loads(row["hf_backup_json"] or "{}")
    except (TypeError, ValueError):
        hf_backup = {}
    if isinstance(hf_backup, dict) and str(hf_backup.get("finalDownloadUrl") or "").strip():
        return str(hf_backup["finalDownloadUrl"]).strip(), None

    if not srv or str(srv["status"]) != "online":
        raise ValueError("尚未上传到 Hugging Face，且目标训练节点当前离线，无法下载 LoRA")

    lora = str(row["lora_name"] or _ascii_slug(row["dataset_name"]) or "").strip()
    client = _resolve_fizgig_client(srv, timeout=15.0, reason="download")
    runs = client.outputs().get("runs") or []
    matched_run = next((r for r in runs if str(r.get("name") or "") == lora), None)
    if not matched_run:
        raise ValueError(f"Fizgig 上未找到 {lora or job_id} 的输出文件")
    lora_files = [f for f in (matched_run.get("files") or []) if f.get("kind") == "lora" and f.get("path")]
    if not lora_files:
        raise ValueError(f"{lora or job_id} 暂无可下载的 .safetensors 权重")
    chosen = next((f for f in lora_files if str(f.get("name") or "") == f"{lora}.safetensors"), lora_files[0])
    resp = client.open_download(str(chosen["path"]))
    filename = str(chosen.get("name") or f"{lora or job_id}.safetensors")
    raw_size = chosen.get("size") or resp.headers.get("Content-Length")
    try:
        content_length = int(raw_size) if raw_size is not None else None
    except (TypeError, ValueError):
        content_length = None

    def _iter_chunks():
        try:
            for chunk in resp.iter_content(chunk_size=1024 * 256):
                if chunk:
                    yield chunk
        finally:
            resp.close()

    return None, (_iter_chunks(), filename, "application/octet-stream", content_length)

def delete_job(job_id: str, *, delete_remote: bool = True) -> None:
    from .training_jobs import _resolve_fizgig_run_id  # local import: avoids a cycle

    with _DISPATCH_LOCK:
        stop_ev = _ACTIVE_STOP_EVENTS.get(job_id)
        if stop_ev is not None:
            stop_ev.set()

    row: Any = None
    srv: Any = None
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        if row:
            srv = _pick_training_server(conn, row["server_id"])
        conn.execute("DELETE FROM training_jobs WHERE id = ?", (job_id,))

    stopped_remote = False
    deleted_remote = False
    remote_err = ""
    recorded_run_id = str(row["fizgig_run_id"] or "").strip() if row else ""
    never_started = bool(row and str(row["phase"] or "") in {"blocked", "queued"} and not recorded_run_id)
    if (
        delete_remote
        and row
        and not never_started
        and srv
        and srv["status"] == "online"
        and _ENABLE_LIVE_DISPATCH
    ):
        try:
            client = _resolve_fizgig_client(srv, timeout=8.0, reason="stop_delete")
            try:
                current = client.run()
            except FizgigError:
                current = {}

            recorded_run_id = str(row["fizgig_run_id"] or "").strip()
            cur_state = str(current.get("state") or "").lower()
            cur_run_id = str(current.get("history_id") or "").strip()
            # `client.stop()` stops whatever run is CURRENT on the node, not the
            # run of the job being deleted. Two jobs sharing a LoRA name (the
            # normal case when re-queueing a dataset) therefore killed each other:
            # deleting an already-stopped old job stopped the new job's live run,
            # because the lora-name fallback matched it. Trust the recorded run id
            # only, and only while that job is the one dispatching.
            owns_current_run = bool(
                recorded_run_id
                and cur_run_id
                and cur_run_id == recorded_run_id
                and cur_state in {"starting", "running", "paused"}
            )
            with _DISPATCH_LOCK:
                is_dispatching = _ACTIVE_STOP_EVENTS.get(job_id) is not None
            if is_dispatching or (row["phase"] in {"training", "uploading"} and owns_current_run):
                try:
                    client.stop()
                    stopped_remote = True
                    deadline = time.monotonic() + 1.5
                    while time.monotonic() < deadline:
                        try:
                            probe = client.run()
                            if str(probe.get("state") or "").lower() not in {"starting", "running"}:
                                current = probe
                                break
                        except FizgigError:
                            break
                        time.sleep(0.15)
                except FizgigError:
                    pass

            run_id = _resolve_fizgig_run_id(row, client, current, allow_any_result=True)
            if run_id:
                res = client.delete_run(run_id)
                if isinstance(res, dict) and res.get("error"):
                    remote_err = str(res["error"])
                else:
                    deleted_remote = True
        except FizgigError as exc:
            remote_err = str(exc)

    event_bus.publish("training.deleted", {"id": job_id})
    if remote_err:
        msg = f"已删除本地记录 {job_id}（Fizgig 远端清理失败：{remote_err}）"
    elif deleted_remote and stopped_remote:
        msg = f"已停止并同步删除任务 {job_id}（含 Fizgig 远端）"
    elif deleted_remote:
        msg = f"已删除任务 {job_id}（已同步清理 Fizgig 远端记录）"
    elif stopped_remote:
        msg = f"已停止远端训练并删除任务 {job_id}"
    else:
        msg = f"已删除训练任务 {job_id}"
    event_bus.publish("toast", {"message": msg})
