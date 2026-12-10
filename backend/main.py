"""Standalone FastAPI entry point for LivePulse backend (runnable independently of dashboard)."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator, Optional

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.api.routes import router as api_router
from backend.config_manager import ConfigManager
from backend.logging_setup import setup_logging
from backend.pipeline.coordinator import PipelineCoordinator
from backend.storage.repository import SQLiteRepository
from backend.transports.base import DeviceTransport

load_dotenv()


def create_app(
    *,
    config_path: Optional[str | Path] = None,
    db_path: Optional[str | Path] = None,
    log_dir: Optional[str | Path] = None,
    transport: Optional[DeviceTransport] = None,
    tiktok_client_factory: Any = None,
    serve_frontend: bool = True,
) -> FastAPI:
    """Create a configured LivePulse FastAPI application with dependency injection hooks."""
    resolved_log_dir = Path(log_dir or os.getenv("LIVEPULSE_LOG_DIR", "logs"))
    resolved_data_dir = Path(os.getenv("LIVEPULSE_DATA_DIR", "data"))
    resolved_db = Path(db_path) if db_path else resolved_data_dir / "livepulse.db"
    resolved_cfg = Path(config_path or os.getenv("LIVEPULSE_CONFIG_PATH", "configs/example_config.json"))
    log_level = os.getenv("LIVEPULSE_LOG_LEVEL", "INFO")

    setup_logging(log_dir=resolved_log_dir, level=log_level)
    logger = logging.getLogger("livepulse.main")

    repository = SQLiteRepository(db_path=resolved_db)
    config_manager = ConfigManager(config_path=resolved_cfg, repository=repository)
    coordinator = PipelineCoordinator(
        config_manager=config_manager,
        repository=repository,
        transport=transport,
        tiktok_client_factory=tiktok_client_factory,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        logger.info("Starting LivePulse backend...")
        await coordinator.start()
        yield
        logger.info("Stopping LivePulse backend...")
        await coordinator.stop()

    app = FastAPI(
        title="LivePulse Automation Engine",
        description="Real-time TikTok LIVE to 8-servo local microcontroller automation server.",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.coordinator = coordinator

    # Localhost-only CORS defaults so the control interface is never exposed publicly by default
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:8000",
            "http://localhost:8000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router)

    # Optionally serve built frontend static bundle if present (backend stays runnable without it)
    frontend_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if serve_frontend and frontend_dist.exists():
        app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")

    return app


app = create_app()


def main() -> None:
    import uvicorn

    host = os.getenv("LIVEPULSE_HOST", "127.0.0.1")
    port = int(os.getenv("LIVEPULSE_PORT", "8000"))
    uvicorn.run(
        "backend.main:app",
        host=host,
        port=port,
        reload=False,
        log_level=os.getenv("LIVEPULSE_LOG_LEVEL", "info").lower(),
    )


if __name__ == "__main__":
    main()
