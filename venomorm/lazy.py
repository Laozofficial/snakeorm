"""LazyCollection: Laravel's lazy collection, backed by a generator.

    DB.table('users').orderBy('id').lazy().filter(lambda user: user['active']).take(10).all()

Nothing runs until the collection is iterated, and only as many items are pulled from
the source as the chain needs, so a query over a million rows holds one chunk in memory.
The source is a function that returns a fresh iterator, which makes the collection
re-iterable: iterating twice runs the source twice (use remember() to iterate it once).
"""

from __future__ import annotations

import inspect
import itertools
import json
from collections import deque
from collections.abc import Iterator as IteratorType
from typing import Any, Callable, Iterable, Iterator

from venomorm.collection import Collection, _get

_MISSING = object()


def adaptCallback(callback: Callable[..., Any], available: int) -> Callable[..., Any]:
    """Laravel passes (value, key, ...) and PHP drops what a closure does not take. Python
    raises instead, so the callback gets only as many arguments as it requires (at least one)."""
    try:
        parameters = inspect.signature(callback).parameters.values()
    except (TypeError, ValueError):
        wanted = 1
    else:
        required = [parameter for parameter in parameters
                    if parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD)
                    and parameter.default is parameter.empty]
        wanted = max(1, len(required))
    wanted = min(wanted, available)
    return lambda *arguments: callback(*arguments[:wanted])


def _whereCheck(operator: Any, value: Any) -> Callable[[Any], bool]:
    """The same comparison rules as Collection.where."""
    if value is None and operator is not None and not isinstance(operator, str):
        operator, value = "=", operator
    elif value is None and operator is not None and operator not in ("=", "!=", "<>", ">", ">=", "<", "<=", "==="):
        operator, value = "=", operator
    checks = {
        "=": lambda actual: actual == value, "===": lambda actual: actual == value,
        "!=": lambda actual: actual != value, "<>": lambda actual: actual != value,
        ">": lambda actual: actual is not None and actual > value, ">=": lambda actual: actual is not None and actual >= value,
        "<": lambda actual: actual is not None and actual < value, "<=": lambda actual: actual is not None and actual <= value,
    }
    return checks.get(operator or "=", checks["="])


def _uniqueMarker(item: Any) -> Any:
    if isinstance(item, (dict, list)):
        return json.dumps(item, sort_keys=True, default=str)
    return item


class LazyCollection:
    """A collection that pulls items from its source only while it is being iterated."""

    def __init__(this, source: Any = None) -> None:
        if source is None:
            this._source: Callable[[], Iterator[Any]] = lambda: iter(())
        elif isinstance(source, LazyCollection):
            this._source = source._source
        elif isinstance(source, dict):
            values = list(source.values())
            this._source = lambda: iter(values)
        elif callable(source):
            this._source = lambda: iter(source())
        elif isinstance(source, IteratorType):
            # a generator object can only be walked once: a second iteration sees what is left
            this._source = lambda: source
        else:
            this._source = lambda: iter(source)

    @classmethod
    def make(cls, source: Any = None) -> "LazyCollection":
        return cls(source)

    @classmethod
    def times(cls, count: int, callback: Callable[[int], Any] | None = None) -> "LazyCollection":
        """Numbers 1 to count, or what the callback makes of each."""
        return cls(lambda: (callback(number) if callback else number for number in range(1, int(count) + 1)))

    @classmethod
    def range(cls, start: int, end: int) -> "LazyCollection":
        """Inclusive, as Laravel's range is; counts down when end is below start."""
        step = 1 if end >= start else -1
        return cls(lambda: iter(range(start, end + step, step)))

    def __iter__(this) -> Iterator[Any]:
        return iter(this._source())

    def getIterator(this) -> Iterator[Any]:
        return iter(this)

    def _then(this, generatorFunction: Callable[[], Iterator[Any]]) -> "LazyCollection":
        return LazyCollection(generatorFunction)

    # Transforming (lazy) ------------------------------------------------------

    def map(this, callback: Callable[..., Any]) -> "LazyCollection":
        invoke = adaptCallback(callback, 2)
        return this._then(lambda: (invoke(item, index) for index, item in enumerate(this)))

    def filter(this, callback: Callable[..., bool] | None = None) -> "LazyCollection":
        if callback is None:
            return this._then(lambda: (item for item in this if item))
        invoke = adaptCallback(callback, 2)
        return this._then(lambda: (item for index, item in enumerate(this) if invoke(item, index)))

    def reject(this, callback: Callable[..., bool]) -> "LazyCollection":
        invoke = adaptCallback(callback, 2)
        return this._then(lambda: (item for index, item in enumerate(this) if not invoke(item, index)))

    def flatMap(this, callback: Callable[..., Iterable[Any]]) -> "LazyCollection":
        invoke = adaptCallback(callback, 2)
        return this._then(lambda: (inner for index, item in enumerate(this) for inner in invoke(item, index)))

    def tapEach(this, callback: Callable[..., Any]) -> "LazyCollection":
        """Call the callback on each item as it passes, without pulling anything early."""
        invoke = adaptCallback(callback, 2)

        def items():
            for index, item in enumerate(this):
                invoke(item, index)
                yield item
        return this._then(items)

    def chunk(this, size: int) -> "LazyCollection":
        """Collections of `size` items, each built only when it is reached."""
        if size <= 0:
            return LazyCollection()

        def chunks():
            iterator = iter(this)
            while True:
                piece = list(itertools.islice(iterator, size))
                if not piece:
                    return
                yield Collection(piece)
        return this._then(chunks)

    def chunkWhile(this, callback: Callable[..., bool]) -> "LazyCollection":
        """Start a new chunk whenever callback(value, key, currentChunk) is false."""
        invoke = adaptCallback(callback, 3)

        def chunks():
            current = Collection()
            for index, item in enumerate(this):
                if current and not invoke(item, index, current):
                    yield current
                    current = Collection()
                current.append(item)
            if current:
                yield current
        return this._then(chunks)

    def take(this, limit: int) -> "LazyCollection":
        """The first `limit` items; a negative limit keeps the last ones, which reads the whole source."""
        if limit < 0:
            return this._then(lambda: iter(deque(this, maxlen=-limit)))
        return this._then(lambda: itertools.islice(this, limit))

    def takeWhile(this, callback: Any) -> "LazyCollection":
        check = this._predicate(callback)
        return this._then(lambda: itertools.takewhile(check, this))

    def takeUntil(this, callback: Any) -> "LazyCollection":
        check = this._predicate(callback)
        return this._then(lambda: itertools.takewhile(lambda item: not check(item), this))

    def skip(this, count: int) -> "LazyCollection":
        return this._then(lambda: itertools.islice(this, max(0, count), None))

    def skipWhile(this, callback: Any) -> "LazyCollection":
        check = this._predicate(callback)
        return this._then(lambda: itertools.dropwhile(check, this))

    def skipUntil(this, callback: Any) -> "LazyCollection":
        check = this._predicate(callback)
        return this._then(lambda: itertools.dropwhile(lambda item: not check(item), this))

    def _predicate(this, callback: Any) -> Callable[[Any], bool]:
        """A callback, or a plain value to compare each item with."""
        if callable(callback):
            invoke = adaptCallback(callback, 1)
            return lambda item: bool(invoke(item))
        return lambda item: item == callback

    def pluck(this, value: str, key: str | None = None) -> "LazyCollection | Collection":
        """Lazy values; with a key the result is a keyed Collection, since a lazy one has no keys."""
        if key is not None:
            return Collection({_get(item, key): _get(item, value) for item in this})
        return this._then(lambda: (_get(item, value) for item in this))

    def keys(this) -> "LazyCollection":
        return this._then(lambda: (index for index, _ in enumerate(this)))

    def values(this) -> "LazyCollection":
        return this._then(lambda: iter(this))

    def unique(this, key: str | Callable[[Any], Any] | None = None) -> "LazyCollection":
        def items():
            seen = set()
            for item in this:
                marker = item if key is None else (key(item) if callable(key) else _get(item, key))
                marker = _uniqueMarker(marker)
                if marker in seen:
                    continue
                seen.add(marker)
                yield item
        return this._then(items)

    def zip(this, *others: Iterable[Any]) -> "LazyCollection":
        """Collections of the items at the same position; a shorter source gives None."""
        return this._then(lambda: (Collection(group) for group in itertools.zip_longest(this, *others)))

    def where(this, key: str, operator: Any = None, value: Any = None) -> "LazyCollection":
        check = _whereCheck(operator, value)
        return this._then(lambda: (item for item in this if check(_get(item, key))))

    def whereIn(this, key: str, values: Iterable[Any]) -> "LazyCollection":
        allowed = list(values)
        return this._then(lambda: (item for item in this if _get(item, key) in allowed))

    def whereNotIn(this, key: str, values: Iterable[Any]) -> "LazyCollection":
        blocked = list(values)
        return this._then(lambda: (item for item in this if _get(item, key) not in blocked))

    def whereNull(this, key: str) -> "LazyCollection":
        return this._then(lambda: (item for item in this if _get(item, key) is None))

    def whereNotNull(this, key: str) -> "LazyCollection":
        return this._then(lambda: (item for item in this if _get(item, key) is not None))

    def remember(this) -> "LazyCollection":
        """Iterate the source once: items already seen are replayed from memory on the next pass."""
        cache: list[Any] = []
        state: dict[str, Any] = {"iterator": None, "done": False}

        def items():
            index = 0
            while True:
                if index < len(cache):
                    yield cache[index]
                    index += 1
                    continue
                if state["done"]:
                    return
                if state["iterator"] is None:
                    state["iterator"] = iter(this)
                try:
                    cache.append(next(state["iterator"]))
                except StopIteration:
                    state["done"] = True
                    return
        return this._then(items)

    def eager(this) -> "LazyCollection":
        """Read the source now and keep the items, so later iterations are free."""
        items = list(this)
        return LazyCollection(items)

    # Reading (these iterate) ----------------------------------------------------

    def each(this, callback: Callable[..., Any]) -> "LazyCollection":
        """Run the callback on every item now; returning False stops early."""
        invoke = adaptCallback(callback, 2)
        for index, item in enumerate(this):
            if invoke(item, index) is False:
                break
        return this

    def first(this, callback: Callable[..., bool] | None = None, default: Any = None) -> Any:
        invoke = adaptCallback(callback, 2) if callback is not None else None
        for index, item in enumerate(this):
            if invoke is None or invoke(item, index):
                return item
        return default

    def last(this, callback: Callable[..., bool] | None = None, default: Any = None) -> Any:
        invoke = adaptCallback(callback, 2) if callback is not None else None
        found = _MISSING
        for index, item in enumerate(this):
            if invoke is None or invoke(item, index):
                found = item
        return default if found is _MISSING else found

    def count(this) -> int:
        return sum(1 for _ in this)

    def isEmpty(this) -> bool:
        for _ in this:
            return False
        return True

    def isNotEmpty(this) -> bool:
        return not this.isEmpty()

    def all(this) -> list[Any]:
        return list(this)

    def toList(this) -> list[Any]:
        return list(this)

    def collect(this) -> Collection:
        return Collection(list(this))

    def toDict(this) -> list[Any]:
        return Collection(list(this)).toDict()

    def toArray(this) -> list[Any]:
        return this.toDict()

    def toJson(this, **options: Any) -> str:
        return json.dumps(this.toDict(), default=str, **options)

    def reduce(this, callback: Callable[..., Any], initial: Any = None) -> Any:
        invoke = adaptCallback(callback, 3)
        carry = initial
        for index, item in enumerate(this):
            carry = invoke(carry, item, index)
        return carry

    def contains(this, key: Any, value: Any = None) -> bool:
        if callable(key):
            invoke = adaptCallback(key, 2)
            return any(invoke(item, index) for index, item in enumerate(this))
        if value is None:
            return any(item == key for item in this)
        return any(_get(item, key) == value for item in this)

    def every(this, callback: Callable[..., bool]) -> bool:
        invoke = adaptCallback(callback, 2)
        return all(invoke(item, index) for index, item in enumerate(this))

    def some(this, callback: Callable[..., bool]) -> bool:
        return this.contains(callback)

    def implode(this, value: str, glue: str | None = None) -> str:
        """implode(', ') joins the items; implode('name', ', ') joins one key of each."""
        if glue is None:
            return value.join(str(item) for item in this)
        return glue.join(str(_get(item, value)) for item in this)

    def _values(this, key: str | Callable[[Any], Any] | None) -> Iterator[Any]:
        for item in this:
            yield item if key is None else (key(item) if callable(key) else _get(item, key))

    def sum(this, key: str | Callable[[Any], Any] | None = None) -> Any:
        total = 0
        for value in this._values(key):
            total += value or 0
        return total

    def avg(this, key: str | Callable[[Any], Any] | None = None) -> Any:
        total, count = 0, 0
        for value in this._values(key):
            if value is not None:
                total += value
                count += 1
        return total / count if count else None

    def average(this, key: str | Callable[[Any], Any] | None = None) -> Any:
        return this.avg(key)

    def min(this, key: str | Callable[[Any], Any] | None = None) -> Any:
        values = [value for value in this._values(key) if value is not None]
        return min(values) if values else None

    def max(this, key: str | Callable[[Any], Any] | None = None) -> Any:
        values = [value for value in this._values(key) if value is not None]
        return max(values) if values else None

    def __repr__(this) -> str:
        return "LazyCollection(...)"
