import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.db import engine
from app.routers import admin, hazards, health, reports, segments, telemetry
from services.ml_predictor import get_predictor
from services.scheduler import build_scheduler

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(_: FastAPI):
    get_predictor()  # load the flood model at startup (logs a warning if none exists yet)
    scheduler = build_scheduler() if get_settings().scheduler_enabled else None
    if scheduler:
        scheduler.start()
    yield
    if scheduler:
        scheduler.shutdown(wait=False)
    await engine.dispose()


app = FastAPI(title="FloodGuard API", version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Admin-Key"],
)

for r in (
    health.router,
    hazards.router,
    reports.router,
    telemetry.router,
    segments.router,
    admin.router,
):
    app.include_router(r, prefix="/api")
