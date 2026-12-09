"""useDateClass: datetime attributes come back as the framework's own datetime subclass."""

import datetime

from snakeorm import Model, Schema, useDateClass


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
