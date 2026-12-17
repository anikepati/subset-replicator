import os
import tempfile

import pytest
from sqlalchemy import text

os.environ["ARTIFACT_DIR"] = tempfile.mkdtemp(prefix="subset-artifacts-")


@pytest.fixture(scope="session")
def require_postgres():
    from api.db import engine

    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"PostgreSQL is not reachable: {exc}")


@pytest.fixture
def db_session(require_postgres):
    from api.db import Base, SessionLocal, engine

    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    session.execute(text("ALTER TABLE subset_jobs ADD COLUMN IF NOT EXISTS row_limit INTEGER"))
    session.execute(text("TRUNCATE TABLE subset_jobs"))
    session.commit()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(db_session):
    from fastapi.testclient import TestClient

    from api.main import app

    with TestClient(app) as test_client:
        yield test_client
