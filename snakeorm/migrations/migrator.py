"""Runs migration files in order and remembers what ran, exactly like Laravel's migrator.

Migration files live in a folder (database/migrations by default), are named
`2024_01_01_000000_create_posts_table.py`, and each defines one Migration subclass.
The `migrations` table records (migration, batch) so rollback undoes the last batch.
"""

from __future__ import annotations

import importlib.util
import inspect
import re
import sys
from pathlib import Path
from typing import Any, Callable

from snakeorm.connection import DB, Connection
from snakeorm.migrations.migration import Migration


class MigrationRepository:
    def __init__(this, connection: Connection, table: str = "migrations") -> None:
        this.connection = connection
        this.table = table

    def createRepository(this) -> None:
        schema = this.connection.getSchemaBuilder()
        if schema.hasTable(this.table):
            return
        blueprint = schema.create(this.table)
        blueprint.increments("id")
        blueprint.string("migration")
        blueprint.integer("batch")
        schema.build(blueprint)

    def repositoryExists(this) -> bool:
        return this.connection.getSchemaBuilder().hasTable(this.table)

    def getRan(this) -> list[str]:
        return [row["migration"] for row in this.connection.table(this.table).orderBy("batch").orderBy("migration").get()]

    def getMigrationBatches(this) -> dict[str, int]:
        return {row["migration"]: row["batch"] for row in this.connection.table(this.table).orderBy("batch").orderBy("migration").get()}

    def getLast(this) -> list[dict[str, Any]]:
        batch = this.getLastBatchNumber()
        return list(this.connection.table(this.table).where("batch", batch).orderBy("migration", "desc").get())

    def getMigrations(this, steps: int) -> list[dict[str, Any]]:
        return list(this.connection.table(this.table).where("batch", ">=", 1).orderBy("batch", "desc").orderBy("migration", "desc").limit(steps).get())

    def log(this, name: str, batch: int) -> None:
        this.connection.table(this.table).insert({"migration": name, "batch": batch})

    def delete(this, name: str) -> None:
        this.connection.table(this.table).where("migration", name).delete()

    def getNextBatchNumber(this) -> int:
        return this.getLastBatchNumber() + 1

    def getLastBatchNumber(this) -> int:
        return int(this.connection.table(this.table).max("batch") or 0)

    def deleteRepository(this) -> None:
        this.connection.getSchemaBuilder().dropIfExists(this.table)


class Migrator:
    def __init__(this, paths: list[str | Path] | str | Path, connectionName: str | None = None,
                 output: Callable[[str], Any] | None = None, table: str = "migrations") -> None:
        this.paths = [Path(path) for path in ([paths] if isinstance(paths, (str, Path)) else paths)]
        this.connectionName = connectionName
        this.connection = DB.connection(connectionName)
        this.repository = MigrationRepository(this.connection, table)
        this.output = output or (lambda line: None)

    # Discovery -----------------------------------------------------------------------

    def getMigrationFiles(this) -> dict[str, Path]:
        files: dict[str, Path] = {}
        for folder in this.paths:
            if not folder.exists():
                continue
            for file in folder.glob("*.py"):
                if file.name.startswith("_"):
                    continue
                files[file.stem] = file
        return dict(sorted(files.items()))

    def resolve(this, name: str, file: Path) -> Migration:
        moduleName = f"snakeorm_migration_{re.sub(r'[^0-9A-Za-z_]', '_', name)}"
        spec = importlib.util.spec_from_file_location(moduleName, file)
        module = importlib.util.module_from_spec(spec)
        sys.modules[moduleName] = module
        spec.loader.exec_module(module)
        candidates = [member for _, member in inspect.getmembers(module, inspect.isclass)
                      if issubclass(member, Migration) and member is not Migration and member.__module__ == moduleName]
        if len(candidates) == 1:
            return candidates[0]()
        if not candidates:
            raise RuntimeError(f"{file.name} defines no Migration subclass.")
        raise RuntimeError(f"{file.name} defines more than one Migration: {', '.join(cls.__name__ for cls in candidates)}. Keep one per file.")

    # Running ----------------------------------------------------------------------

    def run(this, pretend: bool = False, step: bool = False) -> list[str]:
        this.repository.createRepository()
        ran = set(this.repository.getRan())
        pending = [(name, file) for name, file in this.getMigrationFiles().items() if name not in ran]
        if not pending:
            this.output("Nothing to migrate.")
            return []
        batch = this.repository.getNextBatchNumber()
        completed = []
        for name, file in pending:
            migration = this.resolve(name, file)
            this.output(f"Migrating: {name}")
            if pretend:
                for sql in this._pretendSql(migration, "up"):
                    this.output(f"    {sql}")
            else:
                this._runMigration(migration, "up")
                this.repository.log(name, batch)
                if step:
                    batch += 1
            this.output(f"Migrated:  {name}")
            completed.append(name)
        return completed

    def rollback(this, steps: int | None = None, pretend: bool = False) -> list[str]:
        if not this.repository.repositoryExists():
            this.output("Migration table not found.")
            return []
        rows = this.repository.getMigrations(steps) if steps else this.repository.getLast()
        if not rows:
            this.output("Nothing to rollback.")
            return []
        return this._rollbackRows(rows, pretend)

    def reset(this, pretend: bool = False) -> list[str]:
        if not this.repository.repositoryExists():
            this.output("Migration table not found.")
            return []
        rows = [{"migration": name} for name in reversed(this.repository.getRan())]
        if not rows:
            this.output("Nothing to rollback.")
            return []
        return this._rollbackRows(rows, pretend)

    def fresh(this) -> list[str]:
        this.connection.getSchemaBuilder().dropAllTables()
        this.output("Dropped all tables successfully.")
        return this.run()

    def refresh(this) -> list[str]:
        this.reset()
        return this.run()

    def status(this) -> list[dict[str, Any]]:
        batches = this.repository.getMigrationBatches() if this.repository.repositoryExists() else {}
        rows = []
        for name in this.getMigrationFiles():
            rows.append({"migration": name, "ran": name in batches, "batch": batches.get(name)})
        for name, batch in batches.items():
            if name not in this.getMigrationFiles():
                rows.append({"migration": name, "ran": True, "batch": batch, "missing": True})
        return rows

    def _rollbackRows(this, rows: list[dict[str, Any]], pretend: bool) -> list[str]:
        files = this.getMigrationFiles()
        rolledBack = []
        for row in rows:
            name = row["migration"]
            file = files.get(name)
            if file is None:
                this.output(f"Migration not found: {name}")
                continue
            migration = this.resolve(name, file)
            this.output(f"Rolling back: {name}")
            if pretend:
                for sql in this._pretendSql(migration, "down"):
                    this.output(f"    {sql}")
            else:
                this._runMigration(migration, "down")
                this.repository.delete(name)
            this.output(f"Rolled back:  {name}")
            rolledBack.append(name)
        return rolledBack

    def _runMigration(this, migration: Migration, method: str) -> None:
        connection = DB.connection(migration.connection or this.connectionName)
        action = getattr(migration, method)
        if migration.withinTransaction and connection.driver != "mysql":
            connection.transaction(action)
        else:
            action()

    def _pretendSql(this, migration: Migration, method: str) -> list[str]:
        connection = DB.connection(migration.connection or this.connectionName)
        return connection.pretend(getattr(migration, method))
