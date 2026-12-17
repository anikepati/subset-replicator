from dataclasses import dataclass, field


@dataclass
class SubsetResult:
    """Schema DDL plus a referentially intact data script."""

    schema_ddl: str
    data_sql: str
    tables_in_order: list[str] = field(default_factory=list)
    row_counts: dict[str, int] = field(default_factory=dict)
