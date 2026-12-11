"""SQL Server: the SQL the grammars write. Nothing here needs a server; to run the whole suite
against one, see tests/conftest.py."""

import pytest

from venomorm import DB
from venomorm.exceptions import QueryException
from venomorm.schema.blueprint import Blueprint
from venomorm.schema.grammar import grammarFor
from venomorm.schema.sqlserver import _fullType


@pytest.fixture
def sqlServer():
    DB.addConnection("sqlServerForSql", {"driver": "sqlsrv", "database": "shop"})
    yield DB.connection("sqlServerForSql")
    DB._connections.pop("sqlServerForSql", None)


def test_names_are_wrapped_in_square_brackets(sqlServer):
    assert sqlServer.table("users as u").where("u.name", "Ada").toSql() == "select * from [users] as [u] where [u].[name] = ?"
    assert sqlServer.grammar.wrapValue("odd]name") == "[odd]]name]"
    for alias in ("sqlserver", "mssql"):
        DB.addConnection(alias, {"driver": alias})
        assert DB.connection(alias).table("users").toSql() == "select * from [users]"
        DB._connections.pop(alias, None)


def test_a_limit_is_top_and_skipping_rows_is_offset_fetch(sqlServer):
    assert sqlServer.table("users").limit(5).toSql() == "select top 5 * from [users]"
    assert sqlServer.table("users").distinct().limit(5).toSql() == "select distinct top 5 * from [users]"
    assert sqlServer.table("users").orderBy("name").offset(10).limit(5).toSql() == (
        "select * from [users] order by [name] asc offset 10 rows fetch next 5 rows only")
    assert sqlServer.table("users").offset(10).limit(5).toSql() == (
        "select * from [users] order by (select 0) offset 10 rows fetch next 5 rows only")
    assert sqlServer.table("users").orderBy("id").offset(10).toSql() == "select * from [users] order by [id] asc offset 10 rows"
    assert sqlServer.table("users").offset(0).limit(3).toSql() == "select top 3 * from [users]"


def test_locks_are_table_hints_and_random_order_is_newid(sqlServer):
    assert sqlServer.table("users").where("id", 1).lockForUpdate().toSql() == (
        "select * from [users] with(rowlock,updlock,holdlock) where [id] = ?")
    assert sqlServer.table("users").sharedLock().toSql() == "select * from [users] with(rowlock,holdlock)"
    assert sqlServer.table("users").inRandomOrder().toSql() == "select * from [users] order by newid()"
    assert sqlServer.grammar.compileExists(sqlServer.table("users")) == (
        "select cast(case when exists(select * from [users]) then 1 else 0 end as bit) as [exists]")


def test_unions_dates_and_json(sqlServer):
    union = sqlServer.table("a").union(sqlServer.table("b")).orderBy("id").limit(5)
    assert union.toSql() == ("select * from (select * from [a]) as [temp_table] union select * from (select * from [b]) as [temp_table] "
                             "order by [id] asc offset 0 rows fetch next 5 rows only")
    assert sqlServer.table("posts").whereDate("created_at", "2026-01-01").toSql() == "select * from [posts] where cast([created_at] as date) = ?"
    assert sqlServer.table("posts").whereYear("created_at", 2026).toSql() == "select * from [posts] where year([created_at]) = ?"
    assert sqlServer.table("users").where("meta->tags[0]->name", "x").toSql() == (
        "select * from [users] where json_value([meta], '$.\"tags\"[0].\"name\"') = ?")
    assert sqlServer.table("users").whereJsonContains("meta->roles", "admin").toSql() == (
        "select * from [users] where ? in (select [value] from openjson([meta], '$.\"roles\"'))")
    assert sqlServer.table("users").whereJsonLength("meta->roles", ">", 1).toSql() == (
        "select * from [users] where (select count(*) from openjson([meta], '$.\"roles\"')) > ?")


def test_writes_return_the_new_id_and_upsert_is_a_merge(sqlServer):
    grammar = sqlServer.grammar
    assert grammar.compileInsertGetId(sqlServer.table("users"), {"email": "a@b.c"}, None) == (
        "insert into [users] ([email]) output inserted.[id] values (?)")
    assert grammar.compileInsertGetId(sqlServer.table("users"), {}, "user_id") == "insert into [users] output inserted.[user_id] default values"
    assert grammar.compileUpsert(sqlServer.table("users"), [{"email": "a", "name": "b"}, {"email": "c", "name": "d"}], ["email"], ["name"]) == (
        "merge [users] using (values (?, ?), (?, ?)) [venom_source] ([email], [name]) on [venom_source].[email] = [users].[email] "
        "when matched then update set [name] = [venom_source].[name] "
        "when not matched then insert ([email], [name]) values ([venom_source].[email], [venom_source].[name]);")
    joined = sqlServer.table("posts as p").join("users as u", "u.id", "=", "p.user_id").where("u.banned", True)
    assert grammar.compileDelete(joined) == "delete [p] from [posts] as [p] inner join [users] as [u] on [u].[id] = [p].[user_id] where [u].[banned] = ?"
    assert grammar.compileUpdateWithBindings(joined, {"p.hidden": True})[0] == (
        "update [p] set [p].[hidden] = ? from [posts] as [p] inner join [users] as [u] on [u].[id] = [p].[user_id] where [u].[banned] = ?")
    with pytest.raises(QueryException, match="no insert-or-ignore"):
        grammar.compileInsertOrIgnore(sqlServer.table("users"), [{"email": "a"}])


def test_transactions_use_sql_servers_words(sqlServer):
    grammar = sqlServer.grammar
    assert (grammar.beginStatement, grammar.commitStatement, grammar.rollbackStatement) == (
        "begin transaction", "commit transaction", "rollback transaction")
    assert grammar.savepointStatement("trans2") == "save transaction trans2"
    assert grammar.rollbackToSavepointStatement("trans2") == "rollback transaction trans2"
    assert grammar.releaseSavepointStatement("trans2") is None
    assert grammar.placeholders("select * from [users] where [name] like '50%' and [id] = ?") == (
        "select * from [users] where [name] like '50%%' and [id] = %s")


def test_create_table_uses_sql_server_types():
    grammar = grammarFor("sqlsrv")
    table = Blueprint("posts")
    table.creating = True
    table.id()
    table.string("title")
    table.text("body").nullable()
    table.boolean("published").default(False)
    table.json("meta").nullable()
    table.decimal("price", 10, 2)
    table.uuid("public_id")
    table.timestamps()
    table.foreignId("user_id").constrained().restrictOnDelete()
    table.unique("title")
    create, unique = grammar.compileCreate(table)
    assert create == (
        "create table [posts] ([id] bigint not null identity primary key, [title] nvarchar(255) not null, "
        "[body] nvarchar(max) null, [published] bit not null default 0, [meta] nvarchar(max) null, "
        "[price] decimal(10, 2) not null, [public_id] char(36) not null, [created_at] datetime2(0) null, "
        "[updated_at] datetime2(0) null, [user_id] bigint not null, "
        "constraint [posts_user_id_foreign] foreign key ([user_id]) references [users] ([id]) on delete no action)")
    assert unique == "create unique index [posts_title_unique] on [posts] ([title])"


def test_alter_table_statements():
    grammar = grammarFor("mssql")
    table = Blueprint("posts")
    table.string("slug").nullable()
    table.renameColumn("title", "headline")
    table.dropColumn("body")
    table.dropIndex("posts_title_unique")
    table.rename("articles")
    statements = grammar.compileAlter(table)
    assert statements[0] == "alter table [posts] add [slug] nvarchar(255) null"
    assert "exec sp_rename N'[posts].[title]', N'headline', N'COLUMN'" in statements
    assert "alter table [posts] drop column [body]" in statements
    assert any("drop constraint" in statement and "default_object_id <> 0" in statement for statement in statements)
    assert "drop index [posts_title_unique] on [posts]" in statements
    assert "exec sp_rename N'[posts]', N'articles'" in statements

    computed = Blueprint("orders")
    computed.creating = True
    computed.integer("quantity")
    computed.integer("total").storedAs("quantity * 2")
    assert grammar.compileCreate(computed)[0] == "create table [orders] ([quantity] int not null, [total] as (quantity * 2) persisted)"


def test_column_types_read_back_as_they_are_written():
    assert _fullType({"type_name": "nvarchar", "max_length": 510}) == "nvarchar(255)"
    assert _fullType({"type_name": "nvarchar", "max_length": -1}) == "nvarchar(max)"
    assert _fullType({"type_name": "char", "max_length": 36}) == "char(36)"
    assert _fullType({"type_name": "decimal", "number_precision": 10, "scale": 2}) == "decimal(10, 2)"
    assert _fullType({"type_name": "datetime2", "scale": 0}) == "datetime2(0)"
    assert _fullType({"type_name": "bigint"}) == "bigint"


def test_a_missing_driver_names_the_extra_to_install(sqlServer, monkeypatch):
    import builtins

    realImport = builtins.__import__

    def withoutDriver(name, *arguments, **keywords):
        if name == "pymssql":
            raise ImportError("No module named pymssql")
        return realImport(name, *arguments, **keywords)

    monkeypatch.setattr(builtins, "__import__", withoutDriver)
    with pytest.raises(ImportError, match=r"venom-orm\[sqlsrv\]"):
        sqlServer.select("select 1 as one")
