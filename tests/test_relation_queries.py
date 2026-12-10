"""whereBelongsTo, whereAttachedTo, withWhereHas, orWhereRelation, dotted has(),
whereHasMorph / whereDoesntHaveMorph and whereMorphedTo."""

from tests.test_through_and_polymorphic_relations import Article, Note, Video, Writer, library  # noqa: F401


def seedBlog(blog):
    User, Post, Comment, Tag = blog["User"], blog["Post"], blog["Comment"], blog["Tag"]
    alice = User.create({"name": "Alice Smith", "email": "a@example.com"})
    bob = User.create({"name": "Bob Stone", "email": "b@example.com"})
    talk = Post.create({"title": "Talk", "user_id": alice.id})
    quiet = Post.create({"title": "Quiet", "user_id": bob.id})
    Comment.create({"body": "hello", "post_id": talk.id})
    python = Tag.create({"name": "python"})
    talk.relation("tags").attach(python.id)
    return alice, bob, talk, quiet, python


def test_where_belongs_to_one_or_many(blog):
    alice, bob, talk, quiet, _ = seedBlog(blog)
    Post, User = blog["Post"], blog["User"]
    assert Post.whereBelongsTo(alice).pluck("title").all() == ["Talk"]
    both = Post.whereBelongsTo(User.orderBy("id").get()).orderBy("id").pluck("title").all()
    assert both == ["Talk", "Quiet"]
    assert Post.whereBelongsTo(alice, "author").count() == 1


def test_where_attached_to(blog):
    *_, python = seedBlog(blog)
    assert blog["Post"].whereAttachedTo(python).pluck("title").all() == ["Talk"]


def test_with_where_has_filters_and_eager_loads(blog):
    seedBlog(blog)
    posts = blog["Post"].withWhereHas("comments", lambda query: query.where("body", "hello")).get()
    assert [post.title for post in posts] == ["Talk"]
    assert posts[0].relationLoaded("comments") and len(posts[0].comments) == 1


def test_or_where_relation_and_dotted_has(blog):
    seedBlog(blog)
    User, Post = blog["User"], blog["Post"]
    titles = Post.where("title", "Quiet").orWhereRelation("comments", "body", "hello").orderBy("id").pluck("title").all()
    assert titles == ["Talk", "Quiet"]
    assert User.has("posts.comments").pluck("name").all() == ["Alice Smith"]
    assert User.doesntHave("posts.comments").pluck("name").all() == ["Bob Stone"]
    assert Post.orDoesntHave("comments").pluck("title").all() == ["Quiet"]


def seedNotes():
    writer = Writer.create({"name": "Wole"})
    article = Article.create({"title": "Python", "views": 5, "writer_id": writer.id})
    video = Video.create({"title": "Laravel"})
    onArticle = article.relation("notes").create({"body": "on article"})
    onVideo = video.relation("notes").create({"body": "on video"})
    return article, video, onArticle, onVideo


def test_where_has_morph(library):
    article, video, onArticle, onVideo = seedNotes()
    assert Note.whereHasMorph("noteable", [Article]).pluck("body").all() == ["on article"]
    found = Note.whereHasMorph("noteable", "*", lambda query, type: query.where("title", "Laravel")).pluck("body").all()
    assert found == ["on video"]
    assert Note.whereDoesntHaveMorph("noteable", [Article]).pluck("body").all() == ["on video"]
    assert Note.whereMorphRelation("noteable", [Article, Video], "title", "Python").pluck("body").all() == ["on article"]


def test_where_morphed_to(library):
    article, video, onArticle, onVideo = seedNotes()
    assert Note.whereMorphedTo("noteable", article).pluck("body").all() == ["on article"]
    assert Note.whereMorphedTo("noteable", Video).pluck("body").all() == ["on video"]
    assert Note.whereNotMorphedTo("noteable", article).pluck("body").all() == ["on video"]
