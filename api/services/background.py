import logging
from datetime import timedelta

from engine import apply_to_target, create_subset
from engine.exporter import build_restore_sql

from api.db import SessionLocal, get_pod_id, get_settings
from api.services.job_service import (
    claim_pending_job,
    mark_completed,
    mark_failed,
    release_stuck_jobs,
)
from api.storage import store_artifact

logger = logging.getLogger("subset_replicator.jobs")


def _safe_error(exc: Exception) -> str:
    """Exception text safe to store and return. DSNs stay out of job.error."""
    message = f"{type(exc).__name__}: {exc}"
    if "://" in message or "password" in message.lower():
        return f"{type(exc).__name__}: failed (details redacted)"
    return message[:2000]


def process_one_job() -> bool:
    """Claim one pending job, subset the source, and apply or store the result.

    Returns True when a job was claimed (it then completed or failed).
    Returns False when the queue is empty.
    """
    session = SessionLocal()
    try:
        job = claim_pending_job(session, get_pod_id())
        if job is None:
            logger.debug("no pending jobs for %s", get_pod_id())
            return False
        job_id = job.id
        source_dsn = job.source_dsn
        target_dsn = job.target_dsn
        seed_table = job.seed_table
        seed_ids = list(job.seed_ids or [])
        row_limit = job.row_limit
    finally:
        session.close()

    logger.info(
        "job %s claimed by %s seed_table=%s seed_count=%d has_target=%s limit=%s",
        job_id,
        get_pod_id(),
        seed_table,
        len(seed_ids),
        target_dsn is not None,
        row_limit,
    )

    result_url = None
    try:
        result = create_subset(source_dsn, seed_table, seed_ids, row_limit)
        result_url = store_artifact(job_id, build_restore_sql(result))
        if target_dsn:
            apply_to_target(result, target_dsn)
    except Exception as exc:
        safe = _safe_error(exc)
        logger.error("job %s failed: %s", job_id, safe)
        _finish(job_id, error=safe, result_url=result_url)
        return True

    logger.info(
        "job %s finished tables=%d rows=%d",
        job_id,
        len(result.tables_in_order),
        sum(result.row_counts.values()),
    )
    _finish(job_id, error=None, result_url=result_url)
    return True


def _finish(job_id, error: str | None, result_url: str | None) -> None:
    session = SessionLocal()
    try:
        if error is None:
            mark_completed(session, job_id, result_url=result_url)
        else:
            mark_failed(session, job_id, error, result_url=result_url)
    finally:
        session.close()


def run_pending_jobs() -> None:
    """Release stale locks, then drain pending jobs on this pod."""
    _release_stuck()
    while True:
        try:
            claimed = process_one_job()
        except Exception as exc:
            logger.error("background claim stopped: %s", _safe_error(exc))
            return
        if not claimed:
            return


def _release_stuck() -> None:
    session = SessionLocal()
    try:
        released = release_stuck_jobs(
            session,
            timedelta(minutes=get_settings().stuck_job_minutes),
        )
        if released:
            logger.info("released %s stuck jobs", released)
    finally:
        session.close()
