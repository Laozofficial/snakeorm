"""The database commands, with the same names and flags as Artisan. They come with VenomORM, as
Laravel's come with illuminate/database, and reach the console through the venom.commands
entry points in VenomORM's pyproject.toml.

    venom migrate
    venom migrate --seed
    venom migrate:rollback --step=2
    venom migrate:fresh --seed --drop-views
    venom migrate:status
    venom migrate:install
    venom db:seed --class=UserSeeder
    venom db:wipe
    venom db:show --counts
    venom db:table users
    venom model:show Post
    venom model:prune
    venom model:types
    venom schema:dump --prune

The work itself lives in venomorm.console.tasks, shared with the standalone `venomorm` command;
these classes only read their options and hand them over.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from venom.console import Command
from venom.support.project import bootApplication

from venomorm.console import tasks
from venomorm.console.output import ConsoleError
from venomorm.console.project import ProjectSettings
from venomorm.migrations import Migrator
from venomorm.venom.modeltypes import STUB_FOLDER, usesModelTypes, writeModelTypes
from venomorm.venom.paths import folderFor, moduleFor


def venomProject() -> ProjectSettings:
    """A Venom app's layout, in the form the shared commands read."""
    application = bootApplication()
    root = Path(application.basePath)
    return ProjectSettings(
        root=root,
        migrations=[folderFor("migrations", root)],
        seeders=folderFor("seeders", root),
        factories=folderFor("factories", root),
        schema=folderFor("schema", root),
        models=moduleFor("models", root),
        consoleName="venom",
    )


def runTask(command: Command, task: Callable[..., int], *arguments: Any, **options: Any) -> int:
    try:
        return int(task(venomProject(), command, *arguments, **options) or 0)
    except ConsoleError as problem:
        command.fail(str(problem))
        return 1


def runSeeder(command: Command, className: str | None = None, database: str | None = None) -> None:
    runTask(command, tasks.runSeeder, className, database)


def optionalInteger(command: Command, name: str) -> int | None:
    return int(command.option(name)) if command.hasOption(name) else None


def listOption(command: Command, name: str) -> list[str] | None:
    value = command.option(name)
    if not value:
        return None
    return list(value) if isinstance(value, (list, tuple)) else [value]


class DbSeedCommand(Command):
    signature = (
        "db:seed {--class=DatabaseSeeder : The seeder class to run}"
        " {--database= : The database connection to use}"
        " {--force : Run without asking, even in production}"
    )
    description = "Seed the database with records"

    def handle(this) -> int:
        if not tasks.confirmToProceed(this, this.hasOption("force")):
            return 1
        runSeeder(this, this.option("class"), this.option("database"))
        return 0


PYRIGHT_BLOCK = tasks.pyrightBlock(STUB_FOLDER, "venom model:types")


class ModelTypesCommand(Command):
    signature = (
        "model:types {--no-config : Write the stubs only, without touching pyproject.toml or .gitignore}"
    )
    description = "Write type stubs for your models, so your editor knows their columns and relationships"

    def handle(this) -> int:
        application = bootApplication()
        basePath = Path(application.basePath)
        models = folderFor("models", basePath)
        if not models.is_dir():
            this.fail(f"There is no {models.relative_to(basePath).as_posix()} folder to describe.")
        written = writeModelTypes(basePath)
        models = [path for path in written if path.name != "__init__.pyi"]
        this.info(f"Model types written for {len(models)} model file(s) to {STUB_FOLDER}.")
        if not this.hasOption("no-config"):
            this.configureEditor(basePath)
        this.comment("Run `venom model:types` again after changing a model; `venom migrate` refreshes them for you.")
        return 0

    def configureEditor(this, basePath: Path) -> None:
        tasks.configureEditorForStubs(this, basePath, STUB_FOLDER, "venom model:types")


class MigrateBaseCommand(Command):
    def refreshModelTypes(this) -> None:
        """Only for an app that already uses model types: after its tables change, so do its stubs."""
        basePath = Path(bootApplication().basePath)
        if not usesModelTypes(basePath):
            return
        try:
            writeModelTypes(basePath)
        except Exception as problem:  # noqa: BLE001  (stale stubs must never fail a migration)
            this.warn(f"Model types were not refreshed: {problem}")

    def migrator(this) -> Migrator:
        root = Path(bootApplication().basePath)
        connectionName = this.option("database") if this.hasOption("database") else None
        return Migrator(folderFor("migrations", root), connectionName, output=this.line,
                        schemaPath=folderFor("schema", root))

    def seedIfAsked(this) -> None:
        if this.hasOption("seed"):
            this.newLine()
            runSeeder(this, this.option("seeder") if this.hasOption("seeder") else None, this.option("database"))


class MigrateCommand(MigrateBaseCommand):
    signature = (
        "migrate {--database= : The database connection to use}"
        " {--seed : Run the database seeders afterwards}"
        " {--seeder= : The seeder class to run with --seed}"
        " {--pretend : Show the SQL that would run, without running it}"
        " {--step : Record each migration in its own batch so they roll back one at a time}"
        " {--force : Run without asking, even in production}"
        " {--path=* : A migrations folder to use instead}"
        " {--schema-path= : The schema dump to load into an empty database}"
    )
    description = "Run the database migrations"

    def handle(this) -> int:
        code = runTask(this, tasks.migrate, this.option("database"), this.hasOption("pretend"), this.hasOption("step"),
                       False, None, this.hasOption("force"), listOption(this, "path"), this.option("schema-path"))
        if code == 0 and not this.hasOption("pretend"):
            this.refreshModelTypes()
            this.seedIfAsked()
        return code


class MigrateInstallCommand(MigrateBaseCommand):
    signature = "migrate:install {--database= : The database connection to use}"
    description = "Create the migration repository"

    def handle(this) -> int:
        return runTask(this, tasks.migrateInstall, this.option("database"))


class MigrateRollbackCommand(MigrateBaseCommand):
    signature = (
        "migrate:rollback {--database= : The database connection to use}"
        " {--step= : How many migrations to roll back}"
        " {--batch= : Roll back one batch by its number}"
        " {--pretend : Show the SQL that would run, without running it}"
        " {--force : Run without asking, even in production}"
        " {--path=* : A migrations folder to use instead}"
    )
    description = "Rollback the last database migration"

    def handle(this) -> int:
        code = runTask(this, tasks.migrateRollback, this.option("database"), optionalInteger(this, "step"),
                       optionalInteger(this, "batch"), this.hasOption("pretend"), this.hasOption("force"),
                       listOption(this, "path"))
        if code == 0 and not this.hasOption("pretend"):
            this.refreshModelTypes()
        return code


class MigrateResetCommand(MigrateBaseCommand):
    signature = (
        "migrate:reset {--database= : The database connection to use}"
        " {--pretend : Show the SQL that would run}"
        " {--force : Run without asking, even in production}"
        " {--path=* : A migrations folder to use instead}"
    )
    description = "Rollback all database migrations"

    def handle(this) -> int:
        code = runTask(this, tasks.migrateReset, this.option("database"), this.hasOption("pretend"),
                       this.hasOption("force"), listOption(this, "path"))
        if code == 0 and not this.hasOption("pretend"):
            this.refreshModelTypes()
        return code


class MigrateRefreshCommand(MigrateBaseCommand):
    signature = (
        "migrate:refresh {--database= : The database connection to use}"
        " {--step= : Roll back and run again only the last N migrations}"
        " {--seed : Run the database seeders afterwards}"
        " {--seeder= : The seeder class to run with --seed}"
        " {--force : Run without asking, even in production}"
        " {--path=* : A migrations folder to use instead}"
    )
    description = "Reset and re-run all migrations"

    def handle(this) -> int:
        code = runTask(this, tasks.migrateRefresh, this.option("database"), optionalInteger(this, "step"), False, None,
                       this.hasOption("force"), listOption(this, "path"))
        if code == 0:
            this.refreshModelTypes()
            this.seedIfAsked()
        return code


class MigrateFreshCommand(MigrateBaseCommand):
    signature = (
        "migrate:fresh {--database= : The database connection to use}"
        " {--drop-views : Drop all views too}"
        " {--seed : Run the database seeders afterwards}"
        " {--seeder= : The seeder class to run with --seed}"
        " {--step : Record each migration in its own batch}"
        " {--force : Run without asking, even in production}"
        " {--path=* : A migrations folder to use instead}"
        " {--schema-path= : The schema dump to load into the empty database}"
    )
    description = "Drop all tables and re-run all migrations"

    def handle(this) -> int:
        code = runTask(this, tasks.migrateFresh, this.option("database"), this.hasOption("drop-views"), False, None,
                       this.hasOption("step"), this.hasOption("force"), listOption(this, "path"),
                       this.option("schema-path"))
        if code == 0:
            this.refreshModelTypes()
            this.seedIfAsked()
        return code


class MigrateStatusCommand(MigrateBaseCommand):
    signature = (
        "migrate:status {--database= : The database connection to use}"
        " {--pending : Only list pending migrations; exit 1 when there are any}"
        " {--path=* : A migrations folder to use instead}"
    )
    description = "Show the status of each migration"

    def handle(this) -> int:
        return runTask(this, tasks.migrateStatus, this.option("database"), this.hasOption("pending"), listOption(this, "path"))


class DbWipeCommand(Command):
    signature = (
        "db:wipe {--database= : The database connection to use}"
        " {--drop-views : Drop all views too}"
        " {--force : Run without asking, even in production}"
    )
    description = "Drop all tables, and views with --drop-views"

    def handle(this) -> int:
        return runTask(this, tasks.dbWipe, this.option("database"), this.hasOption("drop-views"), this.hasOption("force"))


class DbShowCommand(Command):
    signature = (
        "db:show {--database= : The database connection to use}"
        " {--counts : Count the rows of each table}"
        " {--views : List the views too}"
        " {--json : Print JSON instead of text}"
    )
    description = "Display information about the database"

    def handle(this) -> int:
        return runTask(this, tasks.dbShow, this.option("database"), this.hasOption("counts"), this.hasOption("views"),
                       this.hasOption("json"))


class DbTableCommand(Command):
    signature = (
        "db:table {table? : The table to describe}"
        " {--database= : The database connection to use}"
        " {--json : Print JSON instead of text}"
    )
    description = "Display information about a table"

    def handle(this) -> int:
        return runTask(this, tasks.dbTable, this.argument("table"), this.option("database"), this.hasOption("json"))


class ModelShowCommand(Command):
    signature = "model:show {model : The model, like Post or app.Models.Post} {--json : Print JSON instead of text}"
    description = "Show information about a model"

    def handle(this) -> int:
        return runTask(this, tasks.modelShow, this.argument("model"), this.hasOption("json"))


class ModelPruneCommand(Command):
    signature = (
        "model:prune {--model=* : Only prune these models}"
        " {--except=* : Skip these models}"
        " {--chunk=1000 : How many records to delete per query}"
        " {--pretend : Count what would be pruned, without deleting}"
    )
    description = "Prune models that are no longer needed"

    def handle(this) -> int:
        chunk = int(this.option("chunk") or 1000)
        return runTask(this, tasks.modelPrune, listOption(this, "model"), listOption(this, "except"), chunk,
                       this.hasOption("pretend"))


class SchemaDumpCommand(Command):
    signature = (
        "schema:dump {--database= : The database connection to use}"
        " {--path= : The file to write the dump to}"
        " {--prune : Delete the migration files once the dump is written}"
    )
    description = "Dump the database schema"

    def handle(this) -> int:
        return runTask(this, tasks.schemaDump, this.option("database"), this.option("path"), this.hasOption("prune"))
