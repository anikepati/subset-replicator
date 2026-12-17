import subprocess

import pytest

from engine import SubsetResult, extract_schema
from engine.exporter import build_restore_sql
from engine.ordering import insertion_order
from engine.sqlutil import literal, split_sql


def test_extract_schema_requires_dsn():
    with pytest.raises(ValueError):
        extract_schema("   ")


def test_pg_dump_keeps_password_out_of_argv(monkeypatch):
    captured: dict = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["env"] = kwargs["env"]

        class Result:
            returncode = 0
            stdout = "\\restrict secret-token\nCREATE TABLE public.t (id integer);\n"
            stderr = ""

        return Result()

    monkeypatch.setattr(subprocess, "run", fake_run)
    ddl = extract_schema("postgresql://user:s3cret@db.internal:5432/app")
    assert "--schema-only" in captured["cmd"]
    assert "s3cret" not in " ".join(captured["cmd"])
    assert captured["env"]["PGPASSWORD"] == "s3cret"
    assert captured["env"]["PGDATABASE"] == "app"
    assert "s3cret" not in ddl
    assert "restrict" not in ddl
    assert "CREATE TABLE" in ddl


def test_create_subset_rejects_bad_limit(monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("pg_dump should not run when limit is invalid")

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(ValueError):
        from engine import create_subset

        create_subset("postgresql://db/app", "users", [], 0)


def test_restore_sql_loads_rows_before_foreign_keys():
    result = SubsetResult(
        schema_ddl=(
            "CREATE TABLE public.t (id integer);\n"
            "ALTER TABLE ONLY public.t ADD CONSTRAINT t_fkey "
            "FOREIGN KEY (id) REFERENCES public.p(id);\n"
        ),
        data_sql="INSERT INTO public.t (id) VALUES (1);\n",
        tables_in_order=["public.t"],
        row_counts={"public.t": 1},
    )
    script = build_restore_sql(result)
    assert script.index("CREATE TABLE") < script.index("INSERT INTO")
    assert script.index("INSERT INTO") < script.index("FOREIGN KEY")
    assert script.strip().startswith("BEGIN;")
    assert script.strip().endswith("COMMIT;")


def test_split_sql_ignores_semicolons_inside_function_bodies():
    script = (
        "CREATE TABLE t (id int);\n"
        "CREATE FUNCTION f() RETURNS int AS $$\n"
        "BEGIN\n"
        "  RETURN 1;\n"
        "END;\n"
        "$$ LANGUAGE plpgsql;\n"
    )
    parts = split_sql(script)
    assert len(parts) == 2
    assert "RETURN 1" in parts[1]


def test_literals_are_quoted():
    assert literal(None, "integer") == "NULL"
    assert literal(True, "boolean") == "TRUE"
    assert literal("a'b", "text") == "'a''b'"


def test_insertion_order_is_parents_then_children():
    customers = ("public", "customers")
    orders = ("public", "orders")
    items = ("public", "items")
    ordered = insertion_order(
        {customers, orders, items},
        {
            customers: set(),
            orders: {customers},
            items: {orders},
        },
    )
    assert ordered == [customers, orders, items]


def test_insertion_order_keeps_cycles():
    left = ("public", "a")
    right = ("public", "b")
    ordered = insertion_order({left, right}, {left: {right}, right: {left}})
    assert set(ordered) == {left, right}
