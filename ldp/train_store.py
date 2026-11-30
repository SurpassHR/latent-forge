"""SQLite storage for the training queue.

Every write touches a single row: a new job is an ``INSERT``, a changed job is
an ``UPDATE … WHERE id = ?`` and a removed job is a ``DELETE``.  Nothing ever
rewrites the rest of the queue, which is what used to turn one bad read of
``data/train_queue.json`` into an empty queue.

The database lives at ``data/train_queue.sqlite3``.  A queue left behind by the
old JSON store is imported once and then renamed to
``train_queue.json.imported-<ts>`` so the old file is still there to inspect.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
import time

from pathlib import Path
from typing import Any, Callable, Iterable


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    created REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL,
    updated REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS jobs_created ON jobs(created);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status);
"""


class TrainStoreError(RuntimeError):
    """The queue database could not be opened or written."""


class TrainingStore:
    """One row per job; writes are per row and never replace the queue."""

    def __init__(
        self,
        path: Callable[[], Path],
        *,
        connect: Callable[[Path], sqlite3.Connection] | None = None,
    ):
        self._path_provider = path
        self._connect_fn = connect or self._connect
        self._conn: sqlite3.Connection | None = None
        self._opened_path = ""
        self._snapshot: dict[str, str] = {}
        self._lock = threading.RLock()

    # -- connection ------------------------------------------------------
    def path(self) -> Path:
        return Path(self._path_provider())

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=10.0, isolation_level=None,
                               check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def _connection(self) -> sqlite3.Connection:
        path = self.path()
        if self._conn is not None and str(path) == self._opened_path:
            return self._conn
        self.close()
        try:
            conn = self._connect_fn(path)
            conn.executescript(SCHEMA)
        except sqlite3.Error as exc:
            raise TrainStoreError(f"训练队列数据库打不开（{path}）：{exc}") from exc
        self._conn = conn
        self._opened_path = str(path)
        self._snapshot = {}
        self._import_legacy(conn, path)
        return conn

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
        self._conn = None
        self._opened_path = ""

    # -- legacy JSON import ---------------------------------------------
    def _import_legacy(self, conn: sqlite3.Connection, path: Path) -> None:
        """Bring an old ``train_queue.json`` over once, then park the file."""
        try:
            existing = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        except sqlite3.Error as exc:
            raise TrainStoreError(f"训练队列数据库读不出来：{exc}") from exc
        if existing:
            return
        legacy = path.with_suffix(".json")
        if legacy == path:
            return  # a queue that already lives in a *.json path has nothing to import
        data, source = self._read_legacy(legacy)
        if data is None:
            return
        jobs = data.get("jobs") if isinstance(data, dict) else None
        if not isinstance(jobs, list):
            return
        try:
            conn.execute("BEGIN IMMEDIATE")
            for job in jobs:
                if not isinstance(job, dict) or not job.get("id"):
                    continue
                self._insert(conn, job)
            conn.execute("COMMIT")
        except sqlite3.Error as exc:
            conn.execute("ROLLBACK")
            raise TrainStoreError(f"导入旧训练队列失败：{exc}") from exc
        self._snapshot = {}
        parked = legacy.with_suffix(legacy.suffix + f".imported-{int(time.time())}")
        try:
            source.rename(parked)
        except OSError:
            pass

    def _read_legacy(self, legacy: Path) -> tuple[dict[str, Any] | None, Path]:
        for candidate in (legacy, legacy.with_suffix(legacy.suffix + ".bak")):
            try:
                raw = candidate.read_text()
            except FileNotFoundError:
                continue
            except OSError:
                continue
            try:
                data = json.loads(raw)
            except ValueError:
                # Keep the unreadable file instead of letting anyone overwrite it.
                corrupt = legacy.with_suffix(legacy.suffix + f".corrupt-{int(time.time())}")
                try:
                    shutil.copy2(candidate, corrupt)
                except OSError:
                    pass
                continue
            return (data if isinstance(data, dict) else {}), candidate
        return None, legacy

    # -- row writes ------------------------------------------------------
    @staticmethod
    def _insert(conn: sqlite3.Connection, job: dict[str, Any]) -> None:
        conn.execute(
            "INSERT INTO jobs (id, created, status, payload, updated) VALUES (?, ?, ?, ?, ?)",
            (str(job["id"]), float(job.get("created") or 0),
             str(job.get("status") or ""), json.dumps(job, ensure_ascii=False), time.time()),
        )

    @staticmethod
    def _update(conn: sqlite3.Connection, job: dict[str, Any]) -> None:
        conn.execute(
            "UPDATE jobs SET created = ?, status = ?, payload = ?, updated = ? WHERE id = ?",
            (float(job.get("created") or 0), str(job.get("status") or ""),
             json.dumps(job, ensure_ascii=False), time.time(), str(job["id"])),
        )

    def record(self, job: dict[str, Any]) -> None:
        """Write exactly one job: INSERT when new, UPDATE that row otherwise."""
        if not job.get("id"):
            raise TrainStoreError("训练队列项缺少 id")
        with self._lock:
            conn = self._connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                exists = conn.execute("SELECT 1 FROM jobs WHERE id = ?",
                                      (str(job["id"]),)).fetchone()
                if exists:
                    self._update(conn, job)
                else:
                    self._insert(conn, job)
                conn.execute("COMMIT")
            except sqlite3.Error as exc:
                conn.execute("ROLLBACK")
                raise TrainStoreError(f"训练队列写入失败：{exc}") from exc
            self._snapshot[str(job["id"])] = json.dumps(job, ensure_ascii=False)

    def forget(self, job_id: str) -> None:
        """Delete exactly one job."""
        with self._lock:
            conn = self._connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM jobs WHERE id = ?", (str(job_id),))
                conn.execute("COMMIT")
            except sqlite3.Error as exc:
                conn.execute("ROLLBACK")
                raise TrainStoreError(f"训练队列删除失败：{exc}") from exc
            self._snapshot.pop(str(job_id), None)

    # -- reading ---------------------------------------------------------
    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connection()
            try:
                rows = conn.execute("SELECT payload FROM jobs ORDER BY created, id").fetchall()
            except sqlite3.Error as exc:
                raise TrainStoreError(f"训练队列读取失败：{exc}") from exc
            jobs: list[dict[str, Any]] = []
            self._snapshot = {}
            for row in rows:
                try:
                    job = json.loads(row["payload"])
                except ValueError:
                    continue
                if not isinstance(job, dict) or not job.get("id"):
                    continue
                jobs.append(job)
                self._snapshot[str(job["id"])] = row["payload"]
            return jobs

    # -- legacy list-in/list-out callers ---------------------------------
    def flush(self, jobs: Iterable[dict[str, Any]]) -> None:
        """Persist only what changed: per-row INSERT/UPDATE/DELETE, never a rewrite."""
        current = {str(job["id"]): job for job in jobs if isinstance(job, dict) and job.get("id")}
        payloads = {job_id: json.dumps(job, ensure_ascii=False)
                    for job_id, job in current.items()}
        with self._lock:
            conn = self._connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                for job_id, payload in payloads.items():
                    if self._snapshot.get(job_id) == payload:
                        continue
                    if job_id in self._snapshot:
                        self._update(conn, current[job_id])
                    else:
                        self._insert(conn, current[job_id])
                for job_id in set(self._snapshot) - set(payloads):
                    conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
                conn.execute("COMMIT")
            except sqlite3.Error as exc:
                conn.execute("ROLLBACK")
                raise TrainStoreError(f"训练队列写入失败：{exc}") from exc
            self._snapshot = payloads
