"""The Schema facade.

    with Schema.create('posts') as table:
        table.id()
        table.string('title')

    with Schema.table('posts') as table:
        table.string('slug').nullable()

    Schema.dropIfExists('posts')
    Schema.hasTable('posts')
    Schema.hasColumn('posts', 'slug')

A callback style also works for people porting Laravel code directly:

    Schema.create('posts', lambda table: (table.id(), table.string('title')))
"""

from __future__ import annotations

from typing import Any, Callable

from venomorm.schema.blueprint import Blueprint
from venomorm.schema.grammar import SchemaGrammar, grammarFor


class SchemaBuilder:
    def __init__(this, connection: Any) -> None:
        this.connection = connection
        this.grammar: SchemaGrammar = grammarFor(connection.driver)

    def create(this, table: str, callback: Callable[[Blueprint], Any] | None = None) -> Blueprint:
        blueprint = Blueprint(table, creating=True)
        blueprint._builder = this
        if callback is not None:
            callback(blueprint)
            this.build(blueprint)
        return blueprint

    def table(this, table: str, callback: Callable[[Blueprint], Any] | None = None) -> Blueprint:
        blueprint = Blueprint(table, creating=False)
        blueprint._builder = this
        if callback is not None:
            callback(blueprint)
            this.build(blueprint)
        return blueprint

    def build(this, blueprint: Blueprint) -> None:
        statements = this.grammar.compileCreate(blueprint) if blueprint.creating else this.grammar.compileAlter(blueprint)
        for sql in statements:
            this.connection.statement(sql)
        _schemaChanged()

    def toSql(this, blueprint: Blueprint) -> list[str]:
        return this.grammar.compileCreate(blueprint) if blueprint.creating else this.grammar.compileAlter(blueprint)

    def drop(this, table: str) -> None:
        this.connection.statement(this.grammar.compileDrop(table))
        _schemaChanged()

    def dropIfExists(this, table: str) -> None:
        this.connection.statement(this.grammar.compileDropIfExists(table))
        _schemaChanged()

    def dropAllTables(this) -> None:
        tables = this.getTables()
        if not tables:
            return
        if this.connection.driver == "sqlite":
            this.connection.statement("pragma foreign_keys = off")
            for table in tables:
                this.connection.statement(this.grammar.compileDrop(table))
            this.connection.statement("pragma foreign_keys = on")
        elif this.connection.driver in ("mysql", "mariadb"):
            this.connection.statement("set foreign_key_checks = 0")
            for table in tables:
                this.connection.statement(this.grammar.compileDrop(table))
            this.connection.statement("set foreign_key_checks = 1")
        else:
            for table in tables:
                this.connection.statement(f"drop table if exists {this.grammar.wrapTable(table)} cascade")

    def rename(this, fromName: str, toName: str) -> None:
        blueprint = Blueprint(fromName)
        blueprint.rename(toName)
        this.build(blueprint)

    def hasTable(this, table: str) -> bool:
        return table in this.getTables()

    def hasColumn(this, table: str, column: str) -> bool:
        return column in this.getColumnListing(table)

    def hasColumns(this, table: str, columns: list[str]) -> bool:
        existing = set(this.getColumnListing(table))
        return all(column in existing for column in columns)

    def getTables(this) -> list[str]:
        driver = this.connection.driver
        if driver == "sqlite":
            rows = this.connection.select("select name from sqlite_master where type = 'table' and name not like 'sqlite_%' order by name")
            return [row["name"] for row in rows]
        if driver in ("mysql", "mariadb"):
            rows = this.connection.select("select table_name as name from information_schema.tables where table_schema = database() and table_type = 'BASE TABLE' order by table_name")
            return [row["name"] for row in rows]
        rows = this.connection.select("select tablename as name from pg_catalog.pg_tables where schemaname = current_schema() order by tablename")
        return [row["name"] for row in rows]

    def getColumnTypes(this, table: str) -> dict[str, str]:
        """Each column's declared type, lower case: {'id': 'integer', 'published': 'tinyint(1)', ...}."""
        driver = this.connection.driver
        if driver == "sqlite":
            rows = this.connection.select(f"pragma table_info({this.grammar.wrapTable(table)})")
            return {row["name"]: str(row["type"] or "").lower() for row in rows}
        if driver in ("mysql", "mariadb"):
            rows = this.connection.select(
                "select column_name as name, column_type as type from information_schema.columns "
                "where table_schema = database() and table_name = %s order by ordinal_position", [table])
            return {row["name"]: str(row["type"]).lower() for row in rows}
        rows = this.connection.select(
            "select column_name as name, data_type as type from information_schema.columns "
            "where table_schema = current_schema() and table_name = %s order by ordinal_position", [table])
        return {row["name"]: str(row["type"]).lower() for row in rows}

    def getColumns(this, table: str) -> list[dict[str, Any]]:
        """Each column with its type and whether it takes NULL:
        [{'name': 'id', 'type': 'integer', 'nullable': False}, {'name': 'body', 'type': 'text', 'nullable': True}]."""
        driver = this.connection.driver
        if driver == "sqlite":
            rows = this.connection.select(f"pragma table_info({this.grammar.wrapTable(table)})")
            return [{"name": row["name"], "type": str(row["type"] or "").lower(),
                     "nullable": not row["notnull"] and not row["pk"]} for row in rows]
        if driver in ("mysql", "mariadb"):
            rows = this.connection.select(
                "select column_name as name, column_type as type, is_nullable as nullable from information_schema.columns "
                "where table_schema = database() and table_name = %s order by ordinal_position", [table])
        else:
            rows = this.connection.select(
                "select column_name as name, data_type as type, is_nullable as nullable from information_schema.columns "
                "where table_schema = current_schema() and table_name = %s order by ordinal_position", [table])
        return [{"name": row["name"], "type": str(row["type"]).lower(), "nullable": str(row["nullable"]).upper() == "YES"}
                for row in rows]

    def getColumnListing(this, table: str) -> list[str]:
        driver = this.connection.driver
        if driver == "sqlite":
            rows = this.connection.select(f"pragma table_info({this.grammar.wrapTable(table)})")
            return [row["name"] for row in rows]
        if driver in ("mysql", "mariadb"):
            rows = this.connection.select(
                "select column_name as name from information_schema.columns where table_schema = database() and table_name = %s order by ordinal_position", [table])
            return [row["name"] for row in rows]
        rows = this.connection.select(
            "select column_name as name from information_schema.columns where table_schema = current_schema() and table_name = %s order by ordinal_position", [table])
        return [row["name"] for row in rows]

    def disableForeignKeyConstraints(this) -> None:
        driver = this.connection.driver
        if driver == "sqlite":
            this.connection.statement("pragma foreign_keys = off")
        elif driver in ("mysql", "mariadb"):
            this.connection.statement("set foreign_key_checks = 0")
        else:
            this.connection.statement("set constraints all deferred")

    def enableForeignKeyConstraints(this) -> None:
        driver = this.connection.driver
        if driver == "sqlite":
            this.connection.statement("pragma foreign_keys = on")
        elif driver in ("mysql", "mariadb"):
            this.connection.statement("set foreign_key_checks = 1")
        else:
            this.connection.statement("set constraints all immediate")


def _schemaChanged() -> None:
    """A table was created, changed or dropped: models read their columns again."""
    from venomorm.model import flushColumnCache

    flushColumnCache()


class _SchemaFacade:
    """`Schema.create(...)` on the default connection; `Schema.connection('pgsql').create(...)` on another."""

    def connection(this, name: str | None = None) -> SchemaBuilder:
        from venomorm.connection import DB

        return DB.connection(name).getSchemaBuilder()

    def __getattr__(this, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(this.connection(), name)


Schema = _SchemaFacade()
