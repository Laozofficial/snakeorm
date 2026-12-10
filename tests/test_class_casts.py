"""Enum casts, value-object casts, AsCollection / AsArrayObject changed in place,
encrypted and hashed casts, withCasts and mergeCasts."""

import base64
import enum

import pytest

from venomorm import (
    AsArrayObject,
    AsCollection,
    AsEnumCollection,
    CastsAttributes,
    Collection,
    Model,
    Schema,
    useEncrypter,
    useHasher,
)


class Status(enum.Enum):
    DRAFT = "draft"
    LIVE = "live"


class Priority(enum.IntEnum):
    LOW = 1
    HIGH = 2


class Address:
    def __init__(this, lineOne, lineTwo):
        this.lineOne = lineOne
        this.lineTwo = lineTwo


class AddressCast(CastsAttributes):
    def get(this, model, key, value, attributes):
        return Address(attributes["line_one"], attributes["line_two"])

    def set(this, model, key, value, attributes):
        return {"line_one": value.lineOne, "line_two": value.lineTwo}


class ReversingEncrypter:
    """A stand-in for a real encrypter: base64 of the reversed text."""

    def encryptString(this, value):
        return base64.b64encode(value[::-1].encode()).decode()

    def decryptString(this, value):
        return base64.b64decode(value).decode()[::-1]


class PrefixHasher:
    def make(this, value):
        return "hashed:" + value

    def isHashed(this, value):
        return str(value).startswith("hashed:")


class Order(Model):
    fillable = ["status", "priority", "address", "options", "tags", "roles", "secret", "notes", "password"]
    casts = {
        "status": Status,
        "priority": Priority,
        "address": AddressCast,
        "options": AsArrayObject,
        "tags": AsCollection,
        "roles": AsEnumCollection.of(Status),
        "secret": "encrypted",
        "notes": "encrypted:array",
        "password": "hashed",
    }


@pytest.fixture(autouse=True)
def orders():
    useEncrypter(ReversingEncrypter())
    useHasher(PrefixHasher())
    with Schema.create("orders") as table:
        table.id()
        table.string("status").nullable()
        table.integer("priority").nullable()
        table.string("line_one").nullable()
        table.string("line_two").nullable()
        table.text("options").nullable()
        table.text("tags").nullable()
        table.text("roles").nullable()
        table.text("secret").nullable()
        table.text("notes").nullable()
        table.string("password").nullable()
        table.timestamps()
    yield
    useEncrypter(None)
    useHasher(None)


def test_enum_casts_store_values_and_read_members():
    order = Order.create({"status": Status.LIVE, "priority": 2})
    assert order.getRawAttribute("status") == "live" and order.getRawAttribute("priority") == 2
    fresh = Order.find(order.id)
    assert fresh.status is Status.LIVE and fresh.priority is Priority.HIGH
    fresh.status = "draft"
    assert fresh.getRawAttribute("status") == "draft" and fresh.status is Status.DRAFT


def test_value_object_cast_spans_columns_and_saves_in_place_changes():
    order = Order.create({"address": Address("1 Lagos Road", "Ikeja")})
    assert order.getRawAttribute("line_one") == "1 Lagos Road"
    fresh = Order.find(order.id)
    assert fresh.address.lineTwo == "Ikeja"
    fresh.address.lineTwo = "Yaba"
    assert fresh.isDirty("line_two")
    fresh.save()
    assert Order.find(order.id).address.lineTwo == "Yaba"


def test_array_object_and_collection_change_in_place():
    order = Order.create({"options": {"theme": "light"}, "tags": ["a"]})
    fresh = Order.find(order.id)
    fresh.options["theme"] = "dark"
    assert isinstance(fresh.tags, Collection)
    fresh.tags.push("b")
    fresh.save()
    again = Order.find(order.id)
    assert again.options["theme"] == "dark" and again.tags.all() == ["a", "b"]


def test_enum_collection():
    order = Order.create({"roles": [Status.DRAFT, "live"]})
    assert Order.find(order.id).roles.all() == [Status.DRAFT, Status.LIVE]


def test_encrypted_and_hashed_casts():
    order = Order.create({"secret": "pin 1234", "notes": {"a": 1}, "password": "hunter2"})
    stored = order.getRawAttribute("secret")
    assert stored != "pin 1234" and "1234" not in stored
    fresh = Order.find(order.id)
    assert fresh.secret == "pin 1234" and fresh.notes == {"a": 1}
    assert fresh.password == "hashed:hunter2"
    fresh.password = "hashed:already"
    assert fresh.getRawAttribute("password") == "hashed:already"


def test_encrypted_without_an_encrypter_explains_itself():
    useEncrypter(None)
    with pytest.raises(RuntimeError, match="useEncrypter"):
        Order.create({"secret": "x"})


def test_with_casts_and_merge_casts():
    Order.create({"priority": 1})
    order = Order.query().select("id", "priority").withCasts({"priority": "string"}).first()
    assert order.priority == "1"
    plain = Order.first().mergeCasts({"priority": "string"})
    assert plain.priority == "1" and plain.hasCast("priority", "string")


def test_hashed_cast_defaults_to_pbkdf2_without_a_hasher():
    from venomorm import Pbkdf2Hasher, casts

    saved = casts._hasher
    casts._hasher = None
    try:
        hashed = casts.hashValue("secret")
        assert hashed.startswith("pbkdf2_sha256$") and casts.hashValue(hashed) == hashed
        assert Pbkdf2Hasher().check("secret", hashed) and not Pbkdf2Hasher().check("wrong", hashed)
    finally:
        casts._hasher = saved
