from dataclasses import dataclass, field

import psycopg
from psycopg.rows import dict_row

TableName = tuple[str, str]


@dataclass(frozen=True)
class Column:
    name: str
    type_name: str
    generated: bool
    identity: bool


@dataclass(frozen=True)
class Table:
    schema: str
    name: str
    columns: tuple[Column, ...]
    pk_columns: tuple[str, ...]

    @property
    def key(self) -> TableName:
        return (self.schema, self.name)


@dataclass(frozen=True)
class ForeignKey:
    name: str
    child_schema: str
    child_table: str
    child_columns: tuple[str, ...]
    parent_schema: str
    parent_table: str
    parent_columns: tuple[str, ...]

    @property
    def child(self) -> TableName:
        return (self.child_schema, self.child_table)

    @property
    def parent(self) -> TableName:
        return (self.parent_schema, self.parent_table)


@dataclass
class Catalog:
    tables: dict[TableName, Table] = field(default_factory=dict)
    foreign_keys: list[ForeignKey] = field(default_factory=list)

    def outgoing(self, table: TableName) -> list[ForeignKey]:
        return [fk for fk in self.foreign_keys if fk.child == table]

    def incoming(self, table: TableName) -> list[ForeignKey]:
        return [fk for fk in self.foreign_keys if fk.parent == table]


_TABLES = """
SELECT n.nspname AS schema_name, c.relname AS table_name
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p')
  AND n.nspname <> 'pg_catalog'
  AND n.nspname <> 'information_schema'
  AND n.nspname NOT LIKE 'pg_toast%%'
  AND n.nspname NOT LIKE 'pg_temp%%'
ORDER BY n.nspname, c.relname
"""

_COLUMNS = """
SELECT n.nspname AS schema_name,
       c.relname AS table_name,
       a.attname AS column_name,
       pg_catalog.format_type(a.atttypid, a.atttypmod) AS type_name,
       a.attgenerated AS generated,
       a.attidentity AS identity
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE a.attnum > 0
  AND NOT a.attisdropped
  AND c.relkind IN ('r', 'p')
  AND n.nspname <> 'pg_catalog'
  AND n.nspname <> 'information_schema'
  AND n.nspname NOT LIKE 'pg_toast%%'
ORDER BY n.nspname, c.relname, a.attnum
"""

_PRIMARY_KEYS = """
SELECT n.nspname AS schema_name,
       c.relname AS table_name,
       a.attname AS column_name,
       ord.ordinality AS position
FROM pg_constraint con
JOIN pg_class c ON c.oid = con.conrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN LATERAL unnest(con.conkey) WITH ORDINALITY AS ord(attnum, ordinality) ON true
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = ord.attnum
WHERE con.contype = 'p'
  AND n.nspname <> 'pg_catalog'
  AND n.nspname <> 'information_schema'
ORDER BY n.nspname, c.relname, ord.ordinality
"""

_FOREIGN_KEYS = """
SELECT con.conname AS constraint_name,
       n.nspname AS child_schema,
       c.relname AS child_table,
       a.attname AS child_column,
       fn.nspname AS parent_schema,
       fc.relname AS parent_table,
       fa.attname AS parent_column,
       ord.ordinality AS position
FROM pg_constraint con
JOIN pg_class c ON c.oid = con.conrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_class fc ON fc.oid = con.confrelid
JOIN pg_namespace fn ON fn.oid = fc.relnamespace
JOIN LATERAL unnest(con.conkey, con.confkey)
    WITH ORDINALITY AS ord(child_attnum, parent_attnum, ordinality) ON true
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = ord.child_attnum
JOIN pg_attribute fa ON fa.attrelid = fc.oid AND fa.attnum = ord.parent_attnum
WHERE con.contype = 'f'
  AND n.nspname <> 'pg_catalog'
  AND n.nspname <> 'information_schema'
ORDER BY con.oid, ord.ordinality
"""


def load_catalog(conn: psycopg.Connection) -> Catalog:
    tables: dict[TableName, dict] = {}
    for row in conn.execute(_TABLES).fetchall():
        key = (row[0], row[1])
        tables[key] = {"columns": [], "pk": []}

    for row in conn.execute(_COLUMNS).fetchall():
        key = (row[0], row[1])
        if key not in tables:
            continue
        tables[key]["columns"].append(
            Column(
                name=row[2],
                type_name=row[3],
                generated=bool(row[4]),
                identity=bool(row[5]),
            )
        )

    for row in conn.execute(_PRIMARY_KEYS).fetchall():
        key = (row[0], row[1])
        if key in tables:
            tables[key]["pk"].append(row[2])

    catalog = Catalog()
    for key, payload in tables.items():
        catalog.tables[key] = Table(
            schema=key[0],
            name=key[1],
            columns=tuple(payload["columns"]),
            pk_columns=tuple(payload["pk"]),
        )

    grouped: dict[tuple, dict] = {}
    for row in conn.cursor(row_factory=dict_row).execute(_FOREIGN_KEYS).fetchall():
        group_key = (
            row["constraint_name"],
            row["child_schema"],
            row["child_table"],
            row["parent_schema"],
            row["parent_table"],
        )
        bucket = grouped.setdefault(
            group_key,
            {"child": [], "parent": []},
        )
        bucket["child"].append(row["child_column"])
        bucket["parent"].append(row["parent_column"])

    for group_key, columns in grouped.items():
        name, child_schema, child_table, parent_schema, parent_table = group_key
        catalog.foreign_keys.append(
            ForeignKey(
                name=name,
                child_schema=child_schema,
                child_table=child_table,
                child_columns=tuple(columns["child"]),
                parent_schema=parent_schema,
                parent_table=parent_table,
                parent_columns=tuple(columns["parent"]),
            )
        )
    return catalog
