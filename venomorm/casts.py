"""Attribute casting: Laravel's `casts = {'published': 'bool', 'meta': 'json'}`."""

from __future__ import annotations

import datetime
import decimal
import json
from typing import Any, Callable

DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# The class datetime casts and timestamps come back as. Laravel's Date::use(Carbon): a framework
# can hand out its own datetime subclass, e.g. useDateClass(Carbon.instance).
_dateFactory: Callable[[datetime.datetime], datetime.datetime] | None = None


def useDateClass(factory: Callable[[datetime.datetime], datetime.datetime] | None) -> None:
    """Make every datetime attribute an instance of your own class: useDateClass(Carbon.instance).
    Pass None to go back to plain datetimes."""
    global _dateFactory
    _dateFactory = factory


def _asDateClass(value: Any) -> Any:
    if _dateFactory is not None and isinstance(value, datetime.datetime):
        return _dateFactory(value)
    return value


def castFromDatabase(value: Any, castType: str) -> Any:
    if value is None:
        return None
    base, _, argument = castType.partition(":")
    base = base.lower()
    if base in ("int", "integer"):
        return int(value)
    if base in ("real", "float", "double"):
        return float(value)
    if base == "decimal":
        places = int(argument or 2)
        return round(decimal.Decimal(str(value)), places)
    if base == "string":
        return str(value)
    if base in ("bool", "boolean"):
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on", "t")
        return bool(value)
    if base in ("json", "array", "dict", "list", "object", "collection"):
        if isinstance(value, (dict, list)):
            return value
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return value
    if base in ("datetime", "immutable_datetime", "custom_datetime"):
        return _asDateClass(toDatetime(value))
    if base in ("date", "immutable_date"):
        parsed = toDatetime(value)
        return parsed.date() if isinstance(parsed, datetime.datetime) else parsed
    if base == "timestamp":
        parsed = toDatetime(value)
        return int(parsed.timestamp()) if isinstance(parsed, datetime.datetime) else value
    return value


def castToDatabase(value: Any, castType: str) -> Any:
    if value is None:
        return None
    base = castType.partition(":")[0].lower()
    if base in ("json", "array", "dict", "list", "object", "collection"):
        return value if isinstance(value, str) else json.dumps(value, default=str)
    if base in ("bool", "boolean"):
        # stays a Python bool: each grammar's prepareBindings turns it into what its database wants.
        # Form input arrives as text, and bool("0") is True in Python, so strings read as PHP reads them.
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on", "t")
        return bool(value)
    if base in ("datetime", "date", "immutable_datetime", "immutable_date", "custom_datetime", "timestamp"):
        if isinstance(value, datetime.datetime):
            return value.strftime(DATE_FORMAT)
        if isinstance(value, datetime.date):
            return value.isoformat()
        if isinstance(value, (int, float)) and base == "timestamp":
            return datetime.datetime.fromtimestamp(value).strftime(DATE_FORMAT)
        return value
    if base == "decimal":
        return str(value)
    return value


def toDatetime(value: Any) -> Any:
    if isinstance(value, datetime.datetime):
        return value
    if isinstance(value, datetime.date):
        return datetime.datetime(value.year, value.month, value.day)
    if isinstance(value, (int, float)):
        return datetime.datetime.fromtimestamp(value)
    if isinstance(value, str):
        text = value.strip()
        for layout in (DATE_FORMAT, "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%d"):
            try:
                return datetime.datetime.strptime(text[:26] if "." in text else text[:19] if len(text) > 19 and "T" not in text[19:] else text, layout)
            except ValueError:
                continue
        try:
            return datetime.datetime.fromisoformat(text)
        except ValueError:
            return value
    return value


_clock: Callable[[], datetime.datetime] | None = None


def useNow(clock: Callable[[], datetime.datetime] | None) -> None:
    """Where timestamps come from. A framework passes its own clock, so created_at follows the
    app's timezone and frozen test time (Carbon::setTestNow). None goes back to the local clock."""
    global _clock
    _clock = clock


def now() -> datetime.datetime:
    current = _clock() if _clock is not None else datetime.datetime.now()
    # Stored without a zone, the way Laravel writes `Y-m-d H:i:s`
    return current.replace(microsecond=0, tzinfo=None)
