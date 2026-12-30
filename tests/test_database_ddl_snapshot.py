"""The audit database schema is pinned: DDL and column options, SQLite and PostgreSQL.

Review B6 of PR #2453 asks for the ORM models in ``core.database`` to be typed with
``Mapped``/``mapped_column`` instead of erasing their types, without changing the
schema. ``Mapped[X]`` without an explicit ``nullable`` turns a column NOT NULL, so a
typing change can silently change the DDL. This test compares the compiled
``CREATE TABLE``/``CREATE INDEX`` for both dialects, and the ORM-side column options
(Python defaults and ``onupdate``, which never reach the DDL), with a reference file
generated from the models before the typing change.

A schema change is a migration decision: update the reference file in the same commit
as the model change, and say so in the pull request.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Column, Table
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import Dialect
from sqlalchemy.schema import CreateIndex, CreateTable

from core.database import Base

_REFERENCE = Path(__file__).parent / "fixtures" / "database_schema_reference.txt"


def _option(value: object) -> str:
    if value is None:
        return "-"
    arg = getattr(value, "arg", value)
    if callable(arg):
        return f"callable:{getattr(arg, '__name__', type(arg).__name__)}"
    return repr(arg)


def _column_line(column: Column[object]) -> str:
    return (
        f"  {column.name}: type={column.type!r} nullable={column.nullable} "
        f"pk={column.primary_key} autoincrement={column.autoincrement!r} "
        f"unique={column.unique} index={column.index} "
        f"default={_option(column.default)} onupdate={_option(column.onupdate)} "
        f"server_default={_option(column.server_default)}"
    )


def _ddl(table: Table, dialect: Dialect) -> list[str]:
    lines = [str(CreateTable(table).compile(dialect=dialect)).strip()]
    for index in sorted(table.indexes, key=lambda i: str(i.name)):
        lines.append(str(CreateIndex(index).compile(dialect=dialect)).strip())
    return lines


def render_schema() -> str:
    """The whole schema as text, in a stable order."""
    metadata = Base.metadata
    tables = sorted(metadata.tables.values(), key=lambda t: t.name)
    out: list[str] = []
    for name, dialect in (
        ("sqlite", sqlite.dialect()),
        ("postgresql", postgresql.dialect()),
    ):
        out.append(f"### dialect {name}")
        for table in tables:
            out.extend(_ddl(table, dialect))
    out.append("### orm column options")
    for table in tables:
        out.append(f"{table.name}:")
        out.extend(_column_line(c) for c in table.columns)
    return "\n".join(out) + "\n"


def test_B6_schema_matches_reference_sqlite_and_postgresql() -> None:
    expected = _REFERENCE.read_text(encoding="utf-8")
    assert render_schema() == expected


def test_B6_reference_covers_every_table_in_both_dialects() -> None:
    """The reference is not empty or partial: every model table is in it, per dialect."""
    text = _REFERENCE.read_text(encoding="utf-8")
    sections = text.split("### ")
    by_name = {s.split("\n", 1)[0]: s for s in sections if s}
    names = sorted(Base.metadata.tables)
    assert len(names) >= 16, names
    for section in ("dialect sqlite", "dialect postgresql"):
        body = by_name[section]
        for name in names:
            assert f"CREATE TABLE {name} (" in body, (section, name)
    for name in names:
        assert f"\n{name}:\n" in by_name["orm column options"], name
