"""Restore the legacy training queue and server configs into the workspace DBs.

The workspace split gave every workspace its own ``workspace.sqlite3``, but the
legacy queue (``data/train_queue.sqlite3``, one row per job) and the legacy
server configs (``data/fizgig.json`` / ``modal.json`` / ``comfyui.json`` /
``caption.json``) were never migrated. Result: 训练队列 and 服务在线 showed
0 jobs / 4 placeholder nodes.

This script imports BOTH, with full payload fidelity (progress, loss, steps,
lr, HF backup state, fizgig run id, sample prompts) instead of the lossy
placeholder rows ``import_service`` would write.

Usage:
    python3 scripts/restore_train_queue_and_servers.py [--dry-run]
                                                       [--workspace <id>]
                                                       [--all-workspaces]

Jobs are matched to a collection by their dataset name; ``--all-workspaces``
imports into every workspace (the queue is global history), the default target
is ``--workspace`` or the decensor workspace.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = REPO_ROOT / "data"
LEGACY_QUEUE = DATA_ROOT / "train_queue.sqlite3"
WORKSPACE_ROOT = DATA_ROOT / "workspace"
# Servers are workspace-shared now: one global registry, not per-workspace rows.
SERVERS_DB = WORKSPACE_ROOT / "servers.sqlite3"
DEFAULT_WORKSPACE = "ws-decensor-fedf62"

PHASES = {
    "queued",
    "modal_starting",
    "testing",
    "awaiting_approval",
    "training",
    "completed",
    "stopped",
}

SERVER_SPECS = (
    # (kind, config filename)
    ("fizgig", "fizgig.json"),
    ("modal", "modal.json"),
    ("comfyui", "comfyui.json"),
    ("caption", "caption.json"),
    # No legacy colab.json exists; the seed below builds the node from defaults.
    ("colab", "colab.json"),
)

# Placeholder node ids that ship in every fresh workspace DB. A real legacy
# instance of that kind reuses the slot instead of creating a duplicate node.
PLACEHOLDER_ID_BY_KIND = {
    "fizgig": "srv-fizgig-local",
    "modal": "srv-modal-l40s",
    "comfyui": "srv-comfy-seedvr2",
    "caption": "srv-caption-joy",
    "colab": "srv-colab",
}

# Datasets owned by a workspace other than decensor. The legacy queue is global
# history, so a job is restored into the workspace that owns its dataset.
JOB_WORKSPACE_HINTS = {
    "ps2_style": "ws-ps2-style-c4b535",
    "gonggong_ill_v2": "ws-gonggong-ill-v2-e89a81",
}


def _read_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def load_legacy_jobs() -> list[dict[str, Any]]:
    """Read every legacy queue row with its parsed payload."""
    if not LEGACY_QUEUE.is_file():
        return []
    conn = sqlite3.connect(f"file:{LEGACY_QUEUE}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, created, status, payload FROM jobs ORDER BY created"
        ).fetchall()
    finally:
        conn.close()
    jobs: list[dict[str, Any]] = []
    for row in rows:
        try:
            payload = json.loads(row["payload"]) if row["payload"] else {}
        except ValueError:
            payload = {}
        jobs.append(
            {
                "id": str(row["id"]),
                "created": float(row["created"] or 0),
                "status": str(row["status"] or ""),
                "payload": payload if isinstance(payload, dict) else {},
            }
        )
    return jobs


def _progress(payload: dict[str, Any]) -> dict[str, Any]:
    prog = payload.get("progress")
    return prog if isinstance(prog, dict) else {}


def _normalize_hf_backup(raw: Any) -> dict[str, Any]:
    """Coerce a stored HF backup payload into the shape the UI expects.

    The legacy queue stored ``files`` as a COUNT (``20``) next to a ``paths``
    list, while the current schema expects ``files`` to be an array of
    ``{kind, name, repoPath, size, downloadUrl}``. A bare number is truthy, so
    the UI's ``files || []`` fallback never kicked in and ``.some()`` crashed
    the whole training queue view. Rebuild the array from ``paths`` instead.
    """
    if not isinstance(raw, dict):
        return {}
    backup = dict(raw)
    files = backup.get("files")
    if isinstance(files, list) and files and isinstance(files[0], dict):
        return backup
    paths = backup.get("paths")
    if isinstance(paths, list):
        rebuilt: list[dict[str, Any]] = []
        repo = str(backup.get("repo") or "").strip()
        for entry in paths:
            repo_path = str(entry or "").strip().lstrip("/")
            if not repo_path:
                continue
            low = repo_path.lower()
            if low.endswith(".safetensors"):
                kind = "state" if "-state" in low else "lora"
            elif "/states/" in f"/{low}":
                kind = "state"
            elif "/samples/" in f"/{low}":
                kind = "sample"
            elif low.endswith((".tar.gz", ".tgz")):
                kind = "state"
            else:
                kind = "dataset"
            name = repo_path.rsplit("/", 1)[-1]
            item: dict[str, Any] = {"kind": kind, "name": name, "repoPath": repo_path, "size": 0}
            if repo:
                item["downloadUrl"] = f"https://huggingface.co/{repo}/resolve/main/{repo_path}"
            rebuilt.append(item)
        if rebuilt:
            backup["files"] = rebuilt
            if isinstance(files, (int, float)) and "total" not in backup:
                backup["total"] = int(files)
            backup.setdefault("done", len(rebuilt))
    else:
        backup["files"] = []
    return backup


def _job_row(job: dict[str, Any], dataset_id: str, dataset_name: str) -> dict[str, Any]:
    """Map one legacy queue row onto the workspace ``training_jobs`` schema."""
    payload = job["payload"]
    status = job["status"]
    phase = status if status in PHASES else "completed"
    prog = _progress(payload)
    run = payload.get("run") if isinstance(payload.get("run"), dict) else {}
    backup = payload.get("backup") if isinstance(payload.get("backup"), dict) else {}
    prompts = payload.get("sample_prompts")
    prompts = prompts if isinstance(prompts, list) else []
    lora = str(payload.get("lora_name") or payload.get("target_lora") or job["id"])
    epochs = int(payload.get("epochs") or payload.get("formal_epochs") or 0)
    megapixels = str(payload.get("megapixels") or "")
    rank = 16
    overrides = payload.get("overrides")
    if isinstance(overrides, dict):
        for key in ("NETWORK_DIM", "NETWORK_ALPHA"):
            val = overrides.get(key)
            if isinstance(val, (int, float)) and val > 0:
                rank = int(val)
                break
    loss_raw = prog.get("loss")
    loss = 0.0
    try:
        loss = float(loss_raw)
    except (TypeError, ValueError):
        loss = 0.0
    speed = str(prog.get("speed") or "")
    speed_val = 0.0
    if speed:
        digits = "".join(ch for ch in speed if ch.isdigit() or ch == ".")
        try:
            speed_val = float(digits) if digits else 0.0
        except ValueError:
            speed_val = 0.0
    total_steps = int(prog.get("total_steps") or 0)
    lr = str(prog.get("lr") or "1.00e-04")
    completed = phase == "completed"
    return {
        "id": job["id"],
        "dataset_id": dataset_id,
        "dataset_name": dataset_name,
        "trigger_word": str(payload.get("trigger_word") or ""),
        "train_mode": str(payload.get("train_mode") or "t2i"),
        "family": str(payload.get("family") or ""),
        "lora_name": lora,
        "target_lora": str(payload.get("target_lora") or lora),
        "server_id": "",
        "server_name": "Fizgig",
        "gpu": "L40S (48GB)",
        "rank": rank,
        "epochs": epochs,
        "current_epoch": int(prog.get("epoch") or (epochs if completed else 0)),
        "step": int(prog.get("step") or 0),
        "total_steps": total_steps or epochs * 37,
        "loss": loss,
        "lr": lr,
        "speed_it_per_sec": speed_val,
        "eta_sec": 0 if completed else int(prog.get("percent") or 0),
        "low_res_test_first": 1,
        "phase": phase,
        "sample_prompts_json": json.dumps(prompts, ensure_ascii=False),
        "sample_config_json": json.dumps(
            {k: v for k, v in payload.items() if k.startswith("sample_")},
            ensure_ascii=False,
        ),
        "samples_json": "[]",
        "lora_filename": f"{lora}.safetensors",
        "output_dir": str(run.get("output_dir") or ""),
        "error": str(payload.get("error") or ""),
        "fizgig_run_id": str(payload.get("fizgig_run_id") or ""),
        "hf_backup_json": json.dumps(
            _normalize_hf_backup(payload.get("backup")), ensure_ascii=False
        ),
        "started_at": int(float(payload.get("started") or job["created"]) * 1000),
        "ended_at": int(float(payload.get("ended") or 0) * 1000) or None,
        "created_at": int(job["created"] * 1000),
        # Extra provenance kept in a sidecar table so nothing is lost.
        "_megapixels": megapixels,
        "_preset": str(payload.get("preset") or ""),
        "_strategy": str(payload.get("strategy") or ""),
        "_status": status,
        "_edit_instruction": str(payload.get("edit_instruction") or ""),
        "_control_dataset": str(payload.get("control_dataset") or ""),
        "_progress_json": json.dumps(prog, ensure_ascii=False),
        "_payload_json": json.dumps(payload, ensure_ascii=False),
    }


JOB_COLUMNS = (
    "id",
    "dataset_id",
    "dataset_name",
    "trigger_word",
    "train_mode",
    "family",
    "lora_name",
    "target_lora",
    "server_name",
    "gpu",
    "rank",
    "epochs",
    "current_epoch",
    "step",
    "total_steps",
    "loss",
    "lr",
    "speed_it_per_sec",
    "eta_sec",
    "low_res_test_first",
    "phase",
    "sample_prompts_json",
    "sample_config_json",
    "samples_json",
    "lora_filename",
    "output_dir",
    "error",
    "fizgig_run_id",
    "hf_backup_json",
    "started_at",
    "ended_at",
    "created_at",
)


def resolve_dataset(payload: dict[str, Any], conn: sqlite3.Connection) -> tuple[str, str]:
    """Match a legacy job to a live collection by dataset/control-dataset name."""
    candidates = []
    for key in ("dataset", "name", "control_dataset", "target_lora", "lora_name"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(val.strip())
    seen: set[str] = set()
    for name in candidates:
        if name in seen:
            continue
        seen.add(name)
        row = conn.execute(
            "SELECT id, name FROM collections WHERE trashed = 0 AND name = ? LIMIT 1",
            (name,),
        ).fetchone()
        if row:
            return str(row["id"]), str(row["name"])
    # Fuzzy: the legacy dataset name is often a prefix of the collection name.
    for name in sorted(seen):
        row = conn.execute(
            "SELECT id, name FROM collections WHERE trashed = 0 AND name LIKE ? "
            "ORDER BY length(name) LIMIT 1",
            (f"%{name}%",),
        ).fetchone()
        if row:
            return str(row["id"]), str(row["name"])
    fallback = next(iter(seen), "历史导入")
    return "", fallback


def ensure_provenance_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS training_job_provenance (
            job_id TEXT PRIMARY KEY,
            megapixels TEXT NOT NULL DEFAULT '',
            preset TEXT NOT NULL DEFAULT '',
            strategy TEXT NOT NULL DEFAULT '',
            legacy_status TEXT NOT NULL DEFAULT '',
            edit_instruction TEXT NOT NULL DEFAULT '',
            control_dataset TEXT NOT NULL DEFAULT '',
            progress_json TEXT NOT NULL DEFAULT '{}',
            payload_json TEXT NOT NULL DEFAULT '{}',
            restored_at INTEGER NOT NULL
        )
        """
    )


def _training_nodes(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Live training-capable nodes of this workspace, most usable first."""
    try:
        rows = conn.execute(
            "SELECT id, kind, name, status, url FROM servers ORDER BY id"
        ).fetchall()
    except sqlite3.Error:
        return []
    nodes = [dict(r) for r in rows if str(r["kind"]) in {"fizgig", "modal", "colab"}]
    # Prefer the node the legacy history actually used: the old queue recorded
    # ``resource_plan.gpu == "L4"`` with a "Fizgig 不是 Modal 部署" reason, i.e.
    # the self-hosted Fizgig box, not the Modal L40S placeholder.
    nodes.sort(
        key=lambda n: (
            0 if str(n.get("status")) == "online" else 1,
            0 if str(n.get("kind")) == "fizgig" else 1,
        )
    )
    return nodes


def _pick_training_server_id(conn: sqlite3.Connection) -> str:
    """Bind a restored job to a node the queue UI can actually resolve.

    Restored rows carry no ``server_id``; the job card looks the node up by id
    (falling back to matching ``server_name``), so an empty id leaves the
    continue-training selector stuck on the 请选择 placeholder.
    """
    nodes = _training_nodes(conn)
    return str(nodes[0]["id"]) if nodes else ""


def _training_server_name(conn: sqlite3.Connection, server_id: str) -> str:
    if not server_id:
        return "Fizgig"
    try:
        row = conn.execute(
            "SELECT name FROM servers WHERE id = ?", (server_id,)
        ).fetchone()
    except sqlite3.Error:
        return "Fizgig"
    return str(row["name"]) if row and row["name"] else "Fizgig"


def restore_jobs(
    db_file: Path, dry_run: bool, only_ids: set[str] | None = None
) -> dict[str, int]:
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    report = {"inserted": 0, "skipped": 0, "unmatched": 0, "repaired": 0}
    try:
        legacy_jobs = load_legacy_jobs()
        if not legacy_jobs:
            return report
        ensure_provenance_table(conn)
        for job in legacy_jobs:
            if only_ids is not None and job["id"] not in only_ids:
                continue
            row = _job_row(job, "", "")
            dataset_id, dataset_name = resolve_dataset(job["payload"], conn)
            row["dataset_id"] = dataset_id
            row["dataset_name"] = dataset_name
            if not dataset_id:
                report["unmatched"] += 1
            exists = conn.execute(
                "SELECT hf_backup_json, server_id FROM training_jobs WHERE id = ?",
                (row["id"],),
            ).fetchone()
            if exists is not None:
                # Re-importing must REPAIR legacy rows instead of skipping: the
                # first restore wrote ``files`` as a count, and the rows carry no
                # server binding (which left the job card on 请选择).
                stored = str(exists["hf_backup_json"] or "")
                try:
                    parsed = json.loads(stored) if stored else {}
                except ValueError:
                    parsed = {}
                bad_backup = not (
                    isinstance(parsed.get("files"), list)
                    and parsed["files"]
                    and isinstance(parsed["files"][0], dict)
                )
                target_server_id = _pick_training_server_id(conn)
                missing_server = bool(
                    target_server_id and not str(exists["server_id"] or "").strip()
                )
                if not (bad_backup or missing_server):
                    report["skipped"] += 1
                    continue
                report["repaired"] = report.get("repaired", 0) + 1
                reasons = []
                if bad_backup:
                    reasons.append("hf_backup.files was not an array")
                if missing_server:
                    reasons.append(f"server_id empty -> {target_server_id}")
                print(f"  repair {row['id']}: {'; '.join(reasons)}")
                if not dry_run:
                    conn.execute(
                        "UPDATE training_jobs SET hf_backup_json = ?,"
                        " server_id = ?, server_name = ? WHERE id = ?",
                        (
                            row["hf_backup_json"],
                            target_server_id,
                            _training_server_name(conn, target_server_id),
                            row["id"],
                        ),
                    )
                continue
            report["inserted"] += 1
            print(
                f"  job {row['id']} <- {row['dataset_name']} | {row['train_mode']} "
                f"| {row['current_epoch']}/{row['epochs']} epoch | lora {row['lora_name']} "
                f"| loss {row['loss']} | phase {row['phase']}"
                + ("" if dataset_id else "  (no matching collection)")
            )
            if dry_run:
                continue
            row["server_id"] = _pick_training_server_id(conn)
            row["server_name"] = _training_server_name(conn, row["server_id"])
            placeholders = ", ".join("?" for _ in JOB_COLUMNS)
            conn.execute(
                f"INSERT INTO training_jobs ({', '.join(JOB_COLUMNS)}) "
                f"VALUES ({placeholders})",
                tuple(row[col] for col in JOB_COLUMNS),
            )
            conn.execute(
                """
                INSERT OR REPLACE INTO training_job_provenance (
                    job_id, megapixels, preset, strategy, legacy_status,
                    edit_instruction, control_dataset, progress_json,
                    payload_json, restored_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["id"],
                    row["_megapixels"],
                    row["_preset"],
                    row["_strategy"],
                    row["_status"],
                    row["_edit_instruction"],
                    row["_control_dataset"],
                    row["_progress_json"],
                    row["_payload_json"],
                    int(time.time() * 1000),
                ),
            )
        if not dry_run:
            conn.commit()
    finally:
        conn.close()
    return report


def collect_server_configs() -> list[dict[str, Any]]:
    """Build server rows from the legacy per-service JSON configs.

    Each service keeps a list of instances (Fizgig: Modal + local myhost;
    ComfyUI: remote endpoint + local endpoint), so every instance becomes its
    own node instead of collapsing to a single one.
    """
    configs: list[dict[str, Any]] = []
    for kind, filename in SERVER_SPECS:
        data = _read_json(DATA_ROOT / filename)
        if not isinstance(data, dict):
            continue
        instances = data.get("instances")
        if isinstance(instances, list) and instances:
            for idx, inst in enumerate(instances):
                if isinstance(inst, dict):
                    configs.append(_server_row(kind, idx, inst, data))
        elif data.get("url") or data.get("base_url"):
            configs.append(_server_row(kind, 0, data, data))
        # ComfyUI keeps its endpoints in a separate list; its knobs live at the
        # top level of the same file, so pass the file through as well.
        endpoints = data.get("endpoints")
        if kind == "comfyui" and isinstance(endpoints, list):
            for idx, ep in enumerate(endpoints):
                if isinstance(ep, dict):
                    configs.append(_server_row(kind, idx, ep, data))
    # Colab keeps no legacy file at all (verified against data/, every workspace
    # DB and the backups): seed the node from runtime defaults so the Colab
    # service page is not an empty state.
    if not any(c["kind"] == "colab" for c in configs):
        configs.append(_server_row("colab", 0, {}, {"default": True}))
    return configs


GPU_LABELS = {
    "l4": "L4 (24GB)",
    "l40s": "L40S (48GB)",
    "a10g": "A10G (24GB)",
    "a100": "A100 (40GB)",
    "a100-40gb": "A100 (40GB)",
    "t4": "T4 (16GB)",
}


def _gpu_label(value: Any) -> str | None:
    """Turn a bare legacy GPU id into the spec label the UI shows."""
    text = str(value or "").strip()
    if not text:
        return None
    low = text.lower()
    for key, label in GPU_LABELS.items():
        if low == key or low.startswith(f"{key} ") or low.startswith(f"{key}("):
            return label
    return text


def _config_for(kind: str, inst: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Rebuild the ``servers.config_json`` body the services actually read.

    The first restore only wrote URL + token, which left every node on defaults:
    Modal lost its project dir / GPU / volume, ComfyUI lost max_short_edge and
    the color-correction mode, Fizgig lost its launcher block. Each service
    reads its own keys back out of ``config_json``, so the legacy instance must
    be mapped onto them instead of being stashed under ``legacyIndex``.
    """
    cfg: dict[str, Any] = {}
    if kind == "modal":
        for key in (
            "project_dir",
            "app_file",
            "cli_path",
            "app_name",
            "workspace_volume",
            "profile",
            "environment",
            "gpu",
        ):
            val = inst.get(key)
            if isinstance(val, str) and val.strip():
                cfg[key] = val.strip()
        for key in ("allowed_gpus",):
            val = inst.get(key)
            if isinstance(val, list) and val:
                cfg[key] = [str(v) for v in val if str(v).strip()]
        for key in (
            "auto_gpu",
            "prefetch_models",
            "auto_proxy_token",
            "auto_stop",
        ):
            if key in inst:
                cfg[key] = bool(inst[key])
        for key in (
            "min_containers",
            "scaledown_seconds",
            "stop_grace_seconds",
            "startup_timeout_seconds",
        ):
            val = inst.get(key)
            if isinstance(val, (int, float)):
                cfg[key] = int(val)
    elif kind == "comfyui":
        # ComfyUI keeps its knobs at the TOP level of the legacy file, not on the
        # endpoint instance, so merge both.
        for key in ("max_short_edge", "max_resolution", "workflow", "color_correction"):
            if key in raw:
                cfg[key] = raw[key]
        for key in ("max_short_edge", "max_resolution", "workflow", "color_correction"):
            if key in inst:
                cfg[key] = inst[key]
    elif kind == "fizgig":
        launcher = inst.get("launcher")
        if isinstance(launcher, dict) and launcher:
            cfg["launcher"] = launcher
        colab = raw.get("colab_fizgig")
        if isinstance(colab, dict) and colab:
            cfg["colab_fizgig"] = colab
    elif kind == "colab":
        # Colab nodes carry no URL: the runtime connects through the user's own
        # Google account, so the config body below is everything the service
        # reads. Values match colab_runtime's module constants; a real legacy
        # config file (when one shows up) only overrides the keys it carries.
        cfg = {
            "cli_path": "",
            "session_name": "latent-forge",
            "accelerator": "L4",
            "high_mem": False,
            "auth_mode": "oauth2",
            "idle_timeout_minutes": 60,
            "startup_timeout_seconds": 300,
            "local_port": 18082,
            "remote_port": 8081,
            "drive_mount": False,
            "drive_cache_dir": "/content/drive/MyDrive/fizgig_cache",
            "model_families": "moss_image,krea2",
            "prefetch_models": False,
            "ssh_identity": "",
            "auto_stop_after_train": True,
            "modal_project_dir": "",
            # Colab-Fizgig training: the whole point of a Colab node here is to
            # run Fizgig on rented Colab compute, so enable it by default and
            # point it at the same Modal project dir the other nodes use.
            "fizgig_enabled": True,
        }
        for key in ("cli_path", "session_name", "ssh_identity", "accelerator",
                    "auth_mode", "drive_cache_dir", "model_families",
                    "modal_project_dir"):
            val = inst.get(key)
            if isinstance(val, str) and val.strip():
                cfg[key] = val.strip()
        for key in ("high_mem", "drive_mount", "prefetch_models", "auto_stop_after_train"):
            if key in inst:
                cfg[key] = bool(inst[key])
        for key in ("idle_timeout_minutes", "startup_timeout_seconds",
                    "local_port", "remote_port"):
            val = inst.get(key)
            if isinstance(val, (int, float)):
                cfg[key] = int(val)
    elif kind == "caption":
        for section in ("local", "openai"):
            val = inst.get(section)
            if isinstance(val, dict) and val:
                cfg[section] = val
        if "backend" in inst:
            cfg["backend"] = str(inst["backend"])
        model = inst.get("model") or (inst.get("openai") or {}).get("model")
        if isinstance(model, str) and model.strip():
            cfg["model"] = model.strip()
    return cfg


def _server_row(kind: str, idx: int, inst: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    url = str(inst.get("url") or inst.get("base_url") or "").strip()
    name = str(inst.get("name") or "").strip() or f"{kind} {idx}"
    if kind == "colab" and idx == 0 and not inst:
        name = "colab"
    gpu = str(inst.get("gpu") or inst.get("default_gpu") or "") or None
    secret = inst.get("proxy_token") or inst.get("api_key") or inst.get("token") or ""
    password = inst.get("password") or ""
    cfg = _config_for(kind, inst, raw if isinstance(raw, dict) else {})
    if kind == "modal":
        # The node's own GPU column feeds the resolve/gpu picker, so keep a real
        # spec label instead of the bare legacy id or an empty value.
        gpu = _gpu_label(gpu or cfg.get("gpu") or (raw or {}).get("gpu"))
    if kind == "colab":
        # Colab stores its accelerator in config.accelerator, but the servers.gpu
        # column still drives the UI badge, so mirror the spec label there too.
        gpu = _gpu_label(gpu or cfg.get("accelerator"))
    return {
        "kind": kind,
        "name": name,
        "url": url,
        "gpu": gpu,
        "auto_stop_idle": 0 if kind == "fizgig" else 1,
        "token": str(secret or ""),
        "password": str(password or ""),
        # The whole legacy instance stays as provenance next to the mapped keys.
        "config_json": json.dumps(
            {
                **cfg,
                "legacyKind": kind,
                "legacyIndex": idx,
                "legacyInstance": inst,
            },
            ensure_ascii=False,
        ),
        "model_name": None,
    }


def _node_is_current(row: sqlite3.Row, chosen: dict[str, Any]) -> bool:
    """True when a node already carries this config (endpoint + config body)."""
    stored_url = str(row["url"] or "")
    wanted_url = str(chosen.get("url") or "") or stored_url
    if stored_url != wanted_url:
        return False
    try:
        stored = json.loads(str(row["config_json"] or "{}"))
    except ValueError:
        return False
    try:
        wanted = json.loads(str(chosen.get("config_json") or "{}"))
    except ValueError:
        return False
    if not isinstance(stored, dict) or not isinstance(wanted, dict):
        return False
    # Compare only the mapped keys; the provenance fields are always rewritten.
    def mapped(cfg: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in cfg.items() if not k.startswith("legacy")}

    if mapped(stored) != mapped(wanted):
        return False
    # The node's gpu column is compared too: a bare legacy id ("L4") must be
    # upgraded to its spec label even though the config body already matches.
    # Nodes with no legacy GPU information (Fizgig, ComfyUI, caption) keep
    # whatever the user set in the UI, so an empty legacy value never clears it.
    label = _gpu_label(wanted.get("gpu"))
    if not label:
        return True
    return str(row["gpu"] or "") == label


def restore_servers(db_file: Path, dry_run: bool) -> dict[str, int]:
    """Refresh the placeholder nodes in the GLOBAL server registry.

    Servers are workspace-shared now, so this writes ``servers.sqlite3`` at the
    data root instead of a per-workspace ``workspace.sqlite3``. ``db_file`` is
    kept for call-site compatibility but ignored; the global registry path is
    used directly.
    """
    del db_file
    conn = sqlite3.connect(str(SERVERS_DB))
    conn.row_factory = sqlite3.Row
    report = {"inserted": 0, "updated": 0, "skipped": 0}
    try:
        existing = {str(r["id"]): r for r in conn.execute("SELECT * FROM servers")}
        for kind, _filename in SERVER_SPECS:
            chosen = _choose_active_instance(kind)
            target_id = PLACEHOLDER_ID_BY_KIND.get(kind)
            row = existing.get(target_id) if target_id else None
            if chosen is None:
                report["skipped"] += 1
                continue
            if row is not None and _node_is_current(row, chosen):
                # Already restored by an earlier run (same endpoint AND same config).
                report["skipped"] += 1
                continue
            if row is None:
                report["inserted"] += 1
                # Keep the id in sync with the placeholder map so repeat runs
                # find the node instead of colliding on the primary key.
                new_id = target_id or f"srv-{kind}"
                print(f"  server + {new_id} <- {chosen['name']} | {chosen['url']}")
                if dry_run:
                    continue
                conn.execute(
                    """
                    INSERT INTO servers (
                        id, kind, name, url, status, active, latency_ms, gpu,
                        auto_stop_idle, token_set, auth_token, auth_password,
                        password_set, config_json, model_name, created_at
                    ) VALUES (?, ?, ?, ?, 'offline', 0, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id,
                        kind,
                        chosen["name"],
                        chosen["url"],
                        chosen["gpu"],
                        chosen["auto_stop_idle"],
                        1 if chosen["token"] else 0,
                        chosen["token"] or None,
                        chosen["password"] or None,
                        1 if chosen["password"] else 0,
                        chosen["config_json"],
                        None,
                        int(time.time() * 1000),
                    ),
                )
                continue
            report["updated"] += 1
            # A URL-less config (Modal project dir, caption backend) configures
            # the node without replacing the endpoint it already had.
            new_url = chosen["url"] or str(row["url"] or "")
            print(
                f"  server {target_id} <- {kind} | {chosen['name']} | {new_url}"
                + (" | token yes" if chosen["token"] else "")
                + (" | config yes" if chosen["config_json"] not in ("", "{}") else "")
            )
            if dry_run:
                continue
            conn.execute(
                """
                UPDATE servers
                SET name = ?, url = ?, gpu = ?, auto_stop_idle = ?,
                    token_set = ?, auth_token = ?, password_set = ?,
                    auth_password = ?, config_json = ?, status = 'offline'
                WHERE id = ?
                """,
                (
                    chosen["name"],
                    new_url,
                    chosen["gpu"] or row["gpu"],
                    chosen["auto_stop_idle"],
                    1 if chosen["token"] else 0,
                    chosen["token"] or None,
                    1 if chosen["password"] else 0,
                    chosen["password"] or None,
                    chosen["config_json"],
                    target_id,
                ),
            )
        if not dry_run:
            conn.commit()
    finally:
        conn.close()
    return report


def _choose_active_instance(kind: str) -> dict[str, Any] | None:
    """Pick the instance the legacy config points at as active."""
    # Modal/caption nodes are configured by project dir / backend, not URL, so a
    # URL-less instance is still a valid choice for them. Colab is the same: a
    # node with no URL is a fully-formed node.
    urlless_ok = kind in {"modal", "caption", "colab"}
    candidates = [
        c
        for c in collect_server_configs()
        if c["kind"] == kind and (c["url"] or urlless_ok)
    ]
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    # Several instances exist (Fizgig: Modal + local myhost). Follow the
    # config's active_id; ComfyUI keeps no active_id, so prefer its endpoint
    # list order and finally the one carrying a proxy token.
    data = _read_json(DATA_ROOT / dict((k, f) for k, f in SERVER_SPECS)[kind]) or {}
    active_id = str(data.get("active_id") or "")
    legacy = data.get("instances") if isinstance(data.get("instances"), list) else []
    if active_id and kind != "comfyui":
        for idx, inst in enumerate(legacy):
            if isinstance(inst, dict) and str(inst.get("id") or "") == active_id:
                for cand in candidates:
                    if cand["config_json"].endswith(f'"legacyIndex": {idx}}}'):
                        return cand
    for cand in candidates:
        if cand["token"]:
            return cand
    return candidates[-1]


def idx_suffix(name: str) -> str:
    clean = "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-")
    return clean[:12] or "legacy"


def workspace_dbs(all_workspaces: bool) -> list[Path]:
    dbs = sorted(WORKSPACE_ROOT.glob("*/workspace.sqlite3"))
    if all_workspaces:
        return dbs
    target = WORKSPACE_ROOT / DEFAULT_WORKSPACE / "workspace.sqlite3"
    return [target] if target.is_file() else dbs[:1]


def job_targets(db: Path) -> set[str]:
    """Job ids that belong in this workspace.

    The legacy queue is global history: a job is restored where its dataset
    lives, so every workspace only shows the runs it can actually train again.
    """
    ws_name = db.parent.name
    jobs = load_legacy_jobs()
    ids: set[str] = set()
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        names = {str(r["name"]) for r in conn.execute(
            "SELECT name FROM collections WHERE trashed = 0"
        )}
    finally:
        conn.close()
    for job in jobs:
        payload = job["payload"]
        wanted = {
            str(payload.get(key) or "").strip()
            for key in ("dataset", "name", "control_dataset")
        }
        wanted.discard("")
        hint = JOB_WORKSPACE_HINTS.get(ws_name)
        if hint:
            prefix = hint.rsplit("-", 1)[0]
            if any(w == hint or w.startswith(prefix) for w in wanted):
                ids.add(job["id"])
                continue
        if any(name in names for name in wanted):
            ids.add(job["id"])
            continue
        # The dataset may name the workspace itself (legacy flat datasets).
        if any(w == ws_name for w in wanted):
            ids.add(job["id"])
    return ids


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--all-workspaces", action="store_true")
    args = parser.parse_args()
    if args.workspace:
        global DEFAULT_WORKSPACE
        DEFAULT_WORKSPACE = args.workspace

    dbs = workspace_dbs(args.all_workspaces)
    if not dbs:
        print("没有工作区数据库")
        return 1
    print(f"模式：{'DRY RUN' if args.dry_run else 'WRITE'}")
    print(f"旧队列：{LEGACY_QUEUE} ({len(load_legacy_jobs())} 条)")
    print(f"目标工作区：{', '.join(p.parent.name for p in dbs)}")
    totals = {"inserted": 0, "skipped": 0, "updated": 0, "unmatched": 0}
    for db in dbs:
        print(f"\n== {db.parent.name}")
        jobs = restore_jobs(db, args.dry_run, only_ids=job_targets(db))
        print(
            f"  训练：新增 {jobs['inserted']} / 修复 {jobs.get('repaired', 0)}"
            f" / 跳过 {jobs['skipped']} / 未匹配集合 {jobs['unmatched']}"
        )
        for key in totals:
            totals[key] += jobs.get(key, 0)
    # Servers are workspace-shared: refresh the global registry once, not per workspace.
    servers = restore_servers(dbs[0], args.dry_run)
    print(
        f"\n== 全局服务库 {SERVERS_DB.name}"
        f"：更新 {servers['updated']} / 新增 {servers['inserted']} / 跳过 {servers['skipped']}"
    )
    for key in totals:
        totals[key] += servers.get(key, 0)
    print(
        f"\n合计：训练新增 {totals['inserted']}、跳过 {totals['skipped']}、"
        f"未匹配 {totals['unmatched']}；节点更新 {totals['updated']}"
    )
    return 0

if __name__ == "__main__":
    sys.exit(main())