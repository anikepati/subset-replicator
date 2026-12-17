import psycopg

from engine.catalog import Catalog
from engine.dsn import connect
from engine.models import SubsetResult
from engine.ordering import TableName
from engine.sqlutil import literal, qualify, quote_ident, split_foreign_keys, split_sql


def render_inserts(
    ordered: list[TableName],
    collected: dict[TableName, dict[tuple, dict]],
    catalog: Catalog,
) -> str:
    """Topologically ordered INSERT statements for the closed row set."""
    lines: list[str] = []
    for table_name in ordered:
        table = catalog.tables[table_name]
        stored = collected.get(table_name) or {}
        columns = [column for column in table.columns if not column.generated]
        if not stored or not columns:
            continue
        column_sql = ", ".join(quote_ident(column.name) for column in columns)
        override = " OVERRIDING SYSTEM VALUE" if any(column.identity for column in columns) else ""
        target = qualify(table.schema, table.name)
        for pk in sorted(stored, key=lambda item: tuple(str(part) for part in item)):
            values = ", ".join(
                literal(stored[pk].get(column.name), column.type_name) for column in columns
            )
            lines.append(f"INSERT INTO {target} ({column_sql}){override} VALUES ({values});")
    if not lines:
        return ""
    return "\n".join(lines) + "\n"


def build_restore_sql(result: SubsetResult) -> str:
    """Schema, then rows, then foreign keys, in one transaction."""
    pre_data, foreign_keys = split_foreign_keys(result.schema_ddl)
    parts = [
        "BEGIN;",
        pre_data.strip(),
        result.data_sql.strip(),
        foreign_keys.strip(),
        "COMMIT;",
    ]
    return "\n\n".join(part for part in parts if part) + "\n"


def apply_to_target(result: SubsetResult, target_dsn: str) -> None:
    """Load schema and subset rows into an empty target database."""
    if not isinstance(result, SubsetResult):
        raise ValueError("result must be a SubsetResult")
    if not target_dsn or not str(target_dsn).strip():
        raise ValueError("target_dsn is required")

    statements = split_sql(build_restore_sql(result))
    with connect(target_dsn) as conn:
        conn.autocommit = True
        try:
            for statement in statements:
                # pg_dump output can contain '%' (LIKE, format()). psycopg treats it as a placeholder.
                conn.execute(statement.replace("%", "%%"))
        except Exception:
            _rollback(conn)
            raise


def _rollback(conn: psycopg.Connection) -> None:
    try:
        conn.execute("ROLLBACK")
    except Exception:
        return
