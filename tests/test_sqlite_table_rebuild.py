"""SQLite table rebuilds, as Laravel 11 does them: change(), dropForeign(), dropPrimary(), a primary
key or a foreign key added to an existing table, and dropping an indexed column."""

import pytest

from tests.conftest import DRIVER
from venomorm import DB
from venomorm.migrations import Migration, Migrator
from venomorm.schema import Schema
from venomorm.schema.sqliterebuild import (
    ForeignKeysMustBeOff,
    parseCreateTable,
    segmentColumnName,
    splitTopLevel,
)

pytestmark = pytest.mark.skipif(DRIVER != "sqlite", reason="table rebuilds are how SQLite alters tables")


def createSql(table):
    return DB.selectOne("select sql from sqlite_master where type = 'table' and name = ?", [table])["sql"]


def makeAuthorsAndBooks():
    with Schema.create("authors") as table:
        table.id()
        table.string("name", 50)
        table.string("email").unique()
        table.integer("rank").default(0)
    with Schema.create("books") as table:
        table.id()
        table.foreignId("author_id").constrained().cascadeOnDelete()
        table.string("title").index()
    DB.table("authors").insert([{"name": "Ada", "email": "ada@example.com"}, {"name": "Alan", "email": "alan@example.com"}])
    DB.table("books").insert([{"author_id": 1, "title": "Notes"}, {"author_id": 2, "title": "Machines"}])


def test_parsing_create_table_keeps_each_definition_whole():
    segments, suffix = parseCreateTable(
        'CREATE TABLE "t" ("a" varchar check ("a" in (\'x\', \'y,z\')), "b" text default \'(\', '
        'constraint "fk" foreign key ("a") references "u" ("id")) WITHOUT ROWID')
    assert segments == ['"a" varchar check ("a" in (\'x\', \'y,z\'))', '"b" text default \'(\'',
                        'constraint "fk" foreign key ("a") references "u" ("id")']
    assert suffix == "WITHOUT ROWID"
    assert [segmentColumnName(segment) for segment in segments] == ["a", "b", None]
    assert splitTopLevel('"a, b" int, c') == ['"a, b" int', "c"]


def test_change_keeps_rows_indexes_and_children():
    makeAuthorsAndBooks()
    with Schema.table("authors") as table:
        table.string("name", 200).nullable().change()
        table.integer("rank").default(5).change()
    columns = {column["name"]: column for column in Schema.getColumns("authors")}
    assert columns["name"]["nullable"] is True and columns["rank"]["default"] == "5"
    assert DB.table("authors").orderBy("id").pluck("name").all() == ["Ada", "Alan"]
    assert Schema.hasIndex("authors", "authors_email_unique", "unique")
    assert DB.table("books").count() == 2  # the cascade from books to authors never ran
    assert Schema.getForeignKeys("books")[0]["foreign_table"] == "authors"
    assert DB.selectOne("pragma foreign_keys")["foreign_keys"] == 1
    DB.table("authors").insert({"name": None, "email": "anon@example.com"})


def test_autoincrement_continues_after_a_rebuild():
    makeAuthorsAndBooks()
    with Schema.table("authors") as table:
        table.string("name", 80).change()
    assert "autoincrement" in createSql("authors").lower()
    assert DB.table("authors").insertGetId({"name": "Grace", "email": "grace@example.com"}) == 3


def test_drop_foreign_and_add_it_back():
    makeAuthorsAndBooks()
    with Schema.table("books") as table:
        table.dropForeign(["author_id"])
    assert Schema.getForeignKeys("books") == []
    assert Schema.hasIndex("books", "books_title_index")
    DB.table("books").insert({"author_id": 99, "title": "Orphan allowed now"})
    DB.table("books").where("author_id", 99).delete()
    with Schema.table("books") as table:
        table.foreign("author_id").references("id").on("authors").restrictOnDelete()
    [foreign] = Schema.getForeignKeys("books")
    assert foreign["name"] == "books_author_id_foreign" and foreign["on_delete"] == "restrict"
    with pytest.raises(Exception):
        DB.table("books").insert({"author_id": 99, "title": "Orphan"})


def test_drop_foreign_that_was_never_created_is_a_no_op():
    """Foreign keys added to existing tables were skipped on SQLite before; rolling those back still works."""
    makeAuthorsAndBooks()
    before = createSql("books")
    with Schema.table("books") as table:
        table.dropForeign("books_missing_foreign")
    assert createSql("books") == before


def test_foreign_id_constrained_on_an_existing_table():
    makeAuthorsAndBooks()
    with Schema.table("books") as table:
        table.foreignId("editor_id").nullable().constrained("authors").nullOnDelete()
    keys = {tuple(key["columns"]): key for key in Schema.getForeignKeys("books")}
    assert keys[("editor_id",)]["foreign_table"] == "authors" and keys[("editor_id",)]["on_delete"] == "set null"
    assert DB.table("books").count() == 2


def test_drop_primary_and_add_a_composite_primary():
    with Schema.create("tags") as table:
        table.string("code")
        table.string("scope")
        table.primary("code")
    DB.table("tags").insert({"code": "a", "scope": "x"})
    with Schema.table("tags") as table:
        table.dropPrimary()
    assert not Schema.hasIndex("tags", ["code"], "primary")
    with Schema.table("tags") as table:
        table.primary(["code", "scope"])
    assert Schema.hasIndex("tags", ["code", "scope"], "primary")
    assert DB.table("tags").count() == 1


def test_dropping_an_indexed_column_rebuilds_and_a_plain_one_does_not():
    makeAuthorsAndBooks()
    with Schema.table("books") as table:
        table.dropColumn("title")
    assert Schema.getColumnListing("books") == ["id", "author_id"]
    assert Schema.getIndexListing("books") == ["primary"]
    assert Schema.getForeignKeys("books")[0]["columns"] == ["author_id"]
    blueprint = Schema.table("authors")
    blueprint.dropColumn("rank")
    assert Schema.toSql(blueprint) == ['alter table "authors" drop column "rank"']


def test_dropping_a_foreign_key_column_drops_its_constraint():
    makeAuthorsAndBooks()
    with Schema.table("books") as table:
        table.dropConstrainedForeignId("author_id")
    assert Schema.getColumnListing("books") == ["id", "title"]
    assert Schema.getForeignKeys("books") == []


def test_stored_generated_column_added_by_rebuild():
    makeAuthorsAndBooks()
    with Schema.table("authors") as table:
        table.string("label").storedAs("name || ' <' || email || '>'")
    assert DB.table("authors").where("id", 1).value("label") == "Ada <ada@example.com>"


def test_pretend_shows_the_rebuild_without_running_it():
    makeAuthorsAndBooks()
    before = createSql("authors")
    statements = DB.connection().pretend(lambda: Schema.table("authors", lambda table: table.string("name", 9).change()))
    assert statements[1].startswith('create table "__temp__authors"')
    assert any(statement.startswith('insert into "__temp__authors"') for statement in statements)
    assert 'alter table "__temp__authors" rename to "authors"' in statements
    assert createSql("authors") == before


def test_rebuild_refuses_to_cascade_inside_a_transaction():
    makeAuthorsAndBooks()

    def changeAuthors():
        with Schema.table("authors") as table:
            table.string("name", 10).change()

    with pytest.raises(ForeignKeysMustBeOff):
        DB.transaction(changeAuthors)
    assert DB.table("books").count() == 2


def test_migrator_reruns_a_cascading_rebuild_with_foreign_keys_paused(tmp_path):
    makeAuthorsAndBooks()
    (tmp_path / "2024_01_01_000000_widen_author_names.py").write_text(
        "from venomorm import Migration, Schema\n\n\n"
        "class WidenAuthorNames(Migration):\n"
        "    def up(this):\n"
        "        with Schema.table('authors') as table:\n"
        "            table.string('name', 300).change()\n\n"
        "    def down(this):\n"
        "        with Schema.table('authors') as table:\n"
        "            table.string('name', 50).change()\n", encoding="utf-8")
    migrator = Migrator(tmp_path)
    assert migrator.run() == ["2024_01_01_000000_widen_author_names"]
    assert DB.table("books").count() == 2
    assert migrator.rollback() == ["2024_01_01_000000_widen_author_names"]
    assert DB.table("books").count() == 2
    assert DB.selectOne("pragma foreign_keys")["foreign_keys"] == 1


def test_rebuild_keeps_triggers_and_views():
    makeAuthorsAndBooks()
    DB.statement("create view author_emails as select email from authors")
    DB.statement("create table audit (note text)")
    DB.statement("create trigger authors_audit after insert on authors begin insert into audit values (new.name); end")
    with Schema.table("authors") as table:
        table.string("name", 70).change()
    DB.table("authors").insert({"name": "Grace", "email": "grace@example.com"})
    assert DB.table("audit").pluck("note").all() == ["Grace"]
    assert DB.table("author_emails").count() == 3


def test_declarative_migration_with_change():
    makeAuthorsAndBooks()
    from venomorm.schema import string

    class WidenName(Migration):
        table = "authors"
        columns = {"name": string(120).nullable().change()}

    WidenName().up()
    assert next(column for column in Schema.getColumns("authors") if column["name"] == "name")["nullable"] is True
