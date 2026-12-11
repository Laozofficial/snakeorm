"""Laravel 12 schema parity: column types, modifiers, indexes and introspection on every grammar.

The SQL for MySQL and PostgreSQL is checked as strings, so it is covered without a server; the
tests that touch a database run on whichever driver the suite runs on.
"""

import pytest

from tests.conftest import DRIVER
from venomorm import DB
from venomorm.migrations import Migration
from venomorm.schema import Blueprint, Schema
from venomorm.schema.grammar import MySQLSchemaGrammar, PostgresSchemaGrammar, SQLiteSchemaGrammar, grammarFor

mysql = MySQLSchemaGrammar()
postgres = PostgresSchemaGrammar()
sqlite = SQLiteSchemaGrammar()


def created(build):
    blueprint = Blueprint("places", creating=True)
    build(blueprint)
    return blueprint


def altered(build):
    blueprint = Blueprint("places")
    build(blueprint)
    return blueprint


def column(grammar, build):
    blueprint = created(build)
    return grammar.compileColumn(blueprint.columns[-1])


# Timezone columns -------------------------------------------------------------------------------

def test_timezone_columns_on_every_grammar():
    assert column(postgres, lambda table: table.timestampTz("seen_at")) == '"seen_at" timestamp(0) with time zone not null'
    assert column(postgres, lambda table: table.timestampTz("seen_at", 6)) == '"seen_at" timestamp(6) with time zone not null'
    assert column(postgres, lambda table: table.dateTimeTz("at")) == '"at" timestamp(0) with time zone not null'
    assert column(postgres, lambda table: table.timeTz("at")) == '"at" time(0) with time zone not null'
    assert column(mysql, lambda table: table.timestampTz("seen_at")) == "`seen_at` timestamp not null"
    assert column(mysql, lambda table: table.dateTimeTz("at", 3)) == "`at` datetime(3) not null"
    assert column(mysql, lambda table: table.timeTz("at", 2)) == "`at` time(2) not null"
    assert column(sqlite, lambda table: table.timestampTz("seen_at")) == '"seen_at" datetime not null'
    assert column(sqlite, lambda table: table.timeTz("at")) == '"at" time not null'


def test_timestamps_tz_and_soft_deletes_tz_are_nullable_pairs():
    blueprint = created(lambda table: (table.timestampsTz(), table.softDeletesTz()))
    assert [(column.name, column.columnType, column.isNullable) for column in blueprint.columns] == [
        ("created_at", "timestampTz", True), ("updated_at", "timestampTz", True), ("deleted_at", "timestampTz", True)]
    assert [column.name for column in created(lambda table: table.nullableTimestampsTz()).columns] == ["created_at", "updated_at"]


# ULIDs and UUID morphs --------------------------------------------------------------------------

def test_ulid_columns_and_morphs():
    assert column(mysql, lambda table: table.ulid("id")) == "`id` char(26) not null"
    assert column(postgres, lambda table: table.foreignUlid("owner_id")) == '"owner_id" char(26) not null'
    blueprint = created(lambda table: table.ulidMorphs("taggable"))
    assert [(column.name, column.columnType) for column in blueprint.columns] == [("taggable_type", "string"), ("taggable_id", "char")]
    assert blueprint.indexes[0].indexName == "places_taggable_type_taggable_id_index"
    nullable = created(lambda table: table.nullableUlidMorphs("taggable"))
    assert all(column.isNullable for column in nullable.columns)


def test_uuid_morphs():
    blueprint = created(lambda table: table.uuidMorphs("owner", "owner_lookup"))
    assert [(column.name, column.columnType) for column in blueprint.columns] == [("owner_type", "string"), ("owner_id", "uuid")]
    assert blueprint.indexes[0].indexName == "owner_lookup"
    assert column(postgres, lambda table: table.uuidMorphs("owner")) == '"owner_id" uuid not null'
    assert all(column.isNullable for column in created(lambda table: table.nullableUuidMorphs("owner")).columns)


# Spatial ---------------------------------------------------------------------------------------

def test_spatial_columns():
    assert column(postgres, lambda table: table.geometry("area")) == '"area" geometry not null'
    assert column(postgres, lambda table: table.geometry("spot", "point", 4326)) == '"spot" geometry(point,4326) not null'
    assert column(postgres, lambda table: table.geography("spot", "Point")) == '"spot" geography(point,4326) not null'
    assert column(mysql, lambda table: table.geometry("spot", "point", 4326)) == "`spot` point srid 4326 not null"
    assert column(mysql, lambda table: table.geography("area")) == "`area` geometry srid 4326 not null"
    assert column(mysql, lambda table: table.geometry("area")) == "`area` geometry not null"
    maria = grammarFor("mariadb")
    assert column(maria, lambda table: table.geometry("spot", "point", 4326)) == "`spot` point ref_system_id=4326 not null"
    assert column(sqlite, lambda table: table.geography("spot", "point")) == '"spot" text not null'


# Generated columns -----------------------------------------------------------------------------

def test_generated_columns():
    stored = lambda table: table.string("full_name").storedAs("first || ' ' || last")  # noqa: E731
    virtual = lambda table: table.string("upper_name").virtualAs("upper(name)")  # noqa: E731
    assert column(sqlite, stored) == "\"full_name\" varchar as (first || ' ' || last) stored"
    assert column(sqlite, virtual) == '"upper_name" varchar as (upper(name)) virtual'
    assert column(mysql, virtual) == "`upper_name` varchar(255) as (upper(name)) virtual"
    assert column(mysql, lambda table: table.integer("total").storedAs("a + b").nullable(False)) == \
        "`total` int as (a + b) stored not null"
    assert column(postgres, stored) == "\"full_name\" varchar(255) generated always as (first || ' ' || last) stored"
    with pytest.raises(ValueError, match="virtualAs"):
        column(postgres, virtual)


def test_generated_column_ignores_default():
    assert column(mysql, lambda table: table.integer("total").virtualAs("a + b").default(3)) == "`total` int as (a + b) virtual"


# Modifiers --------------------------------------------------------------------------------------

def test_invisible_is_mysql_only():
    assert column(mysql, lambda table: table.string("secret").invisible()) == "`secret` varchar(255) not null invisible"
    assert column(postgres, lambda table: table.string("secret").invisible()) == '"secret" varchar(255) not null'
    assert column(sqlite, lambda table: table.string("secret").invisible()) == '"secret" varchar not null'


def test_charset_and_collation():
    build = lambda table: table.string("name").charset("utf8mb4").collation("utf8mb4_unicode_ci")  # noqa: E731
    assert column(mysql, build) == "`name` varchar(255) character set utf8mb4 collate 'utf8mb4_unicode_ci' not null"
    assert column(postgres, lambda table: table.string("name").collation("C")) == '"name" varchar(255) collate "C" not null'
    assert column(sqlite, lambda table: table.string("name").collation("nocase")) == '"name" varchar collate "nocase" not null'


def test_use_current_on_update_and_comments():
    build = lambda table: table.timestamp("touched_at").useCurrent().useCurrentOnUpdate().comment("Last touch")  # noqa: E731
    assert column(mysql, build) == \
        "`touched_at` timestamp not null default CURRENT_TIMESTAMP on update CURRENT_TIMESTAMP comment 'Last touch'"
    assert column(postgres, build) == '"touched_at" timestamp(0) without time zone not null default CURRENT_TIMESTAMP'
    statements = postgres.compileCreate(created(lambda table: (table.id(), table.string("name").comment("It's the name"),
                                                               table.comment("Places to go"))))
    assert statements[1:] == ['comment on table "places" is \'Places to go\'',
                              'comment on column "places"."name" is \'It\'\'s the name\'']


def test_starting_values():
    build = lambda table: (table.id().startingValue(1000), table.string("name"))  # noqa: E731
    assert mysql.compileCreate(created(build))[-1] == "alter table `places` auto_increment = 1000"
    assert postgres.compileCreate(created(build))[-1] == "select setval(pg_get_serial_sequence('\"places\"', 'id'), 1000, false)"
    assert created(lambda table: table.id().from_(5)).columns[0].startingValueNumber == 5
    assert sqlite.compileCreate(created(build))[-2].startswith("update sqlite_sequence set seq = 999")


# Indexes ----------------------------------------------------------------------------------------

def test_full_text_indexes():
    build = lambda table: (table.text("title"), table.text("body"), table.fullText(["title", "body"]))  # noqa: E731
    assert mysql.compileCreate(created(build))[1] == "alter table `places` add fulltext `places_title_body_fulltext` (`title`, `body`)"
    assert postgres.compileCreate(created(build))[1] == (
        'create index "places_title_body_fulltext" on "places" using gin '
        "((to_tsvector('english', \"title\") || to_tsvector('english', \"body\")))")
    german = created(lambda table: table.fullText("body", "body_search", "german"))
    assert "to_tsvector('german', \"body\")" in postgres.compileAlter(german)[0]
    assert sqlite.compileCreate(created(build)) == [sqlite.compileCreate(created(build))[0]]  # skipped on SQLite
    assert created(lambda table: table.text("body").fulltext()).indexes[0].indexType == "fulltext"


def test_spatial_indexes():
    build = lambda table: table.geometry("area").spatialIndex()  # noqa: E731
    assert mysql.compileCreate(created(build))[1] == "alter table `places` add spatial index `places_area_spatialindex` (`area`)"
    assert postgres.compileCreate(created(build))[1] == 'create index "places_area_spatialindex" on "places" using gist ("area")'
    assert len(sqlite.compileCreate(created(build))) == 1


def test_dropping_and_renaming_indexes():
    blueprint = altered(lambda table: (table.dropFullText(["title", "body"]), table.dropSpatialIndex(["area"]),
                                       table.renameIndex("old_name", "new_name")))
    assert mysql.compileAlter(blueprint) == [
        "alter table `places` drop index `places_title_body_fulltext`",
        "alter table `places` drop index `places_area_spatialindex`",
        "alter table `places` rename index `old_name` to `new_name`",
    ]
    assert postgres.compileAlter(blueprint) == [
        'drop index "places_title_body_fulltext"',
        'drop index "places_area_spatialindex"',
        'alter index "old_name" rename to "new_name"',
    ]


def test_existing_sql_is_unchanged():
    """The SQL tables were created with before this release stays byte for byte the same."""
    blueprint = created(lambda table: (table.id(), table.string("title").nullable().after("id"), table.timestamps()))
    assert mysql.compileCreate(blueprint)[0] == (
        "create table `places` (`id` bigint unsigned not null auto_increment primary key, "
        "`title` varchar(255) null after `id`, `created_at` timestamp null, `updated_at` timestamp null)")
    assert postgres.compileCreate(blueprint)[0] == (
        'create table "places" ("id" bigserial primary key not null, "title" varchar(255) null, '
        '"created_at" timestamp(0) without time zone null, "updated_at" timestamp(0) without time zone null)')


# Declarative helpers ------------------------------------------------------------------------------

def test_declarative_helpers_for_new_columns():
    from venomorm.schema import softDeletesTz, timestampsTz, ulid, ulidMorphs

    class CreateTrips(Migration):
        create = "trips"
        columns = {"id": ulid(), "taggable": ulidMorphs(), "timestamps": timestampsTz(), "deleted_at": softDeletesTz()}

    CreateTrips().up()
    assert Schema.getColumnListing("trips") == ["id", "taggable_type", "taggable_id", "created_at", "updated_at", "deleted_at"]
    assert CreateTrips()._declaredColumnNames() == ["id", "taggable_type", "taggable_id", "created_at", "updated_at", "deleted_at"]


# Running on the database ---------------------------------------------------------------------------

def makeAuthorsAndBooks():
    with Schema.create("authors") as table:
        table.id()
        table.string("name").unique()
    with Schema.create("books") as table:
        table.id()
        table.foreignId("author_id").constrained().cascadeOnDelete()
        table.string("title")
        table.index(["author_id", "title"])


def test_new_columns_run_on_the_database():
    with Schema.create("events") as table:
        table.id()
        table.ulid("public_id")
        table.timestampTz("starts_at").nullable()
        table.timeTz("doors").nullable()
        table.uuidMorphs("owner")
        table.timestampsTz()
    assert Schema.hasColumns("events", ["public_id", "starts_at", "doors", "owner_type", "owner_id", "created_at"])
    assert Schema.hasIndex("events", ["owner_type", "owner_id"])


def test_get_tables_and_table_listing():
    makeAuthorsAndBooks()
    assert Schema.getTableListing() == ["authors", "books"]
    tables = Schema.getTables()
    assert tables == ["authors", "books"] and "books" in tables
    assert tables[0]["name"] == "authors" and set(tables[0].keys()) >= {"name", "schema", "size", "comment", "collation", "engine"}


def test_get_indexes_and_has_index():
    makeAuthorsAndBooks()
    indexes = {index["name"]: index for index in Schema.getIndexes("books")}
    assert indexes["books_author_id_title_index"]["columns"] == ["author_id", "title"]
    assert any(index["primary"] and index["columns"] == ["id"] for index in indexes.values())
    assert Schema.hasIndex("authors", "authors_name_unique")
    assert Schema.hasIndex("authors", ["name"], "unique")
    assert Schema.hasIndex("books", ["id"], "primary")
    assert not Schema.hasIndex("books", ["title"])
    assert not Schema.hasIndex("books", ["author_id", "title"], "unique")


def test_get_foreign_keys():
    makeAuthorsAndBooks()
    [foreign] = Schema.getForeignKeys("books")
    assert foreign["name"] == "books_author_id_foreign"
    assert foreign["columns"] == ["author_id"] and foreign["foreign_table"] == "authors" and foreign["foreign_columns"] == ["id"]
    assert foreign["on_delete"] == "cascade"
    assert foreign["on_update"] in ("no action", "restrict")  # MariaDB names the default restrict


def test_views():
    makeAuthorsAndBooks()
    DB.statement("create view author_names as select name from authors")
    assert [view["name"] for view in Schema.getViews()] == ["author_names"]
    assert Schema.hasView("author_names") and "author_names" not in Schema.getTableListing()
    Schema.dropAllViews()
    assert Schema.getViews() == []


def test_when_table_has_column():
    makeAuthorsAndBooks()
    Schema.whenTableHasColumn("authors", "name", lambda table: table.string("nickname").nullable())
    Schema.whenTableDoesntHaveColumn("authors", "nickname", lambda table: table.string("never").nullable())
    Schema.whenTableDoesntHaveColumn("authors", "bio", lambda table: table.text("bio").nullable())
    Schema.whenTableHasColumn("authors", "missing", lambda table: table.string("never_either").nullable())
    assert Schema.getColumnListing("authors") == ["id", "name", "nickname", "bio"]


@pytest.mark.skipif(DRIVER == "pgsql", reason="PostgreSQL only defers constraints declared DEFERRABLE, as in Laravel")
def test_without_foreign_key_constraints_turns_them_back_on():
    makeAuthorsAndBooks()

    def insertOrphan():
        DB.table("books").insert({"author_id": 99, "title": "Orphan"})
        DB.table("books").where("author_id", 99).delete()
        return "done"

    assert Schema.withoutForeignKeyConstraints(insertOrphan) == "done"
    with pytest.raises(Exception):
        DB.table("books").insert({"author_id": 98, "title": "Rejected"})


def test_get_columns_reports_defaults_and_auto_increment():
    with Schema.create("counters") as table:
        table.id()
        table.integer("hits").default(0)
        table.string("label").nullable()
    columns = {column["name"]: column for column in Schema.getColumns("counters")}
    assert columns["id"]["auto_increment"] is True
    assert columns["hits"]["auto_increment"] is False and str(columns["hits"]["default"]).strip("'()") == "0"
    assert columns["label"]["nullable"] is True


@pytest.mark.skipif(DRIVER == "pgsql", reason="PostgreSQL only stores generated columns")
def test_virtual_generated_column_runs():
    with Schema.create("people") as table:
        table.id()
        table.string("first")
        table.string("last")
        table.string("shout").virtualAs({"sqlite": "upper(first)", "sqlsrv": "upper([first])"}.get(DRIVER, "upper(`first`)"))
    DB.table("people").insert({"first": "ada", "last": "lovelace"})
    assert DB.table("people").value("shout") == "ADA"


def test_stored_generated_column_runs():
    expression = {"sqlite": "first || ' ' || last", "pgsql": "first || ' ' || last",
                  "sqlsrv": "concat([first], ' ', [last])"}.get(DRIVER, "concat(`first`, ' ', `last`)")
    with Schema.create("people") as table:
        table.id()
        table.string("first")
        table.string("last")
        table.string("full_name").storedAs(expression)
    DB.table("people").insert({"first": "Ada", "last": "Lovelace"})
    assert DB.table("people").value("full_name") == "Ada Lovelace"
    generation = next(column for column in Schema.getColumns("people") if column["name"] == "full_name")["generation"]
    assert generation["type"] == "stored"


def test_starting_value_runs():
    with Schema.create("tickets") as table:
        table.id().startingValue(500)
        table.string("code")
    DB.table("tickets").insert({"code": "a"})
    assert DB.table("tickets").value("id") == 500


@pytest.mark.skipif(DRIVER == "sqlsrv", reason="a SQL Server full text index needs a catalog, made by hand")
def test_full_text_index_runs():
    with Schema.create("articles") as table:
        table.id()
        table.string("title")
        table.text("body").fulltext()
    names = Schema.getIndexListing("articles")
    if DRIVER == "sqlite":
        assert "articles_body_fulltext" not in names  # SQLite has no full text index on ordinary tables
    else:
        assert "articles_body_fulltext" in names
        with Schema.table("articles") as table:
            table.dropFullText(["body"])
        assert "articles_body_fulltext" not in Schema.getIndexListing("articles")


def test_rename_index_runs():
    makeAuthorsAndBooks()
    with Schema.table("books") as table:
        table.renameIndex("books_author_id_title_index", "books_lookup")
    assert Schema.hasIndex("books", "books_lookup")
    assert not Schema.hasIndex("books", "books_author_id_title_index")


def test_change_drop_foreign_and_drop_primary_run_everywhere():
    makeAuthorsAndBooks()
    DB.table("authors").insert({"name": "Ada"})
    DB.table("books").insert({"author_id": 1, "title": "Notes"})
    if DRIVER == "sqlsrv":
        # SQL Server will not change a column while an index uses it
        with Schema.table("authors") as table:
            table.dropUnique(["name"])
    with Schema.table("authors") as table:
        table.string("name", 100).nullable().change()
    assert next(column for column in Schema.getColumns("authors") if column["name"] == "name")["nullable"] is True
    assert DB.table("books").count() == 1
    with Schema.table("books") as table:
        table.dropForeign(["author_id"])
    assert Schema.getForeignKeys("books") == []
    with Schema.table("books") as table:
        table.foreign("author_id").references("id").on("authors").restrictOnDelete()
    assert Schema.getForeignKeys("books")[0]["on_delete"] == ("no action" if DRIVER == "sqlsrv" else "restrict")
