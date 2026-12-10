"""withSum / withAvg / withMin / withMax / withExists, load* aggregates and the model
methods of Collection (load, loadMissing, find, fresh, toQuery, modelKeys...)."""

from venomorm import Collection


def seed(blog):
    User, Post, Comment = blog["User"], blog["Post"], blog["Comment"]
    alice = User.create({"name": "Alice Smith", "email": "a@example.com"})
    bob = User.create({"name": "Bob Stone", "email": "b@example.com"})
    first = Post.create({"title": "First", "user_id": alice.id})
    Post.where("id", first.id).update({"views": 10})
    second = Post.create({"title": "Second", "user_id": alice.id})
    Post.where("id", second.id).update({"views": 30})
    Comment.create({"body": "nice", "post_id": first.id})
    Comment.create({"body": "great", "post_id": first.id})
    return alice, bob, first, second


def test_with_sum_avg_min_max_and_exists(blog):
    alice, bob, *_ = seed(blog)
    users = blog["User"].withSum("posts", "views").withAvg("posts", "views").withMin("posts", "views") \
        .withMax("posts", "views").withExists("posts").withCount("posts").orderBy("id").get()
    first, second = users
    assert float(first.posts_sum_views) == 40 and float(first.posts_avg_views) == 20
    assert first.posts_min_views == 10 and first.posts_max_views == 30
    assert first.posts_exists is True and first.posts_count == 2
    assert second.posts_sum_views is None and second.posts_exists is False and second.posts_count == 0


def test_aggregate_aliases_and_constraints(blog):
    seed(blog)
    users = blog["User"].withSum({"posts as popular_views": lambda query: query.where("views", ">", 15)}, "views") \
        .orderBy("id").get()
    assert float(users[0].popular_views) == 30


def test_load_aggregates_on_a_model_and_a_collection(blog):
    alice, bob, first, second = seed(blog)
    alice.loadSum("posts", "views").loadCount("posts").loadExists("posts")
    assert float(alice.posts_sum_views) == 40 and alice.posts_count == 2 and alice.posts_exists is True
    posts = blog["Post"].orderBy("id").get().loadCount("comments")
    assert posts.pluck("comments_count").all() == [2, 0]


def test_collection_load_and_load_missing(blog):
    seed(blog)
    posts = blog["Post"].orderBy("id").get()
    posts.load("author", "comments")
    assert all(post.relationLoaded("author") for post in posts)
    queries = []
    from venomorm import DB
    DB.listen(lambda query: queries.append(query.sql))
    posts.loadMissing("author")
    assert queries == []
    DB._listeners.clear()
    for connection in DB._connections.values():
        connection.listeners.clear()


def test_find_model_keys_fresh_to_query_and_except(blog):
    alice, bob, first, second = seed(blog)
    posts = blog["Post"].orderBy("id").get()
    assert posts.modelKeys() == [first.id, second.id]
    assert posts.find(second.id).title == "Second"
    assert posts.find([first.id]).modelKeys() == [first.id]
    assert posts.except_([first.id]).modelKeys() == [second.id]
    posts.toQuery().update({"title": "Renamed"})
    assert posts.fresh().pluck("title").all() == ["Renamed", "Renamed"]
    second.delete()
    assert posts.fresh().modelKeys() == [first.id]
    assert isinstance(posts.diff([first]), Collection) and posts.diff([first]).modelKeys() == [second.id]


def test_append_adds_accessors_to_serialised_output(blog):
    alice, *_ = seed(blog)
    assert "initials" not in alice.toDict()
    assert alice.append("initials").toDict()["initials"] == "AS"
    users = blog["User"].orderBy("id").get().appendAttributes("initials")
    assert [user["initials"] for user in users.toDict()] == ["AS", "BS"]
