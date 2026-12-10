"""Custom pivot classes, as_(), the wherePivot family, orderByPivot, withPivotValue,
constraints chained on relation declarations, and eager loads limited per parent."""

import pytest

from venomorm import BelongsToMany, HasMany, Model, Schema


class Membership(Model):
    """A pivot model: its casts and methods work on the pivot row."""
    casts = {"active": "bool"}

    def isAdmin(this):
        return this.role == "admin"



class Club(Model):
    fillable = ["name"]
    members = BelongsToMany("Member", table="club_member").withPivot("role", "active", "joined").withTimestamps()
    admins = BelongsToMany("Member", table="club_member").wherePivot("role", "admin")
    founders = BelongsToMany("Member", table="club_member").withPivot("role").withPivotValue("role", "founder")
    roster = BelongsToMany("Member", table="club_member").withPivot("role", "active").using(Membership).as_("membership")
    posts = HasMany("ClubPost").orderBy("id", "desc")
    approvedPosts = HasMany("ClubPost").where("approved", True)


class Member(Model):
    fillable = ["name"]


class ClubPost(Model):
    fillable = ["club_id", "title", "approved"]


@pytest.fixture(autouse=True)
def clubs():
    with Schema.create("clubs") as table:
        table.id()
        table.string("name")
        table.timestamps()
    with Schema.create("members") as table:
        table.id()
        table.string("name")
        table.timestamps()
    with Schema.create("club_member") as table:
        table.unsignedBigInteger("club_id")
        table.unsignedBigInteger("member_id")
        table.string("role").nullable()
        table.boolean("active").default(True)
        table.integer("joined").nullable()
        table.timestamps()
    with Schema.create("club_posts") as table:
        table.id()
        table.unsignedBigInteger("club_id")
        table.string("title")
        table.boolean("approved").default(False)
        table.timestamps()


def seed():
    chess = Club.create({"name": "Chess"})
    go = Club.create({"name": "Go"})
    names = ["Ada", "Ben", "Chi", "Dayo"]
    members = [Member.create({"name": name}) for name in names]
    chess.relation("members").attach(members[0].id, {"role": "admin", "active": True, "joined": 2019})
    chess.relation("members").attach(members[1].id, {"role": "player", "active": False, "joined": 2021})
    chess.relation("members").attach(members[2].id, {"role": "player", "active": True, "joined": None})
    go.relation("members").attach(members[3].id, {"role": "admin", "active": True, "joined": 2020})
    return chess, go, members


def test_where_pivot_family_and_order_by_pivot():
    chess, go, members = seed()
    names = lambda relation: [member.name for member in relation.get()]   # noqa: E731
    assert names(chess.relation("members").wherePivotIn("role", ["admin"])) == ["Ada"]
    assert names(chess.relation("members").wherePivotNotIn("role", ["admin"]).orderBy("members.id")) == ["Ben", "Chi"]
    assert names(chess.relation("members").wherePivotNull("joined")) == ["Chi"]
    assert names(chess.relation("members").wherePivotBetween("joined", [2018, 2020])) == ["Ada"]
    assert names(chess.relation("members").orderByPivot("joined", "desc").wherePivotNotNull("joined")) == ["Ben", "Ada"]
    assert [member.name for member in chess.admins] == ["Ada"]


def test_with_pivot_value_filters_and_writes():
    chess, go, members = seed()
    chess.relation("founders").attach(members[3].id)
    assert [member.name for member in chess.founders] == ["Dayo"]
    assert chess.founders[0].pivot.role == "founder"


def test_using_a_pivot_model_and_a_custom_accessor():
    chess, go, members = seed()
    roster = Club.find(chess.id).roster
    first = roster[0]
    assert isinstance(first.membership, Membership) and first.membership.isAdmin()
    assert first.membership.active is True and roster[1].membership.active is False
    assert first.pivot is first.membership


def test_pivot_model_events_run_on_attach():
    chess, go, members = seed()
    seen = []
    Membership.creating(lambda pivot: seen.append(pivot.role))
    try:
        chess.relation("roster").attach(members[3].id, {"role": "coach"})
    finally:
        Membership._listeners.clear()
    assert seen == ["coach"]


def test_constraints_chained_on_declarations():
    chess, go, members = seed()
    ClubPost.create({"club_id": chess.id, "title": "old", "approved": True})
    ClubPost.create({"club_id": chess.id, "title": "new", "approved": False})
    club = Club.find(chess.id)
    assert [post.title for post in club.posts] == ["new", "old"]
    assert [post.title for post in club.approvedPosts] == ["old"]
    assert Club.has("approvedPosts").pluck("name").all() == ["Chess"]


def test_eager_load_limits_apply_per_parent():
    chess, go, members = seed()
    for number in range(4):
        ClubPost.create({"club_id": chess.id, "title": f"chess {number}"})
        ClubPost.create({"club_id": go.id, "title": f"go {number}"})
    clubs = Club.with_({"posts": lambda query: query.reorder().orderBy("id", "desc").limit(2)}).orderBy("id").get()
    assert [post.title for post in clubs[0].posts] == ["chess 3", "chess 2"]
    assert [post.title for post in clubs[1].posts] == ["go 3", "go 2"]
    withOffset = Club.with_({"posts": lambda query: query.reorder().orderBy("id").offset(1).limit(1)}).orderBy("id").get()
    assert [post.title for post in withOffset[1].posts] == ["go 1"]
    limitedMembers = Club.with_({"members": lambda query: query.orderBy("members.id").limit(1)}).orderBy("id").get()
    assert [member.name for member in limitedMembers[0].members] == ["Ada"]
    assert limitedMembers[0].members[0].pivot.role == "admin"
