"""Thread-safe SSE event bus for real-time workspace updates."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any


class EventBus:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[tuple[asyncio.AbstractEventLoop | None, asyncio.Queue[dict[str, Any]]]] = []

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        with self._lock:
            self._subscribers.append((loop, q))
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subscribers = [(lp, sub) for lp, sub in self._subscribers if sub is not q]

    def publish(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        msg = {
            "type": event_type,
            "payload": payload or {},
            "ts": int(time.time() * 1000),
        }
        with self._lock:
            subs = list(self._subscribers)
        for loop, q in subs:
            if loop is not None and not loop.is_closed():
                loop.call_soon_threadsafe(self._put_nonblocking, q, msg)
            else:
                self._put_nonblocking(q, msg)

    @staticmethod
    def _put_nonblocking(q: asyncio.Queue[dict[str, Any]], msg: dict[str, Any]) -> None:
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(msg)
        except asyncio.QueueFull:
            pass

    @staticmethod
    def format_sse(msg: dict[str, Any]) -> str:
        return f"event: {msg['type']}\ndata: {json.dumps(msg, ensure_ascii=False)}\n\n"


event_bus = EventBus()
