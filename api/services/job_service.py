import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from api.models import JobCreate, JobStatus, SubsetJob

# Lock one pending row, then mark it running, then commit.
# SKIP LOCKED lets other pods take different rows instead of blocking.
SELECT_PENDING_SQL = text(
    """
    SELECT id
    FROM subset_jobs
    WHERE status = 'pending'
      AND locked_by IS NULL
    ORDER BY created_at, id
    FOR UPDATE SKIP LOCKED
    LIMIT 1
    """
)

UPDATE_CLAIMED_SQL = text(
    """
    UPDATE subset_jobs
    SET status = 'running',
        locked_by = :pod_id,
        locked_at = CURRENT_TIMESTAMP,
        updated_at = CURRENT_TIMESTAMP
    WHERE id = :id
      AND status = 'pending'
      AND locked_by IS NULL
    RETURNING id
    """
)


def create_job(session: Session, data: JobCreate) -> SubsetJob:
    job = SubsetJob(
        status=JobStatus.pending.value,
        source_dsn=data.source_dsn,
        target_dsn=data.target_dsn,
        seed_table=data.seed_table,
        seed_ids=list(data.seed_ids),
        row_limit=data.limit,
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def get_job(session: Session, job_id: uuid.UUID) -> SubsetJob | None:
    return session.get(SubsetJob, job_id)


def list_jobs(session: Session, limit: int = 50) -> list[SubsetJob]:
    stmt = select(SubsetJob).order_by(SubsetJob.created_at.desc()).limit(limit)
    return list(session.scalars(stmt))


def release_stuck_jobs(session: Session, max_age: timedelta) -> int:
    """Return jobs that have been running longer than max_age to the pending queue."""
    cutoff = datetime.now(timezone.utc) - max_age
    result = session.execute(
        text(
            """
            UPDATE subset_jobs
            SET status = 'pending',
                locked_by = NULL,
                locked_at = NULL,
                updated_at = CURRENT_TIMESTAMP
            WHERE status = 'running'
              AND locked_at IS NOT NULL
              AND locked_at < :cutoff
            """
        ),
        {"cutoff": cutoff},
    )
    session.commit()
    return result.rowcount or 0


def claim_pending_job(session: Session, pod_id: str) -> SubsetJob | None:
    """Claim the oldest pending job for this pod, or return None if the queue is empty."""
    if not pod_id or not pod_id.strip():
        raise ValueError("pod_id is required")

    try:
        selected = session.execute(SELECT_PENDING_SQL).mappings().first()
        if selected is None:
            session.rollback()
            return None
        updated = session.execute(
            UPDATE_CLAIMED_SQL,
            {"id": selected["id"], "pod_id": pod_id},
        ).mappings().first()
        if updated is None:
            session.rollback()
            return None
        claimed_id = updated["id"]
        session.commit()
    except Exception:
        session.rollback()
        raise

    job = session.get(SubsetJob, claimed_id)
    if job is None:
        return None
    # The claim was raw SQL, so a job already loaded in this session is stale.
    session.refresh(job)
    return job


def mark_completed(session: Session, job_id: uuid.UUID, result_url: str | None) -> None:
    job = session.get(SubsetJob, job_id)
    if job is None:
        return
    job.status = JobStatus.completed.value
    job.result_url = result_url
    job.error = None
    job.updated_at = datetime.now(timezone.utc)
    session.commit()


def mark_failed(
    session: Session,
    job_id: uuid.UUID,
    error: str,
    result_url: str | None = None,
) -> None:
    job = session.get(SubsetJob, job_id)
    if job is None:
        return
    job.status = JobStatus.failed.value
    job.error = error[:2000]
    if result_url:
        job.result_url = result_url
    job.updated_at = datetime.now(timezone.utc)
    session.commit()
