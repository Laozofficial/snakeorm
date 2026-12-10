"""The database commands, with the same names and flags as Artisan. They come with VenomORM, as
Laravel's come with illuminate/database, and reach the console through the venom.commands
entry points in VenomORM's pyproject.toml.

    venom migrate
    venom migrate --seed
    venom migrate:rollback --step=2
    venom migrate:fresh --seed
    venom migrate:status
    venom db:seed --class=UserSeeder
    venom model:types
"""

from __future__ import annotations

import importlib
from pathlib import Path

from venom.console import Command
from venom.support.project import bootApplication

from venomorm.migrations import Migrator
from venomorm.seeding import Seeder


def runSeeder(command: Command, className: str | None = None) -> None:
    bootApplication()
    className = className or "DatabaseSeeder"
    moduleName = className if "." in className else f"database.seeders.{className}"
    shortName = className.rsplit(".", 1)[-1]
    try:
        module = importlib.import_module(moduleName)
    except ModuleNotFoundError as missing:
        command.fail(f"No seeder named {shortName} was found. Expected database/seeders/{shortName}.py "
                     f"to define class {shortName}(Seeder). Create one with: venom make:seeder {shortName}")
        raise missing
    seederClass = getattr(module, shortName, None)
    if seederClass is None or not (isinstance(seederClass, type) and issubclass(seederClass, Seeder)):
        command.fail(f"database/seeders/{shortName}.py does not define class {shortName}(Seeder).")
    seeder = seederClass()
    seeder.command = command
    command.comment(f"Seeding: {shortName}")
    seeder.run()
    command.info(f"Seeded:  {shortName}")
    command.newLine()
    command.info("Database seeding completed successfully.")


class DbSeedCommand(Command):
    signature = "db:seed {--class=DatabaseSeeder : The seeder class to run} {--database= : The database connection to use}"
    description = "Seed the database with records"

    def handle(this) -> int:
        runSeeder(this, this.option("class"))
        return 0



STUB_FOLDER = ".venom/types"
PYRIGHT_BLOCK = (
    "\n[tool.pyright]\n"
    "# Model types written by `venom model:types`. To stop using them, delete this section and the .venom folder.\n"
    f'stubPath = "{STUB_FOLDER}"\n'
)


def writeModelTypes(basePath: Path) -> list[Path]:
    """Write the model stubs into the project's hidden .venom/types folder."""
    from venomorm.stubs import writeModelStubs

    return writeModelStubs("app.Models", basePath / STUB_FOLDER, dateType=("venom", "Carbon"))


class ModelTypesCommand(Command):
    signature = (
        "model:types {--no-config : Write the stubs only, without touching pyproject.toml or .gitignore}"
    )
    description = "Write type stubs for your models, so your editor knows their columns and relationships"

    def handle(this) -> int:
        application = bootApplication()
        basePath = Path(application.basePath)
        if not (basePath / "app" / "Models").is_dir():
            this.fail("There is no app/Models folder to describe.")
        written = writeModelTypes(basePath)
        models = [path for path in written if path.name != "__init__.pyi"]
        this.info(f"Model types written for {len(models)} model file(s) to {STUB_FOLDER}.")
        if not this.hasOption("no-config"):
            this.configureEditor(basePath)
        this.comment("Run `venom model:types` again after changing a model; `venom migrate` refreshes them for you.")
        return 0

    def configureEditor(this, basePath: Path) -> None:
        pyproject = basePath / "pyproject.toml"
        if pyproject.is_file():
            text = pyproject.read_text(encoding="utf-8")
            if "[tool.pyright]" not in text:
                pyproject.write_text(text.rstrip("\n") + "\n" + PYRIGHT_BLOCK, encoding="utf-8")
                this.line("Pointed editors at the stubs: [tool.pyright] stubPath in pyproject.toml.")
            elif "stubPath" not in text:
                pyproject.write_text(text.replace("[tool.pyright]\n", f'[tool.pyright]\nstubPath = "{STUB_FOLDER}"\n', 1), encoding="utf-8")
                this.line("Pointed editors at the stubs: stubPath in [tool.pyright] of pyproject.toml.")
            elif STUB_FOLDER not in text:
                this.warn(f'pyproject.toml already sets a stubPath. Point it at "{STUB_FOLDER}" for editors to read the model types.')
        gitignore = basePath / ".gitignore"
        if gitignore.is_file():
            lines = gitignore.read_text(encoding="utf-8").splitlines()
            if not any(line.strip() in ("/.venom/", ".venom/", ".venom", "/.venom") for line in lines):
                gitignore.write_text("\n".join(lines).rstrip("\n") + "\n/.venom/\n", encoding="utf-8")
                this.line("Left the generated stubs out of git: /.venom/ in .gitignore.")


class MigrateBaseCommand(Command):
    def refreshModelTypes(this) -> None:
        """Only for an app that already uses model types: after its tables change, so do its stubs."""
        basePath = Path(bootApplication().basePath)
        if not (basePath / STUB_FOLDER).is_dir():
            return
        try:
            writeModelTypes(basePath)
        except Exception as problem:  # noqa: BLE001  (stale stubs must never fail a migration)
            this.warn(f"Model types were not refreshed: {problem}")

    def migrator(this) -> Migrator:
        application = bootApplication()
        connectionName = this.option("database") if this.hasOption("database") else None
        return Migrator(application.databasePath("migrations"), connectionName, output=this.line)

    def seedIfAsked(this) -> None:
        if this.hasOption("seed"):
            this.newLine()
            runSeeder(this, this.option("seeder") if this.hasOption("seeder") else None)


class MigrateCommand(MigrateBaseCommand):
    signature = (
        "migrate {--database= : The database connection to use}"
        " {--seed : Run the database seeders afterwards}"
        " {--seeder= : The seeder class to run with --seed}"
        " {--pretend : Show the SQL that would run, without running it}"
        " {--step : Record each migration in its own batch so they roll back one at a time}"
    )
    description = "Run the database migrations"

    def handle(this) -> int:
        this.migrator().run(pretend=this.hasOption("pretend"), step=this.hasOption("step"))
        if not this.hasOption("pretend"):
            this.refreshModelTypes()
            this.seedIfAsked()
        return 0


class MigrateRollbackCommand(MigrateBaseCommand):
    signature = (
        "migrate:rollback {--database= : The database connection to use}"
        " {--step= : How many migrations to roll back}"
        " {--pretend : Show the SQL that would run, without running it}"
    )
    description = "Rollback the last database migration"

    def handle(this) -> int:
        steps = int(this.option("step")) if this.hasOption("step") else None
        this.migrator().rollback(steps=steps, pretend=this.hasOption("pretend"))
        if not this.hasOption("pretend"):
            this.refreshModelTypes()
        return 0


class MigrateResetCommand(MigrateBaseCommand):
    signature = "migrate:reset {--database= : The database connection to use} {--pretend : Show the SQL that would run}"
    description = "Rollback all database migrations"

    def handle(this) -> int:
        this.migrator().reset(pretend=this.hasOption("pretend"))
        if not this.hasOption("pretend"):
            this.refreshModelTypes()
        return 0


class MigrateRefreshCommand(MigrateBaseCommand):
    signature = (
        "migrate:refresh {--database= : The database connection to use}"
        " {--seed : Run the database seeders afterwards}"
        " {--seeder= : The seeder class to run with --seed}"
    )
    description = "Reset and re-run all migrations"

    def handle(this) -> int:
        this.migrator().refresh()
        this.refreshModelTypes()
        this.seedIfAsked()
        return 0


class MigrateFreshCommand(MigrateBaseCommand):
    signature = (
        "migrate:fresh {--database= : The database connection to use}"
        " {--seed : Run the database seeders afterwards}"
        " {--seeder= : The seeder class to run with --seed}"
    )
    description = "Drop all tables and re-run all migrations"

    def handle(this) -> int:
        this.migrator().fresh()
        this.refreshModelTypes()
        this.seedIfAsked()
        return 0


class MigrateStatusCommand(MigrateBaseCommand):
    signature = "migrate:status {--database= : The database connection to use}"
    description = "Show the status of each migration"

    def handle(this) -> int:
        rows = this.migrator().status()
        if not rows:
            this.comment("No migrations found.")
            return 0
        this.table(["Migration name", "Batch / Status"], [
            [row["migration"], f"[{row['batch']}] Ran" if row["ran"] else "Pending"] for row in rows
        ])
        return 0
