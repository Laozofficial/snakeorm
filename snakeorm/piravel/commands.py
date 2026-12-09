"""The database commands, with the same names and flags as Artisan. They come with SnakeORM, as
Laravel's come with illuminate/database, and reach the console through the piravel.commands
entry points in SnakeORM's pyproject.toml.

    piravel migrate
    piravel migrate --seed
    piravel migrate:rollback --step=2
    piravel migrate:fresh --seed
    piravel migrate:status
    piravel db:seed --class=UserSeeder
"""

from __future__ import annotations

import importlib

from piravel.console import Command
from piravel.support.project import bootApplication

from snakeorm.migrations import Migrator
from snakeorm.seeding import Seeder


def runSeeder(command: Command, className: str | None = None) -> None:
    bootApplication()
    className = className or "DatabaseSeeder"
    moduleName = className if "." in className else f"database.seeders.{className}"
    shortName = className.rsplit(".", 1)[-1]
    try:
        module = importlib.import_module(moduleName)
    except ModuleNotFoundError as missing:
        command.fail(f"No seeder named {shortName} was found. Expected database/seeders/{shortName}.py "
                     f"to define class {shortName}(Seeder). Create one with: piravel make:seeder {shortName}")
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



class MigrateBaseCommand(Command):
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
        return 0


class MigrateResetCommand(MigrateBaseCommand):
    signature = "migrate:reset {--database= : The database connection to use} {--pretend : Show the SQL that would run}"
    description = "Rollback all database migrations"

    def handle(this) -> int:
        this.migrator().reset(pretend=this.hasOption("pretend"))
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
