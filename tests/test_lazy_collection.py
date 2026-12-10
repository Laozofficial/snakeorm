from venomorm.collection import Collection
from venomorm.lazy import LazyCollection


def counting(limit: int | None = None):
    """A source that records how many items were pulled from it."""
    pulled = []

    def source():
        number = 0
        while limit is None or number < limit:
            number += 1
            pulled.append(number)
            yield number
    return LazyCollection(source), pulled


def test_nothing_runs_until_iterated_and_only_what_is_needed():
    numbers, pulled = counting()
    chain = numbers.map(lambda number: number * 10).filter(lambda number: number % 20 == 0)
    assert pulled == []
    assert chain.take(3).all() == [20, 40, 60]
    assert pulled == [1, 2, 3, 4, 5, 6]


def test_re_iterable_from_its_source():
    numbers, pulled = counting(3)
    assert numbers.all() == [1, 2, 3]
    assert list(numbers) == [1, 2, 3]
    assert pulled == [1, 2, 3, 1, 2, 3]
    assert LazyCollection([1, 2]).all() == [1, 2] and LazyCollection([1, 2]).toList() == [1, 2]
    oneShot = LazyCollection(iter([1, 2, 3]))
    assert oneShot.all() == [1, 2, 3] and oneShot.all() == []


def test_remember_reads_the_source_once():
    numbers, pulled = counting(5)
    remembered = numbers.remember()
    assert remembered.take(2).all() == [1, 2]
    assert remembered.all() == [1, 2, 3, 4, 5]
    assert remembered.all() == [1, 2, 3, 4, 5]
    assert pulled == [1, 2, 3, 4, 5]


def test_transformers():
    items = LazyCollection.range(1, 6)
    assert items.map(lambda number, index: (index, number)).first() == (0, 1)
    assert items.reject(lambda number: number % 2).all() == [2, 4, 6]
    assert items.filter().all() == [1, 2, 3, 4, 5, 6]
    assert LazyCollection([0, 1, None, 2]).filter().all() == [1, 2]
    assert [chunk.all() for chunk in items.chunk(4)] == [[1, 2, 3, 4], [5, 6]]
    assert isinstance(items.chunk(2).first(), Collection)
    assert items.take(-2).all() == [5, 6]
    assert items.takeWhile(lambda number: number < 3).all() == [1, 2]
    assert items.takeUntil(4).all() == [1, 2, 3]
    assert items.takeUntil(lambda number: number > 1).all() == [1]
    assert items.skip(4).all() == [5, 6]
    assert items.skipWhile(lambda number: number < 5).all() == [5, 6]
    assert items.skipUntil(5).all() == [5, 6]
    assert items.flatMap(lambda number: [number, -number]).take(4).all() == [1, -1, 2, -2]
    assert items.keys().all() == [0, 1, 2, 3, 4, 5]
    assert items.values().all() == [1, 2, 3, 4, 5, 6]
    assert LazyCollection.range(3, 1).all() == [3, 2, 1]
    assert LazyCollection.times(3, lambda number: number * number).all() == [1, 4, 9]
    assert LazyCollection.make({"a": 1, "b": 2}).all() == [1, 2]


def test_chunk_while_groups_runs():
    letters = LazyCollection(list("AABBCCCD"))
    groups = letters.chunkWhile(lambda value, key, chunk: value == chunk.last())
    assert [chunk.all() for chunk in groups] == [["A", "A"], ["B", "B"], ["C", "C", "C"], ["D"]]


def test_zip_unique_and_tap_each():
    assert [pair.all() for pair in LazyCollection([1, 2, 3]).zip(["a", "b"])] == [[1, "a"], [2, "b"], [3, None]]
    rows = LazyCollection([{"id": 1, "team": "a"}, {"id": 2, "team": "b"}, {"id": 3, "team": "a"}])
    assert rows.unique("team").pluck("id").all() == [1, 2]
    assert LazyCollection([1, 1, 2, {"a": 1}, {"a": 1}]).unique().all() == [1, 2, {"a": 1}]
    tapped = []
    assert rows.tapEach(lambda row: tapped.append(row["id"])).take(2).count() == 2
    assert tapped == [1, 2]


def test_where_pluck_and_aggregates():
    rows = LazyCollection([
        {"name": "Ada", "age": 36, "city": None},
        {"name": "Grace", "age": 85, "city": "New York"},
        {"name": "Linus", "age": 54, "city": "Portland"},
    ])
    assert rows.where("age", ">", 40).pluck("name").all() == ["Grace", "Linus"]
    assert rows.where("name", "Ada").count() == 1
    assert rows.whereIn("name", ["Ada", "Linus"]).count() == 2
    assert rows.whereNotIn("name", ["Ada"]).count() == 2
    assert rows.whereNull("city").pluck("name").all() == ["Ada"]
    assert rows.whereNotNull("city").count() == 2
    assert rows.pluck("age", "name").all() == {"Ada": 36, "Grace": 85, "Linus": 54}
    assert rows.sum("age") == 175 and rows.avg("age") == 175 / 3
    assert rows.min("age") == 36 and rows.max("age") == 85
    assert rows.sum(lambda row: row["age"] * 2) == 350
    assert LazyCollection([1, 2, 3]).sum() == 6
    assert LazyCollection().avg() is None and LazyCollection().max() is None


def test_reading_helpers():
    items = LazyCollection([1, 2, 3, 4])
    assert items.first() == 1 and items.first(lambda number: number > 2) == 3 and items.first(lambda number: number > 9, "none") == "none"
    assert items.last() == 4 and items.last(lambda number: number < 3) == 2 and LazyCollection().last(default=0) == 0
    assert items.count() == 4
    assert items.isNotEmpty() and LazyCollection().isEmpty()
    assert items.collect() == Collection([1, 2, 3, 4]) and isinstance(items.collect(), Collection)
    assert items.reduce(lambda carry, number: carry + number, 10) == 20
    assert items.contains(3) and not items.contains(9) and items.contains(lambda number: number > 3)
    assert items.every(lambda number: number > 0) and items.some(lambda number: number == 2)
    assert items.implode(", ") == "1, 2, 3, 4"
    assert LazyCollection([{"n": "a"}, {"n": "b"}]).implode("n", "-") == "a-b"
    assert LazyCollection([{"n": 1}]).toDict() == [{"n": 1}] and LazyCollection([1]).toJson() == "[1]"
    assert items.eager().all() == [1, 2, 3, 4]


def test_each_stops_on_false():
    seen = []
    items = LazyCollection([1, 2, 3, 4])
    assert items.each(lambda number: seen.append(number) or number < 2) is items
    assert seen == [1, 2]


def test_callbacks_may_take_value_and_key_or_only_value():
    items = LazyCollection(["a", "b"])
    assert items.map(str.upper).all() == ["A", "B"]
    assert items.map(lambda value, key: f"{key}:{value}").all() == ["0:a", "1:b"]
    assert items.filter(lambda value, key: key == 1).all() == ["b"]
