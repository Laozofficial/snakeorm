"""Laravel's Collection over query results: a list that knows the useful verbs.

Works for dict rows from the query builder and for Model instances alike, since
`_get(item, key)` reads either.
"""

from __future__ import annotations

import json
import random
from typing import Any, Callable, Iterable, TypeVar


def _get(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(key, default)
    getter = getattr(item, "getAttribute", None)
    if callable(getter):
        value = getter(key)
        return default if value is None else value
    return getattr(item, key, default)


T = TypeVar("T")


class Collection(list[T]):
    """A list with Laravel's collection methods. Collection[Post] is a collection of posts, for type hints."""

    def __init__(this, items: Iterable[Any] | dict | None = None) -> None:
        if isinstance(items, dict):
            this._keys: list[Any] | None = list(items.keys())
            super().__init__(items.values())
        else:
            this._keys = None
            super().__init__(items or [])

    @classmethod
    def make(cls, items: Iterable[Any] | None = None) -> "Collection":
        return cls(items)

    # Access --------------------------------------------------------------

    def all(this) -> list[Any]:
        if this._keys is not None:
            return dict(zip(this._keys, this))
        return list(this)

    def first(this, callback: Callable[[Any], bool] | None = None, default: Any = None) -> Any:
        for item in this:
            if callback is None or callback(item):
                return item
        return default

    def last(this, callback: Callable[[Any], bool] | None = None, default: Any = None) -> Any:
        for item in reversed(this):
            if callback is None or callback(item):
                return item
        return default

    def __getitem__(this, key: Any) -> Any:
        """A keyed collection (from keyBy, groupBy or a dict) indexes by key; a plain one by position."""
        if this._keys is not None and not isinstance(key, slice):
            try:
                return list.__getitem__(this, this._keys.index(key))
            except ValueError:
                raise KeyError(key) from None
        return list.__getitem__(this, key)

    def __contains__(this, item: Any) -> bool:
        if this._keys is not None:
            return item in this._keys
        return list.__contains__(this, item)

    def get(this, key: Any, default: Any = None) -> Any:
        if this._keys is not None:
            try:
                return list.__getitem__(this, this._keys.index(key))
            except ValueError:
                return default
        try:
            return this[key]
        except (IndexError, TypeError):
            return default

    def isEmpty(this) -> bool:
        return len(this) == 0

    def isNotEmpty(this) -> bool:
        return len(this) > 0

    def count(this) -> int:  # type: ignore[override]
        return len(this)

    def random(this, number: int | None = None) -> Any:
        if number is None:
            return random.choice(this) if this else None
        return Collection(random.sample(list(this), min(number, len(this))))

    def take(this, limit: int) -> "Collection":
        return Collection(this[:limit] if limit >= 0 else this[limit:])

    def skip(this, count: int) -> "Collection":
        return Collection(this[count:])

    def chunk(this, size: int) -> "Collection":
        return Collection([Collection(this[index:index + size]) for index in range(0, len(this), size)])

    # Transforming --------------------------------------------------------

    def map(this, callback: Callable[[Any], Any]) -> "Collection":
        return Collection([callback(item) for item in this])

    def mapWithKeys(this, callback: Callable[[Any], dict]) -> "Collection":
        merged: dict = {}
        for item in this:
            merged.update(callback(item))
        return Collection(merged)

    def flatMap(this, callback: Callable[[Any], Iterable[Any]]) -> "Collection":
        return Collection([inner for item in this for inner in callback(item)])

    def each(this, callback: Callable[[Any], Any]) -> "Collection":
        for item in this:
            if callback(item) is False:
                break
        return this

    def filter(this, callback: Callable[[Any], bool] | None = None) -> "Collection":
        if callback is None:
            return Collection([item for item in this if item])
        return Collection([item for item in this if callback(item)])

    def reject(this, callback: Callable[[Any], bool]) -> "Collection":
        return Collection([item for item in this if not callback(item)])

    def where(this, key: str, operator: Any = None, value: Any = None) -> "Collection":
        if value is None and operator is not None and not isinstance(operator, str):
            operator, value = "=", operator
        elif value is None and operator is not None and operator not in ("=", "!=", "<>", ">", ">=", "<", "<="):
            operator, value = "=", operator
        checks = {
            "=": lambda actual: actual == value, "!=": lambda actual: actual != value, "<>": lambda actual: actual != value,
            ">": lambda actual: actual is not None and actual > value, ">=": lambda actual: actual is not None and actual >= value,
            "<": lambda actual: actual is not None and actual < value, "<=": lambda actual: actual is not None and actual <= value,
        }
        check = checks.get(operator or "=", checks["="])
        return Collection([item for item in this if check(_get(item, key))])

    def whereIn(this, key: str, values: Iterable[Any]) -> "Collection":
        allowed = set(values)
        return Collection([item for item in this if _get(item, key) in allowed])

    def whereNotIn(this, key: str, values: Iterable[Any]) -> "Collection":
        blocked = set(values)
        return Collection([item for item in this if _get(item, key) not in blocked])

    def whereNull(this, key: str) -> "Collection":
        return Collection([item for item in this if _get(item, key) is None])

    def whereNotNull(this, key: str) -> "Collection":
        return Collection([item for item in this if _get(item, key) is not None])

    def pluck(this, value: str, key: str | None = None) -> "Collection":
        if key is None:
            return Collection([_get(item, value) for item in this])
        return Collection({_get(item, key): _get(item, value) for item in this})

    def keyBy(this, key: str | Callable[[Any], Any]) -> "Collection":
        keyed = {}
        for item in this:
            keyed[key(item) if callable(key) else _get(item, key)] = item
        return Collection(keyed)

    def groupBy(this, key: str | Callable[[Any], Any]) -> "Collection":
        groups: dict[Any, Collection] = {}
        for item in this:
            groupKey = key(item) if callable(key) else _get(item, key)
            groups.setdefault(groupKey, Collection()).append(item)
        return Collection(groups)

    def sortBy(this, key: str | Callable[[Any], Any], descending: bool = False) -> "Collection":
        keyFunction = key if callable(key) else (lambda item: _get(item, key))
        return Collection(sorted(this, key=keyFunction, reverse=descending))

    def sortByDesc(this, key: str | Callable[[Any], Any]) -> "Collection":
        return this.sortBy(key, descending=True)

    def reverse(this) -> "Collection":  # type: ignore[override]
        return Collection(list(reversed(this)))

    def unique(this, key: str | None = None) -> "Collection":
        seen = set()
        kept = []
        for item in this:
            marker = item if key is None else _get(item, key)
            if isinstance(marker, (dict, list)):
                marker = json.dumps(marker, sort_keys=True, default=str)
            if marker in seen:
                continue
            seen.add(marker)
            kept.append(item)
        return Collection(kept)

    def values(this) -> "Collection":
        return Collection(list(this))

    def keys(this) -> "Collection":
        return Collection(this._keys if this._keys is not None else list(range(len(this))))

    def merge(this, other: Iterable[Any]) -> "Collection":
        return Collection(list(this) + list(other))

    def concat(this, other: Iterable[Any]) -> "Collection":
        return this.merge(other)

    def push(this, item: Any) -> "Collection":
        this.append(item)
        return this

    def prepend(this, item: Any) -> "Collection":
        this.insert(0, item)
        return this

    def flatten(this) -> "Collection":
        flat = []
        for item in this:
            if isinstance(item, (list, tuple)):
                flat += Collection(item).flatten()
            else:
                flat.append(item)
        return Collection(flat)

    def collapse(this) -> "Collection":
        return Collection([inner for item in this for inner in item])

    def only(this, keys: Iterable[str]) -> "Collection":
        wanted = list(keys)
        return Collection([{key: _get(item, key) for key in wanted} for item in this])

    # Reducing ------------------------------------------------------------

    def sum(this, key: str | Callable[[Any], Any] | None = None) -> Any:
        total = 0
        for item in this:
            total += item if key is None else (key(item) if callable(key) else (_get(item, key) or 0))
        return total

    def avg(this, key: str | None = None) -> Any:
        if not this:
            return None
        return this.sum(key) / len(this)

    def average(this, key: str | None = None) -> Any:
        return this.avg(key)

    def max(this, key: str | None = None) -> Any:
        values = [item if key is None else _get(item, key) for item in this]
        values = [value for value in values if value is not None]
        return max(values) if values else None

    def min(this, key: str | None = None) -> Any:
        values = [item if key is None else _get(item, key) for item in this]
        values = [value for value in values if value is not None]
        return min(values) if values else None

    def reduce(this, callback: Callable[[Any, Any], Any], initial: Any = None) -> Any:
        carry = initial
        for item in this:
            carry = callback(carry, item)
        return carry

    def contains(this, key: Any, value: Any = None) -> bool:
        if callable(key):
            return any(key(item) for item in this)
        if value is None:
            return key in this
        return any(_get(item, key) == value for item in this)

    def implode(this, key: str | None, glue: str = "") -> str:
        if key is None or glue == "" and isinstance(key, str) and not this:
            glue = key or glue
            return glue.join(str(item) for item in this)
        return glue.join(str(_get(item, key)) for item in this)

    def partition(this, callback: Callable[[Any], bool]) -> tuple["Collection", "Collection"]:
        passed = Collection([item for item in this if callback(item)])
        failed = Collection([item for item in this if not callback(item)])
        return passed, failed

    def every(this, callback: Callable[[Any], bool]) -> bool:
        return all(callback(item) for item in this)

    def some(this, callback: Callable[[Any], bool]) -> bool:
        return any(callback(item) for item in this)

    # Output --------------------------------------------------------------

    def toDict(this) -> list | dict:
        def convert(item: Any) -> Any:
            if hasattr(item, "toDict"):
                return item.toDict()
            if isinstance(item, Collection):
                return item.toDict()
            return item

        if this._keys is not None:
            return {key: convert(item) for key, item in zip(this._keys, this)}
        return [convert(item) for item in this]

    def toArray(this) -> list | dict:
        return this.toDict()

    def toJson(this, **options: Any) -> str:
        return json.dumps(this.toDict(), default=str, **options)

    def __repr__(this) -> str:
        return f"Collection({this.toDict()!r})"
