import pytest

from snakeorm import DB
from snakeorm.model import ModelMeta


@pytest.fixture(autouse=True)
def freshDatabase():
    """Every test gets its own in-memory SQLite database and a clean connection manager."""
    DB._connections.clear()
    DB.configure({"default": "sqlite", "connections": {"sqlite": {"driver": "sqlite", "database": ":memory:"}}})
    yield
    for connection in list(DB._connections.values()):
        connection.disconnect()
    DB._connections.clear()


@pytest.fixture
def blog():
    """The users / posts / comments / tags schema the model tests share."""
    DB.unprepared("""
    create table users (id integer primary key autoincrement, name text, email text, created_at text, updated_at text);
    create table posts (id integer primary key autoincrement, user_id integer, title text, body text, published integer default 0, meta text, views integer default 0, created_at text, updated_at text, deleted_at text);
    create table comments (id integer primary key autoincrement, post_id integer, body text, created_at text, updated_at text);
    create table tags (id integer primary key autoincrement, name text, created_at text, updated_at text);
    create table post_tag (post_id integer, tag_id integer, created_at text, updated_at text);
    """)
    from tests.blog import Comment, Post, Tag, User

    return {"User": User, "Post": Post, "Comment": Comment, "Tag": Tag}
