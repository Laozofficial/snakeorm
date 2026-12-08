"""Every test runs on SQLite by default. Point SNAKEORM_TEST_DRIVER at mysql or pgsql to run the
same suite against a real server:

    SNAKEORM_TEST_DRIVER=mysql SNAKEORM_TEST_DATABASE=snakeorm_test pytest
    SNAKEORM_TEST_DRIVER=pgsql SNAKEORM_TEST_PORT=5499 SNAKEORM_TEST_PASSWORD=secret pytest

Optional: SNAKEORM_TEST_HOST, SNAKEORM_TEST_PORT, SNAKEORM_TEST_USERNAME, SNAKEORM_TEST_PASSWORD.
"""

import os

import pytest

from snakeorm import DB, Schema

DRIVER = os.environ.get("SNAKEORM_TEST_DRIVER", "sqlite").lower()


def connectionConfig() -> dict:
    if DRIVER == "sqlite":
        return {"driver": "sqlite", "database": ":memory:"}
    defaults = {"mysql": ("root", "3306"), "mariadb": ("root", "3306"), "pgsql": ("postgres", "5432")}[DRIVER]
    return {
        "driver": DRIVER,
        "host": os.environ.get("SNAKEORM_TEST_HOST", "127.0.0.1"),
        "port": os.environ.get("SNAKEORM_TEST_PORT", defaults[1]),
        "database": os.environ.get("SNAKEORM_TEST_DATABASE", "snakeorm_test"),
        "username": os.environ.get("SNAKEORM_TEST_USERNAME", defaults[0]),
        "password": os.environ.get("SNAKEORM_TEST_PASSWORD", ""),
    }


@pytest.fixture(autouse=True)
def freshDatabase():
    """Each test starts with an empty database and a clean connection manager. The in-memory
    SQLite database is new per connection; a server database is emptied with dropAllTables."""
    DB._connections.clear()
    DB.configure({"default": DRIVER, "connections": {DRIVER: connectionConfig()}})
    if DRIVER != "sqlite":
        Schema.dropAllTables()
    yield
    for connection in list(DB._connections.values()):
        connection.disconnect()
    DB._connections.clear()


@pytest.fixture
def sqliteQuery():
    """A query on a throwaway SQLite connection, for assertions about `?` placeholder SQL."""
    DB.addConnection("sqliteForSql", {"driver": "sqlite", "database": ":memory:"})
    return DB.connection("sqliteForSql").table


@pytest.fixture
def blog():
    """The users / posts / comments / tags schema the model tests share, built with the Schema
    builder so it runs on every driver."""
    with Schema.create("users") as table:
        table.id()
        table.string("name")
        table.string("email")
        table.timestamps()
    with Schema.create("posts") as table:
        table.id()
        table.unsignedBigInteger("user_id").nullable()
        table.string("title")
        table.text("body").nullable()
        table.boolean("published").default(False)
        table.text("meta").nullable()
        table.integer("views").default(0)
        table.timestamps()
        table.softDeletes()
    with Schema.create("comments") as table:
        table.id()
        table.unsignedBigInteger("post_id")
        table.string("body")
        table.timestamps()
    with Schema.create("tags") as table:
        table.id()
        table.string("name")
        table.timestamps()
    with Schema.create("post_tag") as table:
        table.unsignedBigInteger("post_id")
        table.unsignedBigInteger("tag_id")
        table.timestamps()
    from tests.blog import Comment, Post, Tag, User

    return {"User": User, "Post": Post, "Comment": Comment, "Tag": Tag}
