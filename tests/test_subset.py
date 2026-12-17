import os

import pytest

from engine import apply_to_target, create_subset
from engine.dsn import connect, parse_dsn
from engine.schema_extractor import pg_dump_binary
from engine.sqlutil import quote_ident, split_sql

FIXTURE_SQL = """
CREATE TABLE customers (
    id integer PRIMARY KEY,
    name text NOT NULL
);
CREATE TABLE products (
    id integer PRIMARY KEY,
    sku text NOT NULL
);
CREATE TABLE orders (
    id integer PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES customers(id)
);
CREATE TABLE order_items (
    id integer PRIMARY KEY,
    order_id integer NOT NULL REFERENCES orders(id),
    product_id integer NOT NULL REFERENCES products(id),
    qty integer NOT NULL
);
CREATE TABLE employees (
    id integer PRIMARY KEY,
    name text NOT NULL,
    manager_id integer REFERENCES employees(id)
);
CREATE TABLE notes (
    id integer PRIMARY KEY,
    body text NOT NULL
);
CREATE SEQUENCE extra_seq;
CREATE VIEW customer_names AS SELECT id, name FROM customers;
CREATE FUNCTION customer_count() RETURNS bigint
LANGUAGE sql AS $$ SELECT count(*) FROM customers $$;
CREATE FUNCTION name_like_a(needle text) RETURNS boolean
LANGUAGE sql AS $$ SELECT needle LIKE '%a%' $$;

INSERT INTO customers VALUES (1, 'Ann'), (2, 'Bob');
INSERT INTO products VALUES (10, 'widget'), (20, 'gadget');
INSERT INTO orders VALUES (100, 1), (200, 2);
INSERT INTO order_items VALUES
    (1000, 100, 10, 1),
    (1001, 100, 20, 2),
    (1002, 200, 10, 1);
INSERT INTO employees VALUES (1, 'Ada', 2), (2, 'Grace', 1);
INSERT INTO notes VALUES (1, 'alpha'), (2, 'beta'), (3, 'gamma');
"""


def _database_url(name: str) -> str:
    admin = os.environ["DATABASE_URL"]
    target = parse_dsn(admin)
    auth = target.user
    if target.password:
        auth = f"{target.user}:{target.password}"
    return f"postgresql://{auth}@{target.host}:{target.port}/{name}"


def _ensure_database(name: str) -> str:
    admin = os.environ["DATABASE_URL"]
    with connect(admin) as conn:
        conn.autocommit = True
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if exists is None:
            conn.execute(f"CREATE DATABASE {quote_ident(name)}")
    return _database_url(name)


def _reset_public(dsn: str, sql: str | None = None) -> None:
    with connect(dsn) as conn:
        conn.autocommit = True
        conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
        conn.execute("CREATE SCHEMA public")
        if sql:
            for statement in split_sql(sql):
                conn.execute(statement.replace("%", "%%"))


@pytest.fixture(scope="module")
def source_dsn(require_postgres):
    try:
        pg_dump_binary()
    except FileNotFoundError as exc:
        pytest.skip(str(exc))
    dsn = _ensure_database("source_subset")
    _reset_public(dsn, FIXTURE_SQL)
    return dsn


@pytest.fixture
def mini_dsn(require_postgres):
    dsn = _ensure_database("mini_subset")
    _reset_public(dsn)
    return dsn


def test_schema_dump_includes_views_functions_and_sequences(source_dsn):
    from engine import extract_schema

    ddl = extract_schema(source_dsn)
    assert "CREATE TABLE" in ddl
    assert "customer_names" in ddl
    assert "customer_count" in ddl
    assert "extra_seq" in ddl
    assert "name_like_a" in ddl


def test_explicit_seed_closes_the_graph_and_stops_on_cycles(source_dsn):
    result = create_subset(source_dsn, "orders", [100], None)
    assert "public.notes" not in result.row_counts
    assert result.row_counts["public.orders"] == 2
    assert result.row_counts["public.customers"] == 2
    assert result.row_counts["public.products"] == 2
    assert result.row_counts["public.order_items"] == 3
    assert result.tables_in_order.index("public.customers") < result.tables_in_order.index("public.orders")
    assert result.tables_in_order.index("public.orders") < result.tables_in_order.index("public.order_items")

    employees = create_subset(source_dsn, "public.employees", [1], None)
    assert employees.row_counts == {"public.employees": 2}
    assert employees.data_sql.count("INSERT INTO") == 2


def test_limit_samples_the_seed_table(source_dsn):
    result = create_subset(source_dsn, "notes", [], 1)
    assert result.row_counts == {"public.notes": 1}
    assert "alpha" in result.data_sql


def test_apply_round_trip(source_dsn, mini_dsn):
    result = create_subset(source_dsn, "orders", [100], None)
    apply_to_target(result, mini_dsn)
    with connect(mini_dsn) as conn:
        orders = conn.execute("SELECT count(*) FROM orders").fetchone()[0]
        items = conn.execute("SELECT count(*) FROM order_items").fetchone()[0]
        liked = conn.execute("SELECT name_like_a('ann')").fetchone()[0]
    assert orders == 2
    assert items == 3
    assert liked is True
