TableName = tuple[str, str]


def insertion_order(tables: set[TableName], dependencies: dict[TableName, set[TableName]]) -> list[TableName]:
    """Parents before children. Cyclic groups are appended in name order after the DAG."""
    pending = {table: set(dependencies.get(table, ())) for table in tables}
    ready = sorted((table for table, deps in pending.items() if not deps))
    ordered: list[TableName] = []
    while ready:
        table = ready.pop(0)
        ordered.append(table)
        for other, deps in pending.items():
            if table in deps:
                deps.remove(table)
                if not deps and other not in ordered and other not in ready:
                    ready.append(other)
        ready.sort()
    if len(ordered) < len(tables):
        ordered.extend(sorted(set(tables) - set(ordered)))
    return ordered
