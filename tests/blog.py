"""Models shared by the tests. Written the way a Piravel app would write them."""

from snakeorm import Attribute, BelongsTo, BelongsToMany, HasMany, Model, Scope, SoftDeletes


class User(Model):
    fillable = ["name", "email"]

    posts = HasMany("Post")
    initials = Attribute(get=lambda value, attributes: "".join(part[0] for part in attributes["name"].split()))


class Post(Model, SoftDeletes):
    fillable = ["title", "body", "published", "user_id", "meta"]
    casts = {"published": "bool", "meta": "json"}

    author = BelongsTo("User", foreignKey="user_id")
    comments = HasMany("Comment")
    tags = BelongsToMany("Tag").withTimestamps()

    live = Scope(lambda query: query.where("published", True))

    def scopeByAuthor(cls, query, user):
        return query.where("user_id", user.id)


class Comment(Model):
    fillable = ["body", "post_id"]

    post = BelongsTo("Post")


class Tag(Model):
    fillable = ["name"]

    posts = BelongsToMany("Post")
