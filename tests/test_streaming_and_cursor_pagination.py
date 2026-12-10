import base64
import json

import pytest

from venomorm import DB, Schema
from venomorm.exceptions import QueryException
from venomorm.lazy import LazyCollection
from venomorm.pagination import Cursor, CursorPaginator, Paginator


@pytest.fixture
def numbers():
    with Schema.create("numbers") as table:
        table.id()
        table.integer("value")
        table.string("parity")
    DB.table("numbers").insert([{"value": value, "parity": "even" if value % 2 == 0 else "odd"} for value in range(1, 11)])


def test_chunk_by_id_reads_every_row_once_even_while_deleting(numbers):
    seen = []

    def onChunk(rows, page):
        seen.append((page, [row["value"] for row in rows]))
        DB.table("numbers").whereIn("id", [row["id"] for row in rows]).delete()

    assert DB.table("numbers").chunkById(4, onChunk) is True
    assert seen == [(1, [1, 2, 3, 4]), (2, [5, 6, 7, 8]), (3, [9, 10])]
    assert DB.table("numbers").count() == 0


def test_chunk_by_id_desc_alias_and_stopping(numbers):
    pages = []
    DB.table("numbers").where("parity", "odd").chunkByIdDesc(2, lambda rows: pages.append([row["value"] for row in rows]))
    assert pages == [[9, 7], [5, 3], [1]]
    aliased = []
    DB.table("numbers").select("numbers.id as number_id", "value").chunkById(
        5, lambda rows: aliased.append(len(rows)), column="numbers.id", alias="number_id")
    assert aliased == [5, 5]
    stoppedAt = []
    assert DB.table("numbers").chunkById(3, lambda rows, page: stoppedAt.append(page) or False) is False
    assert stoppedAt == [1]


def test_chunk_by_id_needs_the_key_in_the_results(numbers):
    with pytest.raises(QueryException):
        DB.table("numbers").select("value").chunkById(3, lambda rows: None)


def test_each_by_id_and_ordered_chunk_by_id(numbers):
    visited = []
    DB.table("numbers").eachById(lambda row, index: visited.append((index, row["value"])), 4)
    assert visited[0] == (0, 1) and visited[-1] == (9, 10) and len(visited) == 10
    stopped = []
    DB.table("numbers").eachById(lambda row: stopped.append(row["value"]) or row["value"] < 3, 2)
    assert stopped == [1, 2, 3]
    descending = []
    DB.table("numbers").orderedChunkById(6, lambda rows: descending.append(rows[0]["value"]), descending=True)
    assert descending == [10, 4]


def test_chunk_accepts_a_one_argument_callback(numbers):
    sizes = []
    DB.table("numbers").orderBy("id").chunk(4, lambda rows: sizes.append(len(rows)))
    assert sizes == [4, 4, 2]


def test_lazy_reads_in_chunks_and_needs_an_order(numbers):
    DB.enableQueryLog()
    lazy = DB.table("numbers").orderBy("id").lazy(3)
    assert isinstance(lazy, LazyCollection)
    assert DB.getQueryLog() == []
    assert lazy.take(4).pluck("value").all() == [1, 2, 3, 4]
    assert len(DB.getQueryLog()) == 2
    assert lazy.count() == 10
    with pytest.raises(QueryException):
        DB.table("numbers").lazy()
    with pytest.raises(ValueError):
        DB.table("numbers").orderBy("id").lazy(0)


def test_lazy_by_id_and_desc(numbers):
    assert DB.table("numbers").where("parity", "even").lazyById(2).pluck("value").all() == [2, 4, 6, 8, 10]
    assert DB.table("numbers").lazyByIdDesc(4).take(3).pluck("value").all() == [10, 9, 8]
    aliased = DB.table("numbers").select("numbers.id as key", "value").lazyById(3, "numbers.id", "key")
    assert aliased.pluck("key").all() == list(range(1, 11))


def test_cursor_streams_rows_as_a_lazy_collection(numbers):
    stream = DB.table("numbers").where("value", ">", 7).orderBy("value").cursor()
    assert isinstance(stream, LazyCollection)
    assert stream.pluck("value").all() == [8, 9, 10]
    assert stream.map(lambda row: row["value"] * 2).all() == [16, 18, 20]


def test_streaming_methods_pass_rows_through_the_row_processor(numbers):
    calls = []

    def hydrate(rows):
        calls.append(len(rows))
        return [{"wrapped": row["value"], "id": row["id"]} for row in rows]

    def processed():
        query = DB.table("numbers")
        query.rowProcessor = hydrate
        return query

    assert processed().lazyById(4).pluck("wrapped").all() == list(range(1, 11))
    assert calls == [4, 4, 2]
    calls.clear()
    assert processed().cursor().pluck("wrapped").take(2).all() == [1, 2]
    assert calls == [1, 1]
    calls.clear()
    processed().chunkById(5, lambda rows: None)
    assert calls == [5, 5, 0]  # a full last chunk costs one empty query, as in Laravel
    assert processed().where("value", 3).sole()["wrapped"] == 3
    assert processed().orderBy("id").cursorPaginate(3).items[0] == {"wrapped": 1, "id": 1}


def test_chunk_by_id_reads_the_key_from_objects(numbers):
    class Row:
        def __init__(this, row):
            this.attributes = row

        def getAttribute(this, key):
            return this.attributes.get(key)

    query = DB.table("numbers")
    query.rowProcessor = lambda rows: [Row(row) for row in rows]
    pages = []
    query.chunkById(4, lambda rows: pages.append([row.getAttribute("value") for row in rows]))
    assert pages == [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10]]


# Cursor pagination ---------------------------------------------------------------------


def laravelEncode(parameters: dict) -> str:
    """What PHP's str_replace(['+', '/', '='], ['-', '_', ''], base64_encode(json_encode(...))) produces."""
    text = json.dumps(parameters, separators=(",", ":")).replace("/", "\\/")
    return base64.b64encode(text.encode()).decode().replace("+", "-").replace("/", "_").replace("=", "")


def test_cursor_encoding_matches_laravel():
    cursor = Cursor({"id": 15, "name": "a/b"}, True)
    assert cursor.encode() == laravelEncode({"id": 15, "name": "a/b", "_pointsToNextItems": True})
    assert cursor.encode() == "eyJpZCI6MTUsIm5hbWUiOiJhXC9iIiwiX3BvaW50c1RvTmV4dEl0ZW1zIjp0cnVlfQ"
    decoded = Cursor.fromEncoded(cursor.encode())
    assert decoded == cursor and decoded.parameter("name") == "a/b" and decoded.pointsToNextItems()
    previous = Cursor.fromEncoded(laravelEncode({"users.id": 3, "_pointsToNextItems": False}))
    assert previous.pointsToPreviousItems() and previous.parameter("users.id") == 3
    assert Cursor.fromEncoded("not a cursor!!") is None
    assert Cursor.fromEncoded(base64.b64encode(b'{"id": 1}').decode()) is None
    with pytest.raises(KeyError):
        cursor.parameter("missing")


def test_cursor_paginate_walks_forward_and_back(numbers):
    first = DB.table("numbers").orderBy("id").cursorPaginate(4)
    assert isinstance(first, CursorPaginator)
    assert [row["value"] for row in first.items] == [1, 2, 3, 4]
    assert first.onFirstPage() and first.hasMorePages() and first.previousCursor() is None
    assert first.nextCursor().toDict() == {"id": 4, "_pointsToNextItems": True}

    second = DB.table("numbers").orderBy("id").cursorPaginate(4, cursor=first.nextCursor())
    assert [row["value"] for row in second.items] == [5, 6, 7, 8]
    assert not second.onFirstPage() and second.hasMorePages()
    third = DB.table("numbers").orderBy("id").cursorPaginate(4, cursor=second.nextCursor().encode())
    assert [row["value"] for row in third.items] == [9, 10]
    assert not third.hasMorePages() and third.nextCursor() is None and third.nextPageUrl() is None

    back = DB.table("numbers").orderBy("id").cursorPaginate(4, cursor=third.previousCursor())
    assert [row["value"] for row in back.items] == [5, 6, 7, 8]
    assert back.hasMorePages()
    backToStart = DB.table("numbers").orderBy("id").cursorPaginate(4, cursor=back.previousCursor())
    assert [row["value"] for row in backToStart.items] == [1, 2, 3, 4]
    assert backToStart.onFirstPage() and backToStart.previousCursor() is None


def test_cursor_paginate_with_several_order_columns(numbers):
    pages = []
    cursor = None
    while True:
        page = DB.table("numbers").orderBy("parity").orderByDesc("value").cursorPaginate(3, cursor=cursor)
        pages.append([row["value"] for row in page.items])
        cursor = page.nextCursor()
        if cursor is None:
            break
    assert pages == [[10, 8, 6], [4, 2, 9], [7, 5, 3], [1]]
    assert set(Cursor.fromEncoded(DB.table("numbers").orderBy("parity").orderByDesc("value").cursorPaginate(3).nextCursor().encode()).parameters) == {"parity", "value"}


def test_cursor_paginate_uses_the_expression_behind_an_ordered_alias(numbers):
    page = DB.table("numbers").select("id", "value as amount").orderBy("amount").cursorPaginate(4)
    following = DB.table("numbers").select("id", "value as amount").orderBy("amount").cursorPaginate(4, cursor=page.nextCursor())
    assert [row["amount"] for row in following.items] == [5, 6, 7, 8]


def test_cursor_paginator_urls_and_dict(numbers):
    page = DB.table("numbers").orderBy("id").cursorPaginate(3).withPath("/numbers").appends({"sort": "id", "cursor": "ignored"})
    nextCursor = page.nextCursor().encode()
    assert page.nextPageUrl() == f"/numbers?sort=id&cursor={nextCursor}"
    assert page.previousPageUrl() is None
    assert page.url(None) == "/numbers?sort=id"
    data = page.toDict()
    assert list(data) == ["data", "path", "per_page", "next_cursor", "next_page_url", "prev_cursor", "prev_page_url"]
    assert data["per_page"] == 3 and data["next_cursor"] == nextCursor and data["prev_cursor"] is None
    assert [row["value"] for row in data["data"]] == [1, 2, 3]
    assert page.withPath("/n?a=1").nextPageUrl().startswith("/n?a=1&sort=id&cursor=")


def test_cursor_paginate_reads_the_cursor_from_the_request(numbers):
    nextCursor = DB.table("numbers").orderBy("id").cursorPaginate(5).nextCursor().encode()
    Paginator.currentPageResolver(lambda name: {"cursor": nextCursor}.get(name))
    try:
        page = DB.table("numbers").orderBy("id").cursorPaginate(5)
        assert [row["value"] for row in page.items] == [6, 7, 8, 9, 10]
        CursorPaginator.currentCursorResolver(lambda name: "garbage")
        assert DB.table("numbers").orderBy("id").cursorPaginate(5).onFirstPage()
    finally:
        Paginator.currentPageResolver(None)
        CursorPaginator.currentCursorResolver(None)


def test_cursor_paginate_needs_an_order(numbers):
    with pytest.raises(QueryException):
        DB.table("numbers").cursorPaginate()


def test_cursor_paginate_columns_and_empty_results(numbers):
    page = DB.table("numbers").orderBy("id").cursorPaginate(2, ["id", "value"])
    assert set(page.items[0]) == {"id", "value"}
    empty = DB.table("numbers").where("value", ">", 100).orderBy("id").cursorPaginate(2)
    assert empty.isEmpty() and empty.nextCursor() is None and not empty.hasPages()
