"""Centralized outbound HTTP gate for all Modal endpoints.

Every HTTP request targeting a Modal deployment (``*.modal.run`` or any URL
shared with a ``kind='modal'`` server record) passes through this bridge.
Passive/background callers (polling, schema, logs, thumbnails) are hard-blocked
unless there is an active local training job targeting that server, preventing
unexpected traffic from keeping containers warm or blocking scaledown_window.
"""

from __future__ import annotations

from collections import deque
import logging
import threading
import time
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from ldp.fizgig import FizgigClient, FizgigError

from ..db import get_conn, get_server_conn
from . import modal_manager

logger = logging.getLogger("latent_forge.modal_bridge")

ACTIVE_JOB_PHASES = frozenset({"modal_starting", "uploading", "testing", "training"})

# Caller explicitly initiated by a user click or lifecycle transition.
EXPLICIT_USER_REASONS = frozenset({
    "user_manual",
    "user_probe",
    "dispatch",
    "stop_delete",
    "upload_hf",
    "download",
})

# Passive/background intents: require an active local training job on the server.
# Any unknown reason is also treated as passive (fail-closed).
PASSIVE_REASONS = frozenset({
    "active_job",
    "auto_sync",
    "schema",
    "logs",
    "media",
})

_LOCK = threading.RLock()
_AUDIT_EVENTS: deque[dict[str, Any]] = deque(maxlen=120)
_ALLOWED_COUNT = 0
_BLOCKED_COUNT = 0


class ModalIdleBlockedError(FizgigError):
    """Raised when an unexpected/passive request targets an idle Modal endpoint."""


def norm_url(raw: Any) -> str:
    return str(raw or "").strip().rstrip("/").lower()


def _load_modal_context() -> tuple[set[str], set[str], set[str]]:
    """Return (modal_urls, active_server_ids, active_server_urls)."""
    try:
        with get_server_conn() as conn:
            srv_rows = conn.execute("SELECT id, kind, url FROM servers").fetchall()
        with get_conn() as conn:
            job_rows = conn.execute(
                "SELECT server_id, phase FROM training_jobs"
            ).fetchall()
    except Exception:  # noqa: BLE001 - fail closed if DB cannot be inspected
        return set(), set(), set()

    all_urls = {str(r["id"]): norm_url(r["url"]) for r in srv_rows}
    modal_urls = {
        norm_url(r["url"])
        for r in srv_rows
        if str(r["kind"] or "").lower() == "modal" and norm_url(r["url"])
    }
    active_ids: set[str] = set()
    active_urls: set[str] = set()
    for job in job_rows:
        if str(job["phase"] or "") not in ACTIVE_JOB_PHASES:
            continue
        sid = str(job["server_id"] or "").strip()
        if sid:
            active_ids.add(sid)
            u = all_urls.get(sid, "")
            if u:
                active_urls.add(u)
    return modal_urls, active_ids, active_urls


def _url_matches_any(url: str, bases: set[str]) -> bool:
    if not url or not bases:
        return False
    return any(url == base or url.startswith(base + "/") for base in bases)


def is_modal_url(url: Any, *, modal_urls: set[str] | None = None) -> bool:
    norm = norm_url(url)
    if not norm:
        return False
    if ".modal.run" in norm:
        return True
    known = modal_urls if modal_urls is not None else _load_modal_context()[0]
    return _url_matches_any(norm, known)


def is_modal_like_server(srv: dict[str, Any], modal_urls: set[str] | None = None) -> bool:
    if str(srv.get("kind") or "").lower() == "modal":
        return True
    return is_modal_url(srv.get("url"), modal_urls=modal_urls)


def has_active_job(server_id: str, url: str = "") -> bool:
    """Return True if a local active training job currently targets this server/URL."""
    _, active_ids, active_urls = _load_modal_context()
    if server_id and server_id in active_ids:
        return True
    return _url_matches_any(norm_url(url), active_urls)


def _record_audit(
    *,
    url: str,
    server_id: str,
    method: str,
    path: str,
    reason: str,
    allowed: bool,
    detail: str = "",
) -> None:
    global _ALLOWED_COUNT, _BLOCKED_COUNT
    host = urlparse(url).netloc or url
    event = {
        "ts": int(time.time() * 1000),
        "serverId": server_id,
        "host": host,
        "method": method.upper(),
        "path": path,
        "reason": reason,
        "allowed": allowed,
        "detail": detail,
    }
    with _LOCK:
        if allowed:
            _ALLOWED_COUNT += 1
        else:
            _BLOCKED_COUNT += 1
        _AUDIT_EVENTS.append(event)


def guard_request(
    url: str,
    *,
    reason: str,
    server_id: str = "",
    method: str = "GET",
    path: str = "",
) -> None:
    """Enforce Modal egress policy; raises ModalIdleBlockedError on unexpected traffic."""
    norm = norm_url(url)
    modal_urls, active_ids, active_urls = _load_modal_context()
    if not is_modal_url(norm, modal_urls=modal_urls):
        return

    clean_reason = (reason or "").strip() or "unknown"
    if clean_reason in EXPLICIT_USER_REASONS:
        _record_audit(
            url=url,
            server_id=server_id,
            method=method,
            path=path,
            reason=clean_reason,
            allowed=True,
        )
        return

    if (server_id and server_id in active_ids) or _url_matches_any(norm, active_urls):
        _record_audit(
            url=url,
            server_id=server_id,
            method=method,
            path=path,
            reason=clean_reason,
            allowed=True,
        )
        return

    detail = f"拦截空闲 Modal 请求 ({clean_reason}): {method.upper()} {path or '/'}"
    _record_audit(
        url=url,
        server_id=server_id,
        method=method,
        path=path,
        reason=clean_reason,
        allowed=False,
        detail=detail,
    )
    logger.warning("%s [server=%s host=%s]", detail, server_id, urlparse(url).netloc)
    raise ModalIdleBlockedError(detail)


def _attach_session_guard(client: Any, *, url: str, server_id: str, reason: str) -> Any:
    """Wrap client.session.request so _bootstrap, _request, and upload_dataset are all guarded."""
    sess = getattr(client, "session", None)
    orig_request = getattr(sess, "request", None) if sess is not None else None
    if not callable(orig_request):
        return client
    if getattr(orig_request, "_lf_modal_guarded", False):
        return client

    def _guarded_request(method: str, req_url: str, *args: Any, **kwargs: Any) -> Any:
        parsed = urlparse(str(req_url or url))
        guard_request(
            str(req_url or url),
            reason=reason,
            server_id=server_id,
            method=str(method or "GET"),
            path=parsed.path or "/",
        )
        return orig_request(method, req_url, *args, **kwargs)

    setattr(_guarded_request, "_lf_modal_guarded", True)
    sess.request = _guarded_request
    return client


def build_fizgig_client(
    srv: Any,
    *,
    reason: str,
    timeout: float = 15.0,
    client_cls: Callable[..., Any] = FizgigClient,
) -> Any:
    """Single factory for creating Fizgig/Modal HTTP clients through the bridge."""
    keys = srv.keys() if hasattr(srv, "keys") else list(srv.keys())
    server_id = str(srv["id"] if "id" in keys else "")
    kind = str(srv["kind"] if "kind" in keys else "")
    if kind == "modal":
        url, token = modal_manager.resolve_modal_auth(server_id)
        guard_request(url, reason=reason, server_id=server_id, method="CONNECT", path="/")
        client = client_cls(url, proxy_token=token, timeout=timeout)
        return _attach_session_guard(client, url=url, server_id=server_id, reason=reason)

    url = str(srv["url"] or "").strip()
    token = str(srv["auth_token"] or "") if "auth_token" in keys else ""
    pw = str(srv["auth_password"] or "") if "auth_password" in keys else ""
    guard_request(url, reason=reason, server_id=server_id, method="CONNECT", path="/")
    client = client_cls(url, proxy_token=token, password=pw, timeout=timeout)
    return _attach_session_guard(client, url=url, server_id=server_id, reason=reason)


def build_modal_probe_client(
    url: str,
    token: str,
    *,
    server_id: str = "",
    reason: str = "user_probe",
    timeout: float = 8.0,
    client_cls: Callable[..., Any] = FizgigClient,
) -> Any:
    """Single factory for probing a Modal endpoint explicitly."""
    clean = (url or "").strip().rstrip("/")
    guard_request(clean, reason=reason, server_id=server_id, method="CONNECT", path="/")
    client = client_cls(clean, token, timeout=timeout)
    return _attach_session_guard(client, url=clean, server_id=server_id, reason=reason)


def http_get(
    url: str,
    *,
    reason: str,
    server_id: str = "",
    timeout: float = 2.5,
    headers: dict[str, str] | None = None,
) -> requests.Response:
    """Guarded HTTP GET helper for health checks."""
    parsed = urlparse(url)
    guard_request(url, reason=reason, server_id=server_id, method="GET", path=parsed.path or "/")
    return requests.get(url, timeout=timeout, headers=headers)


def get_audit_snapshot() -> dict[str, Any]:
    with _LOCK:
        return {
            "allowedCount": _ALLOWED_COUNT,
            "blockedCount": _BLOCKED_COUNT,
            "events": list(reversed(_AUDIT_EVENTS)),
        }


def reset_audit() -> None:
    global _ALLOWED_COUNT, _BLOCKED_COUNT
    with _LOCK:
        _ALLOWED_COUNT = 0
        _BLOCKED_COUNT = 0
        _AUDIT_EVENTS.clear()
