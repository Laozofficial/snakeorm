"""Connections: one driver connection and transaction per thread, listeners, after-commit
callbacks, streaming cursors and reconnecting after a lost connection."""

import threading

import pytest

from venomorm import DB, Schema
from tests.conftest import DRIVER

pytestmark = pytest.mark.skipif(DRIVER != "sqlite", reason="uses a SQLite file database")


@pytest.fixture
def fileDatabase(tmp_path):
    DB.addConnection("file", {"driver": "sqlite", "database": str(tmp_path / "app.sqlite")}, default=True)
    with Schema.create("notes") as table:
        table.id()
        table.string("body")
    yield DB.connection("file")
    DB.purge("file")


def test_each_thread_has_its_own_transaction(fileDatabase):
    seen = {}
    DB.beginTransaction()
    DB.table("notes").insert({"body": "uncommitted"})

    def otherRequest():
        seen["level"] = DB.transactionLevel()
        seen["rows"] = DB.table("notes").count()   # cannot see the other thread's uncommitted row

    worker = threading.Thread(target=otherRequest)
    worker.start()
    worker.join()
    DB.rollBack()

    assert seen == {"level": 0, "rows": 0}
    assert DB.table("notes").count() == 0


def test_in_memory_sqlite_is_one_database_for_every_thread():
    with Schema.create("notes") as table:
        table.id()
        table.string("body")
    DB.table("notes").insert({"body": "shared"})
    seen = []
    worker = threading.Thread(target=lambda: seen.append(DB.table("notes").count()))
    worker.start()
    worker.join()
    assert seen == [1]


def test_listen_sees_every_query(fileDatabase):
    queries = []
    DB.listen(lambda query: queries.append((query.sql, query.bindings, query.connectionName)))
    DB.table("notes").where("id", 5).first()
    sql, bindings, name = queries[-1]
    assert sql.startswith("select") and bindings == [5] and name == "file"
    DB._listeners.clear()


def test_after_commit_waits_for_the_outer_commit_and_forgets_rolled_back_work(fileDatabase):
    ran = []
    DB.afterCommit(lambda: ran.append("now"))
    assert ran == ["now"]

    with DB.transaction():
        DB.afterCommit(lambda: ran.append("outer"))
        with DB.transaction():
            DB.afterCommit(lambda: ran.append("inner"))
        assert ran == ["now"]
    assert ran == ["now", "outer", "inner"]

    with DB.transaction():
        try:
            with DB.transaction():
                DB.afterCommit(lambda: ran.append("rolled back"))
                raise RuntimeError
        except RuntimeError:
            pass
    assert "rolled back" not in ran


def test_cursor_streams_rows(fileDatabase):
    DB.table("notes").insert([{"body": f"note {number}"} for number in range(25)])
    rows = DB.connection().cursor("select * from notes order by id", chunkSize=10)
    first = next(rows)
    assert first["body"] == "note 0"
    assert len(list(rows)) == 24


def test_a_lost_connection_is_reopened_outside_a_transaction(fileDatabase):
    DB.table("notes").insert({"body": "kept"})
    fileDatabase.raw().close()   # the server dropped us
    assert DB.table("notes").count() == 1


def test_disconnect_closes_only_this_thread(fileDatabase):
    DB.table("notes").count()
    DB.disconnect()
    assert fileDatabase._raw is None
    assert DB.table("notes").count() == 0
