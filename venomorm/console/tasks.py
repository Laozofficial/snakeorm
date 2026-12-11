"""The database commands themselves, written once for both consoles.

The standalone `venomorm` command (venomorm.cli) and the Venom bridge (venomorm.venom.commands)
both call these functions with a ProjectSettings and an output object (`io`) that has line, info,
comment, warn, error and newLine. A function returns the exit code, and raises ConsoleError when
it must stop with a message.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from venomorm.console.output import ConsoleError, writeTwoColumn
from venomorm.console.project import ProjectSettings, registerProjectModules

# Shared helpers --------------------------------------------------------------------------------

def isProduction() -> bool:
    return (os.environ.get("VENOMORM_ENV") or os.environ.get("APP_ENV") or "").lower() == "production"


def confirmToProceed(io: Any, force: bool = False) -> bool:
    """Laravel's guard for commands that change the database: production needs --force or a yes."""
    if force or not isProduction():
        return True
    io.warn("The application is in production.")
    confirm = getattr(io, "confirm", None)
    if callable(confirm) and sys.stdin.isatty() and confirm("Are you sure you want to run this command?", False):
        return True
    io.warn("Command cancelled. Pass --force to run it in production.")
    return False


def connectionFor(database: str | None = None) -> Any:
    from venomorm.connection import DB

    return DB.connection(database or None)


def migratorFor(settings: ProjectSettings, io: Any, database: str | None = None, paths: list[str] | None = None,
                schemaPath: str | None = None) -> Any:
    from venomorm.migrations import Migrator

    folders = [settings.resolvePath(path) for path in paths] if paths else settings.migrations
    schema = settings.resolvePath(schemaPath) if schemaPath else settings.schema
    return Migrator(folders, database or None, output=io.line, schemaPath=schema)


# Migrations ------------------------------------------------------------------------------------

def migrate(settings: ProjectSettings, io: Any, database: str | None = None, pretend: bool = False, step: bool = False,
            seed: bool = False, seeder: str | None = None, force: bool = False, paths: list[str] | None = None,
            schemaPath: str | None = None) -> int:
    if not confirmToProceed(io, force):
        return 1
    migratorFor(settings, io, database, paths, schemaPath).run(pretend=pretend, step=step)
    if seed and not pretend:
        io.newLine()
        runSeeder(settings, io, seeder, database)
    return 0


def migrateInstall(settings: ProjectSettings, io: Any, database: str | None = None) -> int:
    if migratorFor(settings, io, database).install():
        io.info("Migration table created successfully.")
    else:
        io.comment("Migration table already exists.")
    return 0


def migrateRollback(settings: ProjectSettings, io: Any, database: str | None = None, step: int | None = None,
                    batch: int | None = None, pretend: bool = False, force: bool = False,
                    paths: list[str] | None = None) -> int:
    if not confirmToProceed(io, force):
        return 1
    migratorFor(settings, io, database, paths).rollback(steps=step, pretend=pretend, batch=batch)
    return 0


def migrateReset(settings: ProjectSettings, io: Any, database: str | None = None, pretend: bool = False,
                 force: bool = False, paths: list[str] | None = None) -> int:
    if not confirmToProceed(io, force):
        return 1
    migratorFor(settings, io, database, paths).reset(pretend=pretend)
    return 0


def migrateRefresh(settings: ProjectSettings, io: Any, database: str | None = None, step: int | None = None,
                   seed: bool = False, seeder: str | None = None, force: bool = False,
                   paths: list[str] | None = None) -> int:
    if not confirmToProceed(io, force):
        return 1
    migratorFor(settings, io, database, paths).refresh(steps=step)
    if seed:
        io.newLine()
        runSeeder(settings, io, seeder, database)
    return 0


def migrateFresh(settings: ProjectSettings, io: Any, database: str | None = None, dropViews: bool = False,
                 seed: bool = False, seeder: str | None = None, step: bool = False, force: bool = False,
                 paths: list[str] | None = None, schemaPath: str | None = None) -> int:
    if not confirmToProceed(io, force):
        return 1
    migratorFor(settings, io, database, paths, schemaPath).fresh(dropViews=dropViews, step=step)
    if seed:
        io.newLine()
        runSeeder(settings, io, seeder, database)
    return 0


def migrateStatus(settings: ProjectSettings, io: Any, database: str | None = None, pending: bool = False,
                  paths: list[str] | None = None) -> int:
    """Laravel's table: each migration with its batch, or Pending. With pending=True only those are
    listed, and the exit code is 1 when there are any (handy in a deploy check)."""
    migrator = migratorFor(settings, io, database, paths)
    if not migrator.repository.repositoryExists():
        io.error("Migration table not found.")
        return 1
    # Like Laravel, only migration files are listed: rows whose file was pruned into a schema dump are not
    rows = [row for row in migrator.status() if not row.get("missing")]
    if pending:
        rows = [row for row in rows if not row["ran"]]
    if not rows:
        io.info("No pending migrations." if pending else "No migrations found.")
        return 0
    io.newLine()
    writeTwoColumn(io, "Migration name", "Batch / Status")
    for row in rows:
        status = f"[{row['batch']}] Ran" if row["ran"] else "Pending"
        writeTwoColumn(io, row["migration"], status)
    io.newLine()
    return 1 if pending else 0


# Seeding ---------------------------------------------------------------------------------------

def resolveSeeder(settings: ProjectSettings, className: str) -> type:
    from venomorm.seeding import Seeder

    shortName = className.rsplit(".", 1)[-1]
    seederClass = None
    if "." in className:
        settings.useProjectImports()
        for moduleName in (className, className.rpartition(".")[0]):
            try:
                module = importlib.import_module(moduleName)
            except ModuleNotFoundError:
                continue
            seederClass = getattr(module, shortName, None)
            if seederClass is not None:
                break
    else:
        modules = registerProjectModules(settings.seeders, "database.seeders", settings)
        if className in modules:
            seederClass = getattr(modules[className], className, None)
        for module in modules.values() if seederClass is None else []:
            seederClass = getattr(module, className, None)
            if seederClass is not None:
                break
    if seederClass is None:
        raise ConsoleError(
            f"No seeder named {shortName} was found. Expected {settings.relative(settings.seeders)}/{shortName}.py to "
            f"define class {shortName}(Seeder). Create one with: {settings.consoleName} make:seeder {shortName}")
    if not (isinstance(seederClass, type) and issubclass(seederClass, Seeder)):
        raise ConsoleError(f"{className} is not a Seeder subclass.")
    return seederClass


def useProjectModels(settings: ProjectSettings) -> None:
    """A factory without `model = ...` finds its model in the project's models setting."""
    from venomorm.factories import Factory

    if settings.models:
        Factory.useModelNamespace(settings.models)


def runSeeder(settings: ProjectSettings, io: Any, className: str | None = None, database: str | None = None) -> int:
    from venomorm.connection import DB

    className = className or "DatabaseSeeder"
    registerProjectModules(settings.factories, "database.factories", settings)
    useProjectModels(settings)
    seederClass = resolveSeeder(settings, className)
    previous = DB.getDefaultConnection()
    if database:
        DB.setDefaultConnection(database)
    try:
        seeder = seederClass()
        seeder.command = io
        io.comment(f"Seeding: {seederClass.__name__}")
        seeder()
        io.info(f"Seeded:  {seederClass.__name__}")
    finally:
        DB.setDefaultConnection(previous)
    io.newLine()
    io.info("Database seeding completed successfully.")
    return 0


# Database commands ------------------------------------------------------------------------------

def dbWipe(settings: ProjectSettings, io: Any, database: str | None = None, dropViews: bool = False,
           force: bool = False) -> int:
    if not confirmToProceed(io, force):
        return 1
    schema = connectionFor(database).getSchemaBuilder()
    if dropViews:
        schema.dropAllViews()
        io.info("Dropped all views successfully.")
    schema.dropAllTables()
    io.info("Dropped all tables successfully.")
    return 0


PLATFORM_NAMES = {"sqlite": "SQLite", "mysql": "MySQL", "mariadb": "MariaDB", "pgsql": "PostgreSQL",
                  "postgres": "PostgreSQL", "postgresql": "PostgreSQL", "sqlsrv": "SQL Server",
                  "sqlserver": "SQL Server", "mssql": "SQL Server"}


def databaseVersion(connection: Any) -> str | None:
    queries = {"sqlite": "select sqlite_version() as version", "mysql": "select version() as version",
               "mariadb": "select version() as version",
               "sqlsrv": "select cast(serverproperty('productversion') as nvarchar(64)) as version",
               "sqlserver": "select cast(serverproperty('productversion') as nvarchar(64)) as version",
               "mssql": "select cast(serverproperty('productversion') as nvarchar(64)) as version"}
    try:
        return str(connection.scalar(queries.get(connection.driver, "show server_version")))
    except Exception:  # noqa: BLE001  (an unknown version is not worth failing for)
        return None


def countRows(connection: Any, table: str) -> int | None:
    try:
        return int(connection.table(table).count())
    except Exception:  # noqa: BLE001  (a view that errors still gets listed)
        return None


def formatSize(size: int | None) -> str:
    if size is None:
        return "-"
    return f"{size / 1048576:.2f} MiB"


def databaseSize(connection: Any, tables: list[Any]) -> int | None:
    sizes = [table.get("size") for table in tables]
    if sizes and all(size is not None for size in sizes):
        return sum(sizes)
    if connection.driver == "sqlite":
        try:
            return int(connection.scalar("pragma page_count")) * int(connection.scalar("pragma page_size"))
        except Exception:  # noqa: BLE001
            return None
    return None


def dbShow(settings: ProjectSettings, io: Any, database: str | None = None, counts: bool = False, views: bool = False,
           asJson: bool = False) -> int:
    connection = connectionFor(database)
    schema = connection.getSchemaBuilder()
    tables = schema.getTables()
    config = connection.config
    platform = {
        "name": PLATFORM_NAMES.get(connection.driver, connection.driver),
        "version": databaseVersion(connection),
        "connection": connection.name,
        "database": config.get("database"),
        "host": config.get("host"),
        "port": config.get("port"),
        "username": config.get("username"),
    }
    tableRows = [{"table": str(table), "schema": table.get("schema"), "size": table.get("size"),
                  "rows": countRows(connection, str(table)) if counts else None,
                  "engine": table.get("engine"), "comment": table.get("comment")} for table in tables]
    viewRows = [{"view": view["name"], "schema": view.get("schema"),
                 "rows": countRows(connection, view["name"]) if counts else None}
                for view in schema.getViews()] if views else []
    totalSize = databaseSize(connection, tables)
    if asJson:
        io.line(json.dumps({"platform": platform, "tables": tableRows, "views": viewRows if views else None,
                            "total_size": totalSize}, indent=2, default=str))
        return 0
    io.newLine()
    writeTwoColumn(io, platform["name"], platform["version"] or "")
    writeTwoColumn(io, "Connection", connection.name)
    writeTwoColumn(io, "Database", str(platform["database"] or ""))
    for label, key in (("Host", "host"), ("Port", "port"), ("Username", "username")):
        if platform[key]:
            writeTwoColumn(io, label, str(platform[key]))
    writeTwoColumn(io, "Tables", str(len(tables)))
    if totalSize is not None:
        writeTwoColumn(io, "Total Size", formatSize(totalSize))
    io.newLine()
    if tableRows:
        writeTwoColumn(io, "Table", "Size / Rows" if counts else "Size")
        for row in tableRows:
            right = formatSize(row["size"]) + (f" / {row['rows']}" if counts else "")
            writeTwoColumn(io, row["table"], right)
        io.newLine()
    if views:
        if viewRows:
            writeTwoColumn(io, "View", "Rows" if counts else "")
            for row in viewRows:
                writeTwoColumn(io, row["view"], str(row["rows"]) if counts else "")
        else:
            io.comment("No views found.")
        io.newLine()
    return 0


def dbTable(settings: ProjectSettings, io: Any, table: str | None, database: str | None = None,
            asJson: bool = False) -> int:
    connection = connectionFor(database)
    schema = connection.getSchemaBuilder()
    if not table:
        raise ConsoleError(f"Name a table: {settings.consoleName} db:table users. Tables: "
                           f"{', '.join(schema.getTableListing()) or 'none'}.")
    if not schema.hasTable(table):
        raise ConsoleError(f"Table [{table}] doesn't exist.")
    columns = schema.getColumns(table)
    indexes = schema.getIndexes(table)
    foreignKeys = schema.getForeignKeys(table)
    details = next((item for item in schema.getTables() if str(item) == table), None)
    size = details.get("size") if details is not None else None
    if asJson:
        io.line(json.dumps({"table": {"name": table, "columns": len(columns), "size": size},
                            "columns": columns, "indexes": indexes, "foreign_keys": foreignKeys}, indent=2, default=str))
        return 0
    io.newLine()
    writeTwoColumn(io, table)
    writeTwoColumn(io, "Columns", str(len(columns)))
    writeTwoColumn(io, "Size", formatSize(size))
    io.newLine()
    writeTwoColumn(io, "Column", "Type")
    for column in columns:
        flags = []
        if column.get("auto_increment"):
            flags.append("autoincrement")
        if column["nullable"]:
            flags.append("nullable")
        if column.get("default") is not None:
            flags.append(f"default: {column['default']}")
        if column.get("generation"):
            flags.append(f"{column['generation']['type']} generated")
        writeTwoColumn(io, f"{column['name']} {', '.join(flags)}".strip(), column["type"])
    if indexes:
        io.newLine()
        writeTwoColumn(io, "Index")
        for index in indexes:
            kinds = [kind for kind in ("primary", "unique") if index[kind]] + ([index["type"]] if index.get("type") else [])
            writeTwoColumn(io, f"{index['name']} {', '.join(index['columns'])}", ", ".join(kinds))
    if foreignKeys:
        io.newLine()
        writeTwoColumn(io, "Foreign Key", "On Update / On Delete")
        for foreign in foreignKeys:
            name = foreign["name"] or f"{table}_{'_'.join(foreign['columns'])}_foreign"
            left = (f"{name} {', '.join(foreign['columns'])} references {', '.join(foreign['foreign_columns'])} "
                    f"on {foreign['foreign_table']}")
            writeTwoColumn(io, left, f"{foreign['on_update']} / {foreign['on_delete']}")
    io.newLine()
    return 0


# Models ------------------------------------------------------------------------------------------

def modelShow(settings: ProjectSettings, io: Any, model: str, asJson: bool = False) -> int:
    from venomorm.console.models import describeModel, findModel

    description = describeModel(findModel(settings, model))
    if asJson:
        io.line(json.dumps(description, indent=2, default=str))
        return 0
    io.newLine()
    writeTwoColumn(io, description["class"])
    writeTwoColumn(io, "Database", description["database"])
    writeTwoColumn(io, "Table", description["table"])
    if description["fillable"]:
        writeTwoColumn(io, "Fillable", ", ".join(description["fillable"]))
    if description["guarded"] and description["guarded"] != ["*"]:
        writeTwoColumn(io, "Guarded", ", ".join(description["guarded"]))
    if description["hidden"]:
        writeTwoColumn(io, "Hidden", ", ".join(description["hidden"]))
    io.newLine()
    writeTwoColumn(io, "Attributes", "type / cast")
    if not description["attributes"]:
        io.comment("  The table does not exist yet: run the migrations to see its columns.")
    for attribute in description["attributes"]:
        flags = [flag for flag in ("increments", "unique", "nullable", "fillable", "hidden", "appended") if attribute[flag]]
        if attribute["default"] is not None:
            flags.append(f"default: {attribute['default']}")
        right = " / ".join(part for part in (attribute["type"], attribute["cast"]) if part)
        writeTwoColumn(io, f"{attribute['name']} {', '.join(flags)}".strip(), right)
    io.newLine()
    writeTwoColumn(io, "Relations")
    for relation in description["relations"]:
        writeTwoColumn(io, f"{relation['name']} {relation['type']}", relation["related"] or "")
    io.newLine()
    writeTwoColumn(io, "Observers")
    for observer in description["observers"]:
        writeTwoColumn(io, observer["event"], ", ".join(observer["observer"]))
    io.newLine()
    return 0


def modelPrune(settings: ProjectSettings, io: Any, models: list[str] | None = None, exceptModels: list[str] | None = None,
               chunk: int = 1000, pretend: bool = False) -> int:
    """Prune every Prunable and MassPrunable model, or only those named with --model."""
    from venomorm.console.models import discoverModels, findModel
    from venomorm.prunable import Prunable

    candidates = [findModel(settings, name) for name in models] if models else discoverModels(settings)
    excluded = {findModel(settings, name) for name in exceptModels or []}
    prunable = [model for model in candidates if issubclass(model, Prunable) and model not in excluded]
    if not prunable:
        io.info("No prunable models found.")
        return 0
    for model in prunable:
        name = f"{model.__module__}.{model.__name__}"
        if pretend:
            query = model().prunable()
            if model.usesSoftDeletes():
                query = query.withTrashed()
            count = int(query.count())
            if count:
                io.info(f"{count} [{name}] records will be pruned.")
            else:
                io.comment(f"No prunable [{name}] records found.")
            continue
        total = model.pruneAll(chunk)
        if total:
            io.info(f"{total} [{name}] records have been pruned.")
        else:
            io.comment(f"No prunable [{name}] records found.")
    return 0


def pyrightBlock(stubFolder: str, commandName: str) -> str:
    return ("\n[tool.pyright]\n"
            f"# Model types written by `{commandName}`. To stop using them, delete this section and the stub folder.\n"
            f'stubPath = "{stubFolder}"\n')


def configureEditorForStubs(io: Any, basePath: Path, stubFolder: str, commandName: str) -> None:
    """Point pyright and Pylance at the stubs, and keep them out of git."""
    pyproject = basePath / "pyproject.toml"
    if pyproject.is_file():
        text = pyproject.read_text(encoding="utf-8")
        if "[tool.pyright]" not in text:
            pyproject.write_text(text.rstrip("\n") + "\n" + pyrightBlock(stubFolder, commandName), encoding="utf-8")
            io.line("Pointed editors at the stubs: [tool.pyright] stubPath in pyproject.toml.")
        elif "stubPath" not in text:
            pyproject.write_text(text.replace("[tool.pyright]\n", f'[tool.pyright]\nstubPath = "{stubFolder}"\n', 1), encoding="utf-8")
            io.line("Pointed editors at the stubs: stubPath in [tool.pyright] of pyproject.toml.")
        elif stubFolder not in text:
            io.warn(f'pyproject.toml already sets a stubPath. Point it at "{stubFolder}" for editors to read the model types.')
    gitignore = basePath / ".gitignore"
    if gitignore.is_file():
        topFolder = stubFolder.split("/")[0]
        lines = gitignore.read_text(encoding="utf-8").splitlines()
        accepted = {f"/{topFolder}/", f"{topFolder}/", topFolder, f"/{topFolder}"}
        if not any(line.strip() in accepted for line in lines):
            gitignore.write_text("\n".join(lines).rstrip("\n") + f"\n/{topFolder}/\n", encoding="utf-8")
            io.line(f"Left the generated stubs out of git: /{topFolder}/ in .gitignore.")


def modelTypes(settings: ProjectSettings, io: Any, outputFolder: str = ".venomorm/types", configureEditor: bool = True) -> int:
    from venomorm.stubs import writeModelStubs

    if not settings.models:
        raise ConsoleError("There are no models to describe: set models under [tool.venomorm], or keep them in app/models.")
    settings.useProjectImports()
    written = writeModelStubs(settings.models, settings.resolvePath(outputFolder))
    models = [path for path in written if path.name != "__init__.pyi"]
    io.info(f"Model types written for {len(models)} model file(s) to {outputFolder}.")
    if configureEditor:
        configureEditorForStubs(io, settings.root, outputFolder, f"{settings.consoleName} model:types")
    io.comment(f"Run `{settings.consoleName} model:types` again after changing a model.")
    return 0


# Schema dumps ------------------------------------------------------------------------------------

def schemaDump(settings: ProjectSettings, io: Any, database: str | None = None, path: str | None = None,
               prune: bool = False) -> int:
    from venomorm.migrations import SchemaDumper, SchemaDumpError

    connection = connectionFor(database)
    target = settings.resolvePath(path) if path else settings.schema / f"{connection.name}-schema.sql"
    try:
        SchemaDumper(connection).dump(target)
    except SchemaDumpError as problem:
        raise ConsoleError(str(problem)) from problem
    if prune:
        migrator = migratorFor(settings, io, database)
        for file in migrator.getMigrationFiles().values():
            file.unlink()
        for folder in settings.migrations:
            cache = folder / "__pycache__"
            if cache.is_dir():
                for compiled in cache.glob("*.pyc"):
                    compiled.unlink()
        io.info(f"Database schema dumped and pruned successfully: {settings.relative(target)}")
    else:
        io.info(f"Database schema dumped successfully: {settings.relative(target)}")
    return 0
