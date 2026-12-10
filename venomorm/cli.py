"""The standalone `venomorm` console: migrations, seeders and every database command, with no
framework installed. Flask, Django, FastAPI and plain scripts use it the same way.

    venomorm migrate
    venomorm migrate:status
    venomorm make:migration create_flights_table
    venomorm db:seed --class=UserSeeder
    venomorm db:show --counts
    venomorm model:show Flight
    venomorm schema:dump --prune

The names and flags are Artisan's. Where the database configuration and the project folders are
found is described in venomorm.console.project; `venomorm list` shows every command.
"""

from __future__ import annotations

import argparse
import os
import sys
import traceback
from typing import Any, Callable

from venomorm.console import generators, tasks
from venomorm.console.output import ConsoleError, ConsoleOutput
from venomorm.console.project import ProjectSettings, configureDatabase, loadProjectSettings


class CommandSpec:
    def __init__(this, name: str, description: str, handler: Callable[[ProjectSettings, Any, argparse.Namespace], int],
                 addArguments: Callable[[argparse.ArgumentParser], None] | None = None, needsDatabase: bool = True) -> None:
        this.name = name
        this.description = description
        this.handler = handler
        this.addArguments = addArguments or (lambda parser: None)
        this.needsDatabase = needsDatabase


def databaseOption(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--database", help="The database connection to use")


def forceOption(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--force", action="store_true", help="Run without asking, even in production")


def pathOption(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--path", action="append", help="A migrations folder to use instead (repeatable)")


def seedOptions(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", action="store_true", help="Run the database seeders afterwards")
    parser.add_argument("--seeder", help="The seeder class to run with --seed")


def migrateArguments(parser: argparse.ArgumentParser) -> None:
    databaseOption(parser)
    parser.add_argument("--pretend", action="store_true", help="Show the SQL that would run, without running it")
    parser.add_argument("--step", action="store_true", help="Record each migration in its own batch")
    seedOptions(parser)
    forceOption(parser)
    pathOption(parser)
    parser.add_argument("--schema-path", help="The schema dump to load into an empty database")


def rollbackArguments(parser: argparse.ArgumentParser) -> None:
    databaseOption(parser)
    parser.add_argument("--step", type=int, help="How many migrations to roll back")
    parser.add_argument("--batch", type=int, help="Roll back one batch by its number")
    parser.add_argument("--pretend", action="store_true", help="Show the SQL that would run, without running it")
    forceOption(parser)
    pathOption(parser)


def resetArguments(parser: argparse.ArgumentParser) -> None:
    databaseOption(parser)
    parser.add_argument("--pretend", action="store_true", help="Show the SQL that would run, without running it")
    forceOption(parser)
    pathOption(parser)


def refreshArguments(parser: argparse.ArgumentParser) -> None:
    databaseOption(parser)
    parser.add_argument("--step", type=int, help="Roll back and run again only the last N migrations")
    seedOptions(parser)
    forceOption(parser)
    pathOption(parser)


def freshArguments(parser: argparse.ArgumentParser) -> None:
    databaseOption(parser)
    parser.add_argument("--drop-views", action="store_true", help="Drop all views too")
    parser.add_argument("--step", action="store_true", help="Record each migration in its own batch")
    seedOptions(parser)
    forceOption(parser)
    pathOption(parser)
    parser.add_argument("--schema-path", help="The schema dump to load into the empty database")


def statusArguments(parser: argparse.ArgumentParser) -> None:
    databaseOption(parser)
    parser.add_argument("--pending", action="store_true", help="Only list pending migrations; exit 1 when there are any")
    pathOption(parser)


def makeMigrationArguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("name", help="The name of the migration, like create_flights_table")
    parser.add_argument("--create", help="The table to be created")
    parser.add_argument("--table", help="The table to migrate")
    parser.add_argument("--path", help="The folder to write the migration to")


def makeModelArguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("name", help="The name of the model, like Flight")
    parser.add_argument("-m", "--migration", action="store_true", help="Also create a migration")
    parser.add_argument("-f", "--factory", action="store_true", help="Also create a factory")
    parser.add_argument("-s", "--seeder", action="store_true", help="Also create a seeder")
    parser.add_argument("-a", "--all", action="store_true", help="Create a migration, factory and seeder")


def nameArgument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("name", help="The class name")


def makeFactoryArguments(parser: argparse.ArgumentParser) -> None:
    nameArgument(parser)
    parser.add_argument("--model", help="The model the factory builds")


def seedArguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--class", dest="seederClass", default="DatabaseSeeder", help="The seeder class to run")
    databaseOption(parser)
    forceOption(parser)


def wipeArguments(parser: argparse.ArgumentParser) -> None:
    databaseOption(parser)
    parser.add_argument("--drop-views", action="store_true", help="Drop all views too")
    forceOption(parser)


def showArguments(parser: argparse.ArgumentParser) -> None:
    databaseOption(parser)
    parser.add_argument("--counts", action="store_true", help="Count the rows of each table")
    parser.add_argument("--views", action="store_true", help="List the views too")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of text")


def tableArguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("table", nargs="?", help="The table to describe")
    databaseOption(parser)
    parser.add_argument("--json", action="store_true", help="Print JSON instead of text")


def modelShowArguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("model", help="The model, like Flight or app.models.Flight")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of text")


def pruneArguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--model", action="append", help="Only prune this model (repeatable)")
    parser.add_argument("--except", dest="exceptModels", action="append", help="Skip this model (repeatable)")
    parser.add_argument("--chunk", type=int, default=1000, help="How many records to delete per query")
    parser.add_argument("--pretend", action="store_true", help="Count what would be pruned, without deleting")


def typesArguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--output", default=".venomorm/types", help="The folder for the stubs")
    parser.add_argument("--no-config", action="store_true", help="Write the stubs only, without touching pyproject.toml or .gitignore")


def dumpArguments(parser: argparse.ArgumentParser) -> None:
    databaseOption(parser)
    parser.add_argument("--path", help="The file to write the dump to")
    parser.add_argument("--prune", action="store_true", help="Delete the migration files once the dump is written")


COMMANDS = [
    CommandSpec("migrate", "Run the database migrations", lambda settings, io, options: tasks.migrate(
        settings, io, options.database, options.pretend, options.step, options.seed, options.seeder, options.force,
        options.path, options.schema_path), migrateArguments),
    CommandSpec("migrate:install", "Create the migration repository", lambda settings, io, options: tasks.migrateInstall(
        settings, io, options.database), databaseOption),
    CommandSpec("migrate:rollback", "Rollback the last database migration", lambda settings, io, options: tasks.migrateRollback(
        settings, io, options.database, options.step, options.batch, options.pretend, options.force, options.path),
        rollbackArguments),
    CommandSpec("migrate:reset", "Rollback all database migrations", lambda settings, io, options: tasks.migrateReset(
        settings, io, options.database, options.pretend, options.force, options.path), resetArguments),
    CommandSpec("migrate:refresh", "Reset and re-run all migrations", lambda settings, io, options: tasks.migrateRefresh(
        settings, io, options.database, options.step, options.seed, options.seeder, options.force, options.path),
        refreshArguments),
    CommandSpec("migrate:fresh", "Drop all tables and re-run all migrations", lambda settings, io, options: tasks.migrateFresh(
        settings, io, options.database, options.drop_views, options.seed, options.seeder, options.step, options.force,
        options.path, options.schema_path), freshArguments),
    CommandSpec("migrate:status", "Show the status of each migration", lambda settings, io, options: tasks.migrateStatus(
        settings, io, options.database, options.pending, options.path), statusArguments),
    CommandSpec("make:migration", "Create a new migration file", lambda settings, io, options: (generators.makeMigration(
        settings, io, options.name, options.create, options.table, options.path), 0)[1], makeMigrationArguments, False),
    CommandSpec("make:model", "Create a new model, with its migration, factory and seeder if asked",
                lambda settings, io, options: (generators.makeModel(
                    settings, io, options.name, options.migration or options.all, options.factory or options.all,
                    options.seeder or options.all), 0)[1], makeModelArguments, False),
    CommandSpec("make:seeder", "Create a new seeder class", lambda settings, io, options: (generators.makeSeeder(
        settings, io, options.name), 0)[1], nameArgument, False),
    CommandSpec("make:factory", "Create a new model factory", lambda settings, io, options: (generators.makeFactory(
        settings, io, options.name, options.model), 0)[1], makeFactoryArguments, False),
    CommandSpec("db:seed", "Seed the database with records", lambda settings, io, options: (
        tasks.runSeeder(settings, io, options.seederClass, options.database) if tasks.confirmToProceed(io, options.force) else 1),
        seedArguments),
    CommandSpec("db:wipe", "Drop all tables, and views with --drop-views", lambda settings, io, options: tasks.dbWipe(
        settings, io, options.database, options.drop_views, options.force), wipeArguments),
    CommandSpec("db:show", "Display information about the database", lambda settings, io, options: tasks.dbShow(
        settings, io, options.database, options.counts, options.views, options.json), showArguments),
    CommandSpec("db:table", "Display information about a table", lambda settings, io, options: tasks.dbTable(
        settings, io, options.table, options.database, options.json), tableArguments),
    CommandSpec("model:show", "Show information about a model", lambda settings, io, options: tasks.modelShow(
        settings, io, options.model, options.json), modelShowArguments),
    CommandSpec("model:prune", "Prune models that are no longer needed", lambda settings, io, options: tasks.modelPrune(
        settings, io, options.model, options.exceptModels, options.chunk, options.pretend), pruneArguments),
    CommandSpec("model:types", "Write type stubs so your editor knows each model's columns and relationships",
                lambda settings, io, options: tasks.modelTypes(settings, io, options.output, not options.no_config),
                typesArguments),
    CommandSpec("schema:dump", "Dump the database schema, with --prune to delete the migration files",
                lambda settings, io, options: tasks.schemaDump(settings, io, options.database, options.path, options.prune),
                dumpArguments),
]

COMMANDS_BY_NAME = {command.name: command for command in COMMANDS}


def globalOptions(onCommand: bool = False) -> argparse.ArgumentParser:
    """Accepted before or after the command name. On a command they default to nothing at all, so
    `venomorm --config x migrate` is not overwritten by the command's own empty default."""
    defaults = {"default": argparse.SUPPRESS} if onCommand else {}
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--config", help="Where the database configuration is: module:attribute, or path/to/file.py", **defaults)
    parser.add_argument("--no-ansi", action="store_true", help="Never colour the output", **defaults)
    parser.add_argument("-v", "--verbose", action="store_true", help="Show the full traceback of an error", **defaults)
    return parser


def buildParser() -> tuple[argparse.ArgumentParser, dict[str, argparse.ArgumentParser]]:
    shared = globalOptions(onCommand=True)
    parser = argparse.ArgumentParser(prog="venomorm", description="VenomORM console: migrations, seeders and database tools.",
                                     parents=[globalOptions()], add_help=True)
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    parsers: dict[str, argparse.ArgumentParser] = {}
    for command in COMMANDS:
        sub = commands.add_parser(command.name, help=command.description, description=command.description, parents=[shared])
        command.addArguments(sub)
        parsers[command.name] = sub
    commands.add_parser("list", help="List the commands", parents=[shared])
    helpParser = commands.add_parser("help", help="Show the help of a command", parents=[shared])
    helpParser.add_argument("topic", nargs="?", help="The command to explain")
    return parser, parsers


def listCommands(io: Any) -> None:
    io.line("VenomORM console")
    io.newLine()
    io.comment("Usage:")
    io.line("  venomorm <command> [options]")
    io.newLine()
    io.comment("Options:")
    io.line("  --config module:attribute   Where the database configuration is")
    io.line("  --no-ansi                   Never colour the output")
    io.line("  -v, --verbose               Show the full traceback of an error")
    io.newLine()
    io.comment("Available commands:")
    width = max(len(command.name) for command in COMMANDS) + 2
    io.line(f"  {'help':<{width}}Show the help of a command")
    io.line(f"  {'list':<{width}}List the commands")
    group = None
    for command in sorted(COMMANDS, key=lambda command: (command.name.split(":")[0] if ":" in command.name else "", command.name)):
        prefix = command.name.split(":")[0] if ":" in command.name else ""
        if prefix != group:
            group = prefix
            if prefix:
                io.comment(f" {prefix}")
        io.line(f"  {command.name:<{width}}{command.description}")


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    parser, parsers = buildParser()
    try:
        options = parser.parse_args(arguments)
    except SystemExit as exit:
        return int(exit.code or 0)
    io = ConsoleOutput(color=False if options.no_ansi else None)
    if options.command in (None, "list"):
        listCommands(io)
        return 0
    if options.command == "help":
        if options.topic in parsers:
            io.line(parsers[options.topic].format_help().rstrip())
            return 0
        if options.topic:
            io.error(f"Command \"{options.topic}\" is not defined.")
            return 1
        listCommands(io)
        return 0
    command = COMMANDS_BY_NAME[options.command]
    try:
        settings = loadProjectSettings(os.getcwd(), options.config)
        settings.useProjectImports()
        if command.needsDatabase:
            configureDatabase(settings)
        return int(command.handler(settings, io, options) or 0)
    except ConsoleError as problem:
        io.error(str(problem))
        return 1
    except Exception as problem:  # noqa: BLE001  (a console prints the error instead of a traceback)
        if options.verbose or os.environ.get("VENOMORM_DEBUG"):
            traceback.print_exc()
        io.error(f"{type(problem).__name__}: {problem}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
