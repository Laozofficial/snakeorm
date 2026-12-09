import pytest

from venomorm import DB, QueryException, Schema
from venomorm.query.grammar import MySQLGrammar, PostgresGrammar


@pytest.fixture
def people():
    with Schema.create("people") as table:
        table.id()
        table.string("name")
        table.integer("age")
        table.string("city").nullable()
    DB.table("people").insert([
        {"name": "Ada", "age": 36, "city": "London"},
        {"name": "Grace", "age": 85, "city": "New York"},
        {"name": "Linus", "age": 54, "city": "Portland"},
    ])


def test_where_and_aggregates(people):
    assert DB.table("people").where("age", ">", 40).count() == 2
    assert DB.table("people").where("city", "London").value("name") == "Ada"
    assert DB.table("people").whereIn("name", ["Ada", "Linus"]).orderBy("age", "desc").pluck("name").all() == ["Linus", "Ada"]
    assert DB.table("people").sum("age") == 175
    assert DB.table("people").where("age", ">", 100).first() is None


def test_nested_where_and_or(people):
    rows = DB.table("people").where(lambda query: query.where("age", "<", 40).orWhere("city", "Portland")).orderBy("name").get()
    assert [row["name"] for row in rows] == ["Ada", "Linus"]


def test_insert_get_id_update_delete(people):
    newId = DB.table("people").insertGetId({"name": "Guido", "age": 68, "city": "Amsterdam"})
    assert newId == 4
    assert DB.table("people").where("id", newId).update({"city": "Haarlem"}) == 1
    assert DB.table("people").find(newId)["city"] == "Haarlem"
    DB.table("people").where("id", newId).increment("age", 2)
    assert DB.table("people").find(newId)["age"] == 70
    assert DB.table("people").where("id", newId).delete() == 1
    assert DB.table("people").count() == 3


def test_paginate(people):
    page = DB.table("people").orderBy("id").paginate(perPage=2, page=2)
    assert page.total() == 3 and page.lastPage() == 2 and len(page.items) == 1
    assert page.toDict()["data"][0]["name"] == "Linus"


def test_paginators_read_the_page_and_path_from_their_resolvers(people):
    from venomorm import Paginator

    request = {"page": "2", "sort": "age"}
    Paginator.currentPageResolver(lambda pageName: request.get(pageName))
    Paginator.currentPathResolver(lambda: "/people")
    Paginator.queryStringResolver(lambda: request)
    try:
        page = DB.table("people").orderBy("id").paginate(2)
        assert page.currentPage() == 2 and page.path == "/people" and page.items[0]["name"] == "Linus"
        assert page.withQueryString().url(1) == "/people?sort=age&page=1"
        simple = DB.table("people").orderBy("id").simplePaginate(2)
        assert simple.currentPage() == 2 and not simple.hasMorePages()
        request["page"] = "nonsense"
        assert DB.table("people").paginate(2).currentPage() == 1
        assert DB.table("people").paginate(2, page=1).currentPage() == 1
    finally:
        Paginator.currentPageResolver(None)
        Paginator.currentPathResolver(None)
        Paginator.queryStringResolver(None)
    assert DB.table("people").paginate(2).path == "/"


def test_transactions_roll_back(people):
    with pytest.raises(RuntimeError):
        with DB.transaction():
            DB.table("people").insert({"name": "Gone", "age": 1})
            raise RuntimeError("boom")
    assert DB.table("people").where("name", "Gone").exists() is False

    result = DB.transaction(lambda: DB.table("people").insertGetId({"name": "Kept", "age": 2}))
    assert DB.table("people").find(result)["name"] == "Kept"


def test_query_exception_carries_sql(people):
    with pytest.raises(QueryException) as caught:
        DB.table("nowhere").get()
    assert "nowhere" in caught.value.sql


def test_to_sql_for_other_grammars(sqliteQuery):
    query = sqliteQuery("users").where("email", "a@b.c").whereNull("deleted_at").orderBy("id").limit(5)
    assert query.toSql() == 'select * from "users" where "email" = ? and "deleted_at" is null order by "id" asc limit 5'
    mysql = MySQLGrammar().compileSelect(query)
    assert mysql.startswith("select * from `users` where `email` = %s")
    postgres = PostgresGrammar().compileSelect(query)
    assert '"users"' in postgres and "%s" in postgres
