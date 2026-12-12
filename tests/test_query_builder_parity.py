"""Laravel 12 query builder parity: the SQL each grammar writes, and the results on the test database.

SQL assertions build the query on a stand-in connection that only carries a grammar, so every
grammar is checked locally. Execution tests run on whichever driver the suite runs on."""

import datetime

import pytest

from tests.conftest import DRIVER
from venomorm import DB, Schema
from venomorm.connection import Expression
from venomorm.exceptions import MultipleRecordsFoundException, QueryException, RecordsNotFoundException
from venomorm.query.builder import Builder
from venomorm.query.grammar import MySQLGrammar, PostgresGrammar, SQLiteGrammar

GRAMMARS = {"sqlite": SQLiteGrammar(), "mysql": MySQLGrammar(), "pgsql": PostgresGrammar()}


class GrammarOnlyConnection:
    """Enough of a connection to build and compile queries, never to run them."""

    def __init__(this, grammar) -> None:
        this.grammar = grammar
        this.driver = "none"


def queryOn(driver: str, table: str = "users") -> Builder:
    return Builder(GrammarOnlyConnection(GRAMMARS[driver])).from_(table)


def sqlFor(build) -> dict:
    return {driver: build(driver).toSql() for driver in GRAMMARS}


# JSON ----------------------------------------------------------------------------


def test_json_paths_in_where_select_order_and_group():
    sql = sqlFor(lambda driver: queryOn(driver).select("meta->tags[0] as tag").where("meta->profile->name", "Ada")
                 .groupBy("meta->team").orderBy("meta->rank"))
    assert sql["sqlite"] == ('select json_extract("meta", \'$."tags"[0]\') as "tag" from "users" where json_extract("meta", \'$."profile"."name"\') = ? '
                             'group by json_extract("meta", \'$."team"\') order by json_extract("meta", \'$."rank"\') asc')
    assert sql["mysql"] == ("select json_unquote(json_extract(`meta`, '$.\"tags\"[0]')) as `tag` from `users` "
                            "where json_unquote(json_extract(`meta`, '$.\"profile\".\"name\"')) = %s "
                            "group by json_unquote(json_extract(`meta`, '$.\"team\"')) order by json_unquote(json_extract(`meta`, '$.\"rank\"')) asc")
    assert sql["pgsql"] == ('select "meta"->\'tags\'->>0 as "tag" from "users" where "meta"->\'profile\'->>\'name\' = %s '
                            'group by "meta"->>\'team\' order by "meta"->>\'rank\' asc')


def test_json_array_index_segment_and_booleans():
    sql = sqlFor(lambda driver: queryOn(driver).where("meta->[0]", "x").where("meta->active", True).orWhere("meta->blocked", "!=", False))
    assert sql["sqlite"] == ('select * from "users" where json_extract("meta", \'$[0]\') = ? and json_extract("meta", \'$."active"\') = true '
                             'or json_extract("meta", \'$."blocked"\') != false')
    assert sql["mysql"] == ("select * from `users` where json_unquote(json_extract(`meta`, '$[0]')) = %s "
                            "and json_extract(`meta`, '$.\"active\"') = true or json_extract(`meta`, '$.\"blocked\"') != false")
    assert sql["pgsql"] == ('select * from "users" where "meta"->>0 = %s and ("meta"->\'active\')::jsonb = \'true\'::jsonb '
                            'or ("meta"->\'blocked\')::jsonb != \'false\'::jsonb')
    assert queryOn("pgsql").where("meta->active", True).getBindings() == []


def test_json_contains_and_keys_and_length_sql():
    contains = {driver: queryOn(driver).whereJsonContains("meta->tags", ["a", "b"]).orWhereJsonDoesntContain("meta", "x") for driver in GRAMMARS}
    assert contains["mysql"].toSql() == "select * from `users` where json_contains(`meta`, %s, '$.\"tags\"') or not json_contains(`meta`, %s)"
    assert contains["mysql"].getBindings() == ['["a", "b"]', '"x"']
    assert contains["pgsql"].toSql() == 'select * from "users" where ("meta"->\'tags\')::jsonb @> %s::jsonb or not ("meta")::jsonb @> %s::jsonb'
    assert contains["sqlite"].toSql() == (
        'select * from "users" where (exists (select 1 from json_each("meta", \'$."tags"\') where json_each.value is ?) '
        'and exists (select 1 from json_each("meta", \'$."tags"\') where json_each.value is ?)) '
        'or not exists (select 1 from json_each("meta") where json_each.value is ?)')
    assert contains["sqlite"].getBindings() == ["a", "b", "x"]

    keys = sqlFor(lambda driver: queryOn(driver).whereJsonContainsKey("meta->a->b").whereJsonDoesntContainKey("meta->list[1]"))
    assert keys["sqlite"] == 'select * from "users" where json_type("meta", \'$."a"."b"\') is not null and not json_type("meta", \'$."list"[1]\') is not null'
    assert keys["mysql"] == ("select * from `users` where ifnull(json_contains_path(`meta`, 'one', '$.\"a\".\"b\"'), 0) "
                             "and not ifnull(json_contains_path(`meta`, 'one', '$.\"list\"[1]'), 0)")
    assert keys["pgsql"] == ('select * from "users" where coalesce(jsonb_exists(("meta"->\'a\')::jsonb, \'b\'), false) and not '
                             'case when jsonb_typeof(("meta"->\'list\')::jsonb) = \'array\' then jsonb_array_length(("meta"->\'list\')::jsonb) > 1 else false end')

    length = sqlFor(lambda driver: queryOn(driver).whereJsonLength("meta->tags", ">", 1).orWhereJsonLength("meta", 0))
    assert length["sqlite"] == 'select * from "users" where json_array_length("meta", \'$."tags"\') > ? or json_array_length("meta") = ?'
    assert length["mysql"] == "select * from `users` where json_length(`meta`, '$.\"tags\"') > %s or json_length(`meta`) = %s"
    assert length["pgsql"] == 'select * from "users" where jsonb_array_length(("meta"->\'tags\')::jsonb) > %s or jsonb_array_length(("meta")::jsonb) = %s'


def test_json_path_quotes_are_escaped():
    assert "'$.\"it''s\"'" in queryOn("sqlite").where("meta->it's", 1).toSql()
    assert "->>'it''s'" in queryOn("pgsql").where("meta->it's", 1).toSql()


def test_json_update_sql():
    values = {"meta->a->b": True, "name": "x", "meta->c": [1], "meta->n": 3}
    sqlite, sqliteBindings = GRAMMARS["sqlite"].compileUpdateWithBindings(queryOn("sqlite").where("id", 1), values)
    assert sqlite == ('update "users" set "meta" = json_set(ifnull("meta", json(\'{}\')), \'$."a"."b"\', json(\'true\'), \'$."c"\', json(?), '
                      '\'$."n"\', ?), "name" = ? where "id" = ?')
    assert sqliteBindings == ["[1]", 3, "x", 1]
    mysql, mysqlBindings = GRAMMARS["mysql"].compileUpdateWithBindings(queryOn("mysql").where("id", 1), values)
    assert mysql == ("update `users` set `meta` = json_set(ifnull(`meta`, json_object()), '$.\"a\".\"b\"', true, '$.\"c\"', cast(%s as json), "
                     "'$.\"n\"', %s), `name` = %s where `id` = %s")
    assert mysqlBindings == ["[1]", 3, "x", 1]
    pgsql, pgsqlBindings = GRAMMARS["pgsql"].compileUpdateWithBindings(queryOn("pgsql").where("id", 1), values)
    assert pgsql == ('update "users" set "meta" = jsonb_set(jsonb_set(jsonb_set(coalesce("meta"::jsonb, \'{}\'::jsonb), \'{"a","b"}\', %s::jsonb), '
                     '\'{"c"}\', %s::jsonb), \'{"n"}\', %s::jsonb), "name" = %s where "id" = %s')
    assert pgsqlBindings == ["true", "[1]", "3", "x", 1]


# Dates and conditions -------------------------------------------------------------


def test_date_part_wheres_sql():
    sql = sqlFor(lambda driver: queryOn(driver).whereDate("c", datetime.date(2024, 1, 2)).orWhereTime("c", ">", "10:00:00")
                 .whereDay("c", 5).whereMonth("c", 1).orWhereYear("c", 2024))
    assert sql["sqlite"] == ("select * from \"users\" where strftime('%Y-%m-%d', \"c\") = cast(? as text) or strftime('%H:%M:%S', \"c\") > cast(? as text) "
                             "and strftime('%d', \"c\") = cast(? as text) and strftime('%m', \"c\") = cast(? as text) or strftime('%Y', \"c\") = cast(? as text)")
    assert sql["mysql"] == "select * from `users` where date(`c`) = %s or time(`c`) > %s and day(`c`) = %s and month(`c`) = %s or year(`c`) = %s"
    assert sql["pgsql"] == ('select * from "users" where "c"::date = %s or "c"::time > %s and extract(day from "c") = %s '
                            'and extract(month from "c") = %s or extract(year from "c") = %s')
    assert queryOn("mysql").whereDate("c", datetime.date(2024, 1, 2)).whereDay("c", 5).whereMonth("c", 1).getBindings() == ["2024-01-02", "05", "01"]


def test_past_future_and_today_use_the_orm_clock():
    from venomorm.casts import useNow

    useNow(lambda: datetime.datetime(2024, 3, 4, 12, 30, 15, 999))
    try:
        query = queryOn("sqlite").wherePast(["starts_at", "ends_at"]).orWhereNowOrFuture("due_at").whereToday("created_at")
        assert query.toSql() == ('select * from "users" where "starts_at" < ? and "ends_at" < ? or "due_at" >= ? '
                                 "and strftime('%Y-%m-%d', \"created_at\") = cast(? as text)")
        moment = datetime.datetime(2024, 3, 4, 12, 30, 15)
        assert query.getBindings() == [moment, moment, moment, "2024-03-04"]
        operators = {"whereBeforeToday": "<", "whereAfterToday": ">", "whereTodayOrBefore": "<=", "whereTodayOrAfter": ">="}
        for method, operator in operators.items():
            assert f"\"c\") {operator} cast" in getattr(queryOn("sqlite"), method)("c").toSql()
        assert '"c" > ?' in queryOn("sqlite").whereFuture("c").toSql()
        assert '"c" <= ?' in queryOn("sqlite").whereNowOrPast("c").toSql()
    finally:
        useNow(None)


def test_full_text_sql():
    sql = {
        "sqlite": queryOn("sqlite").whereFullText(["title", "body"], "hello"),
        "mysql": queryOn("mysql").whereFullText(["title", "body"], "hello").orWhereFullText("title", "+a -b", {"mode": "boolean"}),
        "pgsql": queryOn("pgsql").whereFullText(["title", "body"], "hello", {"language": "french", "mode": "websearch"}),
    }
    assert sql["sqlite"].toSql() == 'select * from "users" where ("title" like ? or "body" like ?)'
    assert sql["sqlite"].getBindings() == ["%hello%", "%hello%"]
    assert sql["mysql"].toSql() == ("select * from `users` where match (`title`, `body`) against (%s in natural language mode) "
                                    "or match (`title`) against (%s in boolean mode)")
    assert sql["pgsql"].toSql() == ("select * from \"users\" where (to_tsvector('french', \"title\") || to_tsvector('french', \"body\")) "
                                    "@@ websearch_to_tsquery('french', %s)")
    assert "with query expansion" in queryOn("mysql").whereFullText("t", "x", {"expanded": True}).toSql()
    assert "plainto_tsquery('english'" in queryOn("pgsql").whereFullText("t", "x").toSql()
    with pytest.raises(QueryException):
        queryOn("pgsql").whereFullText("t", "x", {"language": "english'); drop table users; --"}).toSql()


def test_where_like_case_sensitivity_sql():
    sql = {driver: queryOn(driver).whereLike("name", "A%_*", caseSensitive=True).orWhereNotLike("name", "b%") for driver in GRAMMARS}
    assert sql["sqlite"].toSql() == 'select * from "users" where "name" glob ? or "name" not like ?'
    assert sql["sqlite"].getBindings() == ["A*?[*]", "b%"]
    assert sql["mysql"].toSql() == "select * from `users` where `name` like binary %s or `name` not like %s"
    assert sql["pgsql"].toSql() == 'select * from "users" where "name"::text like %s or "name"::text not ilike %s'
    assert queryOn("pgsql").whereLike("name", "a%").toSql() == 'select * from "users" where "name"::text ilike %s'


def test_any_all_none_and_not():
    sql = queryOn("sqlite").whereAny(["a", "b"], "like", "%x%").whereNone(["c", "d"], 1).orWhereAll(["e", "f"], ">", 2).toSql()
    assert sql == 'select * from "users" where ("a" like ? or "b" like ?) and not ("c" = ? or "d" = ?) or ("e" > ? and "f" > ?)'
    assert queryOn("sqlite").where("x", 0).orWhereAny(["a", "b"], 1).orWhereNone(["c"], 2).toSql() == \
        'select * from "users" where "x" = ? or ("a" = ? or "b" = ?) or not ("c" = ?)'
    negated = queryOn("mysql").whereNot(lambda query: query.where("a", 1).orWhere("b", 2)).orWhereNot("c", 3)
    assert negated.toSql() == "select * from `users` where not (`a` = %s or `b` = %s) or not (`c` = %s)"
    assert negated.getBindings() == [1, 2, 3]


def test_between_columns_value_between_integer_in_raw_and_column_lists():
    query = (queryOn("sqlite").whereBetweenColumns("x", ["lo", "hi"]).orWhereNotBetweenColumns("y", ["lo", "hi"])
             .whereValueBetween(5, ["lo", "hi"]).orWhereValueNotBetween(6, ["lo", "hi"])
             .whereIntegerInRaw("id", ["1", 2]).whereIntegerNotInRaw("id", []).whereColumn([["a", "b"], ["c", ">", "d"]]))
    assert query.toSql() == ('select * from "users" where "x" between "lo" and "hi" or "y" not between "lo" and "hi" '
                             'and ? between "lo" and "hi" or ? not between "lo" and "hi" and "id" in (1, 2) and 1 = 1 and ("a" = "b" and "c" > "d")')
    assert query.getBindings() == [5, 6]
    with pytest.raises(ValueError):
        queryOn("sqlite").whereIntegerInRaw("id", ["1 or 1=1"])


def test_where_exists_and_where_in_with_builders():
    posts = queryOn("sqlite", "posts").whereColumn("posts.user_id", "users.id").where("published", True)
    query = queryOn("sqlite").whereExists(posts).orWhereIn("id", queryOn("sqlite", "admins").select("user_id").where("level", ">", 2))
    assert query.toSql() == ('select * from "users" where exists (select * from "posts" where "posts"."user_id" = "users"."id" and "published" = ?) '
                             'or "id" in (select "user_id" from "admins" where "level" > ?)')
    assert query.getBindings() == [True, 2]


# Subqueries -------------------------------------------------------------------------


def test_select_sub_add_select_dict_and_from_sub():
    def build(driver):
        latestLogin = queryOn(driver, "logins").select("at").whereColumn("logins.user_id", "users.id").limit(1)
        postCount = queryOn(driver, "posts").selectRaw("count(*)").whereColumn("posts.user_id", "users.id").where("published", True)
        return queryOn(driver).select("id").selectSub(postCount, "posts_count").addSelect({"last_login": latestLogin})
    assert sqlFor(build)["pgsql"] == ('select "id", (select count(*) from "posts" where "posts"."user_id" = "users"."id" and "published" = %s) as "posts_count", '
                                      '(select "at" from "logins" where "logins"."user_id" = "users"."id" limit 1) as "last_login" from "users"')
    assert queryOn("sqlite").addSelect({"total": queryOn("sqlite", "posts").selectRaw("count(*)")}).toSql() == \
        'select "users".*, (select count(*) from "posts") as "total" from "users"'
    fromSub = Builder(GrammarOnlyConnection(GRAMMARS["mysql"])).fromSub(queryOn("mysql", "orders").where("paid", 1), "o").where("total", ">", 5)
    assert fromSub.toSql() == "select * from (select * from `orders` where `paid` = %s) as `o` where `total` > %s"
    assert fromSub.getBindings() == [1, 5]
    fromRaw = Builder(GrammarOnlyConnection(GRAMMARS["sqlite"])).fromRaw('(select ? as n) as "t"', [3]).where("n", 3)
    assert fromRaw.toSql() == 'select * from (select ? as n) as "t" where "n" = ?' and fromRaw.getBindings() == [3, 3]


def test_join_sub_and_lateral_joins():
    def build(driver):
        return queryOn(driver).joinSub(queryOn(driver, "posts").where("p", 1), "latest", "latest.user_id", "=", "users.id").where("u", 2)
    assert sqlFor(build)["mysql"] == ("select * from `users` inner join (select * from `posts` where `p` = %s) as `latest` "
                                      "on `latest`.`user_id` = `users`.`id` where `u` = %s")
    assert queryOn("sqlite").leftJoinSub(queryOn("sqlite", "posts"), "p", "p.user_id", "users.id").toSql() == \
        'select * from "users" left join (select * from "posts") as "p" on "p"."user_id" = "users"."id"'

    def lateral(driver):
        return queryOn(driver).leftJoinLateral(queryOn(driver, "posts").whereColumn("posts.user_id", "users.id").limit(3), "recent")
    assert lateral("pgsql").toSql() == ('select * from "users" left join lateral (select * from "posts" where "posts"."user_id" = "users"."id" limit 3) '
                                        'as "recent" on true')
    assert lateral("mysql").toSql().startswith("select * from `users` left join lateral (")
    with pytest.raises(QueryException):
        lateral("sqlite").toSql()


def test_order_by_subquery_and_ordering_helpers():
    query = queryOn("sqlite").orderBy(queryOn("sqlite", "logins").select("at").whereColumn("logins.user_id", "users.id").where("ok", 1).limit(1), "desc")
    assert query.toSql() == 'select * from "users" order by (select "at" from "logins" where "logins"."user_id" = "users"."id" and "ok" = ? limit 1) desc'
    assert query.getBindings() == [1]
    assert queryOn("sqlite").latest().toSql().endswith('order by "created_at" desc')
    assert queryOn("sqlite").oldest("id").reorder("name", "desc").toSql().endswith('order by "name" desc')
    assert queryOn("mysql").inRandomOrder(7).toSql().endswith("order by rand(7)")
    assert queryOn("mysql").inRandomOrder().toSql().endswith("order by rand()")
    assert queryOn("pgsql").inRandomOrder(7).toSql().endswith("order by random()")


def test_grouping_and_having_helpers():
    query = (queryOn("sqlite").select("team").groupByRaw("strftime('%Y', created_at), team").havingBetween("score", [1, 5])
             .orHavingNull("captain").havingNotNull("coach").orHavingRaw("count(*) > ?", [3]))
    assert query.toSql() == ('select "team" from "users" group by strftime(\'%Y\', created_at), team having "score" between ? and ? '
                             'or "captain" is null and "coach" is not null or count(*) > ?')
    assert query.getBindings() == [1, 5, 3]


def test_locks_per_grammar():
    assert queryOn("mysql").lockForUpdate().toSql().endswith("for update")
    assert queryOn("mysql").sharedLock().toSql().endswith("lock in share mode")
    assert queryOn("pgsql").sharedLock().toSql().endswith("for share")
    assert queryOn("pgsql").lockWith("for update skip locked").toSql().endswith("for update skip locked")
    assert queryOn("sqlite").lockForUpdate().toSql() == 'select * from "users"'


def test_update_and_delete_with_joins_sql():
    def joined(driver):
        return queryOn(driver).join("posts", "posts.user_id", "=", "users.id").where("posts.flagged", 1)
    assert GRAMMARS["mysql"].compileUpdate(joined("mysql"), {"users.banned": 1}) == \
        "update `users` inner join `posts` on `posts`.`user_id` = `users`.`id` set `users`.`banned` = %s where `posts`.`flagged` = %s"
    assert GRAMMARS["sqlite"].compileUpdate(joined("sqlite"), {"banned": 1}) == \
        ('update "users" set "banned" = ? where "rowid" in (select "users"."rowid" from "users" inner join "posts" '
         'on "posts"."user_id" = "users"."id" where "posts"."flagged" = ?)')
    assert GRAMMARS["pgsql"].compileDelete(joined("pgsql")) == \
        ('delete from "users" where "ctid" in (select "users"."ctid" from "users" inner join "posts" '
         'on "posts"."user_id" = "users"."id" where "posts"."flagged" = %s)')
    assert GRAMMARS["mysql"].compileDelete(joined("mysql")) == \
        "delete `users` from `users` inner join `posts` on `posts`.`user_id` = `users`.`id` where `posts`.`flagged` = %s"
    sql, bindings = GRAMMARS["pgsql"].compileUpdateFrom(joined("pgsql").where("users.active", True), {"banned": 1})
    assert sql == 'update "users" set "banned" = %s from "posts" where "posts"."user_id" = "users"."id" and ("posts"."flagged" = %s and "users"."active" = %s)'
    assert bindings == [1, 1, True]
    with pytest.raises(QueryException):
        GRAMMARS["mysql"].compileUpdateFrom(joined("mysql"), {"banned": 1})


def test_insert_using_sql():
    select = queryOn("pgsql", "users").select("id", "email").where("active", True)
    assert GRAMMARS["pgsql"].compileInsertOrIgnoreUsing(queryOn("pgsql", "archive"), ["id", "email"], select.toSql()) == \
        'insert into "archive" ("id", "email") select "id", "email" from "users" where "active" = %s on conflict do nothing'
    assert GRAMMARS["mysql"].compileInsertOrIgnoreUsing(queryOn("mysql", "archive"), ["id"], "select 1").startswith("insert ignore into `archive`")
    assert GRAMMARS["sqlite"].compileInsertUsing(queryOn("sqlite", "archive"), ["id"], "select 1") == 'insert into "archive" ("id") select 1'


# Raw SQL -------------------------------------------------------------------------------


def test_to_raw_sql_inlines_and_quotes_bindings_per_grammar():
    def build(driver):
        return (queryOn(driver).where("name", "O'Brien\\").where("ok", True).where("missing", None)
                .whereRaw("note = 'what?'").where("score", 1.5).whereIn("id", [1, 2]))
    assert build("sqlite").toRawSql() == ('select * from "users" where "name" = \'O\'\'Brien\\\' and "ok" = 1 and "missing" is null '
                                          'and note = \'what?\' and "score" = 1.5 and "id" in (1, 2)')
    assert build("mysql").toRawSql().startswith("select * from `users` where `name` = 'O''Brien\\\\' and `ok` = 1")
    assert build("pgsql").toRawSql().startswith('select * from "users" where "name" = \'O\'\'Brien\\\' and "ok" = true')
    assert queryOn("sqlite").where("at", datetime.datetime(2024, 1, 2, 3, 4, 5)).toRawSql().endswith("\"at\" = '2024-01-02 03:04:05'")


def test_dump_raw_sql_prints_and_returns_the_builder(capsys):
    query = queryOn("sqlite").where("id", 3)
    assert query.dumpRawSql() is query
    assert capsys.readouterr().out.strip() == 'select * from "users" where "id" = 3'


# Before-query callbacks ------------------------------------------------------------------


def test_before_query_callbacks_run_once_and_clones_keep_their_own_copy():
    calls = []

    def scope(query):
        calls.append(query)
        query.whereNull("deleted_at")

    query = queryOn("sqlite").where("active", 1).beforeQuery(scope)
    copied = query.clone()
    assert query.toSql() == 'select * from "users" where "active" = ? and "deleted_at" is null'
    assert query.toSql() == 'select * from "users" where "active" = ? and "deleted_at" is null'
    assert len(calls) == 1 and query.beforeQueryCallbacks == []
    assert copied.beforeQueryCallbacks == [scope]
    assert copied.toRawSql() == 'select * from "users" where "active" = 1 and "deleted_at" is null'
    assert len(calls) == 2 and calls[1] is copied
    assert queryOn("sqlite").newQuery().beforeQueryCallbacks == []


def test_before_query_callbacks_apply_to_executing_methods(people):
    def onlyAdults():
        return DB.table("people").beforeQuery(lambda query: query.where("age", ">=", 40))
    assert onlyAdults().count() == 2
    assert onlyAdults().pluck("name").all() == ["Grace", "Linus"]
    assert onlyAdults().exists() is True
    assert len(onlyAdults().orderBy("id").lazy(1).all()) == 2
    assert onlyAdults().update({"city": "Old Town"}) == 2
    assert onlyAdults().delete() == 2
    assert DB.table("people").count() == 1


# Execution -------------------------------------------------------------------------------


@pytest.fixture
def people():
    with Schema.create("people") as table:
        table.id()
        table.string("name")
        table.integer("age")
        table.string("city").nullable()
        table.integer("min_age").default(0)
        table.integer("max_age").default(100)
        table.json("meta").nullable()
        table.dateTime("born_at").nullable()
    DB.table("people").insert([
        {"name": "Ada", "age": 36, "city": "London", "meta": '{"tags": ["math", "poetry"], "active": true, "team": "a", "profile": {"lang": "en"}}',
         "born_at": datetime.datetime(1815, 12, 10, 8, 0, 0)},
        {"name": "Grace", "age": 85, "city": "New York", "meta": '{"tags": ["navy"], "active": false, "team": "b", "profile": {"lang": "en"}}',
         "born_at": datetime.datetime(1906, 12, 9, 17, 30, 0)},
        {"name": "Linus", "age": 54, "city": "Portland", "meta": '{"tags": [], "active": true, "team": "a"}',
         "born_at": datetime.datetime(1969, 12, 28, 23, 15, 0)},
    ])


def names(query) -> list:
    return [row["name"] for row in query.orderBy("id").get()]


def test_json_where_select_and_pluck_run(people):
    assert names(DB.table("people").where("meta->team", "a")) == ["Ada", "Linus"]
    assert names(DB.table("people").where("meta->active", True)) == ["Ada", "Linus"]
    assert names(DB.table("people").where("meta->active", False)) == ["Grace"]
    assert names(DB.table("people").where("meta->profile->lang", "en")) == ["Ada", "Grace"]
    assert names(DB.table("people").where("meta->tags[0]", "navy")) == ["Grace"]
    assert DB.table("people").orderBy("id").pluck("meta->team").all() == ["a", "b", "a"]
    assert DB.table("people").where("name", "Ada").value("meta->profile->lang") == "en"
    row = DB.table("people").select("name", "meta->tags[1] as second").where("name", "Ada").first()
    assert row["second"] == "poetry"


def test_json_contains_keys_and_length_run(people):
    assert names(DB.table("people").whereJsonContains("meta->tags", "navy")) == ["Grace"]
    assert names(DB.table("people").whereJsonContains("meta->tags", ["math", "poetry"])) == ["Ada"]
    assert names(DB.table("people").whereJsonDoesntContain("meta->tags", "math")) == ["Grace", "Linus"]
    assert names(DB.table("people").whereJsonContainsKey("meta->profile->lang")) == ["Ada", "Grace"]
    assert names(DB.table("people").whereJsonDoesntContainKey("meta->profile")) == ["Linus"]
    assert names(DB.table("people").whereJsonContainsKey("meta->tags[1]")) == ["Ada"]
    assert names(DB.table("people").whereJsonLength("meta->tags", 0)) == ["Linus"]
    assert names(DB.table("people").whereJsonLength("meta->tags", ">", 0)) == ["Ada", "Grace"]


def test_json_update_runs(people):
    DB.table("people").where("name", "Linus").update({"meta->team": "c", "meta->active": False, "meta->score": 7, "age": 55})
    assert names(DB.table("people").where("meta->team", "c").where("meta->active", False)) == ["Linus"]
    assert DB.table("people").where("name", "Linus").value("age") == 55
    assert str(DB.table("people").where("name", "Linus").value("meta->score")) == "7"
    assert names(DB.table("people").whereJsonContains("meta->tags", [])) == ["Ada", "Grace", "Linus"]


def test_date_wheres_run(people):
    assert names(DB.table("people").whereDate("born_at", "1906-12-09")) == ["Grace"]
    assert names(DB.table("people").whereDate("born_at", ">", datetime.date(1900, 1, 1))) == ["Grace", "Linus"]
    assert names(DB.table("people").whereTime("born_at", ">=", "17:00:00")) == ["Grace", "Linus"]
    assert names(DB.table("people").whereDay("born_at", 9).orWhereDay("born_at", 28)) == ["Grace", "Linus"]
    assert names(DB.table("people").whereMonth("born_at", 12)) == ["Ada", "Grace", "Linus"]
    assert names(DB.table("people").whereYear("born_at", "1815")) == ["Ada"]
    assert names(DB.table("people").wherePast("born_at")) == ["Ada", "Grace", "Linus"]
    assert names(DB.table("people").whereFuture("born_at")) == []
    assert names(DB.table("people").whereBeforeToday(["born_at"])) == ["Ada", "Grace", "Linus"]
    assert names(DB.table("people").whereToday("born_at")) == []


def test_like_any_all_none_not_run(people):
    assert names(DB.table("people").whereLike("name", "a%")) == ["Ada"]
    assert names(DB.table("people").whereLike("name", "a%", caseSensitive=True)) == []
    assert names(DB.table("people").whereLike("name", "A_a", caseSensitive=True)) == ["Ada"]
    assert names(DB.table("people").whereNotLike("name", "%a%")) == ["Linus"]
    assert names(DB.table("people").whereNotLike("name", "%r%").orWhereLike("city", "port%")) == ["Ada", "Linus"]
    assert names(DB.table("people").whereAny(["name", "city"], "like", "%o%")) == ["Ada", "Grace", "Linus"]
    assert names(DB.table("people").whereAll(["name", "city"], "like", "%n%")) == ["Linus"]
    assert names(DB.table("people").whereNone(["name", "city"], "like", "%York%")) == ["Ada", "Linus"]
    assert names(DB.table("people").whereNot(lambda query: query.where("age", ">", 50))) == ["Ada"]
    assert names(DB.table("people").where("age", 36).orWhereNot("age", "<", 80)) == ["Ada", "Grace"]


def test_between_columns_and_raw_integers_run(people):
    DB.table("people").where("name", "Grace").update({"max_age": 80})
    assert names(DB.table("people").whereBetweenColumns("age", ["min_age", "max_age"])) == ["Ada", "Linus"]
    assert names(DB.table("people").whereNotBetweenColumns("age", ["min_age", "max_age"])) == ["Grace"]
    assert names(DB.table("people").whereValueBetween(90, ["min_age", "max_age"])) == ["Ada", "Linus"]
    assert names(DB.table("people").whereIntegerInRaw("id", [1, 3])) == ["Ada", "Linus"]
    assert names(DB.table("people").whereColumn([["min_age", "<", "age"], ["age", "<", "max_age"]])) == ["Ada", "Linus"]


@pytest.mark.skipif(DRIVER == "mysql", reason="MySQL full text search needs a FULLTEXT index")
@pytest.mark.skipif(DRIVER == "sqlsrv", reason="a SQL Server full text index needs a catalog, made by hand")
def test_full_text_runs(people):
    assert names(DB.table("people").whereFullText(["name", "city"], "york")) == ["Grace"]


def test_subqueries_run(people):
    DB.table("people").insert({"name": "Ada", "age": 20, "city": "Paris"})
    oldestByName = DB.table("people").selectRaw("name, max(age) as oldest").groupBy("name")
    rows = DB.table("people").fromSub(oldestByName, "o").where("oldest", ">", 50).orderBy("name").get()
    assert [(row["name"], row["oldest"]) for row in rows] == [("Grace", 85), ("Linus", 54)]
    youngestAda = DB.table("people").select("city").where("name", "Ada").orderBy("age").limit(1)
    row = DB.table("people").select("name").selectSub(youngestAda, "ada_city").where("id", 1).first()
    assert row == {"name": "Ada", "ada_city": "Paris"}
    joined = (DB.table("people").select("people.name", "counts.total")
              .joinSub(DB.table("people").selectRaw("name, count(*) as total").groupBy("name"), "counts", "counts.name", "=", "people.name")
              .where("people.age", ">", 30).orderBy("people.id").get())
    assert [(row["name"], row["total"]) for row in joined] == [("Ada", 2), ("Grace", 1), ("Linus", 1)]
    ordered = DB.table("people").select("name").where("age", ">", 30).orderBy(
        DB.table("people", "inner_people").selectRaw("count(*)").whereColumn("inner_people.name", "people.name"), "desc").orderBy("id").get()
    assert [row["name"] for row in ordered] == ["Ada", "Grace", "Linus"]
    assert names(DB.table("people").whereIn("id", DB.table("people").select("id").where("age", ">", 80))) == ["Grace"]


@pytest.mark.skipif(DRIVER == "sqlite", reason="SQLite has no lateral joins")
def test_lateral_join_runs(people):
    oldestOther = DB.table("people", "others").select("others.name as other").whereColumn("others.id", "!=", "people.id").orderByDesc("others.age").limit(1)
    rows = DB.table("people").select("people.name", "best.other").joinLateral(oldestOther, "best").orderBy("people.id").get()
    assert [row["other"] for row in rows] == ["Grace", "Linus", "Grace"]


def test_insert_using_and_update_with_joins_run(people):
    with Schema.create("archive") as table:
        table.id()
        table.string("name")
    inserted = DB.table("archive").insertUsing(["name"], DB.table("people").select("name").where("age", ">", 50).orderBy("id"))
    assert inserted == 2
    assert DB.table("archive").orderBy("id").pluck("name").all() == ["Grace", "Linus"]
    changed = DB.table("people").join("archive", "archive.name", "=", "people.name").where("archive.id", 1).update({"city": "Archived"})
    assert changed == 1
    assert DB.table("people").where("city", "Archived").value("name") == "Grace"
    deleted = DB.table("people").join("archive", "archive.name", "=", "people.name").delete()
    assert deleted == 2 and DB.table("people").count() == 1


@pytest.mark.skipif(DRIVER != "pgsql", reason="UPDATE ... FROM is PostgreSQL only")
def test_update_from_runs_on_postgres(people):
    with Schema.create("moves") as table:
        table.string("name")
        table.string("city")
    DB.table("moves").insert({"name": "Ada", "city": "Cambridge"})
    changed = DB.table("people").join("moves", "moves.name", "=", "people.name").updateFrom({"city": DB.raw('"moves"."city"')})
    assert changed == 1 and DB.table("people").where("name", "Ada").value("city") == "Cambridge"


def test_update_from_raises_elsewhere(people):
    if DRIVER == "pgsql":
        return
    with pytest.raises(QueryException):
        DB.table("people").join("people as p", "p.id", "=", "people.id").updateFrom({"age": 1})


def test_sole_value_implode_and_each_increments(people):
    assert DB.table("people").where("name", "Ada").sole()["age"] == 36
    with pytest.raises(RecordsNotFoundException):
        DB.table("people").where("name", "Nobody").sole()
    with pytest.raises(MultipleRecordsFoundException) as caught:
        DB.table("people").where("age", ">", 40).sole()
    assert caught.value.count == 2
    assert DB.table("people").where("name", "Grace").soleValue("city") == "New York"
    assert DB.table("people").orderBy("id").implode("name", ", ") == "Ada, Grace, Linus"
    assert DB.table("people").where("name", "Ada").incrementEach({"age": 2, "min_age": 1}, {"city": "Bath"}) == 1
    row = DB.table("people").where("name", "Ada").first()
    assert (row["age"], row["min_age"], row["city"]) == (38, 1, "Bath")
    DB.table("people").where("name", "Ada").decrementEach({"age": 8, "max_age": 50})
    assert DB.table("people").where("name", "Ada").value("max_age") == 50
    with pytest.raises(QueryException):
        DB.table("people").incrementEach({"age": "1; drop table people"})


def test_explain_having_grouping_and_random_order_run(people):
    if DRIVER != "sqlsrv":      # SQL Server has no EXPLAIN statement
        plan = DB.table("people").where("age", ">", 40).explain()
        assert len(plan) >= 1 and isinstance(plan[0], dict)
    grouped = (DB.table("people").selectRaw("city, count(*) as total").groupBy("city").havingBetween(DB.raw("count(*)"), [1, 1])
               .havingNotNull("city").orderBy("city").get())
    assert [row["city"] for row in grouped] == ["London", "New York", "Portland"]
    assert DB.table("people").inRandomOrder(3).count() == 3
    assert len(DB.table("people").inRandomOrder().get()) == 3


def test_to_raw_sql_runs_as_the_same_query(people):
    query = DB.table("people").where("name", "O'Hara").orWhere("age", ">", 80).orderBy("id")
    assert [row["name"] for row in DB.select(query.toRawSql())] == ["Grace"]


def test_lock_for_update_runs(people):
    with DB.transaction():
        assert DB.table("people").where("id", 1).lockForUpdate().first()["name"] == "Ada"
        assert DB.table("people").where("id", 2).sharedLock().first()["name"] == "Grace"
