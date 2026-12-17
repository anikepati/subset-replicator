import re
from collections import defaultdict

import psycopg
from psycopg.rows import dict_row

from engine.catalog import Catalog, ForeignKey, Table, load_catalog
from engine.dsn import connect
from engine.exporter import render_inserts
from engine.models import SubsetResult
from engine.ordering import TableName, insertion_order
from engine.schema_extractor import extract_schema
from engine.sqlutil import qualify, quote_ident

MAX_SUBSET_ROWS = 50_000
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_INTEGERS = {"smallint", "integer", "bigint"}


def create_subset(
    source_dsn: str,
    seed_table: str,
    seed_ids: list,
    limit: int | None,
) -> SubsetResult:
    """Close the foreign-key graph around the seed rows and return schema plus INSERTs."""
    if not source_dsn or not str(source_dsn).strip():
        raise ValueError("source_dsn is required")
    if not seed_table or not str(seed_table).strip():
        raise ValueError("seed_table is required")
    if seed_ids is None:
        raise ValueError("seed_ids is required")
    if limit is not None and limit < 1:
        raise ValueError("limit must be a positive integer")
    if len(seed_ids) == 0 and limit is None:
        raise ValueError("provide seed_ids or limit")
    parse_table_name(seed_table)

    schema_ddl = extract_schema(source_dsn)
    with connect(source_dsn) as conn:
        catalog = load_catalog(conn)
        collected = collect_rows(conn, catalog, seed_table, list(seed_ids), limit)

    dependencies = {table: set() for table in collected}
    for foreign_key in catalog.foreign_keys:
        if foreign_key.parent == foreign_key.child:
            continue
        if foreign_key.parent in dependencies and foreign_key.child in dependencies:
            dependencies[foreign_key.child].add(foreign_key.parent)
    ordered = insertion_order(set(collected), dependencies)
    data_sql = render_inserts(ordered, collected, catalog)
    names = [f"{schema}.{table}" for schema, table in ordered]
    counts = {f"{schema}.{table}": len(collected[(schema, table)]) for schema, table in ordered}
    return SubsetResult(
        schema_ddl=schema_ddl,
        data_sql=data_sql,
        tables_in_order=names,
        row_counts=counts,
    )


def parse_table_name(name: str) -> TableName:
    parts = [part.strip() for part in str(name).split(".")]
    if len(parts) == 1:
        schema, table = "public", parts[0]
    elif len(parts) == 2:
        schema, table = parts
    else:
        raise ValueError("seed_table must be table or schema.table")
    if not _IDENT.match(schema) or not _IDENT.match(table):
        raise ValueError("seed_table contains unsupported characters")
    return schema, table


def collect_rows(
    conn: psycopg.Connection,
    catalog: Catalog,
    seed_table: str,
    seed_ids: list,
    limit: int | None,
) -> dict[TableName, dict[tuple, dict]]:
    """Walk parent and child foreign keys. Visited primary keys stop cycles."""
    seed_name = parse_table_name(seed_table)
    seed = catalog.tables.get(seed_name)
    if seed is None:
        raise ValueError(f"table {seed_name[0]}.{seed_name[1]} was not found")
    if len(seed.pk_columns) != 1:
        raise ValueError(f"{seed_name[0]}.{seed_name[1]} must have a single-column primary key")

    if seed_ids:
        pk_type = _column_type(seed, seed.pk_columns[0])
        initial = {(seed_name, (_coerce(value, pk_type),)) for value in seed_ids}
    else:
        sampled = _sample_keys(conn, seed, limit or 1)
        if not sampled:
            raise ValueError(f"{seed_name[0]}.{seed_name[1]} has no rows to sample")
        initial = {(seed_name, key) for key in sampled}

    rows: dict[TableName, dict[tuple, dict]] = {}
    seen: set[tuple[TableName, tuple]] = set()
    frontier = set(initial)

    while frontier:
        wave = frontier
        frontier = set()
        by_table: dict[TableName, set[tuple]] = defaultdict(set)
        for table_name, pk in wave:
            if (table_name, pk) not in seen:
                by_table[table_name].add(pk)

        for table_name, pks in by_table.items():
            info = catalog.tables.get(table_name)
            if info is None:
                raise ValueError(f"table {table_name[0]}.{table_name[1]} was not found")
            missing = [pk for pk in pks if pk not in rows.get(table_name, {})]
            for record in _fetch_by_pks(conn, info, missing):
                rows.setdefault(table_name, {})[_pk_tuple(info, record)] = record
            absent = [pk for pk in pks if pk not in rows.get(table_name, {})]
            if absent:
                shown = ", ".join(_show(pk) for pk in absent[:10])
                raise ValueError(f"row {shown} was not found in {table_name[0]}.{table_name[1]}")

        expanded: list[tuple[TableName, dict]] = []
        for table_name, pks in by_table.items():
            for pk in pks:
                marker = (table_name, pk)
                if marker in seen:
                    continue
                seen.add(marker)
                expanded.append((table_name, rows[table_name][pk]))

        if sum(len(bucket) for bucket in rows.values()) > MAX_SUBSET_ROWS:
            raise RuntimeError(f"subset exceeded {MAX_SUBSET_ROWS} rows")

        child_keys: dict[ForeignKey, list[tuple]] = defaultdict(list)
        for table_name, record in expanded:
            for foreign_key in catalog.outgoing(table_name):
                parent_hit = _lookup_parent(conn, catalog, foreign_key, record)
                if parent_hit is None:
                    continue
                parent_pk, parent_row = parent_hit
                if parent_row is not None:
                    rows.setdefault(foreign_key.parent, {})[parent_pk] = parent_row
                if (foreign_key.parent, parent_pk) not in seen:
                    frontier.add((foreign_key.parent, parent_pk))
            for foreign_key in catalog.incoming(table_name):
                match = tuple(record[column] for column in foreign_key.parent_columns)
                if any(value is None for value in match):
                    continue
                child_keys[foreign_key].append(match)

        for foreign_key, matches in child_keys.items():
            child = catalog.tables.get(foreign_key.child)
            if child is None:
                continue
            unique = list(dict.fromkeys(matches))
            for record in _fetch_children(conn, foreign_key, unique):
                child_pk = _pk_tuple(child, record)
                rows.setdefault(foreign_key.child, {})[child_pk] = record
                if (foreign_key.child, child_pk) not in seen:
                    frontier.add((foreign_key.child, child_pk))

    return rows


def _column_type(table: Table, column_name: str) -> str:
    for column in table.columns:
        if column.name == column_name:
            return column.type_name
    return "text"


def _coerce(value, type_name: str):
    if type_name.lower() not in _INTEGERS:
        return value
    if isinstance(value, bool):
        raise ValueError("seed ids must be strings or numbers")
    if isinstance(value, str):
        return int(value)
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError("seed id is not a whole number")
        return int(value)
    return int(value)


def _sample_keys(conn: psycopg.Connection, table: Table, limit: int) -> list[tuple]:
    column = table.pk_columns[0]
    sql = (
        f"SELECT {quote_ident(column)} AS seed_id "
        f"FROM {qualify(table.schema, table.name)} "
        f"ORDER BY {quote_ident(column)} LIMIT %s"
    )
    return [(row["seed_id"],) for row in _fetch_dicts(conn, sql, (limit,))]


def _fetch_by_pks(conn: psycopg.Connection, table: Table, pks: list[tuple]) -> list[dict]:
    if not pks:
        return []
    found: list[dict] = []
    target = qualify(table.schema, table.name)
    for chunk in _chunks(pks):
        if len(table.pk_columns) == 1:
            placeholders = ", ".join(["%s"] * len(chunk))
            sql = (
                f"SELECT * FROM {target} "
                f"WHERE {quote_ident(table.pk_columns[0])} IN ({placeholders})"
            )
            params = [pk[0] for pk in chunk]
        else:
            row_sql = "(" + ", ".join(["%s"] * len(table.pk_columns)) + ")"
            placeholders = ", ".join([row_sql] * len(chunk))
            columns = ", ".join(quote_ident(column) for column in table.pk_columns)
            sql = f"SELECT * FROM {target} WHERE ({columns}) IN ({placeholders})"
            params = [value for pk in chunk for value in pk]
        found.extend(_fetch_dicts(conn, sql, params))
    return found


def _fetch_children(conn: psycopg.Connection, foreign_key: ForeignKey, matches: list[tuple]) -> list[dict]:
    found: list[dict] = []
    target = qualify(foreign_key.child_schema, foreign_key.child_table)
    width = len(foreign_key.child_columns)
    for chunk in _chunks(matches):
        if width == 1:
            placeholders = ", ".join(["%s"] * len(chunk))
            sql = (
                f"SELECT * FROM {target} "
                f"WHERE {quote_ident(foreign_key.child_columns[0])} IN ({placeholders})"
            )
            params = [match[0] for match in chunk]
        else:
            row_sql = "(" + ", ".join(["%s"] * width) + ")"
            placeholders = ", ".join([row_sql] * len(chunk))
            columns = ", ".join(quote_ident(column) for column in foreign_key.child_columns)
            sql = f"SELECT * FROM {target} WHERE ({columns}) IN ({placeholders})"
            params = [value for match in chunk for value in match]
        found.extend(_fetch_dicts(conn, sql, params))
    return found


def _lookup_parent(
    conn: psycopg.Connection,
    catalog: Catalog,
    foreign_key: ForeignKey,
    row: dict,
) -> tuple[tuple, dict | None] | None:
    values = tuple(row[column] for column in foreign_key.child_columns)
    if any(value is None for value in values):
        return None
    parent = catalog.tables.get(foreign_key.parent)
    if parent is None:
        raise ValueError(f"foreign key {foreign_key.name} references a missing table")
    if foreign_key.parent_columns == parent.pk_columns:
        return values, None
    where = " AND ".join(
        f"{quote_ident(column)} = %s" for column in foreign_key.parent_columns
    )
    sql = f"SELECT * FROM {qualify(parent.schema, parent.name)} WHERE {where}"
    found = _fetch_dicts(conn, sql, values)
    if not found:
        raise ValueError(f"foreign key {foreign_key.name} points at a missing parent row")
    return _pk_tuple(parent, found[0]), found[0]


def _fetch_dicts(conn: psycopg.Connection, sql: str, params: tuple | list = ()) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cursor:
        cursor.execute(sql, params)
        return list(cursor.fetchall())


def _pk_tuple(table: Table, row: dict) -> tuple:
    if table.pk_columns:
        return tuple(row[column] for column in table.pk_columns)
    return tuple(row[column.name] for column in table.columns)


def _chunks(items: list, size: int = 500):
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _show(pk: tuple) -> str:
    if len(pk) == 1:
        return str(pk[0])
    return str(pk)
