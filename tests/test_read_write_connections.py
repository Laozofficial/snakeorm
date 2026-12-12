"""Separate read and write hosts: selects go to the `read` side, everything else to `write`.
Two SQLite files stand in for a primary and a replica that has not caught up."""

import pytest

from venomorm import DB, Model
from venomorm.connection import Connection, _sideConfig
from tests.conftest import DRIVER

pytestmark = pytest.mark.skipif(DRIVER != "sqlite", reason="uses SQLite file databases")


class Note(Model):
    table = "notes"
    fillable = ["body"]
    timestamps = False
    connection = "split"


def makeSplit(tmp_path, sticky=False):
    primary, replica = str(tmp_path / "primary.sqlite"), str(tmp_path / "replica.sqlite")
    DB.addConnection("split", {"driver": "sqlite", "sticky": sticky,
                               "read": {"database": replica}, "write": {"database": primary}}, default=True)
    connection = DB.connection("split")
    for side in (connection.raw(), connection.readRaw()):
        side.execute("create table notes (id integer primary key autoincrement, body text)")
    connection.readRaw().execute("insert into notes (body) values ('on the replica')")
    connection.forgetRecordModificationState()
    return connection


@pytest.fixture
def split(tmp_path):
    yield makeSplit(tmp_path)
    DB.purge("split")


@pytest.fixture
def stickySplit(tmp_path):
    yield makeSplit(tmp_path, sticky=True)
    DB.purge("split")


def bodies(rows):
    return [row["body"] for row in rows]


def test_selects_read_from_the_read_side_and_writes_go_to_the_write_side(split):
    DB.table("notes").insert({"body": "on the primary"})
    assert bodies(DB.table("notes").get()) == ["on the replica"]
    assert bodies(split.select("select * from notes")) == ["on the replica"]
    assert bodies(split.selectFromWriteConnection("select * from notes")) == ["on the primary"]
    assert DB.table("notes").count() == 1 and DB.table("notes").where("body", "on the primary").exists() is False
    assert list(DB.table("notes").pluck("body")) == ["on the replica"]
    assert bodies(DB.table("notes").cursor()) == ["on the replica"]

    assert DB.table("notes").where("body", "on the replica").update({"body": "changed"}) == 0   # not on the primary
    assert DB.table("notes").where("body", "on the primary").delete() == 1
    assert split.selectFromWriteConnection("select * from notes") == []


def test_use_write_pdo_and_locks_read_from_the_write_side(split):
    DB.table("notes").insert({"body": "on the primary"})
    assert bodies(DB.table("notes").useWritePdo().get()) == ["on the primary"]
    assert DB.table("notes").useWritePdo().count() == 1
    assert DB.table("notes").useWritePdo().where("body", "on the primary").exists()
    assert list(DB.table("notes").useWritePdo().pluck("body")) == ["on the primary"]
    assert bodies(DB.table("notes").useWritePdo().cursor()) == ["on the primary"]
    assert DB.table("notes").lockForUpdate().lock is True
    assert DB.table("notes").lockForUpdate()._readsFromReadSide() is False
    assert DB.table("notes").sharedLock()._readsFromReadSide() is False
    assert Note.onWriteConnection().first().body == "on the primary"
    assert Note.query().first().body == "on the replica"


def test_a_transaction_reads_where_it_writes(split):
    with DB.transaction():
        DB.table("notes").insert({"body": "inside"})
        assert bodies(DB.table("notes").get()) == ["inside"]
    assert bodies(DB.table("notes").get()) == ["on the replica"]


def test_sticky_reads_its_own_writes_until_the_request_ends(stickySplit):
    assert stickySplit.hasModifiedRecords() is False
    assert bodies(DB.table("notes").get()) == ["on the replica"]
    assert DB.table("notes").where("id", 999).delete() == 0
    assert stickySplit.hasModifiedRecords() is False            # nothing was changed
    DB.table("notes").insert({"body": "just written"})
    assert stickySplit.hasModifiedRecords() is True
    assert bodies(DB.table("notes").get()) == ["just written"]
    stickySplit.forgetRecordModificationState()
    assert bodies(DB.table("notes").get()) == ["on the replica"]


def test_sticky_is_per_request_so_another_request_still_reads_the_replica(stickySplit):
    import contextvars

    def aRequestThatWrites():
        DB.table("notes").insert({"body": "written by another request"})
        return bodies(DB.table("notes").get())

    assert contextvars.copy_context().run(aRequestThatWrites) == ["written by another request"]
    assert stickySplit.hasModifiedRecords() is False
    assert bodies(DB.table("notes").get()) == ["on the replica"]


def test_without_sticky_a_write_does_not_move_the_reads(split):
    DB.table("notes").insert({"body": "just written"})
    assert split.hasModifiedRecords() is True
    assert bodies(DB.table("notes").get()) == ["on the replica"]


def test_one_host_is_picked_from_a_list_and_shared_settings_are_kept():
    config = {"driver": "mysql", "database": "shop", "username": "app", "sticky": True,
              "read": {"host": ["10.0.0.1", "10.0.0.2"]}, "write": {"host": ["10.0.0.9"], "username": "writer"}}
    read, write = _sideConfig(config, "read"), _sideConfig(config, "write")
    assert read["host"] in ("10.0.0.1", "10.0.0.2") and read["username"] == "app" and read["database"] == "shop"
    assert write["host"] == "10.0.0.9" and write["username"] == "writer"
    assert "read" not in read and "write" not in read
    assert {_sideConfig(config, "read")["host"] for _ in range(60)} == {"10.0.0.1", "10.0.0.2"}
    choices = {"driver": "mysql", "read": [{"host": "a"}, {"host": "b"}], "write": {"host": "primary"}}
    assert {_sideConfig(choices, "read")["host"] for _ in range(60)} == {"a", "b"}


def test_a_connection_without_read_uses_one_connection_for_everything(tmp_path):
    plain = Connection("plain", {"driver": "sqlite", "database": str(tmp_path / "one.sqlite")})
    assert plain.readConfig is None and plain.readRaw() is plain.raw()
    writeOnly = Connection("write-only", {"driver": "sqlite", "write": {"database": str(tmp_path / "two.sqlite")}})
    assert writeOnly.readConfig is None and writeOnly.writeConfig["database"].endswith("two.sqlite")
    assert writeOnly.readRaw() is writeOnly.raw()
    plain.disconnect()
    writeOnly.disconnect()


def test_disconnect_closes_both_sides(split):
    readSide, writeSide = split.readRaw(), split.raw()
    assert readSide is not writeSide
    split.disconnect()
    assert split._state().raw is None and split._state().readRaw is None
    assert bodies(DB.table("notes").get()) == ["on the replica"]      # both reopen on the next query
