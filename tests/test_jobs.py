import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

from api.db import SessionLocal
from api.models import JobStatus, SubsetJob
from api.services.job_service import claim_pending_job, release_stuck_jobs
from engine import SubsetResult


def _insert(session, seed_ids, created_at=None, target_dsn=None):
    job = SubsetJob(
        status=JobStatus.pending.value,
        source_dsn="postgresql://user:s3cret@source.internal/app",
        target_dsn=target_dsn,
        seed_table="public.users",
        seed_ids=seed_ids,
    )
    if created_at is not None:
        job.created_at = created_at
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


@pytest.fixture
def stub_engine(monkeypatch):
    def fake_create_subset(_source_dsn, _seed_table, _seed_ids, _limit):
        return SubsetResult(
            schema_ddl="CREATE TABLE public.users (id integer);\n",
            data_sql="INSERT INTO public.users (id) VALUES (1);\n",
            tables_in_order=["public.users"],
            row_counts={"public.users": 1},
        )

    monkeypatch.setattr("api.services.background.create_subset", fake_create_subset)
    monkeypatch.setattr("api.services.background.apply_to_target", lambda *_args, **_kwargs: None)


def test_claim_marks_oldest_job_running_and_skips_it_next(db_session):
    older = _insert(
        db_session,
        [1],
        created_at=datetime.now(timezone.utc) - timedelta(minutes=5),
    )
    _insert(db_session, [2], created_at=datetime.now(timezone.utc))

    claimed = claim_pending_job(db_session, "pod-a")
    assert claimed is not None
    assert claimed.id == older.id
    assert claimed.status == JobStatus.running.value
    assert claimed.locked_by == "pod-a"
    assert claimed.locked_at is not None

    second = claim_pending_job(db_session, "pod-b")
    assert second is not None
    assert second.id != older.id
    assert second.locked_by == "pod-b"

    assert claim_pending_job(db_session, "pod-c") is None


def test_concurrent_claims_are_unique(db_session):
    for index in range(20):
        _insert(db_session, [index])

    claimed = []
    errors = []
    lock = threading.Lock()
    barrier = threading.Barrier(20)

    def worker(index):
        session = SessionLocal()
        try:
            barrier.wait(timeout=10)
            job = claim_pending_job(session, f"pod-{index}")
            with lock:
                if job is not None:
                    claimed.append((str(job.id), job.locked_by, job.status))
        except Exception as exc:
            with lock:
                errors.append(repr(exc))
        finally:
            session.close()

    threads = [threading.Thread(target=worker, args=(index,)) for index in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    assert len(claimed) == 20
    assert len({item[0] for item in claimed}) == 20
    assert {item[2] for item in claimed} == {JobStatus.running.value}
    assert {item[1] for item in claimed} == {f"pod-{index}" for index in range(20)}


def test_create_job_is_claimed_and_completed(client, stub_engine):
    response = client.post(
        "/jobs",
        json={
            "source_dsn": "postgresql://user:s3cret@source.internal/app",
            "seed_table": "public.users",
            "seed_ids": [10, "abc"],
        },
    )
    assert response.status_code == 201
    job_id = response.json()["job_id"]

    body = client.get(f"/jobs/{job_id}").json()
    assert body["status"] == "completed"
    assert body["seed_table"] == "public.users"
    assert body["seed_ids"] == [10, "abc"]
    assert body["has_target"] is False
    assert body["limit"] is None
    assert body["result_url"] == f"/jobs/{job_id}/artifact"
    assert body["error"] is None
    artifact = client.get(body["result_url"])
    assert artifact.status_code == 200
    assert b"INSERT INTO" in artifact.content
    listing = client.get("/jobs").json()
    assert any(item["id"] == job_id for item in listing)
    assert body["locked_by"]
    encoded = json.dumps(body)
    assert "s3cret" not in encoded
    assert "source_dsn" not in body
    assert "target_dsn" not in body


def test_post_drains_an_older_pending_job(client, db_session, stub_engine):
    stranded = _insert(db_session, ["stranded"])
    response = client.post(
        "/jobs",
        json={
            "source_dsn": "postgresql://user:s3cret@source.internal/app",
            "target_dsn": "postgresql://user:s3cret@mini.internal/app",
            "seed_table": "orders",
            "seed_ids": [1],
        },
    )
    assert response.status_code == 201
    created_id = response.json()["job_id"]

    stranded_body = client.get(f"/jobs/{stranded.id}").json()
    created_body = client.get(f"/jobs/{created_id}").json()
    assert stranded_body["status"] == "completed"
    assert created_body["status"] == "completed"
    assert created_body["has_target"] is True
    assert "s3cret" not in json.dumps(created_body)


def test_engine_error_fails_the_job_without_leaking_dsn(client, monkeypatch):
    def boom(source_dsn, _seed_table, _seed_ids, _limit):
        raise RuntimeError(f"connect failed {source_dsn}")

    monkeypatch.setattr("api.services.background.create_subset", boom)
    response = client.post(
        "/jobs",
        json={
            "source_dsn": "postgresql://user:s3cret@source.internal/app",
            "seed_table": "users",
            "seed_ids": [1],
        },
    )
    body = client.get(f"/jobs/{response.json()['job_id']}").json()
    assert body["status"] == "failed"
    assert "s3cret" not in body["error"]
    assert "postgresql://" not in body["error"]
    assert "RuntimeError" in body["error"]


def test_limit_round_trip(client, stub_engine):
    response = client.post(
        "/jobs",
        json={
            "source_dsn": "postgresql://user:s3cret@source.internal/app",
            "seed_table": "notes",
            "seed_ids": [],
            "limit": 2,
        },
    )
    assert response.status_code == 201
    body = client.get(f"/jobs/{response.json()['job_id']}").json()
    assert body["status"] == "completed"
    assert body["limit"] == 2
    assert "s3cret" not in json.dumps(body)


def test_missing_seed_is_rejected(client):
    response = client.post(
        "/jobs",
        json={
            "source_dsn": "postgresql://user:s3cret@source.internal/app",
            "seed_table": "users",
            "seed_ids": [],
        },
    )
    assert response.status_code == 422
    assert "s3cret" not in response.text


def test_stuck_running_job_returns_to_the_queue(db_session):
    stale = _insert(db_session, [1])
    stale.status = JobStatus.running.value
    stale.locked_by = "pod-old"
    stale.locked_at = datetime.now(timezone.utc) - timedelta(minutes=45)
    db_session.commit()

    assert release_stuck_jobs(db_session, timedelta(minutes=30)) == 1
    db_session.refresh(stale)
    assert stale.status == JobStatus.pending.value
    assert stale.locked_by is None
    assert stale.locked_at is None

    fresh = _insert(db_session, [2])
    fresh.status = JobStatus.running.value
    fresh.locked_by = "pod-new"
    fresh.locked_at = datetime.now(timezone.utc)
    db_session.commit()
    assert release_stuck_jobs(db_session, timedelta(minutes=30)) == 0
    db_session.refresh(fresh)
    assert fresh.status == JobStatus.running.value


def test_missing_job_is_404(client):
    response = client.get("/jobs/00000000-0000-0000-0000-000000000000")
    assert response.status_code == 404
    assert response.json()["detail"] == "Job not found"


def test_invalid_dsn_does_not_echo_the_secret(client):
    response = client.post(
        "/jobs",
        json={
            "source_dsn": "mysql://user:s3cret@db/app",
            "seed_table": "users",
        },
    )
    assert response.status_code == 422
    assert "s3cret" not in response.text


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["pod_id"]
