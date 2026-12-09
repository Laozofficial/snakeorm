"""A model with no fillable or guarded takes its columns, and casts for them, from its table."""

import datetime

import pytest

from venomorm import Model, Schema
from venomorm.exceptions import MassAssignmentException


def createArticles():
    with Schema.create("articles") as table:
        table.id()
        table.string("title")
        table.text("body").nullable()
        table.boolean("published").default(False)
        table.date("published_on").nullable()
        table.timestamps()


class Article(Model):
    pass


def test_columns_are_read_from_the_table():
    createArticles()
    assert Article.columns() == ["id", "title", "body", "published", "published_on", "created_at", "updated_at"]
    assert Article.usesTableColumns()


def test_mass_assignment_follows_the_columns():
    createArticles()
    article = Article.create({"title": "Hello", "body": "World", "published": True, "_token": "x",
                              "id": 99, "created_at": "2000-01-01 00:00:00", "not_a_column": 1})
    assert article.title == "Hello" and article.body == "World"
    assert article.id != 99
    assert "not_a_column" not in article.attributes and "_token" not in article.attributes
    assert article.created_at.year != 2000


def test_casts_come_from_the_column_types():
    createArticles()
    Article.create({"title": "Typed", "published": True, "published_on": "2026-12-09"})
    article = Article.where("title", "Typed").first()
    assert article.published is True
    assert isinstance(article.published_on, datetime.date)


def test_a_cast_on_the_model_wins():
    createArticles()

    class StringlyArticle(Model):
        table = "articles"
        casts = {"published": "string"}

    StringlyArticle.create({"title": "x", "published": True})
    assert StringlyArticle.first().published in ("1", "True", "true")


def test_a_model_with_fillable_keeps_its_own_rules():
    createArticles()

    class Strict(Model):
        table = "articles"
        fillable = ["title"]

    strict = Strict.create({"title": "Only", "body": "dropped"})
    assert strict.body is None and not Strict.usesTableColumns()


def test_a_table_that_does_not_exist_yet_keeps_the_guard():
    class Missing(Model):
        table = "missing"

    assert Missing.columns() == []
    with pytest.raises(MassAssignmentException):
        Missing({"anything": 1})


def test_a_migration_change_is_seen_at_once():
    createArticles()
    assert "summary" not in Article.columns()
    with Schema.table("articles") as table:
        table.string("summary").nullable()
    assert "summary" in Article.columns()
    assert Article.create({"title": "t", "summary": "s"}).summary == "s"
