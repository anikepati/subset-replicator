import io
import uuid
from pathlib import Path

from api.db import get_settings


def ensure_artifact_store() -> None:
    settings = get_settings()
    if not settings.minio_endpoint:
        Path(settings.artifact_dir).mkdir(parents=True, exist_ok=True)
        return
    client = _client()
    if not client.bucket_exists(settings.minio_bucket):
        client.make_bucket(settings.minio_bucket)


def store_artifact(job_id: uuid.UUID, script: str) -> str:
    payload = script.encode("utf-8")
    settings = get_settings()
    if settings.minio_endpoint:
        client = _client()
        client.put_object(
            settings.minio_bucket,
            _object_name(job_id),
            io.BytesIO(payload),
            length=len(payload),
            content_type="application/sql",
        )
    else:
        path = _local_path(job_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    return f"/jobs/{job_id}/artifact"


def load_artifact(job_id: uuid.UUID) -> bytes:
    settings = get_settings()
    if settings.minio_endpoint:
        client = _client()
        response = client.get_object(settings.minio_bucket, _object_name(job_id))
        try:
            return response.read()
        finally:
            response.close()
            response.release_conn()
    path = _local_path(job_id)
    if not path.is_file():
        raise FileNotFoundError(str(job_id))
    return path.read_bytes()


def _object_name(job_id: uuid.UUID) -> str:
    return f"{job_id}.sql"


def _local_path(job_id: uuid.UUID) -> Path:
    return Path(get_settings().artifact_dir) / _object_name(job_id)


def _client():
    from minio import Minio

    settings = get_settings()
    return Minio(
        settings.minio_endpoint,
        access_key=settings.minio_access_key,
        secret_key=settings.minio_secret_key,
        secure=settings.minio_secure,
    )
