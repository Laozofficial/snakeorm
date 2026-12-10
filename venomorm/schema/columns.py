"""Declarative column helpers for migrations written as data instead of code.

    class CreatePostsTable(Migration):
        create = 'posts'
        columns = {
            'id':        id(),
            'user_id':   foreignId().constrained().cascadeOnDelete(),
            'title':     string(),
            'body':      text().nullable(),
            'published': boolean().default(False),
            'timestamps': timestamps(),
            'deleted_at': softDeletes(),
        }

Each helper records the Blueprint method to call and the modifiers chained after it, then
replays them onto a real Blueprint when the migration runs. The dict key is the column name,
so the helper itself never needs one (passing one anyway is fine and wins).
"""

from __future__ import annotations

from typing import Any


class DeclaredColumn:
    def __init__(this, method: str, *arguments: Any, name: str | None = None, **keywordArguments: Any) -> None:
        this.method = method
        this.arguments = arguments
        this.keywordArguments = keywordArguments
        this.columnName = name
        this.modifiers: list[tuple[str, tuple, dict]] = []

    def __getattr__(this, modifier: str) -> Any:
        if modifier.startswith("_"):
            raise AttributeError(modifier)

        def record(*arguments: Any, **keywordArguments: Any) -> "DeclaredColumn":
            this.modifiers.append((modifier, arguments, keywordArguments))
            return this

        return record

    def applyTo(this, blueprint: Any, name: str | None = None) -> Any:
        columnName = this.columnName or name
        method = getattr(blueprint, this.method)
        if this.method in TABLE_WIDE_HELPERS:
            result = method(*this.arguments, **this.keywordArguments)
        elif this.method == "rememberToken":
            result = method()
        elif this.method in ("softDeletes", "softDeletesTz"):
            result = method(columnName or "deleted_at", *this.arguments, **this.keywordArguments)
        else:
            arguments = list(this.arguments)
            if columnName is None and arguments and isinstance(arguments[0], str):
                # list form: string('title'), decimal('price', 10, 2)
                columnName = arguments.pop(0)
            if columnName is None:
                columnName = DEFAULT_NAMES.get(this.method)
            if columnName is None:
                raise ValueError(
                    f"The {this.method}() column has no name. Give it one: {this.method}('title'), "
                    f"or use it in a dict: {{'title': {this.method}()}}.")
            result = method(columnName, *arguments, **this.keywordArguments)
        for modifier, arguments, keywordArguments in this.modifiers:
            if result is None:
                raise ValueError(f"{this.method}() cannot be modified with .{modifier}().")
            result = getattr(result, modifier)(*arguments, **keywordArguments)
        return result


# Helpers Laravel lets you call without a name
DEFAULT_NAMES = {"id": "id", "uuid": "uuid", "ulid": "ulid", "ipAddress": "ip_address", "macAddress": "mac_address"}

# Helpers that add several columns and take no column name
TABLE_WIDE_HELPERS = ("timestamps", "nullableTimestamps", "timestampsTz", "nullableTimestampsTz")


def _helper(method: str):
    def make(*arguments: Any, name: str | None = None, **keywordArguments: Any) -> DeclaredColumn:
        return DeclaredColumn(method, *arguments, name=name, **keywordArguments)

    make.__name__ = method
    make.__doc__ = f"Declarative Blueprint.{method}()."
    return make


id = _helper("id")
uuid = _helper("uuid")
string = _helper("string")
char = _helper("char")
text = _helper("text")
mediumText = _helper("mediumText")
longText = _helper("longText")
integer = _helper("integer")
smallInteger = _helper("smallInteger")
bigInteger = _helper("bigInteger")
unsignedInteger = _helper("unsignedInteger")
unsignedBigInteger = _helper("unsignedBigInteger")
foreignId = _helper("foreignId")
float_ = _helper("float_")
double = _helper("double")
decimal = _helper("decimal")
boolean = _helper("boolean")
enum = _helper("enum")
json = _helper("json")
date = _helper("date")
dateTime = _helper("dateTime")
time = _helper("time")
timestamp = _helper("timestamp")
timestamps = _helper("timestamps")
softDeletes = _helper("softDeletes")
rememberToken = _helper("rememberToken")
morphs = _helper("morphs")
nullableMorphs = _helper("nullableMorphs")
uuidMorphs = _helper("uuidMorphs")
nullableUuidMorphs = _helper("nullableUuidMorphs")
ulidMorphs = _helper("ulidMorphs")
nullableUlidMorphs = _helper("nullableUlidMorphs")
ulid = _helper("ulid")
foreignUuid = _helper("foreignUuid")
foreignUlid = _helper("foreignUlid")
timestampTz = _helper("timestampTz")
timestampsTz = _helper("timestampsTz")
nullableTimestampsTz = _helper("nullableTimestampsTz")
softDeletesTz = _helper("softDeletesTz")
dateTimeTz = _helper("dateTimeTz")
timeTz = _helper("timeTz")
geometry = _helper("geometry")
geography = _helper("geography")
