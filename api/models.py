import uuid
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import CheckConstraint, DateTime, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from api.db import Base


class JobStatus(str, Enum):
    pending = "pending"
    running = "running"
    completed = "completed"
    failed = "failed"


class SubsetJob(Base):
    __tablename__ = "subset_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed')",
            name="ck_subset_jobs_status",
        ),
        Index(
            "ix_subset_jobs_pending_created",
            "created_at",
            "id",
            postgresql_where=text("status = 'pending' AND locked_by IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=JobStatus.pending.value,
    )
    locked_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Credentials. Never log these columns or return them from the API.
    source_dsn: Mapped[str] = mapped_column(Text, nullable=False)
    target_dsn: Mapped[str | None] = mapped_column(Text, nullable=True)
    seed_table: Mapped[str] = mapped_column(String(255), nullable=False)
    seed_ids: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    row_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


_POSTGRES_PREFIXES = ("postgresql://", "postgresql+", "postgres://")


class JobCreate(BaseModel):
    source_dsn: str = Field(min_length=1)
    target_dsn: str | None = None
    seed_table: str = Field(min_length=1, max_length=255)
    seed_ids: list[Any] = Field(default_factory=list)
    limit: int | None = Field(default=None, ge=1)

    @field_validator("source_dsn", "target_dsn", "seed_table", mode="before")
    @classmethod
    def strip_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("source_dsn", "target_dsn")
    @classmethod
    def postgres_dsn(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        if not value.startswith(_POSTGRES_PREFIXES):
            raise ValueError("only PostgreSQL DSNs are supported")
        return value

    @field_validator("seed_table")
    @classmethod
    def seed_table_required(cls, value: str) -> str:
        if not value:
            raise ValueError("seed_table is required")
        return value

    @field_validator("seed_ids")
    @classmethod
    def seed_ids_are_scalars(cls, value: list[Any]) -> list[Any]:
        for item in value:
            if isinstance(item, bool) or not isinstance(item, (str, int, float)):
                raise ValueError("seed_ids must be strings or numbers")
            if isinstance(item, str) and not item.strip():
                raise ValueError("seed_ids must not contain blank strings")
        return value

    @model_validator(mode="after")
    def seed_or_limit(self) -> "JobCreate":
        if not self.seed_ids and self.limit is None:
            raise ValueError("provide seed_ids or a limit")
        return self


class JobCreated(BaseModel):
    job_id: uuid.UUID


class JobRead(BaseModel):
    """Job status for clients. Source and target DSNs are omitted on purpose."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: JobStatus
    locked_by: str | None = None
    locked_at: datetime | None = None
    seed_table: str
    seed_ids: list[Any]
    limit: int | None = None
    has_target: bool
    result_url: str | None = None
    error: str | None = None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="before")
    @classmethod
    def from_job(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return data
        return {
            "id": data.id,
            "status": data.status,
            "locked_by": data.locked_by,
            "locked_at": data.locked_at,
            "seed_table": data.seed_table,
            "seed_ids": list(data.seed_ids or []),
            "limit": data.row_limit,
            "has_target": bool(data.target_dsn),
            "result_url": data.result_url,
            "error": data.error,
            "created_at": data.created_at,
            "updated_at": data.updated_at,
        }
