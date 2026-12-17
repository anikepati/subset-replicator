import logging
import os
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import text

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import api.models  # noqa: F401  (registers SubsetJob before create_all)
from api.db import Base, engine
from api.routes.health import router as health_router
from api.routes.jobs import router as jobs_router
from api.storage import ensure_artifact_store

logger = logging.getLogger("subset_replicator")


def configure_logging() -> None:
    level = os.environ.get("LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


configure_logging()


def _public_error_value(value: Any) -> Any:
    """JSON-safe error payload that never echoes a DSN or password."""
    if isinstance(value, str):
        if "://" in value or "password" in value.lower():
            return "[redacted]"
        return value
    if isinstance(value, bool) or value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, dict):
        return {
            str(key): _public_error_value(item)
            for key, item in value.items()
            if key != "input"
        }
    if isinstance(value, (list, tuple)):
        return [_public_error_value(item) for item in value]
    text = str(value)
    if "://" in text or "password" in text.lower():
        return "[redacted]"
    return text


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE subset_jobs ADD COLUMN IF NOT EXISTS row_limit INTEGER")
        )
    try:
        ensure_artifact_store()
    except Exception:
        logger.error("artifact store is not ready")
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="Subset Replicator", version="0.1.0", lifespan=lifespan)

    origins = [
        origin.strip()
        for origin in os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(",")
        if origin.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, exc: RequestValidationError):
        # Drop `input` so a rejected body cannot echo a DSN password.
        detail = [
            _public_error_value({key: value for key, value in error.items() if key != "input"})
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": detail})

    @app.exception_handler(Exception)
    async def unhandled(_request, exc: Exception):
        if isinstance(exc, HTTPException):
            raise exc
        logger.error("unhandled %s", type(exc).__name__)
        return JSONResponse(status_code=500, content={"detail": "internal error"})

    app.include_router(health_router)
    app.include_router(jobs_router)
    return app


app = create_app()
