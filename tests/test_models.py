import pytest

from venomorm import DB, MassAssignmentException, ModelNotFound


def seed(blog):
    User, Post, Tag = blog["User"], blog["Post"], blog["Tag"]
    ada = User.create({"name": "Ada Lovelace", "email": "ada@example.com"})
    bob = User.create({"name": "Bob", "email": "bob@example.com"})
    first = ada.posts().create({"title": "Hello", "body": "world", "published": True, "meta": {"tags": ["a"]}})
    second = Post.create({"title": "Draft", "body": "...", "user_id": ada.id})
    third = bob.posts().create({"title": "Bob post", "body": "b", "published": True})
    first.comments().createMany([{"body": "nice"}, {"body": "great"}])
    python, orm = Tag.create({"name": "python"}), Tag.create({"name": "orm"})
    first.tags().attach([python.id, orm.id])
    third.tags().attach(python)
    return ada, bob, first, second, third, python, orm


def test_table_name_casts_and_accessors(blog):
    ada, bob, first, *_ = seed(blog)
    assert blog["Post"].getTable() == "posts"
    assert ada.initials == "AL"
    assert first.published is True and first.meta == {"tags": ["a"]}
    assert blog["Post"].find(first.id).meta == {"tags": ["a"]}


def test_mass_assignment_guard(blog):
    # with a fillable list, unknown keys are quietly dropped, as in Laravel
    user = blog["User"].create({"name": "x", "email": "y", "is_admin": True})
    assert "is_admin" not in user.attributes

    class Locked(blog["Tag"]):
        table = "tags"
        fillable = []

    with pytest.raises(MassAssignmentException):
        Locked({"name": "nope"})
    assert Locked().forceFill({"name": "ok"}).name == "ok"


def test_scopes(blog):
    ada, *_ = seed(blog)
    Post = blog["Post"]
    assert [post.title for post in Post.live().orderBy("id").get()] == ["Hello", "Bob post"]
    assert Post.byAuthor(ada).count() == 2
    assert Post.live().byAuthor(ada).count() == 1


def test_lazy_relationships_and_relation_calls(blog):
    ada, bob, first, *_ = seed(blog)
    assert first.author.name == "Ada Lovelace"
    assert len(first.comments) == 2
    assert first.comments().count() == 2
    assert sorted(tag.name for tag in first.tags) == ["orm", "python"]
    # calling the relationship forgets the cached value, so the next read is fresh
    first.comments().create({"body": "third"})
    assert len(first.comments) == 3


def test_eager_loading_uses_one_query_per_relation(blog):
    seed(blog)
    Post = blog["Post"]
    DB.enableQueryLog()
    posts = Post.with_("author", "comments", "tags").orderBy("id").get()
    assert len(DB.getQueryLog()) == 4
    assert [(post.title, post.author.name, len(post.comments)) for post in posts] == [
        ("Hello", "Ada Lovelace", 2), ("Draft", "Ada Lovelace", 0), ("Bob post", "Bob", 0)]
    assert len(DB.getQueryLog()) == 4


def test_nested_eager_loading(blog):
    seed(blog)
    DB.enableQueryLog()
    posts = blog["Post"].with_("comments.post").orderBy("id").get()
    assert [comment.post.title for comment in posts[0].comments] == ["Hello", "Hello"]
    assert len(DB.getQueryLog()) == 3


def test_relationship_existence_queries(blog):
    seed(blog)
    Post = blog["Post"]
    assert [post.title for post in Post.whereHas("comments", lambda query: query.where("body", "nice")).get()] == ["Hello"]
    assert [post.title for post in Post.doesntHave("comments").orderBy("id").get()] == ["Draft", "Bob post"]
    assert [(post.title, post.comments_count) for post in Post.withCount("comments").orderBy("id").get()] == [
        ("Hello", 2), ("Draft", 0), ("Bob post", 0)]
    assert [post.title for post in Post.whereHas("tags", lambda query: query.where("tags.name", "orm")).get()] == ["Hello"]


def test_belongs_to_many_pivot_operations(blog):
    *_, first, second, third, python, orm = seed(blog)
    assert first.tags[0].pivot.post_id == first.id
    changes = first.tags().sync([orm.id])
    assert changes["detached"] == [python.id] and changes["attached"] == []
    assert [tag.name for tag in first.fresh().tags] == ["orm"]
    first.tags().toggle([python.id, orm.id])
    assert [tag.name for tag in first.fresh().tags] == ["python"]
    first.tags().detach()
    assert first.fresh().tags.isEmpty()


def test_update_dirty_tracking_and_timestamps(blog):
    *_, first, second, third, python, orm = seed(blog)
    Post = blog["Post"]
    assert first.created_at is not None
    first.update({"title": "Hello again"})
    assert first.wasChanged("title") and not first.isDirty()
    assert Post.find(first.id).title == "Hello again"
    first.title = "Changed"
    assert first.isDirty("title") and first.getOriginal("title") == "Hello again"
    first.save()
    assert Post.find(first.id).title == "Changed"


def test_soft_deletes(blog):
    *_, first, second, third, python, orm = seed(blog)
    Post = blog["Post"]
    second.delete()
    assert second.trashed() and Post.count() == 2 and Post.withTrashed().count() == 3
    assert Post.onlyTrashed().first().title == "Draft"
    assert Post.find(second.id) is None
    second.restore()
    assert Post.count() == 3
    second.forceDelete()
    assert Post.withTrashed().count() == 2


def test_find_or_fail(blog):
    with pytest.raises(ModelNotFound) as caught:
        blog["Post"].findOrFail(999)
    assert "Post" in str(caught.value)


def test_first_or_create_and_update_or_create(blog):
    *_, python, orm = seed(blog)
    Tag = blog["Tag"]
    assert Tag.firstOrCreate({"name": "python"}).id == python.id
    created = Tag.updateOrCreate({"name": "new"}, {"name": "new"})
    assert created.wasRecentlyCreated and Tag.count() == 3
    renamed = Tag.updateOrCreate({"id": created.id}, {"name": "renamed"})
    assert renamed.name == "renamed" and Tag.count() == 3


def test_serialisation_hides_and_nests(blog):
    ada, bob, first, *_ = seed(blog)
    first.load("author")
    data = first.toDict()
    assert data["title"] == "Hello" and data["published"] is True and data["author"]["name"] == "Ada Lovelace"
    assert '"title": "Hello"' in first.toJson()
    first.makeHidden("body")
    assert "body" not in first.toDict()


def test_pagination_and_collections(blog):
    seed(blog)
    Post = blog["Post"]
    page = Post.orderBy("id").paginate(2)
    assert page.total() == 3 and len(page.items) == 2
    assert Post.pluck("title").all() == ["Hello", "Draft", "Bob post"]
    assert Post.all().sortByDesc("id").first().title == "Bob post"
    assert Post.all().keyBy("id")[1].title == "Hello"


def test_model_events(blog):
    Tag = blog["Tag"]
    seen = []
    Tag.creating(lambda tag: seen.append(("creating", tag.name)))
    Tag.created(lambda tag: seen.append(("created", tag.id)))
    Tag.deleting(lambda tag: False)
    tag = Tag.create({"name": "events"})
    assert seen == [("creating", "events"), ("created", tag.id)]
    assert tag.delete() is False and Tag.count() == 1
    Tag._listeners.clear()


def test_replicate_and_is(blog):
    ada, bob, first, *_ = seed(blog)
    copy = first.replicate()
    assert copy.exists is False and copy.title == "Hello" and copy.getKey() is None
    copy.save()
    assert copy.id != first.id and first.isNot(copy) and first.is_(blog["Post"].find(first.id))
