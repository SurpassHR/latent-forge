"""SQLite (WAL) database layer and serializers."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
import sqlite3
import threading
import time
from typing import Any, Iterator

from .config import db_path, ensure_dirs, servers_db_path

_DB_LOCK = threading.RLock()
_SERVERS_LOCK = threading.RLock()
_INITIALIZED_PATH: str | None = None
_SERVERS_INITIALIZED_PATH: str | None = None

DATASET_TYPES: tuple[str, ...] = (
    "normal",
    "t2i",
    "i2i",
    "i2i_val",
    "annotation",
)


def normalize_dataset_type(value: Any, *, default: str = "normal") -> str:
    text = str(value or "").strip() or default
    if text == "t2i_val":
        raise ValueError(
            "t2i_val 已移除，不能再新建或更新；T2I 采样请直接使用 samplePrompts 纯文本提示词"
        )
    if text not in DATASET_TYPES:
        allowed = " / ".join(DATASET_TYPES)
        raise ValueError(f"dataset_type 只能是 {allowed}")
    return text


DEFAULT_APP_SETTINGS: dict[str, Any] = {
    "viewMode": "grid",
    "gridSize": "medium",
    "showTileDetails": True,
    "showPromptComposer": True,
    "clearPromptOnSubmit": False,
}

DEFAULT_PROMPT_SETTINGS: dict[str, Any] = {
    "mode": "image",
    "videoSubMode": "ingredients",
    "aspectRatio": "2:3",
    "imageModel": "flux-dev",
    "videoModel": "wan-2.1",
    "imageResolution": "1K",
    "videoResolution": "720p",
    "thinkingLevel": "medium",
    "count": 2,
    "durationStep": 5,
}

DEFAULT_AGENT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "sidebarOpen": False,
    "sidebarWidth": 340,
    "confirmBeforeGenerate": "always",
    "defaultMode": "image",
    "memories": [
        "优先保留原始未裁切图片，裁切/放大始终生成衍生文件。",
        "训练前优先启用 0.25 MP 低分辨率先行测试确认。",
    ],
}

# Only workspace-domain nav items are part of the draggable sidebar order;
# 训练队列 and 服务在线 are fixed global entries rendered right above the
# collapse button, so they are excluded from the persisted order.
DEFAULT_SIDEBAR_ORDER: list[str] = ["library", "pairing", "trash", "privacy", "mask"]

DEFAULT_WORKSPACES: list[dict[str, Any]] = [
    {
        "id": "ws-default",
        "name": "Latent Forge 工作区",
        "coverAssetId": None,
        "pinned": True,
    }
]


def _connect() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(db_path()), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


_SERVERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS servers (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'offline',
    active INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER,
    gpu TEXT,
    auto_stop_idle INTEGER NOT NULL DEFAULT 1,
    token_set INTEGER NOT NULL DEFAULT 0,
    auth_token TEXT,
    auth_password TEXT,
    password_set INTEGER NOT NULL DEFAULT 0,
    config_json TEXT NOT NULL DEFAULT '{}',
    model_name TEXT,
    created_at INTEGER NOT NULL
);
"""


def _connect_servers() -> sqlite3.Connection:
    """Open the global (workspace-shared) server registry database."""
    ensure_dirs()
    conn = sqlite3.connect(str(servers_db_path()), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_servers_db(*, force: bool = False) -> None:
    """Create/seed the global servers table and migrate legacy per-workspace rows.

    Servers are machine-level config shared by every workspace, so they live in
    one global SQLite file. On first run the rows from each workspace's old
    ``workspace.sqlite3`` are merged in (first-seen wins on id collision) and
    the per-workspace copies are dropped so they cannot drift again.
    """
    global _SERVERS_INITIALIZED_PATH
    target = str(servers_db_path())
    with _SERVERS_LOCK:
        if (
            not force
            and _SERVERS_INITIALIZED_PATH == target
            and servers_db_path().exists()
        ):
            return
        with _connect_servers() as conn:
            conn.executescript(_SERVERS_SCHEMA)
            _migrate_legacy_server_rows(conn)
            _seed_default_servers(conn)
            _migrate_colab_fizgig_servers(conn)
            _migrate_colab_model_families(conn)
            conn.commit()
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        _SERVERS_INITIALIZED_PATH = target


def _migrate_legacy_server_rows(conn: sqlite3.Connection) -> None:
    """Merge servers from every workspace DB into the global registry (idempotent)."""
    try:
        from . import workspaces as ws_registry

        ws_ids = [entry["id"] for entry in ws_registry.list_workspaces()]
    except Exception:  # noqa: BLE001 - registry unavailable (tests); nothing to merge
        ws_ids = []
    if not ws_ids:
        return
    for ws_id in ws_ids:
        try:
            ws_db = ws_registry.workspace_dir(ws_id) / "workspace.sqlite3"
        except Exception:  # noqa: BLE001
            continue
        if not ws_db.exists():
            continue
        try:
            wconn = sqlite3.connect(f"file:{ws_db}?mode=ro", uri=True)
            wconn.row_factory = sqlite3.Row
        except sqlite3.Error:
            continue
        try:
            has_table = wconn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='servers'"
            ).fetchone()
            if not has_table:
                continue
            rows = wconn.execute("SELECT * FROM servers").fetchall()
        finally:
            wconn.close()
        for row in rows:
            exists = conn.execute(
                "SELECT 1 FROM servers WHERE id = ?", (str(row["id"]),)
            ).fetchone()
            if exists:
                continue
            keys = row.keys()
            conn.execute(
                """
                INSERT INTO servers (
                    id, kind, name, url, status, active, latency_ms, gpu,
                    auto_stop_idle, token_set, auth_token, auth_password,
                    password_set, config_json, model_name, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["id"], row["kind"], row["name"], row["url"],
                    row["status"], row["active"], row["latency_ms"], row["gpu"],
                    row["auto_stop_idle"], row["token_set"], row["auth_token"],
                    row["auth_password"] if "auth_password" in keys else None,
                    row["password_set"] if "password_set" in keys else 0,
                    row["config_json"] or "{}",
                    row["model_name"] if "model_name" in keys else None,
                    row["created_at"],
                ),
            )


def _seed_default_servers(conn: sqlite3.Connection) -> None:
    """Seed the four placeholder nodes when the global registry is empty."""
    count = conn.execute("SELECT COUNT(*) FROM servers").fetchone()[0]
    if count:
        return
    now_ms = int(time.time() * 1000)
    default_servers = [
        (
            "srv-fizgig-local", "fizgig", "Fizgig Local / SSH",
            "http://127.0.0.1:7860", "offline", 1, None, "NVIDIA RTX 4090 (24GB)",
            0, 0, None, now_ms,
        ),
        (
            "srv-modal-l40s", "modal", "Modal · modal-fizgig",
            "https://modal.run/xmsthc/fizgig-l40s", "offline", 1, None, "L40S (48GB)",
            1, 0, None, now_ms,
        ),
        (
            "srv-comfy-seedvr2", "comfyui", "ComfyUI SeedVR2 (T4)",
            "http://127.0.0.1:8188", "offline", 1, None, "T4 (1280px 短边上限)",
            1, 0, None, now_ms,
        ),
        (
            "srv-caption-joy", "caption", "JoyCaption Beta One (Metal)",
            "http://127.0.0.1:8088/v1", "offline", 1, None, None,
            0, 0, "llama-joycaption-beta-one-Q4_K", now_ms,
        ),
    ]
    conn.executemany(
        """
        INSERT INTO servers (
            id, kind, name, url, status, active, latency_ms, gpu,
            auto_stop_idle, token_set, model_name, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        default_servers,
    )


@contextmanager
def get_server_conn() -> Iterator[sqlite3.Connection]:
    """Connection to the global (workspace-shared) servers database."""
    init_servers_db()
    with _SERVERS_LOCK:
        conn = _connect_servers()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def init_db(*, force: bool = False) -> None:
    global _INITIALIZED_PATH
    target = str(db_path())
    with _DB_LOCK:
        if not force and _INITIALIZED_PATH == target and db_path().exists():
            return
        with _connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS collections (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    parent_id TEXT,
                    favorite INTEGER NOT NULL DEFAULT 0,
                    date_group TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER,
                    trashed INTEGER NOT NULL DEFAULT 0,
                    expanded INTEGER NOT NULL DEFAULT 1,
                    dataset_type TEXT NOT NULL DEFAULT 'normal'
                        CHECK (dataset_type IN ('normal', 't2i', 't2i_val', 'i2i', 'i2i_val', 'annotation')),
                    trigger_word TEXT NOT NULL DEFAULT '',
                    scheme TEXT NOT NULL DEFAULT 'style',
                    caption_mode TEXT NOT NULL DEFAULT 'long'
                );

                CREATE TABLE IF NOT EXISTS assets (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    origin TEXT NOT NULL,
                    aspect_ratio TEXT NOT NULL,
                    numeric_ratio REAL NOT NULL,
                    dimensions TEXT,
                    duration_sec INTEGER,
                    resolution TEXT,
                    model TEXT,
                    thinking_level TEXT,
                    prompt TEXT,
                    ingredient_ids_json TEXT,
                    orig_path TEXT NOT NULL,
                    current_path TEXT NOT NULL,
                    hr_path TEXT,
                    thumb_path TEXT,
                    sha256 TEXT,
                    favorite INTEGER NOT NULL DEFAULT 0,
                    collection_id TEXT,
                    date_group TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    trashed INTEGER NOT NULL DEFAULT 0,
                    trashed_at INTEGER,
                    upscaled INTEGER NOT NULL DEFAULT 0,
                    upscale_scale TEXT,
                    crop_box_json TEXT,
                    crop_skipped INTEGER NOT NULL DEFAULT 0,
                    caption TEXT NOT NULL DEFAULT '',
                    caption_status TEXT NOT NULL DEFAULT 'none',
                    caption_model TEXT,
                    description TEXT NOT NULL DEFAULT '',
                    mask_data_json TEXT NOT NULL DEFAULT '[]',
                    mask_base_path TEXT
                );

                CREATE TABLE IF NOT EXISTS servers (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'offline',
                    active INTEGER NOT NULL DEFAULT 0,
                    latency_ms INTEGER,
                    gpu TEXT,
                    auto_stop_idle INTEGER NOT NULL DEFAULT 1,
                    token_set INTEGER NOT NULL DEFAULT 0,
                    auth_token TEXT,
                    auth_password TEXT,
                    password_set INTEGER NOT NULL DEFAULT 0,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    model_name TEXT,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS training_jobs (
                    id TEXT PRIMARY KEY,
                    dataset_id TEXT NOT NULL,
                    dataset_name TEXT NOT NULL,
                    trigger_word TEXT NOT NULL DEFAULT '',
                    train_mode TEXT NOT NULL DEFAULT 't2i',
                    family TEXT NOT NULL DEFAULT '',
                    lora_name TEXT NOT NULL DEFAULT '',
                    target_lora TEXT NOT NULL DEFAULT '',
                    server_id TEXT,
                    server_name TEXT NOT NULL,
                    gpu TEXT NOT NULL,
                    rank INTEGER NOT NULL DEFAULT 16,
                    epochs INTEGER NOT NULL DEFAULT 20,
                    current_epoch INTEGER NOT NULL DEFAULT 0,
                    step INTEGER NOT NULL DEFAULT 0,
                    total_steps INTEGER NOT NULL DEFAULT 480,
                    loss REAL NOT NULL DEFAULT 0.0,
                    lr TEXT NOT NULL DEFAULT '1.0e-4',
                    speed_it_per_sec REAL NOT NULL DEFAULT 0.0,
                    eta_sec INTEGER NOT NULL DEFAULT 0,
                    phase TEXT NOT NULL DEFAULT 'queued',
                    sample_prompts_json TEXT NOT NULL DEFAULT '[]',
                    sample_config_json TEXT NOT NULL DEFAULT '{}',
                    samples_json TEXT NOT NULL DEFAULT '[]',
                    lora_filename TEXT,
                    output_dir TEXT,
                    error TEXT NOT NULL DEFAULT '',
                    fizgig_run_id TEXT NOT NULL DEFAULT '',
                    hf_backup_json TEXT NOT NULL DEFAULT '{}',
                    started_at INTEGER,
                    ended_at INTEGER,
                    created_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS agent_sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    model TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS agent_messages (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    thinking TEXT,
                    tool_calls_json TEXT,
                    created_at INTEGER NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES agent_sessions(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS i2i_pool_items (
                    id TEXT PRIMARY KEY,
                    collection_id TEXT NOT NULL,
                    side TEXT NOT NULL CHECK(side IN ('start', 'end')),
                    asset_id TEXT NOT NULL,
                    added_at INTEGER NOT NULL,
                    UNIQUE(collection_id, side, asset_id),
                    FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE,
                    FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS i2i_pairs (
                    id TEXT PRIMARY KEY,
                    collection_id TEXT NOT NULL,
                    pair_index INTEGER NOT NULL,
                    start_asset_id TEXT NOT NULL,
                    end_asset_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    UNIQUE(collection_id, start_asset_id),
                    FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE,
                    FOREIGN KEY (start_asset_id) REFERENCES assets(id) ON DELETE CASCADE,
                    FOREIGN KEY (end_asset_id) REFERENCES assets(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_i2i_pairs_collection_end
                    ON i2i_pairs(collection_id, end_asset_id);

                CREATE TABLE IF NOT EXISTS i2i_end_instructions (
                    collection_id TEXT NOT NULL,
                    asset_id TEXT NOT NULL,
                    instruction TEXT NOT NULL DEFAULT '',
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (collection_id, asset_id),
                    FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE,
                    FOREIGN KEY (asset_id) REFERENCES assets(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_i2i_end_instructions_asset
                    ON i2i_end_instructions(asset_id);

                CREATE TABLE IF NOT EXISTS kv_store (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS collection_sources (
                    merged_collection_id TEXT NOT NULL,
                    source_collection_id TEXT NOT NULL,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    added_at INTEGER NOT NULL,
                    PRIMARY KEY (merged_collection_id, source_collection_id),
                    FOREIGN KEY (merged_collection_id) REFERENCES collections(id) ON DELETE CASCADE,
                    FOREIGN KEY (source_collection_id) REFERENCES collections(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_collection_sources_source
                    ON collection_sources(source_collection_id);

                CREATE TABLE IF NOT EXISTS annotation_datasets (
                    collection_id TEXT PRIMARY KEY,
                    source_collection_id TEXT,
                    model TEXT NOT NULL DEFAULT '',
                    source_run TEXT NOT NULL DEFAULT '',
                    coordinate_space TEXT NOT NULL DEFAULT 'normalized-v1',
                    storage_mode TEXT NOT NULL DEFAULT 'linked',
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER,
                    FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS annotation_assets (
                    collection_id TEXT NOT NULL,
                    source_asset_id TEXT NOT NULL,
                    source_collection_id TEXT,
                    source_sha256 TEXT NOT NULL DEFAULT '',
                    width INTEGER,
                    height INTEGER,
                    created_at INTEGER NOT NULL,
                    PRIMARY KEY (collection_id, source_asset_id),
                    FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS annotations (
                    id TEXT PRIMARY KEY,
                    collection_id TEXT NOT NULL,
                    asset_id TEXT NOT NULL DEFAULT '',
                    source_asset_id TEXT NOT NULL DEFAULT '',
                    label TEXT NOT NULL,
                    geometry_kind TEXT NOT NULL CHECK (geometry_kind IN ('seg', 'bbox')),
                    geometry_json TEXT NOT NULL,
                    confidence REAL,
                    model TEXT NOT NULL DEFAULT '',
                    source_run TEXT NOT NULL DEFAULT '',
                    reviewed INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE
                );

                CREATE TRIGGER IF NOT EXISTS trg_collections_dataset_type_insert
                BEFORE INSERT ON collections
                WHEN NEW.dataset_type NOT IN ('normal', 't2i', 't2i_val', 'i2i', 'i2i_val', 'annotation')
                BEGIN
                    SELECT RAISE(ABORT, 'invalid dataset_type');
                END;

                CREATE TRIGGER IF NOT EXISTS trg_collections_dataset_type_update
                BEFORE UPDATE OF dataset_type ON collections
                WHEN NEW.dataset_type NOT IN ('normal', 't2i', 't2i_val', 'i2i', 'i2i_val', 'annotation')
                BEGIN
                    SELECT RAISE(ABORT, 'invalid dataset_type');
                END;

                DROP TRIGGER IF EXISTS trg_collections_reject_legacy_t2i_val_insert;
                DROP TRIGGER IF EXISTS trg_collections_reject_legacy_t2i_val_update;

                CREATE TRIGGER trg_collections_reject_legacy_t2i_val_insert
                BEFORE INSERT ON collections
                WHEN NEW.dataset_type = 't2i_val'
                BEGIN
                    SELECT RAISE(ABORT, 'dataset_type t2i_val is read-only legacy');
                END;

                CREATE TRIGGER trg_collections_reject_legacy_t2i_val_update
                BEFORE UPDATE OF dataset_type ON collections
                WHEN NEW.dataset_type = 't2i_val'
                BEGIN
                    SELECT RAISE(ABORT, 'dataset_type t2i_val is read-only legacy');
                END;
                """
            )
            _migrate_i2i_pairs_shared_end(conn)
            _migrate_single_source_i2i_instructions(conn)
            _migrate_annotation_schema(conn)
            asset_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(assets)").fetchall()
            }
            if "mask_data_json" not in asset_cols:
                conn.execute(
                    "ALTER TABLE assets ADD COLUMN mask_data_json TEXT NOT NULL DEFAULT '[]'"
                )
            if "mask_base_path" not in asset_cols:
                conn.execute("ALTER TABLE assets ADD COLUMN mask_base_path TEXT")
            if "description" not in asset_cols:
                conn.execute(
                    "ALTER TABLE assets ADD COLUMN description TEXT NOT NULL DEFAULT ''"
                )
            col_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(collections)").fetchall()
            }
            if "updated_at" not in col_cols:
                conn.execute("ALTER TABLE collections ADD COLUMN updated_at INTEGER")
            conn.execute(
                "UPDATE collections SET updated_at = created_at WHERE updated_at IS NULL"
            )
            job_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(training_jobs)").fetchall()
            }
            for col_name, col_def in (
                ("family", "TEXT NOT NULL DEFAULT ''"),
                ("lora_name", "TEXT NOT NULL DEFAULT ''"),
                ("target_lora", "TEXT NOT NULL DEFAULT ''"),
                ("sample_config_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("error", "TEXT NOT NULL DEFAULT ''"),
                ("fizgig_run_id", "TEXT NOT NULL DEFAULT ''"),
                ("hf_backup_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("started_at", "INTEGER"),
                ("ended_at", "INTEGER"),
            ):
                if col_name not in job_cols:
                    conn.execute(f"ALTER TABLE training_jobs ADD COLUMN {col_name} {col_def}")
            _seed_defaults_if_empty(conn)
            conn.commit()
        _INITIALIZED_PATH = target


def _migrate_colab_fizgig_servers(conn: sqlite3.Connection) -> None:
    """Split legacy Colab servers with fizgig_enabled=true into standalone Fizgig entries."""
    fizgig_rows = conn.execute(
        "SELECT id, config_json FROM servers WHERE kind = 'fizgig'"
    ).fetchall()
    linked_colab_ids: set[str] = set()
    for fr in fizgig_rows:
        try:
            fcfg = json.loads(fr["config_json"] or "{}")
        except (TypeError, ValueError):
            fcfg = {}
        if isinstance(fcfg, dict):
            cf = fcfg.get("colab_fizgig")
            if isinstance(cf, dict) and cf.get("colab_server_id"):
                linked_colab_ids.add(str(cf["colab_server_id"]).strip())

    colab_rows = conn.execute(
        "SELECT * FROM servers WHERE kind = 'colab'"
    ).fetchall()
    now_ms = int(time.time() * 1000)
    for cr in colab_rows:
        colab_id = str(cr["id"])
        try:
            ccfg = json.loads(cr["config_json"] or "{}")
        except (TypeError, ValueError):
            ccfg = {}
        if not isinstance(ccfg, dict) or not ccfg.get("fizgig_enabled"):
            continue
        if colab_id not in linked_colab_ids:
            local_port = int(ccfg.get("local_port") or 18082)
            remote_port = int(ccfg.get("remote_port") or 8081)
            short_id = colab_id.replace("srv-", "")[:10]
            new_fizgig_id = f"srv-fizgig-colab-{short_id}"
            exists = conn.execute(
                "SELECT 1 FROM servers WHERE id = ?", (new_fizgig_id,)
            ).fetchone()
            if not exists:
                fizgig_cfg = {
                    "launcher_mode": "colab",
                    "launcher": {
                        "host": "",
                        "workdir": "",
                        "start_command": "",
                        "stop_command": "",
                        "health_url": "",
                        "startup_timeout_seconds": 600,
                        "stop_timeout_seconds": 60,
                    },
                    "colab_fizgig": {
                        "colab_server_id": colab_id,
                        "local_port": local_port,
                        "remote_port": remote_port,
                        "drive_mount": bool(ccfg.get("drive_mount", False)),
                        "drive_cache_dir": str(
                            ccfg.get("drive_cache_dir") or "/content/drive/MyDrive/fizgig_cache"
                        ),
                        "model_families": str(ccfg.get("model_families") or "moss_image"),
                        "prefetch_models": bool(ccfg.get("prefetch_models", False)),
                        "ssh_identity": str(ccfg.get("ssh_identity") or ""),
                        "auto_stop_after_train": bool(ccfg.get("auto_stop_after_train", True)),
                        "modal_project_dir": str(ccfg.get("modal_project_dir") or ""),
                    },
                }
                conn.execute(
                    """
                    INSERT INTO servers (
                        id, kind, name, url, status, active, latency_ms, gpu,
                        auto_stop_idle, token_set, auth_token, auth_password, password_set,
                        config_json, model_name, created_at
                    ) VALUES (?, 'fizgig', ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                    """,
                    (
                        new_fizgig_id,
                        f"Colab · Fizgig ({cr['name']})",
                        f"http://127.0.0.1:{local_port}",
                        cr["status"] or "offline",
                        cr["latency_ms"],
                        cr["gpu"],
                        int(bool(ccfg.get("auto_stop_after_train", True))),
                        int(bool(cr["token_set"])),
                        cr["auth_token"],
                        cr["auth_password"],
                        int(bool(cr["password_set"])),
                        json.dumps(fizgig_cfg, ensure_ascii=False),
                        now_ms,
                    ),
                )
        # Clear fizgig_enabled on Colab row so Colab settings stay pure compute config
        ccfg["fizgig_enabled"] = False
        conn.execute(
            "UPDATE servers SET config_json = ? WHERE id = ?",
            (json.dumps(ccfg, ensure_ascii=False), colab_id),
        )


def _migrate_colab_model_families(conn: sqlite3.Connection) -> None:
    """One-time cleanup of the legacy default that prefetched Krea 2 for MOSS-Image."""
    version = int((conn.execute("PRAGMA user_version").fetchone() or [0])[0] or 0)
    if version >= 1:
        return
    rows = conn.execute(
        "SELECT id, config_json FROM servers WHERE kind IN ('fizgig', 'colab')"
    ).fetchall()
    for row in rows:
        try:
            cfg = json.loads(row["config_json"] or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(cfg, dict):
            continue
        changed = False
        if str(cfg.get("model_families") or "").strip() == "moss_image,krea2":
            cfg["model_families"] = "moss_image"
            changed = True
        cf = cfg.get("colab_fizgig")
        if isinstance(cf, dict) and str(cf.get("model_families") or "").strip() == "moss_image,krea2":
            cf["model_families"] = "moss_image"
            changed = True
        if changed:
            conn.execute(
                "UPDATE servers SET config_json = ? WHERE id = ?",
                (json.dumps(cfg, ensure_ascii=False), row["id"]),
            )
    conn.execute("PRAGMA user_version = 1")


def _i2i_pairs_has_unique_end(conn: sqlite3.Connection) -> bool:
    """Return True when the legacy UNIQUE(collection_id, end_asset_id) exists."""
    for idx in conn.execute("PRAGMA index_list(i2i_pairs)").fetchall():
        if not int(idx["unique"]):
            continue
        index_name = str(idx["name"]).replace("'", "''")
        cols = [
            row["name"]
            for row in conn.execute(
                f"PRAGMA index_info('{index_name}')"
            ).fetchall()
        ]
        if cols == ["collection_id", "end_asset_id"]:
            return True
    return False


def _migrate_i2i_pairs_shared_end(conn: sqlite3.Connection) -> None:
    """Drop the legacy end uniqueness constraint while preserving all pair data.

    SQLite cannot drop a table-level UNIQUE constraint in place, so rebuild the
    table inside one transaction. Any failure rolls back to the original table
    and rows. For an already-migrated database, restore the pre-migration
    ``sqlite3 .backup`` file if the old constraint is needed again.
    """
    if not _i2i_pairs_has_unique_end(conn):
        return
    conn.commit()
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if "instruction" in {
                row["name"]
                for row in conn.execute("PRAGMA table_info(i2i_pairs)").fetchall()
            }:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO i2i_end_instructions (
                        collection_id, asset_id, instruction, updated_at
                    )
                    SELECT collection_id, end_asset_id, instruction, created_at
                    FROM i2i_pairs
                    WHERE TRIM(COALESCE(instruction, '')) <> ''
                    """
                )
            conn.execute(
                """
                CREATE TABLE i2i_pairs_migrated (
                    id TEXT PRIMARY KEY,
                    collection_id TEXT NOT NULL,
                    pair_index INTEGER NOT NULL,
                    start_asset_id TEXT NOT NULL,
                    end_asset_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    UNIQUE(collection_id, start_asset_id),
                    FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE,
                    FOREIGN KEY (start_asset_id) REFERENCES assets(id) ON DELETE CASCADE,
                    FOREIGN KEY (end_asset_id) REFERENCES assets(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute(
                """
                INSERT INTO i2i_pairs_migrated (
                    id, collection_id, pair_index, start_asset_id, end_asset_id,
                    created_at
                )
                SELECT id, collection_id, pair_index, start_asset_id, end_asset_id,
                       created_at
                FROM i2i_pairs
                """
            )
            before = conn.execute("SELECT COUNT(*) FROM i2i_pairs").fetchone()[0]
            after = conn.execute(
                "SELECT COUNT(*) FROM i2i_pairs_migrated"
            ).fetchone()[0]
            if before != after:
                raise RuntimeError(
                    f"i2i_pairs migration row count mismatch: {before} -> {after}"
                )
            conn.execute("DROP TABLE i2i_pairs")
            conn.execute("ALTER TABLE i2i_pairs_migrated RENAME TO i2i_pairs")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_i2i_pairs_collection_end "
                "ON i2i_pairs(collection_id, end_asset_id)"
            )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")


def _migrate_single_source_i2i_instructions(conn: sqlite3.Connection) -> None:
    """Keep i2i_end_instructions as the single source of truth for I2I instructions.

    Legacy databases stored a redundant copy on i2i_pairs.instruction. Copy any
    non-empty legacy value into i2i_end_instructions (without overwriting newer
    end-level tags), then remove the duplicated column.
    """
    cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(i2i_pairs)").fetchall()
    }
    if "instruction" not in cols:
        return
    conn.execute(
        """
        INSERT OR IGNORE INTO i2i_end_instructions (
            collection_id, asset_id, instruction, updated_at
        )
        SELECT collection_id, end_asset_id, instruction, created_at
        FROM i2i_pairs
        WHERE TRIM(COALESCE(instruction, '')) <> ''
        """
    )
    conn.execute("ALTER TABLE i2i_pairs DROP COLUMN instruction")


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (name,),
    ).fetchone()
    return row is not None


def _table_columns(conn: sqlite3.Connection, name: str) -> list[str]:
    if not _table_exists(conn, name):
        return []
    return [str(row["name"]) for row in conn.execute(f"PRAGMA table_info({name})").fetchall()]


def _migrate_annotation_schema(conn: sqlite3.Connection) -> None:
    """Move annotation links off cloned assets while preserving legacy data.

    Legacy annotation datasets cloned rows into ``assets`` and kept the clone id
    in ``annotation_assets.asset_id``. New datasets only store a link to the
    source asset. Existing rows are copied to the new link table and the old
    table is retained as ``annotation_assets_legacy`` so the old datasets stay
    readable; they are marked ``legacy-cloned`` and remain read-only until the
    explicit dry-run migration is executed.
    """
    ds_cols = _table_columns(conn, "annotation_datasets")
    if ds_cols and "storage_mode" not in ds_cols:
        conn.execute(
            "ALTER TABLE annotation_datasets "
            "ADD COLUMN storage_mode TEXT NOT NULL DEFAULT 'linked'"
        )

    aa_cols = _table_columns(conn, "annotation_assets")
    legacy_assets = bool(aa_cols and "asset_id" in aa_cols)
    an_cols = _table_columns(conn, "annotations")
    annotation_fks = (
        conn.execute("PRAGMA foreign_key_list(annotations)").fetchall()
        if an_cols
        else []
    )
    annotations_need_rebuild = bool(
        an_cols
        and (
            "source_asset_id" not in an_cols
            or any(str(fk["table"]) == "assets" for fk in annotation_fks)
        )
    )

    if not legacy_assets and not annotations_need_rebuild:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_annotations_collection_asset "
            "ON annotations(collection_id, asset_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_annotations_collection_source "
            "ON annotations(collection_id, source_asset_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_annotation_assets_collection "
            "ON annotation_assets(collection_id)"
        )
        return

    conn.commit()
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if legacy_assets:
                had_legacy_table = _table_exists(conn, "annotation_assets_legacy")
                if had_legacy_table:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO annotation_assets_legacy (
                            collection_id, asset_id, source_asset_id,
                            source_collection_id, source_sha256, image_path,
                            width, height, created_at
                        )
                        SELECT collection_id, asset_id, source_asset_id,
                               source_collection_id, source_sha256, image_path,
                               width, height, created_at
                        FROM annotation_assets
                        """
                    )
                    conn.execute("DROP TABLE annotation_assets")
                else:
                    conn.execute(
                        "ALTER TABLE annotation_assets RENAME TO annotation_assets_legacy"
                    )
                conn.execute(
                    """
                    CREATE TABLE annotation_assets (
                        collection_id TEXT NOT NULL,
                        source_asset_id TEXT NOT NULL,
                        source_collection_id TEXT,
                        source_sha256 TEXT NOT NULL DEFAULT '',
                        width INTEGER,
                        height INTEGER,
                        created_at INTEGER NOT NULL,
                        PRIMARY KEY (collection_id, source_asset_id),
                        FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO annotation_assets (
                        collection_id, source_asset_id, source_collection_id,
                        source_sha256, width, height, created_at
                    )
                    SELECT collection_id, source_asset_id, source_collection_id,
                           source_sha256, width, height, created_at
                    FROM annotation_assets_legacy
                    """
                )
                conn.execute(
                    "UPDATE annotation_datasets SET storage_mode = 'legacy-cloned'"
                )

            if annotations_need_rebuild:
                conn.execute(
                    """
                    CREATE TABLE annotations_migrated (
                        id TEXT PRIMARY KEY,
                        collection_id TEXT NOT NULL,
                        asset_id TEXT NOT NULL DEFAULT '',
                        source_asset_id TEXT NOT NULL DEFAULT '',
                        label TEXT NOT NULL,
                        geometry_kind TEXT NOT NULL CHECK (geometry_kind IN ('seg', 'bbox')),
                        geometry_json TEXT NOT NULL,
                        confidence REAL,
                        model TEXT NOT NULL DEFAULT '',
                        source_run TEXT NOT NULL DEFAULT '',
                        reviewed INTEGER NOT NULL DEFAULT 0,
                        created_at INTEGER NOT NULL,
                        updated_at INTEGER NOT NULL,
                        FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE CASCADE
                    )
                    """
                )
                if _table_exists(conn, "annotation_assets_legacy"):
                    conn.execute(
                        """
                        INSERT INTO annotations_migrated (
                            id, collection_id, asset_id, source_asset_id, label,
                            geometry_kind, geometry_json, confidence, model,
                            source_run, reviewed, created_at, updated_at
                        )
                        SELECT n.id, n.collection_id, n.asset_id,
                               COALESCE(
                                   NULLIF(n.source_asset_id, ''),
                                   COALESCE(aa.source_asset_id, '')
                               ),
                               n.label, n.geometry_kind, n.geometry_json,
                               n.confidence, n.model, n.source_run, n.reviewed,
                               n.created_at, n.updated_at
                        FROM annotations n
                        LEFT JOIN annotation_assets_legacy aa
                          ON aa.collection_id = n.collection_id
                         AND aa.asset_id = n.asset_id
                        """
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO annotations_migrated (
                            id, collection_id, asset_id, source_asset_id, label,
                            geometry_kind, geometry_json, confidence, model,
                            source_run, reviewed, created_at, updated_at
                        )
                        SELECT id, collection_id, asset_id,
                               COALESCE(NULLIF(source_asset_id, ''), asset_id),
                               label, geometry_kind, geometry_json, confidence,
                               model, source_run, reviewed, created_at, updated_at
                        FROM annotations
                        """
                    )
                conn.execute("DROP TABLE annotations")
                conn.execute("ALTER TABLE annotations_migrated RENAME TO annotations")

            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_annotations_collection_asset "
                "ON annotations(collection_id, asset_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_annotations_collection_source "
                "ON annotations(collection_id, source_asset_id)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_annotation_assets_collection "
                "ON annotation_assets(collection_id)"
            )
            conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")


def _seed_defaults_if_empty(conn: sqlite3.Connection) -> None:
    now_ms = int(time.time() * 1000)

    ses_count = conn.execute("SELECT COUNT(*) FROM agent_sessions").fetchone()[0]
    if ses_count == 0:
        conn.execute(
            "INSERT INTO agent_sessions (id, title, model, updated_at) VALUES (?, ?, ?, ?)",
            ("ses-default-1", "工作区助手", "Gemini 2.5 Pro", now_ms),
        )
        conn.execute(
            """
            INSERT INTO agent_messages (id, session_id, role, text, thinking, tool_calls_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "msg-welcome-1",
                "ses-default-1",
                "agent",
                "你好！我是全局 Pi Agent，已连接真实后端引擎与工作区数据库。你可以上传图片、框选建立集合、执行裁切/放大/打标，或输入 /? 查看可用 MCP 工具。",
                None,
                None,
                now_ms,
            ),
        )

    defaults_kv = {
        "projectTitle": "Latent Forge 工作区",
        "projectCoverId": None,
        "sidebarOrder": DEFAULT_SIDEBAR_ORDER,
        "appSettings": DEFAULT_APP_SETTINGS,
        "promptSettings": DEFAULT_PROMPT_SETTINGS,
        "agentConfig": DEFAULT_AGENT_CONFIG,
        "workspaces": DEFAULT_WORKSPACES,
    }
    for k, v in defaults_kv.items():
        exists = conn.execute("SELECT 1 FROM kv_store WHERE key = ?", (k,)).fetchone()
        if not exists:
            conn.execute(
                "INSERT INTO kv_store (key, value_json) VALUES (?, ?)",
                (k, json.dumps(v, ensure_ascii=False)),
            )


def reset_db() -> None:
    with _DB_LOCK:
        init_db()
        with _connect() as conn:
            for tbl in (
                "annotations",
                "annotation_assets",
                "annotation_datasets",
                "i2i_pairs",
                "i2i_pool_items",
                "agent_messages",
                "agent_sessions",
                "training_jobs",
                "assets",
                "collections",
                "kv_store",
            ):
                conn.execute(f"DELETE FROM {tbl}")
            _seed_defaults_if_empty(conn)
            conn.commit()


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    init_db()
    with _DB_LOCK:
        conn = _connect()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def _media_scope_query(*, first: bool = False) -> str:
    """Query suffix that scopes ``/media/...`` URLs to the active workspace.

    ``<img src>`` and ``<a href>`` cannot carry the ``X-Workspace-Id`` header, so
    the workspace must travel in the URL. The middleware reads ``workspaceId``
    from the query string for exactly this reason (EventSource, image tags).

    Returns ``?workspaceId=...`` when ``first=True`` (URL has no existing query)
    or ``&workspaceId=...`` otherwise.
    """
    try:
        from . import workspaces as ws_registry

        ws_id = ws_registry.resolve_active_workspace_id()
    except Exception:
        return ""
    if not ws_id:
        return ""
    return f"{'?' if first else '&'}workspaceId={ws_id}"


def serialize_asset(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    r = dict(row)
    crop_box = None
    if r.get("crop_box_json"):
        try:
            crop_box = json.loads(r["crop_box_json"])
        except ValueError:
            crop_box = None
    ingredient_ids = None
    if r.get("ingredient_ids_json"):
        try:
            ingredient_ids = json.loads(r["ingredient_ids_json"])
        except ValueError:
            ingredient_ids = None
    mask_data: list[Any] = []
    if r.get("mask_data_json"):
        try:
            parsed_mask_data = json.loads(r["mask_data_json"])
            if isinstance(parsed_mask_data, list):
                mask_data = parsed_mask_data
        except ValueError:
            mask_data = []
    current_name = str(r.get("current_path") or "").replace("\\", "/").rsplit("/", 1)[-1]
    ver = (
        f"{r.get('created_at', 0)}_{current_name}_"
        f"{1 if crop_box else 0}_{1 if r.get('upscaled') else 0}"
    )
    scope = _media_scope_query()
    first_scope = _media_scope_query(first=True)
    return {
        "id": r["id"],
        "title": r["title"],
        "kind": r["kind"],
        "origin": r["origin"],
        "aspectRatio": r["aspect_ratio"],
        "numericRatio": r["numeric_ratio"],
        "dimensions": r.get("dimensions"),
        "durationSec": r.get("duration_sec"),
        "resolution": r.get("resolution"),
        "model": r.get("model"),
        "thinkingLevel": r.get("thinking_level"),
        "prompt": r.get("prompt"),
        "ingredientIds": ingredient_ids,
        "thumbnailUrl": f"/media/{r['id']}/thumb?v={ver}{scope}",
        "originalThumbnailUrl": (
            f"/media/{r['id']}/orig{first_scope}"
            if r.get("crop_box_json") or r.get("hr_path")
            else None
        ),
        "sha256": r.get("sha256"),
        "favorite": bool(r["favorite"]),
        "collectionId": r.get("collection_id"),
        "dateGroup": r["date_group"],
        "createdAt": r["created_at"],
        "trashed": bool(r["trashed"]),
        "trashedAt": r.get("trashed_at"),
        "upscaled": bool(r["upscaled"]),
        "upscaleScale": r.get("upscale_scale"),
        "cropBox": crop_box,
        "cropSkipped": bool(r["crop_skipped"]),
        "caption": r.get("caption") or "",
        "captionStatus": r.get("caption_status") or "none",
        "captionModel": r.get("caption_model"),
        "description": r.get("description") or "",
        "maskData": mask_data,
        "maskBaseUrl": (
            f"/media/{r['id']}/mask-base?v={ver}{scope}"
            if r.get("mask_base_path")
            else None
        ),
    }


def serialize_collection(
    row: sqlite3.Row | dict[str, Any],
    *,
    source_ids: list[str] | None = None,
) -> dict[str, Any]:
    r = dict(row)
    return {
        "id": r["id"],
        "name": r["name"],
        "parentId": r.get("parent_id"),
        "favorite": bool(r["favorite"]),
        "dateGroup": r["date_group"],
        "createdAt": r["created_at"],
        "updatedAt": int(r.get("updated_at") or r["created_at"]),
        "trashed": bool(r["trashed"]),
        "expanded": bool(r["expanded"]),
        "datasetType": r.get("dataset_type") or "normal",
        "triggerWord": r.get("trigger_word") or "",
        "scheme": r.get("scheme") or "style",
        "captionMode": r.get("caption_mode") or "long",
        "sourceCollectionIds": list(source_ids) if source_ids is not None else [],
    }


def fetch_collection_sources_map(conn: sqlite3.Connection) -> dict[str, list[str]]:
    rows = conn.execute(
        """
        SELECT merged_collection_id, source_collection_id
        FROM collection_sources
        ORDER BY sort_order ASC, added_at ASC
        """
    ).fetchall()
    out: dict[str, list[str]] = {}
    for r in rows:
        out.setdefault(str(r["merged_collection_id"]), []).append(str(r["source_collection_id"]))
    return out


def fetch_collection_source_ids(conn: sqlite3.Connection, collection_id: str) -> list[str]:
    rows = conn.execute(
        """
        SELECT source_collection_id
        FROM collection_sources
        WHERE merged_collection_id = ?
        ORDER BY sort_order ASC, added_at ASC
        """,
        (collection_id,),
    ).fetchall()
    return [str(r["source_collection_id"]) for r in rows]


MERGED_READONLY_ERROR = "合并数据集为只读视图，不允许直接修改内容，请前往对应的源子数据集操作"
I2I_SINGLE_ASSET_ERROR = "I2I 数据集不允许直接放入单张图像，请通过图像配对添加或拆开（删除）Pair"


def is_merged_collection(conn: sqlite3.Connection, collection_id: str | None) -> bool:
    if not collection_id:
        return False
    row = conn.execute(
        "SELECT dataset_type FROM collections WHERE id = ?",
        (collection_id,),
    ).fetchone()
    if not row:
        return False
    src_rows = conn.execute(
        """
        SELECT c.dataset_type
        FROM collection_sources cs
        JOIN collections c ON c.id = cs.source_collection_id
        WHERE cs.merged_collection_id = ?
        """,
        (collection_id,),
    ).fetchall()
    if not src_rows:
        return False
    if (row["dataset_type"] or "normal") == "i2i":
        return any((r["dataset_type"] or "normal") == "i2i" for r in src_rows)
    return True


def assert_not_merged_collection(conn: sqlite3.Connection, collection_id: str | None) -> None:
    if is_merged_collection(conn, collection_id):
        raise ValueError(MERGED_READONLY_ERROR)


def assert_collection_accepts_single_assets(
    conn: sqlite3.Connection, collection_id: str | None
) -> None:
    if not collection_id:
        return
    row = conn.execute(
        "SELECT dataset_type FROM collections WHERE id = ?",
        (collection_id,),
    ).fetchone()
    if row and (row["dataset_type"] or "normal") == "i2i":
        raise ValueError(I2I_SINGLE_ASSET_ERROR)


def touch_collections_updated_at(
    conn: sqlite3.Connection,
    collection_ids: list[str | None],
    *,
    ts_ms: int | None = None,
) -> list[str]:
    """Update updated_at on collections and propagate upward to linked merged datasets."""
    seeds = [str(cid).strip() for cid in collection_ids if cid and str(cid).strip()]
    if not seeds:
        return []
    now_ms = int(ts_ms if ts_ms is not None else time.time() * 1000)
    rev_rows = conn.execute(
        "SELECT merged_collection_id, source_collection_id FROM collection_sources"
    ).fetchall()
    rev_map: dict[str, list[str]] = {}
    for r in rev_rows:
        rev_map.setdefault(str(r["source_collection_id"]), []).append(
            str(r["merged_collection_id"])
        )
    visited: list[str] = []
    seen: set[str] = set()
    stack = list(seeds)
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        visited.append(cur)
        for parent_merged in rev_map.get(cur, []):
            if parent_merged not in seen:
                stack.append(parent_merged)
    if visited:
        ph = ",".join("?" for _ in visited)
        conn.execute(
            f"UPDATE collections SET updated_at = ? WHERE id IN ({ph})",
            [now_ms, *visited],
        )
    return visited


def clear_dangling_collection_parents(
    conn: sqlite3.Connection,
    collection_ids: list[str] | None = None,
) -> list[str]:
    """Detach collections whose parent_id points at a missing collection.

    A dangling parent_id hides a collection from the library tree (which only
    renders root collections and children of existing nodes), so restoring an
    orphan should promote it to a root collection.
    """
    rows = conn.execute("SELECT id, parent_id FROM collections").fetchall()
    existing = {str(r["id"]) for r in rows}
    scope = {str(cid) for cid in collection_ids} if collection_ids is not None else None
    cleared: list[str] = []
    for r in rows:
        cid = str(r["id"])
        pid = r["parent_id"]
        if not pid:
            continue
        if scope is not None and cid not in scope:
            continue
        if str(pid) not in existing:
            conn.execute("UPDATE collections SET parent_id = NULL WHERE id = ?", (cid,))
            cleared.append(cid)
    return cleared


def reparent_children_of_deleted_collections(
    conn: sqlite3.Connection,
    deleted_ids: set[str],
) -> list[str]:
    """Reparent surviving children of collections about to be permanently deleted.

    Each surviving child attaches to its nearest ancestor outside ``deleted_ids``
    (or becomes a root when none exists), preventing dangling parent_id values.
    """
    if not deleted_ids:
        return []
    rows = conn.execute("SELECT id, parent_id FROM collections").fetchall()
    parent_by_id = {str(r["id"]): r["parent_id"] for r in rows}
    reparented: list[str] = []
    for cid_raw, pid_raw in parent_by_id.items():
        if cid_raw in deleted_ids or not pid_raw:
            continue
        cur = str(pid_raw)
        seen: set[str] = set()
        while cur and cur in deleted_ids:
            if cur in seen:
                cur = ""
                break
            seen.add(cur)
            nxt = parent_by_id.get(cur)
            cur = str(nxt) if nxt else ""
        if cur and cur not in parent_by_id:
            cur = ""
        new_pid = cur or None
        if new_pid != pid_raw:
            conn.execute(
                "UPDATE collections SET parent_id = ? WHERE id = ?",
                (new_pid, cid_raw),
            )
            reparented.append(cid_raw)
    return reparented


def deep_merge_dicts(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge dict overrides without wiping sibling nested keys."""
    out: dict[str, Any] = {
        k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v)
        for k, v in base.items()
    }
    for k, v in patch.items():
        if v is None:
            continue
        if isinstance(out.get(k), dict) and isinstance(v, dict):
            out[k] = deep_merge_dicts(out[k], v)
        else:
            out[k] = v
    return out


def _short_gpu_id(gpu_label: str | None) -> str:
    raw = str(gpu_label or "").strip()
    if not raw:
        return "L40S"
    head = raw.split("(")[0].strip()
    return head.split()[0].strip() if head else "L40S"


def default_server_config(kind: str, row: dict[str, Any]) -> dict[str, Any]:
    """Return kind-specific default configuration matching main's multi-instance schema."""
    if kind == "fizgig":
        return {
            "launcher_mode": "ssh",
            "launcher": {
                "host": "",
                "workdir": "",
                "start_command": "",
                "stop_command": "",
                "health_url": "",
                "startup_timeout_seconds": 600,
                "stop_timeout_seconds": 60,
            },
            "colab_fizgig": {
                "colab_server_id": "",
                "local_port": 18082,
                "remote_port": 8081,
                "drive_mount": False,
                "drive_cache_dir": "/content/drive/MyDrive/fizgig_cache",
                "model_families": "moss_image",
                "prefetch_models": False,
                "ssh_identity": "",
                "auto_stop_after_train": True,
                "modal_project_dir": "",
            },
        }
    if kind == "modal":
        return {
            "project_dir": "",
            "app_file": "app.py",
            "cli_path": "",
            "app_name": "modal-fizgig",
            "workspace_volume": "modal-fizgig-workspace",
            "profile": "",
            "environment": "",
            "gpu": _short_gpu_id(row.get("gpu")),
            "auto_gpu": True,
            "allowed_gpus": ["L4", "A10G", "L40S", "A100-40GB"],
            "min_containers": 1,
            "scaledown_seconds": 300,
            "prefetch_models": False,
            "auto_proxy_token": True,
            "auto_stop": bool(row.get("auto_stop_idle", 1)),
            "stop_grace_seconds": 0,
            "startup_timeout_seconds": 1200,
        }
    if kind == "colab":
        from ldp import colab_runtime

        raw_accel = str(row.get("gpu") or colab_runtime.DEFAULT_ACCELERATOR)
        return {
            "cli_path": "",
            "session_name": colab_runtime.DEFAULT_SESSION_NAME,
            "accelerator": colab_runtime.normalize_accelerator_id(raw_accel),
            "high_mem": False,
            "auth_mode": colab_runtime.DEFAULT_AUTH_MODE,
            "auto_stop": bool(row.get("auto_stop_idle", 1)),
            "idle_timeout_minutes": 60,
            "startup_timeout_seconds": 300,
            "fizgig_enabled": False,
            "local_port": colab_runtime.DEFAULT_LOCAL_PORT,
            "remote_port": colab_runtime.DEFAULT_REMOTE_PORT,
            "drive_mount": False,
            "drive_cache_dir": colab_runtime.DEFAULT_DRIVE_CACHE_DIR,
            "model_families": colab_runtime.DEFAULT_MODEL_FAMILIES,
            "prefetch_models": False,
            "ssh_identity": "",
            "auto_stop_after_train": True,
            "modal_project_dir": "",
        }
    if kind == "comfyui":
        return {
            "max_short_edge": 1280,
            "max_resolution": 2048,
            "workflow": "",
            "color_correction": "lab",
            "offload_device": "cuda:0",
            "cache_model": True,
            "encode_tiled": False,
            "decode_tiled": True,
        }
    if kind == "caption":
        return {
            "backend": "local",
            "local": {
                "models_dir": "",
                "model_file": row.get("model_name") or "",
                "mmproj_file": "",
                "port": 8088,
                "llama_server": "",
            },
            "openai": {
                "base_url": "",
                "model": "",
                "max_tokens": 512,
                "timeout": 180,
                "temperature": 0.6,
                "top_p": 0.9,
            },
        }
    return {}


def serialize_server(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    r = dict(row)
    kind = r["kind"]
    try:
        stored_cfg = json.loads(r.get("config_json") or "{}")
    except ValueError:
        stored_cfg = {}
    if not isinstance(stored_cfg, dict):
        stored_cfg = {}
    merged_cfg = deep_merge_dicts(default_server_config(kind, r), stored_cfg)
    return {
        "id": r["id"],
        "kind": kind,
        "name": r["name"],
        "url": r["url"],
        "status": r["status"],
        "active": bool(r["active"]),
        "latencyMs": r.get("latency_ms"),
        "gpu": r.get("gpu"),
        "autoStopIdle": bool(r["auto_stop_idle"]) if kind in ("modal", "colab") else None,
        "tokenSet": bool(r["token_set"]),
        "passwordSet": bool(r.get("password_set")),
        "modelName": r.get("model_name"),
        "config": merged_cfg,
    }


def fetch_collection_names(conn: sqlite3.Connection) -> dict[str, str]:
    """Return {collection_id: current_name} for live ID-based display resolution."""
    rows = conn.execute("SELECT id, name FROM collections").fetchall()
    return {str(r["id"]): str(r["name"]) for r in rows if r["id"] and r["name"]}


def fetch_job_system_stats(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Return {job_id: systemStats} from persisted train_telemetry_v1 kv entries."""
    rows = conn.execute(
        "SELECT key, value_json FROM kv_store WHERE key LIKE 'train_telemetry_v1:%'"
    ).fetchall()
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row["key"] or "")
        job_id = key.split(":", 1)[1] if ":" in key else ""
        if not job_id or not row["value_json"]:
            continue
        try:
            payload = json.loads(row["value_json"])
        except (TypeError, ValueError):
            continue
        stats = payload.get("systemStats") if isinstance(payload, dict) else None
        if isinstance(stats, dict) and stats:
            out[job_id] = stats
    return out


def serialize_training_job(
    row: sqlite3.Row | dict[str, Any],
    *,
    collection_names: dict[str, str] | None = None,
    system_stats_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    r = dict(row)
    try:
        sample_cfg = json.loads(r.get("sample_config_json") or "{}")
    except (TypeError, ValueError):
        sample_cfg = {}
    if not isinstance(sample_cfg, dict):
        sample_cfg = {}
    # Normalize legacy sample-ref thumbnails written before the query prefix fix
    # (`/media/<id>/thumb&workspaceId=...` -> `/media/<id>/thumb?workspaceId=...`).
    raw_refs = sample_cfg.get("refs")
    if isinstance(raw_refs, list):
        fixed_refs = []
        changed = False
        for ref in raw_refs:
            if isinstance(ref, dict):
                url = str(ref.get("thumbnailUrl") or "")
                if url.startswith("/media/") and "?" not in url and "&workspaceId=" in url:
                    ref = {**ref, "thumbnailUrl": url.replace("&workspaceId=", "?workspaceId=", 1)}
                    changed = True
            fixed_refs.append(ref)
        if changed:
            sample_cfg = {**sample_cfg, "refs": fixed_refs}
    try:
        hf_backup = json.loads(r.get("hf_backup_json") or "{}")
    except (TypeError, ValueError):
        hf_backup = {}
    if not isinstance(hf_backup, dict):
        hf_backup = {}
    dataset_id = str(r["dataset_id"] or "")
    snapshot_name = str(r["dataset_name"] or "")
    resolved_name = (
        collection_names.get(dataset_id) if collection_names else None
    ) or snapshot_name
    if collection_names:
        if str(sample_cfg.get("valCollectionType") or "").strip() == "t2i_val":
            sample_cfg = {
                **{
                    key: value
                    for key, value in sample_cfg.items()
                    if key
                    not in {
                        "valCollectionId",
                        "valCollectionName",
                        "valCollectionType",
                        "refCollectionId",
                        "refAssetIds",
                        "refs",
                    }
                },
                "valCollectionId": None,
                "valCollectionName": "",
                "valCollectionType": "",
                "refCollectionId": "",
                "refAssetIds": [],
                "refs": [],
            }
        val_id = str(sample_cfg.get("valCollectionId") or "").strip()
        if val_id and val_id in collection_names:
            sample_cfg = {**sample_cfg, "valCollectionName": collection_names[val_id]}
    system_stats = (
        system_stats_map.get(str(r["id"]))
        if system_stats_map
        else None
    )
    return {
        "id": r["id"],
        "datasetId": dataset_id,
        "datasetName": resolved_name,
        "datasetSnapshotName": snapshot_name,
        "systemStats": system_stats,
        "triggerWord": r["trigger_word"] or "",
        "trainMode": r["train_mode"],
        "family": r.get("family") or "",
        "loraName": r.get("lora_name") or "",
        "targetLora": r.get("target_lora") or "",
        "serverId": r.get("server_id") or "",
        "serverName": r["server_name"],
        "gpu": r["gpu"],
        "rank": r["rank"],
        "epochs": r["epochs"],
        "currentEpoch": r["current_epoch"],
        "step": r["step"],
        "totalSteps": r["total_steps"],
        "loss": r["loss"],
        "lr": r["lr"],
        "speedItPerSec": r["speed_it_per_sec"],
        "etaSec": r["eta_sec"],
        "megapixels": str(sample_cfg.get("megapixels") or "1.0"),
        "sampleAtFirst": bool(sample_cfg.get("sampleAtFirst", False)),
        "phase": r["phase"],
        "samplePrompts": json.loads(r.get("sample_prompts_json") or "[]"),
        "sampleConfig": sample_cfg,
        "samples": json.loads(r.get("samples_json") or "[]"),
        "loraFilename": r.get("lora_filename"),
        "error": r.get("error") or "",
        "fizgigRunId": r.get("fizgig_run_id") or "",
        "hfBackup": hf_backup or None,
        "startedAt": r.get("started_at"),
        "endedAt": r.get("ended_at"),
        "createdAt": r["created_at"],
    }


def serialize_agent_sessions(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    sessions = conn.execute(
        "SELECT * FROM agent_sessions ORDER BY updated_at DESC"
    ).fetchall()
    result: list[dict[str, Any]] = []
    for s in sessions:
        msgs = conn.execute(
            "SELECT * FROM agent_messages WHERE session_id = ? ORDER BY created_at ASC",
            (s["id"],),
        ).fetchall()
        result.append(
            {
                "id": s["id"],
                "title": s["title"],
                "model": s["model"],
                "updatedAt": s["updated_at"],
                "messages": [
                    {
                        "id": m["id"],
                        "role": m["role"],
                        "text": m["text"],
                        "thinking": m["thinking"],
                        "toolCalls": json.loads(m["tool_calls_json"]) if m["tool_calls_json"] else None,
                        "createdAt": m["created_at"],
                    }
                    for m in msgs
                ],
            }
        )
    return result


def get_kv(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value_json FROM kv_store WHERE key = ?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value_json"])
    except ValueError:
        return default


def set_kv(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        """
        INSERT INTO kv_store (key, value_json) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
        """,
        (key, json.dumps(value, ensure_ascii=False)),
    )
