"""Global Pi Agent sessions and real MCP tool dispatch endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..schemas import (
    AgentMessageCreateIn,
    AgentSessionCreateIn,
    AgentSessionPatchIn,
)
from ..services import agent_service

router = APIRouter(prefix="/api/agent", tags=["agent"])


@router.get("/sessions")
def get_sessions() -> list[dict]:
    return agent_service.list_sessions()


@router.post("/sessions")
def create_session(body: AgentSessionCreateIn) -> dict:
    return agent_service.create_session(model=body.model, title=body.title)


@router.patch("/sessions/{session_id}")
def patch_session(session_id: str, body: AgentSessionPatchIn) -> dict:
    try:
        return agent_service.update_session(
            session_id, model=body.model, title=body.title
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/sessions/{session_id}/messages")
def post_message(session_id: str, body: AgentMessageCreateIn) -> dict:
    try:
        return agent_service.send_message(
            session_id,
            text=body.text,
            selected_ids=body.selectedIds,
            active_collection_id=body.activeCollectionId,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/mcp")
def get_mcp_tools() -> dict:
    from ldp.mcp_server import list_tool_specs

    tools = list_tool_specs(studio_up=True)
    return {
        "ok": True,
        "studioUp": True,
        "count": len(tools),
        "tools": tools,
    }
