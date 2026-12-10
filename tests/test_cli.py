"""The standalone `venomorm` console, run in-process inside a throwaway project folder, the way a
Flask, Django or FastAPI project would use it."""

import json
import sys
import textwrap

import pytest

from venomorm import DB
from venomorm.cli import main
from venomorm.console.project import loadProjectSettings, splitConfigSource
from venomorm.model import ModelMeta

FLIGHT_MODELS = '''
from venomorm import HasFactory, MassPrunable, Model


class Voyage(HasFactory, MassPrunable, Model):
    fillable = ['name', 'gate']
    hidden = ['gate']
    casts = {'delayed': 'boolean'}

    def prunable(this):
        return Voyage.where('name', 'like', 'old%')

    def crew(this):
        return this.hasMany('Sailor')


class Sailor(Model):
    def voyage(this):
        return this.belongsTo(Voyage)
'''

FLIGHTS_MIGRATION = '''
from venomorm import Migration, Schema


class CreateVoyagesTable(Migration):
    def up(this):
        with Schema.create('voyages') as table:
            table.id()
            table.string('name').unique()
            table.string('gate').nullable()
            table.boolean('delayed').default(False)
            table.timestamps()
        with Schema.create('sailors') as table:
            table.id()
            table.foreignId('voyage_id').constrained().cascadeOnDelete()

    def down(this):
        Schema.dropIfExists('sailors')
        Schema.dropIfExists('voyages')
'''


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A project with a database.py, a [tool.venomorm] section and the usual folders. The modules it
    imports (app.*, database.*) and the models it defines are forgotten afterwards."""
    (tmp_path / "database.py").write_text(
        "config = {'default': 'sqlite', 'connections': {'sqlite': {'driver': 'sqlite', 'database': 'storage/app.sqlite'}}}\n",
        encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n\n[tool.venomorm]\nmodels = "app/models"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("VENOMORM_CONFIG", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("VENOMORM_ENV", raising=False)
    savedModules = set(sys.modules)
    savedRegistry = dict(ModelMeta.registry)
    savedPath = list(sys.path)
    yield tmp_path
    for name in set(sys.modules) - savedModules:
        if name.split(".")[0] in ("app", "database") or name.startswith("venomorm_project_config_"):
            del sys.modules[name]
    ModelMeta.registry.clear()
    ModelMeta.registry.update(savedRegistry)
    sys.path[:] = savedPath
    DB.purge()


def run(capsys, *arguments):
    code = main(["--no-ansi", *arguments])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def writeVoyages(project):
    (project / "app" / "models").mkdir(parents=True)
    (project / "app" / "models" / "__init__.py").write_text("from .Voyage import Sailor, Voyage\n", encoding="utf-8")
    (project / "app" / "models" / "Voyage.py").write_text(FLIGHT_MODELS, encoding="utf-8")
    (project / "database" / "migrations").mkdir(parents=True)
    (project / "database" / "migrations" / "2024_01_01_000000_create_voyages_table.py").write_text(FLIGHTS_MIGRATION, encoding="utf-8")


def writeSeeders(project):
    (project / "database" / "seeders").mkdir(parents=True, exist_ok=True)
    (project / "database" / "factories").mkdir(parents=True, exist_ok=True)
    (project / "database" / "seeders" / "DatabaseSeeder.py").write_text(textwrap.dedent('''
        from venomorm import Seeder
        from database.seeders.VoyageSeeder import VoyageSeeder


        class DatabaseSeeder(Seeder):
            def run(this):
                this.call(VoyageSeeder)
    '''), encoding="utf-8")
    (project / "database" / "seeders" / "VoyageSeeder.py").write_text(textwrap.dedent('''
        from venomorm import Seeder
        from app.models import Voyage


        class VoyageSeeder(Seeder):
            def run(this):
                Voyage.factory().count(2).create()
                Voyage.create({'name': 'old one'})
    '''), encoding="utf-8")
    (project / "database" / "factories" / "VoyageFactory.py").write_text(textwrap.dedent('''
        from venomorm import Factory, Sequence
        from app.models import Voyage


        class VoyageFactory(Factory):
            model = Voyage

            def definition(this) -> dict:
                return {'name': 'voyage', 'gate': 'A1'}

            def configure(this):
                return this.sequence({'name': 'first'}, {'name': 'second'})
    '''), encoding="utf-8")


# Configuration -------------------------------------------------------------------------------------

def test_config_source_splitting():
    assert splitConfigSource("myapp.settings:DATABASES") == ("myapp.settings", "DATABASES")
    assert splitConfigSource("myapp.settings") == ("myapp.settings", "config")
    assert splitConfigSource("C:\\app\\database.py") == ("C:\\app\\database.py", "config")
    assert splitConfigSource("C:\\app\\database.py:config") == ("C:\\app\\database.py", "config")


def test_settings_read_pyproject_and_defaults(project):
    settings = loadProjectSettings(project)
    assert settings.root == project
    assert settings.migrations == [project / "database" / "migrations"]
    assert settings.seeders == project / "database" / "seeders"
    assert settings.models == "app.models"
    assert settings.config.endswith("database.py:config")


def test_settings_lookup_order(project, monkeypatch):
    (project / "pyproject.toml").write_text(textwrap.dedent('''
        [tool.venomorm]
        config = "settings_module:DATABASES"
        migrations = ["db/migrations", "db/more"]
        seeders = "db/seeders"
        factories = "db/factories"
        schema = "db/schema"
        models = "myapp.models"
        connection = "replica"
    '''), encoding="utf-8")
    settings = loadProjectSettings(project)
    assert settings.config == "settings_module:DATABASES"
    assert settings.migrations == [project / "db" / "migrations", project / "db" / "more"]
    assert (settings.seeders, settings.factories, settings.schema) == (project / "db/seeders", project / "db/factories", project / "db/schema")
    assert settings.models == "myapp.models" and settings.connection == "replica"
    monkeypatch.setenv("VENOMORM_CONFIG", "from_environment:config")
    assert loadProjectSettings(project).config == "from_environment:config"
    assert loadProjectSettings(project, "from_flag:config").config == "from_flag:config"


def test_config_module_attribute_and_callable(project, capsys):
    (project / "database.py").unlink()
    (project / "myconfig.py").write_text(
        "def DATABASES():\n    return {'default': 'main', 'connections': {'main': {'driver': 'sqlite', 'database': 'other.sqlite'}}}\n",
        encoding="utf-8")
    code, out, err = run(capsys, "--config", "myconfig:DATABASES", "migrate:install")
    assert code == 0 and "Migration table created successfully." in out
    assert (project / "other.sqlite").is_file()
    assert DB.getDefaultConnection() == "main"


def test_config_in_config_folder(project, capsys):
    (project / "database.py").unlink()
    (project / "config").mkdir()
    (project / "config" / "database.py").write_text(
        "config = {'default': 'sqlite', 'connections': {'sqlite': {'driver': 'sqlite', 'database': 'from_config_folder.sqlite'}}}\n",
        encoding="utf-8")
    assert run(capsys, "migrate:install")[0] == 0
    assert (project / "from_config_folder.sqlite").is_file()


def test_missing_configuration_is_explained(project, capsys):
    (project / "database.py").unlink()
    code, out, err = run(capsys, "migrate")
    assert code == 1 and "No database configuration was found" in err


def test_list_and_help(project, capsys):
    code, out, err = run(capsys, "list")
    assert code == 0
    for name in ("migrate:install", "migrate:fresh", "db:wipe", "db:show", "db:table", "model:show", "model:prune",
                 "model:types", "schema:dump", "make:model", "make:factory"):
        assert name in out
    assert "\033[" not in out
    code, out, err = run(capsys, "help", "migrate")
    assert code == 0 and "--pretend" in out and "--schema-path" in out
    assert run(capsys, "help", "nope")[0] == 1


# Generators ---------------------------------------------------------------------------------------

def test_make_commands(project, capsys):
    code, out, err = run(capsys, "make:model", "Trip", "-mfs")
    assert code == 0, err
    assert (project / "app" / "models" / "Trip.py").is_file()
    assert "from .Trip import Trip" in (project / "app" / "models" / "__init__.py").read_text(encoding="utf-8")
    factory = (project / "database" / "factories" / "TripFactory.py").read_text(encoding="utf-8")
    assert "from app.models import Trip" in factory and "model = Trip" in factory
    assert (project / "database" / "seeders" / "TripSeeder.py").is_file()
    [migration] = (project / "database" / "migrations").glob("*_create_trips_table.py")
    assert "Schema.create('trips')" in migration.read_text(encoding="utf-8")

    assert run(capsys, "make:migration", "add_gate_to_trips_table")[0] == 0
    [update] = (project / "database" / "migrations").glob("*_add_gate_to_trips_table.py")
    assert "Schema.table('trips')" in update.read_text(encoding="utf-8")
    assert update.name > migration.name  # made later, runs later, even within the same second
    assert run(capsys, "make:migration", "create_custom", "--table=trips")[0] == 0
    code, out, err = run(capsys, "make:migration", "add_gate_to_trips_table")
    assert code == 1 and "already exists" in err
    assert run(capsys, "make:seeder", "Lookup")[0] == 0
    assert (project / "database" / "seeders" / "LookupSeeder.py").is_file()
    assert run(capsys, "make:factory", "Ticket", "--model=Trip")[0] == 0
    assert "model = Trip" in (project / "database" / "factories" / "TicketFactory.py").read_text(encoding="utf-8")
    for file in (project / "app").rglob("*.py"):
        assert "venom import" not in file.read_text(encoding="utf-8")


def test_make_model_appends_to_a_single_models_file(project, capsys):
    (project / "pyproject.toml").write_text('[tool.venomorm]\nmodels = "models.py"\n', encoding="utf-8")
    (project / "models.py").write_text("from venomorm import HasFactory, Model\n\n\nclass First(Model):\n    pass\n", encoding="utf-8")
    assert run(capsys, "make:model", "Second")[0] == 0
    text = (project / "models.py").read_text(encoding="utf-8")
    assert "class First(Model)" in text and "class Second(HasFactory, Model)" in text
    assert text.count("from venomorm import") == 1


# Migrations ---------------------------------------------------------------------------------------

def test_migrate_status_rollback_and_reset(project, capsys):
    writeVoyages(project)
    code, out, err = run(capsys, "migrate", "--pretend")
    assert code == 0 and "create table" in out
    code, out, err = run(capsys, "migrate")
    assert code == 0 and "Migrated:  2024_01_01_000000_create_voyages_table" in out
    code, out, err = run(capsys, "migrate:status")
    assert code == 0
    assert "Migration name" in out and "Batch / Status" in out
    assert "2024_01_01_000000_create_voyages_table" in out and "[1] Ran" in out
    assert run(capsys, "migrate:status", "--pending") == (0, "No pending migrations.\n", "")
    code, out, err = run(capsys, "migrate:rollback", "--pretend")
    assert "drop table" in out
    assert run(capsys, "migrate:rollback")[0] == 0
    code, out, err = run(capsys, "migrate:status", "--pending")
    assert code == 1 and "Pending" in out
    assert run(capsys, "migrate:refresh")[0] == 0
    assert run(capsys, "migrate:rollback", "--batch=1")[0] == 0
    assert run(capsys, "migrate")[0] == 0
    assert run(capsys, "migrate:reset")[0] == 0
    assert DB.connection().getSchemaBuilder().getTableListing() == ["migrations"]


def test_migrate_status_without_a_migrations_table(project, capsys):
    writeVoyages(project)
    code, out, err = run(capsys, "migrate:status")
    assert code == 1 and "Migration table not found." in err


def test_migrate_with_path_option(project, capsys):
    writeVoyages(project)
    other = project / "elsewhere"
    other.mkdir()
    (project / "database" / "migrations" / "2024_01_01_000000_create_voyages_table.py").rename(
        other / "2024_01_01_000000_create_voyages_table.py")
    assert run(capsys, "migrate")[1].strip() == "Nothing to migrate."
    code, out, err = run(capsys, "migrate", "--path", "elsewhere")
    assert code == 0 and "Migrated:" in out


def test_production_needs_force(project, capsys, monkeypatch):
    writeVoyages(project)
    monkeypatch.setenv("APP_ENV", "production")
    code, out, err = run(capsys, "migrate")
    assert code == 1 and "Pass --force" in out
    assert run(capsys, "migrate", "--force")[0] == 0


def test_fresh_with_drop_views_and_seed(project, capsys):
    writeVoyages(project)
    writeSeeders(project)
    assert run(capsys, "migrate")[0] == 0
    DB.statement("create view voyage_names as select name from voyages")
    code, out, err = run(capsys, "migrate:fresh", "--drop-views", "--seed")
    assert code == 0, err
    assert "Dropped all views successfully." in out and "Database seeding completed successfully." in out
    assert "Seeding: VoyageSeeder" in out
    assert DB.table("voyages").orderBy("id").pluck("name").all() == ["first", "second", "old one"]
    assert DB.connection().getSchemaBuilder().getViews() == []


# Seeding --------------------------------------------------------------------------------------------

def test_db_seed_with_class_and_errors(project, capsys):
    writeVoyages(project)
    writeSeeders(project)
    run(capsys, "migrate")
    code, out, err = run(capsys, "db:seed", "--class=VoyageSeeder")
    assert code == 0, err
    assert "Seeded:  VoyageSeeder" in out and DB.table("voyages").count() == 3
    code, out, err = run(capsys, "db:seed", "--class=MissingSeeder")
    assert code == 1 and "No seeder named MissingSeeder" in err and "venomorm make:seeder MissingSeeder" in err


def test_seeder_in_a_snake_case_file(project, capsys):
    writeVoyages(project)
    run(capsys, "migrate")
    (project / "database" / "seeders").mkdir(parents=True)
    (project / "database" / "seeders" / "lookup_seeder.py").write_text(textwrap.dedent('''
        from venomorm import DB, Seeder


        class LookupSeeder(Seeder):
            def run(this):
                DB.table('voyages').insert({'name': 'lookup'})
    '''), encoding="utf-8")
    assert run(capsys, "db:seed", "--class=LookupSeeder")[0] == 0
    assert DB.table("voyages").value("name") == "lookup"


# Database commands ------------------------------------------------------------------------------------

def test_db_show_and_db_table(project, capsys):
    writeVoyages(project)
    writeSeeders(project)
    run(capsys, "migrate", "--seed")
    code, out, err = run(capsys, "db:show", "--counts", "--views")
    assert code == 0, err
    assert "SQLite" in out and "Tables" in out and "voyages" in out and "/ 3" in out and "No views found." in out
    code, out, err = run(capsys, "db:show", "--json", "--counts")
    data = json.loads(out)
    assert data["platform"]["name"] == "SQLite"
    assert {table["table"]: table["rows"] for table in data["tables"]}["voyages"] == 3
    code, out, err = run(capsys, "db:table", "sailors")
    assert code == 0
    assert "voyage_id" in out and "sailors_voyage_id_foreign" in out and "cascade" in out
    data = json.loads(run(capsys, "db:table", "voyages", "--json")[1])
    assert [column["name"] for column in data["columns"]][:2] == ["id", "name"]
    assert any(index["name"] == "voyages_name_unique" for index in data["indexes"])
    code, out, err = run(capsys, "db:table", "nope")
    assert code == 1 and "Table [nope] doesn't exist." in err


def test_db_wipe(project, capsys):
    writeVoyages(project)
    run(capsys, "migrate")
    DB.statement("create view voyage_names as select name from voyages")
    code, out, err = run(capsys, "db:wipe", "--drop-views")
    assert code == 0 and "Dropped all tables successfully." in out
    schema = DB.connection().getSchemaBuilder()
    assert schema.getTableListing() == [] and schema.getViews() == []


# Models -------------------------------------------------------------------------------------------------

def test_model_show(project, capsys):
    writeVoyages(project)
    run(capsys, "migrate")
    code, out, err = run(capsys, "model:show", "Voyage")
    assert code == 0, err
    assert "app.models.Voyage.Voyage" in out and "voyages" in out
    assert "id increments, unique" in out
    assert "gate nullable, fillable, hidden" in out
    assert "boolean" in out and "default: 0" in out
    assert "crew HasMany" in out and "app.models.Voyage.Sailor" in out
    data = json.loads(run(capsys, "model:show", "app.models.Sailor", "--json")[1])
    assert data["table"] == "sailors"
    assert data["relations"] == [{"name": "voyage", "type": "BelongsTo", "related": "app.models.Voyage.Voyage"}]
    code, out, err = run(capsys, "model:show", "Nope")
    assert code == 1 and "Model [Nope] was not found" in err


def test_model_show_lists_observers(project, capsys):
    writeVoyages(project)
    run(capsys, "migrate")
    (project / "app" / "models" / "__init__.py").write_text(textwrap.dedent('''
        from .Voyage import Sailor, Voyage


        class VoyageObserver:
            def created(this, voyage):
                pass


        Voyage.observe(VoyageObserver)
    '''), encoding="utf-8")
    code, out, err = run(capsys, "model:show", "Voyage")
    assert code == 0 and "created" in out and "VoyageObserver.created" in out


def test_model_prune(project, capsys):
    writeVoyages(project)
    writeSeeders(project)
    run(capsys, "migrate", "--seed")
    code, out, err = run(capsys, "model:prune", "--pretend")
    assert code == 0 and "1 [app.models.Voyage.Voyage] records will be pruned." in out
    assert DB.table("voyages").count() == 3
    code, out, err = run(capsys, "model:prune", "--model", "Voyage", "--chunk", "10")
    assert code == 0 and "1 [app.models.Voyage.Voyage] records have been pruned." in out
    assert DB.table("voyages").count() == 2
    assert "No prunable models found." in run(capsys, "model:prune", "--except", "Voyage")[1]


def test_model_types(project, capsys):
    writeVoyages(project)
    run(capsys, "migrate")
    (project / ".gitignore").write_text("*.pyc\n", encoding="utf-8")
    code, out, err = run(capsys, "model:types")
    assert code == 0, err
    stub = (project / ".venomorm" / "types" / "app" / "models" / "Voyage.pyi").read_text(encoding="utf-8")
    assert "class Voyage" in stub and "name" in stub
    assert 'stubPath = ".venomorm/types"' in (project / "pyproject.toml").read_text(encoding="utf-8")
    assert "/.venomorm/" in (project / ".gitignore").read_text(encoding="utf-8")


# Schema dumps --------------------------------------------------------------------------------------------

def test_schema_dump_prune_and_load(project, capsys):
    writeVoyages(project)
    run(capsys, "migrate")
    code, out, err = run(capsys, "schema:dump", "--prune")
    assert code == 0 and "dumped and pruned successfully" in out
    dump = (project / "database" / "schema" / "sqlite-schema.sql").read_text(encoding="utf-8")
    assert 'CREATE TABLE "voyages"' in dump and 'CREATE UNIQUE INDEX "voyages_name_unique"' in dump
    assert "values ('2024_01_01_000000_create_voyages_table', 1)" in dump
    assert list((project / "database" / "migrations").glob("*.py")) == []

    (project / "database" / "migrations" / "2024_02_01_000000_add_port_to_voyages.py").write_text(textwrap.dedent('''
        from venomorm import Migration, Schema


        class AddPortToVoyages(Migration):
            def up(this):
                with Schema.table('voyages') as table:
                    table.string('port').nullable()

            def down(this):
                with Schema.table('voyages') as table:
                    table.dropColumn('port')
    '''), encoding="utf-8")
    assert run(capsys, "db:wipe")[0] == 0
    code, out, err = run(capsys, "migrate")
    assert code == 0, err
    assert "Loading stored database schema" in out
    assert "Migrated:  2024_02_01_000000_add_port_to_voyages" in out
    assert "create_voyages_table" not in out.replace("Loading", "")
    schema = DB.connection().getSchemaBuilder()
    assert schema.hasColumn("voyages", "port") and schema.hasTable("sailors")
    batches = DB.table("migrations").orderBy("id").pluck("batch", "migration").all()
    assert batches == {"2024_01_01_000000_create_voyages_table": 1, "2024_02_01_000000_add_port_to_voyages": 2}
    code, out, err = run(capsys, "migrate:status")
    assert "add_port_to_voyages" in out and "create_voyages_table" not in out

    code, out, err = run(capsys, "schema:dump", "--path", "backups/schema.sql")
    assert code == 0 and (project / "backups" / "schema.sql").is_file()


def test_fresh_loads_the_dump(project, capsys):
    writeVoyages(project)
    run(capsys, "migrate")
    run(capsys, "schema:dump")
    code, out, err = run(capsys, "migrate:fresh")
    assert code == 0 and "Loading stored database schema" in out and "Nothing to migrate." in out


# The Venom bridge shares the same work ------------------------------------------------------------------

def test_venom_bridge_commands_are_registered():
    pytest.importorskip("venom")
    import tomllib
    from importlib import import_module
    from pathlib import Path

    pyproject = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text(encoding="utf-8"))
    entryPoints = pyproject["project"]["entry-points"]["venom.commands"]
    for name in ("db:wipe", "db:show", "db:table", "model:show", "model:prune", "schema:dump", "migrate:install"):
        modulePath, className = entryPoints[name].split(":")
        command = getattr(import_module(modulePath), className)()
        assert command.name == name
    assert pyproject["project"]["scripts"]["venomorm"] == "venomorm.cli:main"
    fresh = getattr(import_module("venomorm.venom.commands"), "MigrateFreshCommand")()
    assert {option.name for option in fresh.parsed.options} >= {"drop-views", "force", "path", "schema-path"}
