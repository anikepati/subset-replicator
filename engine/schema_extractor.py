import os
import shutil
import subprocess

from engine.dsn import parse_dsn
from engine.sqlutil import strip_psql_meta


def pg_dump_binary() -> str:
    configured = os.environ.get("PG_DUMP_BIN", "").strip() or "pg_dump"
    resolved = shutil.which(configured)
    if resolved:
        return resolved
    if os.path.isfile(configured) and os.access(configured, os.X_OK):
        return configured
    raise FileNotFoundError(
        "pg_dump was not found. Install the PostgreSQL client tools or set PG_DUMP_BIN."
    )


def extract_schema(source_dsn: str) -> str:
    """Return schema-only DDL from pg_dump.

    The password is passed through the process environment, not the argument list.
    """
    target = parse_dsn(source_dsn)
    command = [
        pg_dump_binary(),
        "--schema-only",
        "--no-owner",
        "--no-acl",
        "--no-password",
        "--encoding=UTF8",
        "--format=p",
    ]
    env = os.environ.copy()
    env.pop("PGSERVICE", None)
    env.update(target.libpq_env())
    env.setdefault("PGCLIENTENCODING", "UTF8")

    try:
        completed = subprocess.run(
            command,
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("pg_dump timed out after 300 seconds") from exc

    if completed.returncode != 0:
        detail = _redact(completed.stderr or completed.stdout or "pg_dump failed", target.password)
        raise RuntimeError(detail.strip() or "pg_dump failed")

    ddl = strip_psql_meta(completed.stdout or "")
    if not ddl.strip():
        raise RuntimeError("pg_dump returned an empty schema")
    return ddl


def _redact(text: str, password: str) -> str:
    if password:
        text = text.replace(password, "***")
    return text[:2000]
