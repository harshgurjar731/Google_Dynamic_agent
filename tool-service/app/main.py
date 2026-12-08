"""Dynamic Agent — Tool Service.

Lifecycle (database, native tool seeding, cache warm-up, job recovery),
routers, static document downloads, and health / metrics / model-route
endpoints. There is no authentication: the service relies on network
isolation (only the backend reaches port 9000).
"""
import logging
import os
from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app import metrics
from app.config import settings
from app.database import SessionLocal, init_db
from app.routes import execution, management, synthesis
from app.routes import settings as settings_routes
from app.seed_native_tools import seed_native_tools
from app.services.execution_service import DOCUMENTS_DIR, warm_cache

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s")
logger = logging.getLogger("tool-service")


def _log_credentials() -> None:
    from app.llm.google_genai import credentials_status

    found, detail = credentials_status()
    if found:
        logger.info("Google credentials found: %s; project %s", detail, settings.GOOGLE_CLOUD_PROJECT or "(unset)")
    else:
        logger.warning("Google credentials not found (%s); model calls will fail until they are configured", detail)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    os.makedirs(DOCUMENTS_DIR, exist_ok=True)
    _log_credentials()
    db = SessionLocal()
    try:
        seed_native_tools(db)
        loaded = warm_cache(db)
        logger.info("warmed %d active tool version(s)", loaded)
    finally:
        db.close()
    from app.synthesis.jobs import get_manager

    interrupted = get_manager().recover()
    if interrupted:
        logger.warning("marked %d synthesis job(s) interrupted by the restart", interrupted)
    yield
    get_manager().shutdown()


app = FastAPI(title="Dynamic Agent — Tool Service", version="1.0.0", lifespan=lifespan)

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"],
                   allow_headers=["*"])

app.include_router(synthesis.router)
app.include_router(execution.router)
app.include_router(management.router)
app.include_router(settings_routes.router)
try:
    from app.routes import mcp

    app.include_router(mcp.router)
except ImportError as e:  # pragma: no cover
    logger.warning("MCP routes unavailable: %s", e)

# The directory is created in `lifespan`; check_dir=False lets the app be imported first.
app.mount("/documents", StaticFiles(directory=DOCUMENTS_DIR, check_dir=False), name="documents")


@app.get("/health")
def health_check() -> dict:
    return {"status": "healthy", "service": "tool-service"}


@app.get("/metrics")
def metrics_endpoint() -> dict:
    return metrics.snapshot()


@app.get("/models")
def model_routes() -> dict:
    from app.llm.routes import all_routes

    return {role: asdict(route) for role, route in all_routes().items()}
