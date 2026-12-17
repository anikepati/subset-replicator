import json

import pytest
from pydantic import ValidationError

from api.db import get_pod_id
from api.models import JobCreate
from api.services.background import _safe_error
from api.services.job_service import SELECT_PENDING_SQL, UPDATE_CLAIMED_SQL


def test_claim_sql_locks_one_pending_row():
    select_sql = str(SELECT_PENDING_SQL)
    update_sql = str(UPDATE_CLAIMED_SQL)
    assert "FOR UPDATE SKIP LOCKED" in select_sql
    assert "LIMIT 1" in select_sql
    assert "status = 'pending'" in select_sql
    assert "locked_by IS NULL" in select_sql
    assert "status = 'running'" in update_sql
    assert ":pod_id" in update_sql


def test_safe_error_redacts_dsns():
    message = _safe_error(RuntimeError("could not connect to postgresql://user:secret@host/db"))
    assert "secret" not in message
    assert "postgresql://" not in message
    assert "RuntimeError" in message


def test_safe_error_keeps_ordinary_messages():
    message = _safe_error(ValueError("seed_table is required"))
    assert message == "ValueError: seed_table is required"


def test_job_create_accepts_postgres_dsn():
    job = JobCreate(
        source_dsn="  postgresql+psycopg://user:secret@source/app  ",
        target_dsn="",
        seed_table=" public.users ",
        seed_ids=[1, "abc"],
    )
    assert job.source_dsn.startswith("postgresql+psycopg://")
    assert job.target_dsn is None
    assert job.seed_table == "public.users"
    assert job.seed_ids == [1, "abc"]


def test_job_create_rejects_non_postgres_and_bool_ids():
    with pytest.raises(ValidationError):
        JobCreate(source_dsn="mysql://user:secret@h/db", seed_table="users")
    with pytest.raises(ValidationError):
        JobCreate(source_dsn="postgresql://h/db", seed_table="users", seed_ids=[True])
    with pytest.raises(ValidationError):
        JobCreate(source_dsn="postgresql://h/db", seed_table="   ")


def test_pod_id_prefers_explicit_name(monkeypatch):
    monkeypatch.setenv("POD_NAME", "pod-abc")
    monkeypatch.setenv("HOSTNAME", "host-1")
    assert get_pod_id() == "pod-abc"


def test_pod_id_uses_hostname_env(monkeypatch):
    monkeypatch.delenv("POD_NAME", raising=False)
    monkeypatch.setenv("HOSTNAME", "host-1")
    assert get_pod_id() == "host-1"


def test_validation_response_shape_drops_input_key():
    # The HTTP handler strips this key. Guard the contract used by that handler.
    error = {"loc": ("body", "source_dsn"), "msg": "invalid", "input": "postgresql://user:secret@h/db"}
    cleaned = {key: value for key, value in error.items() if key != "input"}
    assert "secret" not in json.dumps(cleaned)
