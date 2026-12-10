"""Has-one-through, has-many-through, the polymorphic relations, one-of-many and the morph map.
Runs on every driver the suite is pointed at."""

import pytest

from venomorm import (
    BelongsTo,
    HasMany,
    HasManyThrough,
    HasOne,
    HasOneThrough,
    Model,
    MorphedByMany,
    MorphMany,
    MorphOne,
    MorphTo,
    MorphToMany,
    Relation,
    Schema,
    SoftDeletes,
)


class Country(Model):
    fillable = ["name"]

    writers = HasMany("Writer")
    articles = HasManyThrough("Article", "Writer")


class Writer(Model):
    fillable = ["name", "country_id"]

    country = BelongsTo("Country")
    articles = HasMany("Article")
    latestArticle = HasOne("Article").latestOfMany()
    oldestArticle = HasOne("Article").oldestOfMany()
    mostReadArticle = HasOne("Article").ofMany("views", "max")
    photo = MorphOne("Photo", "imageable")


class Article(Model, SoftDeletes):
    fillable = ["title", "views", "writer_id"]

    writer = BelongsTo("Writer")
    notes = MorphMany("Note", "noteable")
    latestNote = MorphOne("Note", "noteable").latestOfMany()
    labels = MorphToMany("Label", "labelable")


class Video(Model):
    fillable = ["title"]

    notes = MorphMany("Note", "noteable")
    labels = MorphToMany("Label", "labelable")


class Note(Model):
    fillable = ["body"]

    noteable = MorphTo()


class Photo(Model):
    fillable = ["path"]

    imageable = MorphTo()


class Label(Model):
    fillable = ["name"]

    articles = MorphedByMany("Article", "labelable")
    videos = MorphedByMany("Video", "labelable")


class Mechanic(Model):
    fillable = ["name"]

    carOwner = HasOneThrough("CarOwner", "Car")


class Car(Model):
    fillable = ["model", "mechanic_id"]


class CarOwner(Model):
    fillable = ["name", "car_id"]


@pytest.fixture
def library():
    with Schema.create("countries") as table:
        table.id()
        table.string("name")
        table.timestamps()
    with Schema.create("writers") as table:
        table.id()
        table.unsignedBigInteger("country_id").nullable()
        table.string("name")
        table.timestamps()
    with Schema.create("articles") as table:
        table.id()
        table.unsignedBigInteger("writer_id")
        table.string("title")
        table.integer("views").default(0)
        table.timestamps()
        table.softDeletes()
    with Schema.create("videos") as table:
        table.id()
        table.string("title")
        table.timestamps()
    with Schema.create("notes") as table:
        table.id()
        table.morphs("noteable")
        table.string("body")
        table.timestamps()
    with Schema.create("photos") as table:
        table.id()
        table.morphs("imageable")
        table.string("path")
        table.timestamps()
    with Schema.create("labels") as table:
        table.id()
        table.string("name")
        table.timestamps()
    with Schema.create("labelables") as table:
        table.unsignedBigInteger("label_id")
        table.morphs("labelable")
    with Schema.create("mechanics") as table:
        table.id()
        table.string("name")
        table.timestamps()
    with Schema.create("cars") as table:
        table.id()
        table.unsignedBigInteger("mechanic_id")
        table.string("model")
        table.timestamps()
    with Schema.create("car_owners") as table:
        table.id()
        table.unsignedBigInteger("car_id")
        table.string("name")
        table.timestamps()

    nigeria = Country.create({"name": "Nigeria"})
    ghana = Country.create({"name": "Ghana"})
    ada = Writer.create({"name": "Ada", "country_id": nigeria.id})
    kofi = Writer.create({"name": "Kofi", "country_id": ghana.id})
    tobi = Writer.create({"name": "Tobi", "country_id": nigeria.id})
    first = ada.articles().create({"title": "First", "views": 50})
    ada.articles().create({"title": "Second", "views": 900})
    ada.articles().create({"title": "Third", "views": 10})
    kofi.articles().create({"title": "Accra notes", "views": 5})
    video = Video.create({"title": "Launch film"})
    yield {"nigeria": nigeria, "ghana": ghana, "ada": ada, "kofi": kofi, "tobi": tobi, "first": first, "video": video}
    Relation.morphMap({}, merge=False)


def titles(models):
    return sorted(model.title for model in models)


def test_has_many_through_reads_lazily_and_eagerly(library):
    assert titles(library["nigeria"].articles) == ["First", "Second", "Third"]
    assert library["ghana"].articles.pluck("title").all() == ["Accra notes"]
    countries = Country.with_("articles").orderBy("id").get()
    assert [len(country.articles) for country in countries] == [3, 1]
    assert "through_key" not in countries[0].articles[0].toDict()


def test_has_many_through_skips_soft_deleted_rows_and_filters(library):
    library["first"].delete()
    assert titles(library["nigeria"].articles) == ["Second", "Third"]
    assert titles(library["nigeria"].articles().where("views", ">", 100).get()) == ["Second"]
    assert Country.has("articles", ">=", 2).pluck("name").all() == ["Nigeria"]
    assert Country.whereHas("articles", lambda query: query.where("title", "Accra notes")).pluck("name").all() == ["Ghana"]
    counted = Country.withCount("articles").orderBy("id").get()
    assert [country.articles_count for country in counted] == [2, 1]


def test_has_one_through(library):
    mechanic = Mechanic.create({"name": "Bayo"})
    idle = Mechanic.create({"name": "Idle"})
    car = Car.create({"model": "Corolla", "mechanic_id": mechanic.id})
    CarOwner.create({"name": "Funke", "car_id": car.id})
    assert mechanic.carOwner.name == "Funke"
    assert idle.carOwner is None
    loaded = Mechanic.with_("carOwner").orderBy("id").get()
    assert [mechanic.carOwner.name if mechanic.carOwner else None for mechanic in loaded] == ["Funke", None]


def test_one_of_many(library):
    ada = library["ada"]
    assert ada.latestArticle.title == "Third"
    assert ada.oldestArticle.title == "First"
    assert ada.mostReadArticle.title == "Second"
    assert library["tobi"].latestArticle is None
    writers = Writer.with_("latestArticle", "mostReadArticle").orderBy("id").get()
    assert [writer.latestArticle.title if writer.latestArticle else None for writer in writers] == ["Third", "Accra notes", None]
    assert writers[0].mostReadArticle.title == "Second"
    Article.where("title", "Third").first().delete()
    assert Writer.find(ada.id).latestArticle.title == "Second"


def test_morph_many_keeps_parent_types_apart(library):
    article, video = library["first"], library["video"]
    assert article.id == video.id
    article.notes().create({"body": "on the article"})
    video.notes().create({"body": "on the video"})
    video.notes().create({"body": "second on the video"})
    assert article.notes.pluck("body").all() == ["on the article"]
    assert len(video.notes) == 2
    assert Note.where("body", "on the video").first().noteable_type == "Video"
    loaded = Video.with_("notes").get()
    assert len(loaded[0].notes) == 2
    assert Video.withCount("notes").first().notes_count == 2
    assert Article.has("notes").pluck("title").all() == ["First"]
    assert article.latestNote.body == "on the article"


def test_morph_to_resolves_each_type(library):
    article, video = library["first"], library["video"]
    article.notes().create({"body": "a"})
    video.notes().create({"body": "v"})
    notes = Note.orderBy("id").get()
    assert [type(note.noteable).__name__ for note in notes] == ["Article", "Video"]
    eager = Note.with_("noteable").orderBy("id").get()
    assert [note.noteable.title for note in eager] == ["First", "Launch film"]

    loose = Note({"body": "moved"})
    loose.relation("noteable").associate(video)
    loose.save()
    assert Note.find(loose.id).noteable.title == "Launch film"
    with pytest.raises(NotImplementedError):
        Note.has("noteable").get()


def test_morph_one(library):
    library["ada"].relation("photo").create({"path": "ada.png"})
    assert library["ada"].photo.path == "ada.png"
    assert library["kofi"].photo is None
    assert type(Photo.first().imageable).__name__ == "Writer"
    writers = Writer.with_("photo").orderBy("id").get()
    assert [writer.photo.path if writer.photo else None for writer in writers] == ["ada.png", None, None]


def test_morph_to_many_and_its_inverse(library):
    article, video = library["first"], library["video"]
    featured = Label.create({"name": "featured"})
    news = Label.create({"name": "news"})
    article.labels().attach([featured.id, news.id])
    video.labels().attach(featured)
    assert sorted(label.name for label in article.labels) == ["featured", "news"]
    assert video.labels().pluck("name").all() == ["featured"]
    assert titles(featured.articles) == ["First"]
    assert titles(featured.videos) == ["Launch film"]
    assert news.videos.count() == 0

    video.labels().sync([news.id])
    assert Video.find(video.id).labels.pluck("name").all() == ["news"]
    assert sorted(label.name for label in Article.find(article.id).labels) == ["featured", "news"]
    article.labels().detach(news.id)
    assert Article.find(article.id).labels.pluck("name").all() == ["featured"]

    eager = Label.with_("articles", "videos").orderBy("id").get()
    assert [(len(label.articles), len(label.videos)) for label in eager] == [(1, 0), (0, 1)]
    assert [label.videos_count for label in Label.withCount("videos").orderBy("id").get()] == [0, 1]


def test_morph_map_stores_the_alias(library):
    Relation.morphMap({"video": "Video", "article": Article})
    assert Video.getMorphClass() == "video"
    assert Article.getMorphClass() == "article"
    library["video"].notes().create({"body": "mapped"})
    note = Note.where("body", "mapped").first()
    assert note.noteable_type == "video"
    assert note.noteable.title == "Launch film"
    assert Note.with_("noteable").first().noteable.title == "Launch film"


def test_declarative_migrations_take_morphs():
    from venomorm import Migration
    from venomorm.schema import id, morphs, nullableMorphs, string

    class CreateReactionsTable(Migration):
        create = "reactions"
        columns = {"id": id(), "reactable": morphs(), "source": nullableMorphs(), "emoji": string()}

    CreateReactionsTable().up()
    assert {"reactable_type", "reactable_id", "source_type", "source_id", "emoji"} <= set(Schema.getColumnListing("reactions"))


def test_paginate_keeps_with_count(library):
    library["first"].notes().create({"body": "one"})
    library["first"].notes().create({"body": "two"})
    page = Article.withCount("notes").orderBy("id").paginate(2, page=1)
    assert page.total() == 4
    assert [article.notes_count for article in page] == [2, 0]
    simple = Article.withCount("notes").orderBy("id").simplePaginate(2, page=1)
    assert [article.notes_count for article in simple][:2] == [2, 0]


def test_blueprint_primary_takes_a_composite_key():
    with Schema.create("memberships") as table:
        table.unsignedBigInteger("team_id")
        table.unsignedBigInteger("member_id")
        table.primary(["team_id", "member_id"])
    assert Schema.hasTable("memberships")
