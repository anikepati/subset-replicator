from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit

import psycopg


@dataclass(frozen=True)
class PostgresTarget:
    user: str
    password: str
    host: str
    port: int
    dbname: str
    sslmode: str | None = None

    def libpq_env(self) -> dict[str, str]:
        values = {
            "PGHOST": self.host,
            "PGPORT": str(self.port),
            "PGUSER": self.user,
            "PGPASSWORD": self.password,
            "PGDATABASE": self.dbname,
        }
        if self.sslmode:
            values["PGSSLMODE"] = self.sslmode
        return values


def parse_dsn(dsn: str) -> PostgresTarget:
    """Parse a PostgreSQL URL. The password stays on the returned object and out of logs."""
    if not dsn or not str(dsn).strip():
        raise ValueError("source_dsn is required")
    raw = str(dsn).strip()
    if "://" not in raw:
        raise ValueError("invalid PostgreSQL DSN")
    scheme, rest = raw.split("://", 1)
    if scheme.startswith("postgresql+"):
        scheme = "postgresql"
    elif scheme == "postgres":
        scheme = "postgresql"
    if scheme != "postgresql":
        raise ValueError("invalid PostgreSQL DSN")

    parts = urlsplit(f"postgresql://{rest}")
    dbname = unquote(parts.path.lstrip("/"))
    if not parts.hostname or not dbname or "/" in dbname:
        raise ValueError("invalid PostgreSQL DSN")
    query = parse_qs(parts.query)
    sslmode = query.get("sslmode", [None])[0]
    return PostgresTarget(
        user=unquote(parts.username or ""),
        password=unquote(parts.password or ""),
        host=parts.hostname,
        port=parts.port or 5432,
        dbname=dbname,
        sslmode=sslmode,
    )


def connect(dsn: str) -> psycopg.Connection:
    target = parse_dsn(dsn)
    kwargs = {
        "host": target.host,
        "port": target.port,
        "dbname": target.dbname,
        "connect_timeout": 10,
    }
    if target.user:
        kwargs["user"] = target.user
    if target.password:
        kwargs["password"] = target.password
    if target.sslmode:
        kwargs["sslmode"] = target.sslmode
    return psycopg.connect(**kwargs)
