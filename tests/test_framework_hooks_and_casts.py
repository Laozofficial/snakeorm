"""Framework hooks (useDateClass, useNow) and casts that read form input the way PHP does."""

import datetime

from venomorm import Model, Schema, useDateClass, useNow


class Moment(datetime.datetime):
    @classmethod
    def instance(cls, value):
        return cls(value.year, value.month, value.day, value.hour, value.minute, value.second, value.microsecond, value.tzinfo)

    def friendly(self):
        return "a moment"


class Note(Model):
    fillable = ["title"]
    casts = {"remind_at": "datetime"}


def test_datetime_attributes_use_the_registered_class():
    with Schema.create("notes") as table:
        table.id()
        table.string("title")
        table.dateTime("remind_at").nullable()
        table.timestamps()
    try:
        useDateClass(Moment.instance)
        note = Note.create({"title": "Call Ada"})
        note.remind_at = datetime.datetime(2026, 12, 24, 9, 0)
        note.save()
        fresh = Note.find(note.id)
        assert isinstance(fresh.created_at, Moment) and fresh.created_at.friendly() == "a moment"
        assert isinstance(fresh.remind_at, Moment) and fresh.remind_at.day == 24
    finally:
        useDateClass(None)
    assert type(Note.find(note.id).created_at) is datetime.datetime


def test_timestamps_come_from_the_registered_clock():
    with Schema.create("notes") as table:
        table.id()
        table.string("title")
        table.dateTime("remind_at").nullable()
        table.timestamps()
    frozen = datetime.datetime(2030, 1, 2, 3, 4, 5, 678, tzinfo=datetime.timezone.utc)
    try:
        useNow(lambda: frozen)
        note = Note.create({"title": "Later"})
        assert Note.find(note.id).created_at == datetime.datetime(2030, 1, 2, 3, 4, 5)
    finally:
        useNow(None)


def test_boolean_casts_read_form_strings_like_php():
    from venomorm.casts import castToDatabase

    assert castToDatabase("0", "boolean") is False and castToDatabase("", "boolean") is False
    assert castToDatabase("false", "bool") is False and castToDatabase("off", "bool") is False
    assert castToDatabase("1", "boolean") is True and castToDatabase("on", "boolean") is True
    assert castToDatabase(0, "boolean") is False and castToDatabase(True, "boolean") is True
