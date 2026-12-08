from pathlib import Path

import pytest

from snakeorm import DB, QueryException
from snakeorm.migrations import Migrator
from snakeorm.schema import Blueprint, Schema
from snakeorm.schema.grammar import MySQLSchemaGrammar, PostgresSchemaGrammar

FIXTURES = Path(__file__).parent / "migrations"


def test_create_table_with_blueprint():
    with Schema.create("posts") as table:
        table.id()
        table.string("title")
        table.text("body").nullable()
        table.boolean("published").default(False)
        table.timestamps()
    assert Schema.hasTable("posts")
    assert Schema.getColumnListing("posts") == ["id", "title", "body", "published", "created_at", "updated_at"]
    DB.table("posts").insert({"title": "a"})
    assert DB.table("posts").first()["published"] == 0


def test_alter_table_and_drop():
    Schema.create("posts", lambda table: (table.id(), table.string("title")))
    with Schema.table("posts") as table:
        table.string("slug").nullable()
    assert Schema.hasColumn("posts", "slug")
    with Schema.table("posts") as table:
        table.dropColumn("slug")
        table.renameColumn("title", "headline")
    assert Schema.getColumnListing("posts") == ["id", "headline"]
    Schema.dropIfExists("posts")
    assert not Schema.hasTable("posts")


def test_migrator_runs_rolls_back_and_reports(tmp_path):
    lines = []
    migrator = Migrator(FIXTURES, output=lines.append)

    pretend = migrator.run(pretend=True)
    assert len(pretend) == 3 and Schema.getTables() == ["migrations"]
    assert any(line.strip().startswith("create table") and "users" in line for line in lines)

    ran = migrator.run()
    assert ran == ["2024_01_01_000000_create_users_table", "2024_01_02_000000_create_posts_table", "2024_01_03_000000_add_slug_to_posts"]
    assert Schema.getTables() == ["migrations", "posts", "users"]
    assert Schema.hasColumn("posts", "slug")
    assert all(row["ran"] and row["batch"] == 1 for row in migrator.status())
    assert migrator.run() == [] and "Nothing to migrate." in lines

    DB.table("users").insert({"name": "Ada", "email": "a@x"})
    DB.table("posts").insert({"user_id": 1, "title": "t", "status": "live"})
    with pytest.raises(QueryException):
        DB.table("posts").insert({"user_id": 1, "title": "t", "status": "nope"})
    with pytest.raises(QueryException):
        DB.table("users").insert({"name": "Ada", "email": "a@x"})
    DB.table("users").where("id", 1).delete()
    assert DB.table("posts").count() == 0

    assert migrator.rollback() == list(reversed(ran))
    assert Schema.getTables() == ["migrations"]
    assert migrator.fresh() == ran
    assert migrator.rollback(steps=1) == [ran[-1]]
    assert not Schema.hasColumn("posts", "slug")
    assert migrator.reset() == list(reversed(ran[:2]))


def test_step_batches(tmp_path):
    migrator = Migrator(FIXTURES)
    migrator.run(step=True)
    batches = migrator.repository.getMigrationBatches()
    assert sorted(batches.values()) == [1, 2, 3]
    assert len(migrator.rollback()) == 1


def test_other_grammars_compile_create():
    blueprint = Blueprint("posts", creating=True)
    blueprint.id()
    blueprint.foreignId("user_id").constrained().cascadeOnDelete()
    blueprint.string("title").unique()
    blueprint.boolean("live").default(True)
    blueprint.enum("status", ["a", "b"])
    blueprint.timestamps()

    mysql = MySQLSchemaGrammar().compileCreate(blueprint)
    assert mysql[0].startswith("create table `posts` (`id` bigint unsigned not null auto_increment primary key")
    assert "enum('a', 'b')" in mysql[0] and "on delete cascade" in mysql[0]
    assert mysql[1] == "alter table `posts` add unique `posts_title_unique` (`title`)"

    postgres = PostgresSchemaGrammar().compileCreate(blueprint)
    assert '"id" bigserial primary key not null' in postgres[0]
    assert '"live" boolean not null default true' in postgres[0]
    assert postgres[1] == 'create unique index "posts_title_unique" on "posts" ("title")'


def test_other_grammars_compile_alter():
    alter = Blueprint("posts")
    alter.string("slug").nullable().after("title")
    alter.dropColumn("body")
    alter.integer("views").default(0).change()
    assert MySQLSchemaGrammar().compileAlter(alter) == [
        "alter table `posts` add column `slug` varchar(255) null after `title`",
        "alter table `posts` modify `views` int not null default 0",
        "alter table `posts` drop column `body`",
    ]
    assert PostgresSchemaGrammar().compileAlter(alter)[1:4] == [
        'alter table "posts" alter column "views" type integer',
        'alter table "posts" alter column "views" set not null',
        'alter table "posts" alter column "views" set default 0',
    ]


def test_declarative_list_form_names_columns_positionally():
    from snakeorm import Migration
    from snakeorm.schema import decimal, foreignId, id, string, timestamps

    class CreateOrdersTable(Migration):
        create = "orders"
        columns = [id(), foreignId("user_id"), string("reference", 40).unique(), decimal("total", 10, 2).default(0), timestamps()]

    CreateOrdersTable().up()
    assert Schema.getColumnListing("orders") == ["id", "user_id", "reference", "total", "created_at", "updated_at"]

    class AddNoteToOrders(Migration):
        table = "orders"
        columns = [string("note").nullable()]

    AddNoteToOrders().up()
    assert Schema.hasColumn("orders", "note")
    AddNoteToOrders().down()
    assert not Schema.hasColumn("orders", "note")
