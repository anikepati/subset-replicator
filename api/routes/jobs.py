import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from api.db import get_db
from api.models import JobCreate, JobCreated, JobRead
from api.services.background import run_pending_jobs
from api.services.job_service import create_job, get_job, list_jobs
from api.storage import load_artifact

router = APIRouter(tags=["jobs"])


@router.post("/jobs", response_model=JobCreated, status_code=201)
def create_job_route(
    payload: JobCreate,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_db),
):
    job = create_job(session, payload)
    background_tasks.add_task(run_pending_jobs)
    return JobCreated(job_id=job.id)


@router.get("/jobs", response_model=list[JobRead])
def list_jobs_route(
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_db),
):
    return list_jobs(session, limit)


@router.get("/jobs/{job_id}", response_model=JobRead)
def get_job_route(job_id: uuid.UUID, session: Session = Depends(get_db)):
    job = get_job(session, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.get("/jobs/{job_id}/artifact")
def download_artifact(job_id: uuid.UUID, session: Session = Depends(get_db)):
    job = get_job(session, job_id)
    if job is None or not job.result_url:
        raise HTTPException(status_code=404, detail="Artifact not found")
    try:
        payload = load_artifact(job_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Artifact not found") from None
    return Response(
        content=payload,
        media_type="application/sql",
        headers={"Content-Disposition": f'attachment; filename="{job_id}.sql"'},
    )
