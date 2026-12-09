"""Turns a Blueprint into CREATE TABLE / ALTER TABLE statements for each database."""

from __future__ import annotations

from typing import Any

from venomorm.schema.blueprint import Blueprint, ColumnDefinition, ForeignKeyDefinition, IndexDefinition


class SchemaGrammar:
    quoteCharacter = '"'
    supportsDropColumn = True
    modifiers = ("Unsigned", "Nullable", "Default", "Increment", "Comment")

    # Wrapping ---------------------------------------------------------------------

    def wrap(this, value: str) -> str:
        if value == "*":
            return value
        quote = this.quoteCharacter
        return quote + value.replace(quote, quote + quote) + quote

    def wrapTable(this, table: str) -> str:
        return this.wrap(table)

    def columnize(this, columns: list[str]) -> str:
        return ", ".join(this.wrap(column) for column in columns)

    def literal(this, value: Any) -> str:
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "1" if value else "0"
        if isinstance(value, (int, float)):
            return str(value)
        return "'" + str(value).replace("'", "''") + "'"

    # Create ----------------------------------------------------------------------------

    def compileCreate(this, blueprint: Blueprint) -> list[str]:
        definitions = [this.compileColumn(column) for column in blueprint.columns]
        definitions.extend(this.inlineKeys(blueprint))
        create = "create temporary table" if blueprint.isTemporary else "create table"
        statements = [f"{create} {this.wrapTable(blueprint.table)} ({', '.join(definitions)})" + this.tableOptions(blueprint)]
        statements.extend(this.compileIndexes(blueprint))
        return statements

    def tableOptions(this, blueprint: Blueprint) -> str:
        return ""

    def inlineKeys(this, blueprint: Blueprint) -> list[str]:
        """Keys that must live inside CREATE TABLE: composite primary keys and foreign keys."""
        parts = []
        for index in blueprint.indexes:
            if index.indexType == "primary":
                parts.append(f"primary key ({this.columnize(index.columns)})")
        for foreign in blueprint.foreignKeys:
            parts.append(this.compileForeignInline(foreign))
        return parts

    def compileForeignInline(this, foreign: ForeignKeyDefinition) -> str:
        sql = (f"constraint {this.wrap(foreign.name())} foreign key ({this.columnize(foreign.columns)}) "
               f"references {this.wrapTable(foreign.referencedTable or '')} ({this.columnize(foreign.referencedColumns)})")
        if foreign.onDeleteAction:
            sql += f" on delete {foreign.onDeleteAction}"
        if foreign.onUpdateAction:
            sql += f" on update {foreign.onUpdateAction}"
        return sql

    def compileIndexes(this, blueprint: Blueprint) -> list[str]:
        statements = []
        for index in blueprint.indexes:
            if index.indexType == "unique":
                statements.append(f"create unique index {this.wrap(index.indexName)} on {this.wrapTable(blueprint.table)} ({this.columnize(index.columns)})")
            elif index.indexType == "index":
                statements.append(f"create index {this.wrap(index.indexName)} on {this.wrapTable(blueprint.table)} ({this.columnize(index.columns)})")
        return statements

    # Alter -----------------------------------------------------------------------------

    def compileAlter(this, blueprint: Blueprint) -> list[str]:
        table = this.wrapTable(blueprint.table)
        statements: list[str] = []
        for column in blueprint.columns:
            if column.isChange:
                statements.extend(this.compileChangeColumn(blueprint, column))
            else:
                statements.append(f"alter table {table} add column {this.compileColumn(column)}")
        for foreign in blueprint.foreignKeys:
            statements.extend(this.compileAddForeign(blueprint, foreign))
        statements.extend(this.compileIndexes(blueprint))
        for index in blueprint.indexes:
            if index.indexType == "primary":
                statements.append(f"alter table {table} add primary key ({this.columnize(index.columns)})")
        for command in blueprint.commands:
            handler = getattr(this, "compile" + command.name[:1].upper() + command.name[1:])
            statements.extend(handler(blueprint, **command.parameters))
        return statements

    def compileChangeColumn(this, blueprint: Blueprint, column: ColumnDefinition) -> list[str]:
        return [f"alter table {this.wrapTable(blueprint.table)} modify {this.compileColumn(column)}"]

    def compileAddForeign(this, blueprint: Blueprint, foreign: ForeignKeyDefinition) -> list[str]:
        return [f"alter table {this.wrapTable(blueprint.table)} add {this.compileForeignInline(foreign)}"]

    def compileDropColumn(this, blueprint: Blueprint, columns: list[str]) -> list[str]:
        return [f"alter table {this.wrapTable(blueprint.table)} drop column {this.wrap(column)}" for column in columns]

    def compileRenameColumn(this, blueprint: Blueprint, fromName: str, toName: str) -> list[str]:
        return [f"alter table {this.wrapTable(blueprint.table)} rename column {this.wrap(fromName)} to {this.wrap(toName)}"]

    def compileDropIndex(this, blueprint: Blueprint, indexName: str) -> list[str]:
        return [f"drop index {this.wrap(indexName)}"]

    def compileDropPrimary(this, blueprint: Blueprint, indexName: str | None) -> list[str]:
        return [f"alter table {this.wrapTable(blueprint.table)} drop primary key"]

    def compileDropForeign(this, blueprint: Blueprint, indexName: str) -> list[str]:
        return [f"alter table {this.wrapTable(blueprint.table)} drop constraint {this.wrap(indexName)}"]

    def compileRename(this, blueprint: Blueprint, toName: str) -> list[str]:
        return [f"alter table {this.wrapTable(blueprint.table)} rename to {this.wrapTable(toName)}"]

    # Drop ------------------------------------------------------------------------------

    def compileDrop(this, table: str) -> str:
        return f"drop table {this.wrapTable(table)}"

    def compileDropIfExists(this, table: str) -> str:
        return f"drop table if exists {this.wrapTable(table)}"

    # Columns -----------------------------------------------------------------------------

    def compileColumn(this, column: ColumnDefinition) -> str:
        typeMethod = getattr(this, "type" + column.columnType[:1].upper() + column.columnType[1:])
        sql = f"{this.wrap(column.name)} {typeMethod(column)}"
        for modifier in this.modifiers:
            sql += getattr(this, "modify" + modifier)(column)
        return sql

    def modifyUnsigned(this, column: ColumnDefinition) -> str:
        return ""

    def modifyNullable(this, column: ColumnDefinition) -> str:
        return " null" if column.isNullable else " not null"

    def modifyDefault(this, column: ColumnDefinition) -> str:
        if column.useCurrentDefault:
            return " default CURRENT_TIMESTAMP"
        if column.hasDefault():
            return f" default {this.literal(column.defaultValue)}"
        return ""

    def modifyIncrement(this, column: ColumnDefinition) -> str:
        return ""

    def modifyComment(this, column: ColumnDefinition) -> str:
        return ""

    # Types every grammar shares unless overridden
    def typeString(this, column): return f"varchar({column.parameters.get('length', 255)})"
    def typeChar(this, column): return f"char({column.parameters.get('length', 255)})"
    def typeText(this, column): return "text"
    def typeMediumText(this, column): return "text"
    def typeLongText(this, column): return "text"
    def typeInteger(this, column): return "integer"
    def typeTinyInteger(this, column): return "tinyint"
    def typeSmallInteger(this, column): return "smallint"
    def typeMediumInteger(this, column): return "mediumint"
    def typeBigInteger(this, column): return "bigint"
    def typeFloat(this, column): return "float"
    def typeDouble(this, column): return "double precision"
    def typeDecimal(this, column): return f"decimal({column.parameters.get('total', 8)}, {column.parameters.get('places', 2)})"
    def typeBoolean(this, column): return "boolean"
    def typeEnum(this, column): return f"varchar(255) check ({this.wrap(column.name)} in ({', '.join(this.literal(value) for value in column.parameters['allowed'])}))"
    def typeJson(this, column): return "json"
    def typeJsonb(this, column): return "json"
    def typeDate(this, column): return "date"
    def typeDateTime(this, column): return "datetime"
    def typeTime(this, column): return "time"
    def typeTimestamp(this, column): return "timestamp"
    def typeYear(this, column): return "integer"
    def typeBinary(this, column): return "blob"
    def typeUuid(this, column): return "char(36)"


class SQLiteSchemaGrammar(SchemaGrammar):
    """SQLite: autoincrement needs `integer primary key autoincrement`, and ALTER is limited."""

    def compileColumn(this, column: ColumnDefinition) -> str:
        if column.isAutoIncrement:
            return f"{this.wrap(column.name)} integer primary key autoincrement not null"
        return super().compileColumn(column)

    def inlineKeys(this, blueprint: Blueprint) -> list[str]:
        parts = super().inlineKeys(blueprint)
        if any(column.isAutoIncrement for column in blueprint.columns):
            parts = [part for part in parts if not part.startswith("primary key")]
        return parts

    def compileAddForeign(this, blueprint, foreign):
        return []  # SQLite cannot add a foreign key after the table exists; it is silently skipped as Laravel does

    def compileChangeColumn(this, blueprint, column):
        raise NotImplementedError("SQLite cannot change a column in place. Create a new column, copy the data, then drop the old one.")

    def compileDropPrimary(this, blueprint, indexName):
        raise NotImplementedError("SQLite cannot drop a primary key.")

    def compileDropForeign(this, blueprint, indexName):
        return []

    def typeString(this, column): return "varchar"
    def typeChar(this, column): return "varchar"
    def typeTinyInteger(this, column): return "integer"
    def typeSmallInteger(this, column): return "integer"
    def typeMediumInteger(this, column): return "integer"
    def typeBigInteger(this, column): return "integer"
    def typeDecimal(this, column): return "numeric"
    def typeBoolean(this, column): return "tinyint(1)"
    def typeJson(this, column): return "text"
    def typeJsonb(this, column): return "text"
    def typeTimestamp(this, column): return "datetime"
    def typeUuid(this, column): return "varchar"
    def typeEnum(this, column): return f"varchar check ({this.wrap(column.name)} in ({', '.join(this.literal(value) for value in column.parameters['allowed'])}))"


class MySQLSchemaGrammar(SchemaGrammar):
    quoteCharacter = "`"
    modifiers = ("Unsigned", "Nullable", "Default", "OnUpdate", "Increment", "Comment", "After", "First")

    def modifyAfter(this, column):
        return f" after {this.wrap(column.afterColumn)}" if column.afterColumn else ""

    def modifyFirst(this, column):
        return " first" if column.isFirst else ""

    def tableOptions(this, blueprint: Blueprint) -> str:
        options = ""
        if blueprint.engineName:
            options += f" engine = {blueprint.engineName}"
        if blueprint.charsetName:
            options += f" default character set {blueprint.charsetName}"
        if blueprint.collationName:
            options += f" collate '{blueprint.collationName}'"
        if blueprint.commentText:
            options += f" comment = {this.literal(blueprint.commentText)}"
        return options

    def compileIndexes(this, blueprint: Blueprint) -> list[str]:
        statements = []
        table = this.wrapTable(blueprint.table)
        for index in blueprint.indexes:
            if index.indexType == "unique":
                statements.append(f"alter table {table} add unique {this.wrap(index.indexName)} ({this.columnize(index.columns)})")
            elif index.indexType == "index":
                statements.append(f"alter table {table} add index {this.wrap(index.indexName)} ({this.columnize(index.columns)})")
        return statements

    def compileDropIndex(this, blueprint, indexName):
        return [f"alter table {this.wrapTable(blueprint.table)} drop index {this.wrap(indexName)}"]

    def compileDropForeign(this, blueprint, indexName):
        return [f"alter table {this.wrapTable(blueprint.table)} drop foreign key {this.wrap(indexName)}"]

    def compileDropIfExists(this, table: str) -> str:
        return f"drop table if exists {this.wrapTable(table)}"

    def modifyUnsigned(this, column):
        return " unsigned" if column.isUnsigned else ""

    def modifyIncrement(this, column):
        return " auto_increment primary key" if column.isAutoIncrement else ""

    def modifyOnUpdate(this, column):
        return " on update CURRENT_TIMESTAMP" if column.useCurrentOnUpdateFlag else ""

    def modifyComment(this, column):
        return f" comment {this.literal(column.commentText)}" if column.commentText else ""

    def typeMediumText(this, column): return "mediumtext"
    def typeLongText(this, column): return "longtext"
    def typeInteger(this, column): return "int"
    def typeDouble(this, column): return "double"
    def typeBoolean(this, column): return "tinyint(1)"
    def typeEnum(this, column): return f"enum({', '.join(this.literal(value) for value in column.parameters['allowed'])})"
    def typeDateTime(this, column):
        precision = column.parameters.get("precision", 0)
        return f"datetime({precision})" if precision else "datetime"
    def typeTimestamp(this, column):
        precision = column.parameters.get("precision", 0)
        return f"timestamp({precision})" if precision else "timestamp"
    def typeYear(this, column): return "year"
    def typeUuid(this, column): return "char(36)"


class PostgresSchemaGrammar(SchemaGrammar):
    modifiers = ("Nullable", "Default", "Increment")

    def compileColumn(this, column: ColumnDefinition) -> str:
        if column.isAutoIncrement:
            serial = "bigserial" if column.columnType == "bigInteger" else "serial"
            return f"{this.wrap(column.name)} {serial} primary key not null"
        return super().compileColumn(column)

    def inlineKeys(this, blueprint: Blueprint) -> list[str]:
        parts = super().inlineKeys(blueprint)
        if any(column.isAutoIncrement for column in blueprint.columns):
            parts = [part for part in parts if not part.startswith("primary key")]
        return parts

    def compileChangeColumn(this, blueprint, column):
        table = this.wrapTable(blueprint.table)
        name = this.wrap(column.name)
        typeMethod = getattr(this, "type" + column.columnType[:1].upper() + column.columnType[1:])
        statements = [f"alter table {table} alter column {name} type {typeMethod(column)}"]
        statements.append(f"alter table {table} alter column {name} {'drop' if column.isNullable else 'set'} not null")
        if column.hasDefault():
            statements.append(f"alter table {table} alter column {name} set default {this.literal(column.defaultValue)}")
        return statements

    def compileDropPrimary(this, blueprint, indexName):
        return [f"alter table {this.wrapTable(blueprint.table)} drop constraint {this.wrap(indexName or blueprint.table + '_pkey')}"]

    def literal(this, value: Any) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        return super().literal(value)

    def typeDouble(this, column): return "double precision"
    def typeFloat(this, column): return "real"
    def typeTinyInteger(this, column): return "smallint"
    def typeMediumInteger(this, column): return "integer"
    def typeJsonb(this, column): return "jsonb"
    def typeDateTime(this, column): return "timestamp(0) without time zone"
    def typeTimestamp(this, column): return "timestamp(0) without time zone"
    def typeBinary(this, column): return "bytea"
    def typeUuid(this, column): return "uuid"
    def typeYear(this, column): return "integer"


def grammarFor(driver: str) -> SchemaGrammar:
    if driver == "sqlite":
        return SQLiteSchemaGrammar()
    if driver in ("mysql", "mariadb"):
        return MySQLSchemaGrammar()
    if driver in ("pgsql", "postgres", "postgresql"):
        return PostgresSchemaGrammar()
    raise ValueError(f"No schema grammar for the [{driver}] driver.")
