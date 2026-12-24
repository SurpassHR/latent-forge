"""FastAPI main application for Latent Forge."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import REPO_ROOT, ensure_dirs
from .db import init_db
from . import workspaces as ws_registry
from .routers import (
    agent,
    assets,
    collections,
    events,
    imports,
    mask_desk,
    ops,
    pairing,
    privacy_detection,
    prompt_templates,
    servers,
    training,
    workspace,
)
from .services import privacy_detection_service, training_service


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_dirs()
    # Register/migrate workspaces before any DB access so the registry exists
    # and a legacy flat layout is moved into the primary workspace folder.
    ws_registry.ensure_registry_and_migration()
    init_db()
    training_service.sync_active_runs_on_startup()
    privacy_detection_service.sync_jobs_on_startup()
    yield


app = FastAPI(title="Latent Forge", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5173",
        "http://localhost:5173",
        "http://127.0.0.1:4173",
        "http://localhost:4173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def resolve_active_workspace(request, call_next):
    """Bind every request to a workspace via the X-Workspace-Id header.

    The active workspace id is stored in a context variable that all path
    helpers (db_path, blobs_dir, ...) read, so routers and services become
    workspace-scoped without per-endpoint changes. Requests without the header
    fall back to the primary workspace.
    """
    ws_id = request.headers.get("x-workspace-id") or request.query_params.get("workspaceId")
    token = ws_registry.set_active_workspace(ws_id.strip() if ws_id else None)
    try:
        response = await call_next(request)
    finally:
        ws_registry._active_workspace_id.reset(token)
    return response


app.include_router(workspace.router)
app.include_router(assets.router)
app.include_router(collections.router)
app.include_router(ops.router)
app.include_router(servers.router)
app.include_router(training.router)
app.include_router(prompt_templates.router)
app.include_router(agent.router)
app.include_router(imports.router)
app.include_router(pairing.router)
app.include_router(events.router)
app.include_router(privacy_detection.router)
app.include_router(mask_desk.router)

frontend_dist = REPO_ROOT / "frontend" / "dist"
if frontend_dist.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")
