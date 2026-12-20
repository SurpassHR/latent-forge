"""FastAPI main application for Latent Forge."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import REPO_ROOT, ensure_dirs
from .db import init_db
from .routers import (
    agent,
    assets,
    collections,
    events,
    imports,
    ops,
    pairing,
    privacy_detection,
    servers,
    training,
    workspace,
)
from .services import privacy_detection_service, training_service


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_dirs()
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

app.include_router(workspace.router)
app.include_router(assets.router)
app.include_router(collections.router)
app.include_router(ops.router)
app.include_router(servers.router)
app.include_router(training.router)
app.include_router(agent.router)
app.include_router(imports.router)
app.include_router(pairing.router)
app.include_router(events.router)
app.include_router(privacy_detection.router)

frontend_dist = REPO_ROOT / "frontend" / "dist"
if frontend_dist.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")
