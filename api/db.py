import os
import socket
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = (
        "postgresql+psycopg://replicator:replicator@localhost:5432/replicator"
    )
    artifact_dir: str = "./artifacts"
    minio_endpoint: str = ""
    minio_access_key: str = ""
    minio_secret_key: str = ""
    minio_bucket: str = "subset-artifacts"
    minio_secure: bool = False
    stuck_job_minutes: int = 30


class Base(DeclarativeBase):
    pass


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
)


def get_db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def get_pod_id() -> str:
    """Identity stored in subset_jobs.locked_by.

    OpenShift should set POD_NAME. Otherwise use HOSTNAME, then the socket hostname.
    """
    for key in ("POD_NAME", "HOSTNAME"):
        value = os.environ.get(key, "").strip()
        if value:
            return value
    return socket.gethostname()
