import datetime as dt
import json
import math
import uuid
from decimal import Decimal


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def qualify(schema: str, table: str) -> str:
    return f"{quote_ident(schema)}.{quote_ident(table)}"


def quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def literal(value: object, type_name: str = "text") -> str:
    """Render a Python value as a SQL literal for a PostgreSQL type name."""
    if value is None:
        return "NULL"

    base = type_name.lower().strip()
    if base.endswith("[]"):
        if isinstance(value, (bytes, memoryview, str)):
            return quote_literal(str(value))
        inner = type_name[:-2].strip()
        items = ", ".join(literal(item, inner) for item in value)
        return f"ARRAY[{items}]::{base}"

    if base in {"json", "jsonb"}:
        if isinstance(value, str):
            encoded = value
        else:
            encoded = json.dumps(value, default=str)
        return quote_literal(encoded) + f"::{base}"

    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "'NaN'::float8"
        if math.isinf(value):
            sign = "-" if value < 0 else ""
            return f"'{sign}Infinity'::float8"
        return repr(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, uuid.UUID):
        return quote_literal(str(value))
    if isinstance(value, dt.datetime):
        return quote_literal(value.isoformat())
    if isinstance(value, dt.date):
        return quote_literal(value.isoformat())
    if isinstance(value, dt.time):
        return quote_literal(value.isoformat())
    if isinstance(value, (bytes, memoryview)):
        return "'\\x" + bytes(value).hex() + "'::bytea"
    if isinstance(value, str):
        return quote_literal(value)
    if isinstance(value, (dict, list)):
        return quote_literal(json.dumps(value, default=str)) + "::jsonb"
    return quote_literal(str(value))


def _dollar_tag(script: str, index: int) -> str | None:
    if script[index] != "$":
        return None
    cursor = index + 1
    while cursor < len(script) and (script[cursor].isalnum() or script[cursor] == "_"):
        cursor += 1
    if cursor < len(script) and script[cursor] == "$":
        return script[index : cursor + 1]
    return None


def split_sql(script: str) -> list[str]:
    """Split a script on semicolons that are not inside quotes, comments, or dollar bodies."""
    statements: list[str] = []
    buffer: list[str] = []
    index = 0
    length = len(script)
    dollar: str | None = None
    in_single = False
    in_line = False
    in_block = False

    while index < length:
        char = script[index]
        nxt = script[index + 1] if index + 1 < length else ""

        if in_line:
            buffer.append(char)
            if char == "\n":
                in_line = False
            index += 1
            continue
        if in_block:
            buffer.append(char)
            if char == "*" and nxt == "/":
                buffer.append(nxt)
                index += 2
                in_block = False
                continue
            index += 1
            continue
        if dollar is not None:
            if script.startswith(dollar, index):
                buffer.append(dollar)
                index += len(dollar)
                dollar = None
                continue
            buffer.append(char)
            index += 1
            continue
        if in_single:
            buffer.append(char)
            if char == "'":
                if nxt == "'":
                    buffer.append(nxt)
                    index += 2
                    continue
                in_single = False
            index += 1
            continue
        if char == "-" and nxt == "-":
            buffer.append("--")
            index += 2
            in_line = True
            continue
        if char == "/" and nxt == "*":
            buffer.append("/*")
            index += 2
            in_block = True
            continue
        if char == "'":
            in_single = True
            buffer.append(char)
            index += 1
            continue
        if char == "$":
            tag = _dollar_tag(script, index)
            if tag:
                dollar = tag
                buffer.append(tag)
                index += len(tag)
                continue
        if char == ";":
            text = "".join(buffer).strip()
            if text:
                statements.append(text)
            buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1

    tail = "".join(buffer).strip()
    if tail:
        statements.append(tail)
    return statements


def is_foreign_key_statement(statement: str) -> bool:
    compact = " ".join(statement.split()).upper()
    if "FOREIGN KEY" not in compact:
        return False
    return "ADD CONSTRAINT" in compact or "ADD FOREIGN KEY" in compact


def split_foreign_keys(script: str) -> tuple[str, str]:
    """Keep foreign keys out of the pre-data section so cyclic references can load."""
    pre: list[str] = []
    post: list[str] = []
    for statement in split_sql(script):
        target = post if is_foreign_key_statement(statement) else pre
        target.append(statement + ";")
    return "\n".join(pre), "\n".join(post)


def strip_psql_meta(script: str) -> str:
    """Drop psql directives such as \\restrict that newer pg_dump releases emit."""
    kept = [line for line in script.splitlines() if not line.lstrip().startswith("\\")]
    return "\n".join(kept).strip() + "\n"
