"""Schema dumps: the whole database structure in one SQL file, as Laravel's `schema:dump` writes it.

    database/schema/sqlite-schema.sql

A project with hundreds of migrations can squash them into the dump. When the migrations table does
not exist yet, `migrate` loads the dump first and then runs only the migrations newer than it.

SQLite is read from sqlite_master and MySQL with SHOW CREATE TABLE, both in Python. PostgreSQL uses
pg_dump, which must be on PATH: its catalog is too rich to rebuild by hand without losing details.
Every dump ends with the rows of the migrations table, so the loaded database knows what already ran.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from venomorm.exceptions import VenomORMError


class SchemaDumpError(VenomORMError):
    """The dump could not be written or loaded: a missing pg_dump, or the database said no."""


class SchemaDumper:
    def __init__(this, connection: Any, migrationTable: str = "migrations") -> None:
        this.connection = connection
        this.migrationTable = migrationTable

    # Writing ----------------------------------------------------------------------------------

    def dump(this, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        driver = this.connection.driver
        header = f"-- Schema of the [{this.connection.name}] connection ({driver}), written by VenomORM schema:dump.\n\n"
        if driver == "sqlite":
            body = this.joinStatements(this.sqliteStatements() + this.migrationRows())
        elif driver in ("mysql", "mariadb"):
            body = this.joinStatements(["set foreign_key_checks = 0", *this.mysqlStatements(), *this.migrationRows(),
                                        "set foreign_key_checks = 1"])
        elif driver in ("pgsql", "postgres", "postgresql"):
            body = this.postgresDump() + "\n" + this.joinStatements(this.migrationRows())
        else:
            raise SchemaDumpError(f"schema:dump does not support the [{driver}] driver.")
        path.write_text(header + body, encoding="utf-8", newline="\n")
        return path

    @staticmethod
    def joinStatements(statements: list[str]) -> str:
        return "".join(statement.rstrip().rstrip(";") + ";\n\n" for statement in statements)

    def sqliteStatements(this) -> list[str]:
        rows = this.connection.select(
            "select sql from sqlite_master where sql is not null and name not like 'sqlite_%' "
            "order by case type when 'table' then 0 when 'index' then 1 when 'view' then 2 else 3 end, rowid")
        return [row["sql"] for row in rows]

    def mysqlStatements(this) -> list[str]:
        schema = this.connection.getSchemaBuilder()
        statements = []
        for table in schema.getTableListing():
            row = this.connection.selectOne(f"show create table {schema.grammar.wrapTable(table)}")
            statements.append(re.sub(r"\s+AUTO_INCREMENT=\d+", "", _valueOf(row, "Create Table")))
        for view in schema.getViews():
            row = this.connection.selectOne(f"show create view {schema.grammar.wrapTable(view['name'])}")
            # The definer names a user of this server; the dump must load anywhere
            statements.append(re.sub(r"\s+DEFINER=\S+", "", _valueOf(row, "Create View")))
        return statements

    def postgresDump(this) -> str:
        executable = shutil.which("pg_dump")
        if executable is None:
            raise SchemaDumpError(
                "Dumping a PostgreSQL schema needs pg_dump on PATH. It comes with the PostgreSQL client tools "
                "(apt install postgresql-client, brew install libpq, or the PostgreSQL installer on Windows).")
        config = this.connection.config
        arguments = [executable, "--schema-only", "--no-owner", "--no-acl",
                     "--host", str(config.get("host", "127.0.0.1")), "--port", str(config.get("port", 5432)),
                     "--username", str(config.get("username", "postgres")), "--dbname", str(config.get("database", ""))]
        environment = {**os.environ, "PGPASSWORD": str(config.get("password") or "")}
        result = subprocess.run(arguments, capture_output=True, text=True, env=environment)
        if result.returncode != 0:
            raise SchemaDumpError(f"pg_dump failed: {result.stderr.strip()}")
        return result.stdout

    def migrationRows(this) -> list[str]:
        """The migrations that already ran, without ids so the table's sequence keeps counting."""
        schema = this.connection.getSchemaBuilder()
        if not schema.hasTable(this.migrationTable):
            return []
        grammar = schema.grammar
        table = grammar.wrapTable(this.migrationTable)
        if this.connection.driver in ("pgsql", "postgres", "postgresql"):
            # pg_dump empties search_path, so the table is named with its schema
            table = f"{grammar.wrap(str(this.connection.scalar('select current_schema()')))}.{table}"
        rows = this.connection.select(
            f"select migration, batch from {grammar.wrapTable(this.migrationTable)} order by batch, migration")
        return [f"insert into {table} ({grammar.wrap('migration')}, {grammar.wrap('batch')}) "
                f"values ({grammar.literal(row['migration'])}, {int(row['batch'])})" for row in rows]

    # Loading ----------------------------------------------------------------------------------

    def load(this, path: str | Path) -> None:
        text = Path(path).read_text(encoding="utf-8")
        driver = this.connection.driver
        if driver == "sqlite":
            this.connection.unprepared(text)
        elif driver in ("mysql", "mariadb"):
            for statement in splitStatements(text):
                this.connection.unprepared(statement)
        else:
            # psql meta commands (\restrict and friends) are for psql, not for the server
            script = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("\\"))
            this.connection.unprepared(script)
            searchPath = this.connection.config.get("search_path")
            this.connection.unprepared(f"set search_path to {searchPath}" if searchPath else "reset search_path")
        from venomorm.schema.builder import _schemaChanged

        _schemaChanged()


def splitStatements(text: str) -> list[str]:
    """Split a SQL script on semicolons outside quotes and comments."""
    statements: list[str] = []
    current: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(text):
        character = text[index]
        if quote:
            current.append(character)
            if character == "\\" and quote != "`" and index + 1 < len(text):
                current.append(text[index + 1])
                index += 2
                continue
            if character == quote:
                quote = None
        elif character in ("'", '"', "`"):
            quote = character
            current.append(character)
        elif character == "-" and text.startswith("--", index):
            newline = text.find("\n", index)
            index = len(text) if newline < 0 else newline
            continue
        elif character == "/" and text.startswith("/*", index) and not text.startswith("/*!", index):
            closing = text.find("*/", index + 2)
            index = len(text) if closing < 0 else closing + 2
            continue
        elif character == ";":
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
        else:
            current.append(character)
        index += 1
    statement = "".join(current).strip()
    if statement:
        statements.append(statement)
    return statements


def _valueOf(row: dict[str, Any] | None, key: str) -> str:
    if not row:
        raise SchemaDumpError(f"The database returned nothing for {key}.")
    for name, value in row.items():
        if name.lower() == key.lower():
            return str(value)
    return str(list(row.values())[-1])
