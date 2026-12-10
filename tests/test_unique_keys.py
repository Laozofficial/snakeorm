"""HasUuids (ordered v7), HasVersion4Uuids and HasUlids."""

import re
import time
import uuid

from venomorm import HasUlids, HasUuids, HasVersion4Uuids, Model, Schema, orderedUuid, ulid


class Ticket(Model, HasUuids):
    fillable = ["title", "code"]

    def uniqueIds(this):
        return ["id", "code"]


class Receipt(Model, HasUlids):
    fillable = ["title"]


class Legacy(Model, HasVersion4Uuids):
    table = "receipts"
    fillable = ["title"]


def makeTables():
    with Schema.create("tickets") as table:
        table.uuid("id").primary()
        table.uuid("code")
        table.string("title")
        table.timestamps()
    with Schema.create("receipts") as table:
        table.string("id", 36).primary()
        table.string("title")
        table.timestamps()


def test_ordered_uuid_is_version_7_and_sorts_by_time():
    first = orderedUuid()
    time.sleep(0.002)
    second = orderedUuid()
    assert uuid.UUID(first).version == 7 and uuid.UUID(first).variant == uuid.RFC_4122
    assert first < second


def test_ulid_shape_and_order():
    first = ulid()
    time.sleep(0.002)
    second = ulid()
    assert re.fullmatch(r"[0-9a-hjkmnp-tv-z]{26}", first)
    assert first < second


def test_models_fill_their_keys_and_do_not_expect_auto_increment():
    makeTables()
    assert Ticket.incrementing is False and Ticket.keyType == "string"
    ticket = Ticket.create({"title": "Concert"})
    assert uuid.UUID(ticket.id).version == 7 and uuid.UUID(ticket.code)
    assert Ticket.find(ticket.id).title == "Concert"
    receipt = Receipt.create({"title": "Bread"})
    assert len(receipt.id) == 26 and Receipt.find(receipt.id).title == "Bread"
    assert uuid.UUID(Legacy.create({"title": "Old"}).id).version == 4


def test_a_malformed_key_is_not_found_without_a_database_error():
    makeTables()
    Ticket.create({"title": "Concert"})
    assert Ticket.resolveRouteBinding("not-a-uuid") is None
    assert Receipt.resolveRouteBinding("!!") is None


def test_replicate_leaves_unique_ids_for_the_copy_to_make():
    makeTables()
    ticket = Ticket.create({"title": "Concert"})
    copy = ticket.replicate()
    assert copy.getAttribute("code") is None
    copy.save()
    assert copy.id != ticket.id and copy.code != ticket.code
