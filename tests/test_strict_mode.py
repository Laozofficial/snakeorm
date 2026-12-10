"""Model.preventLazyLoading, preventAccessingMissingAttributes and shouldBeStrict."""

import pytest

from venomorm import LazyLoadingViolationException, MissingAttributeException, Model


@pytest.fixture(autouse=True)
def relaxedAfterwards():
    yield
    Model.shouldBeStrict(False)
    Model.handleLazyLoadingViolationUsing(None)
    Model.handleMissingAttributeViolationUsing(None)


def seed(blog):
    alice = blog["User"].create({"name": "Alice Smith", "email": "a@example.com"})
    for number in range(2):
        blog["Post"].create({"title": f"Post {number}", "user_id": alice.id})
    return alice


def test_lazy_loading_a_relation_of_many_models_raises(blog):
    seed(blog)
    Model.preventLazyLoading()
    posts = blog["Post"].all()
    with pytest.raises(LazyLoadingViolationException, match=r"\[author\] on model \[Post\]"):
        posts[0].author


def test_eager_loaded_and_single_models_still_work(blog):
    seed(blog)
    Model.preventLazyLoading()
    posts = blog["Post"].with_("author").get()
    assert posts[0].author.name == "Alice Smith"
    single = blog["Post"].first()
    assert single.author.name == "Alice Smith"   # one model alone may lazy load, as in Laravel


def test_a_violation_handler_reports_instead_of_raising(blog):
    seed(blog)
    reported = []
    Model.preventLazyLoading()
    Model.handleLazyLoadingViolationUsing(lambda model, relation: reported.append((type(model).__name__, relation)))
    posts = blog["Post"].all()
    assert posts[0].author.name == "Alice Smith"
    assert reported == [("Post", "author")]


def test_reading_a_column_that_was_not_selected(blog):
    seed(blog)
    post = blog["Post"].select("id", "title").first()
    assert post.body is None
    Model.preventAccessingMissingAttributes()
    with pytest.raises(MissingAttributeException, match=r"\[body\]"):
        post.body
    with pytest.raises(MissingAttributeException):
        post.getAttribute("body")
    assert blog["Post"]().body is None   # an unsaved model has nothing to miss


def test_should_be_strict_turns_on_all_three(blog):
    Model.shouldBeStrict()
    assert Model.preventsLazyLoading() and Model.preventsAccessingMissingAttributes()
    assert Model.preventsSilentlyDiscardingAttributes()
    Model.shouldBeStrict(False)
    assert not Model.preventsLazyLoading()
