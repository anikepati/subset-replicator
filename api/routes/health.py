import logging

from fastapi import APIRouter, HTTPException
from sqlalchemy import text

from api.db import engine, get_pod_id

logger = logging.getLogger("subset_replicator.health")

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        logger.error("database health check failed")
        raise HTTPException(status_code=503, detail="database unavailable") from None
    return {"status": "ok", "pod_id": get_pod_id()}
