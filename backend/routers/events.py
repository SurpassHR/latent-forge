"""SSE events stream endpoint."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from ..events import event_bus

router = APIRouter(prefix="/api", tags=["events"])


@router.get("/events")
async def stream_events(request: Request):
    queue = event_bus.subscribe()

    async def gen():
        try:
            yield event_bus.format_sse({"type": "connected", "payload": {"ok": True}})
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield event_bus.format_sse(msg)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            event_bus.unsubscribe(queue)

    return StreamingResponse(gen(), media_type="text/event-stream")
