"""The query builder: Laravel's fluent query API over a connection and a grammar.

    DB.table('users').where('votes', '>', 100).orderBy('name').get()
    DB.table('users').whereIn('id', [1, 2, 3]).update({'active': True})

The builder only collects parts. The grammar writes the SQL; the connection runs it.
"""

from __future__ import annotations

import copy
import math
from typing import TYPE_CHECKING, Any, Callable, Iterable

from venomorm.collection import Collection
from venomorm.exceptions import QueryException
from venomorm.pagination import LengthAwarePaginator, Paginator

if TYPE_CHECKING:
    from venomorm.connection import Connection

OPERATORS = {
    "=", "<", ">", "<=", ">=", "<>", "!=", "<=>", "like", "like binary", "not like", "ilike",
    "&", "|", "^", "<<", ">>", "&~", "is", "is not", "rlike", "not rlike", "regexp", "not regexp",
    "~", "~*", "!~", "!~*", "similar to", "not similar to", "not ilike", "~~*", "!~~*",
}


class JoinClause:
    def __init__(this, parentQuery: "Builder", joinType: str, table: str) -> None:
        this.type = joinType
        this.table = table
        this.wheres: list[dict[str, Any]] = []
        this.bindings: list[Any] = []
        this.grammar = parentQuery.grammar

    def on(this, first: str, operator: str | None = None, second: str | None = None, boolean: str = "and") -> "JoinClause":
        if callable(first):
            nested = JoinClause(this._fakeParent(), this.type, this.table)
            first(nested)
            this.wheres.append({"type": "Nested", "query": nested, "boolean": boolean})
            this.bindings += nested.bindings
            return this
        if second is None:
            first, operator, second = first, "=", operator
        this.wheres.append({"type": "Column", "first": first, "operator": operator, "second": second, "boolean": boolean})
        return this

    def orOn(this, first: str, operator: str | None = None, second: str | None = None) -> "JoinClause":
        return this.on(first, operator, second, "or")

    def where(this, column: str, operator: Any = None, value: Any = None, boolean: str = "and") -> "JoinClause":
        if value is None:
            operator, value = "=", operator
        this.wheres.append({"type": "Basic", "column": column, "operator": operator, "value": value, "boolean": boolean})
        this.bindings.append(value)
        return this

    def orWhere(this, column: str, operator: Any = None, value: Any = None) -> "JoinClause":
        return this.where(column, operator, value, "or")

    def _fakeParent(this):
        class _Parent:
            grammar = this.grammar
        return _Parent()


class Builder:
    def __init__(this, connection: "Connection") -> None:
        this.connection = connection
        this.grammar = connection.grammar
        this.bindings: dict[str, list[Any]] = {
            "select": [], "from": [], "join": [], "where": [], "groupBy": [], "having": [], "order": [], "union": [],
        }
        this.aggregate: dict | None = None
        this.columns: list[Any] = []
        this.isDistinct: bool = False
        this.fromTable: Any = None
        this.joins: list[JoinClause] = []
        this.wheres: list[dict[str, Any]] = []
        this.groups: list[Any] = []
        this.havings: list[dict[str, Any]] = []
        this.orders: list[dict[str, Any]] = []
        this.limitValue: int | None = None
        this.offsetValue: int | None = None
        this.unions: list[dict[str, Any]] = []
        this.unionLimit: int | None = None
        this.unionOffset: int | None = None
        this.unionOrders: list[dict[str, Any]] = []
        this.lock: Any = None
        this.rowProcessor: Callable[[list[dict]], Any] | None = None

    # Select --------------------------------------------------------------

    def select(this, *columns: Any) -> "Builder":
        this.columns = list(_flatten(columns)) or ["*"]
        this.bindings["select"] = []
        return this

    def addSelect(this, *columns: Any) -> "Builder":
        if not this.columns or this.columns == ["*"]:
            this.columns = []
        this.columns += list(_flatten(columns))
        return this

    def selectRaw(this, expression: str, bindings: Iterable[Any] = ()) -> "Builder":
        from venomorm.connection import Expression

        this.addSelect(Expression(expression))
        this.bindings["select"] += list(bindings)
        return this

    def distinct(this, value: bool = True) -> "Builder":
        this.isDistinct = value
        return this

    def from_(this, table: Any) -> "Builder":
        """Laravel's from(); `from` is a Python keyword."""
        this.fromTable = table
        return this

    def table(this, table: Any) -> "Builder":
        return this.from_(table)

    # Joins ---------------------------------------------------------------

    def join(this, table: str, first: Any, operator: str | None = None, second: str | None = None,
             joinType: str = "inner") -> "Builder":
        clause = JoinClause(this, joinType, table)
        if callable(first):
            first(clause)
        else:
            clause.on(first, operator, second)
        this.joins.append(clause)
        this.bindings["join"] += clause.bindings
        return this

    def leftJoin(this, table: str, first: Any, operator: str | None = None, second: str | None = None) -> "Builder":
        return this.join(table, first, operator, second, "left")

    def rightJoin(this, table: str, first: Any, operator: str | None = None, second: str | None = None) -> "Builder":
        return this.join(table, first, operator, second, "right")

    def crossJoin(this, table: str) -> "Builder":
        this.joins.append(JoinClause(this, "cross", table))
        return this

    # Wheres --------------------------------------------------------------

    def where(this, column: Any, operator: Any = None, value: Any = None, boolean: str = "and") -> "Builder":
        if isinstance(column, dict):
            for key, item in column.items():
                this.where(key, "=", item, boolean)
            return this
        if isinstance(column, (list, tuple)) and column and isinstance(column[0], (list, tuple)):
            for condition in column:
                this.where(*condition, boolean=boolean)
            return this
        if callable(column):
            return this.whereNested(column, boolean)
        if value is None and operator is not None and not _isOperator(operator):
            operator, value = "=", operator
        if value is None and operator is None:
            return this.whereNull(column, boolean)
        if value is None and operator in ("=", "is"):
            return this.whereNull(column, boolean)
        if value is None and operator in ("!=", "<>", "is not"):
            return this.whereNotNull(column, boolean)
        if callable(value):
            subquery = this.newQuery()
            value(subquery)
            this.wheres.append({"type": "Raw", "sql": f"{this.grammar.wrap(column)} {operator} ({subquery.toSql()})", "boolean": boolean})
            this.bindings["where"] += subquery.getBindings()
            return this
        this.wheres.append({"type": "Basic", "column": column, "operator": str(operator), "value": value, "boolean": boolean})
        this._addBinding(value)
        return this

    def orWhere(this, column: Any, operator: Any = None, value: Any = None) -> "Builder":
        return this.where(column, operator, value, "or")

    def whereNot(this, column: Any, operator: Any = None, value: Any = None, boolean: str = "and") -> "Builder":
        nested = this.forNestedWhere()
        nested.where(column, operator, value)
        inner = this.grammar.compileWheres(nested, nested.wheres, prefix="")
        this.wheres.append({"type": "Raw", "sql": f"not ({inner.strip()})", "boolean": boolean})
        this.bindings["where"] += nested.bindings["where"]
        return this

    def whereColumn(this, first: str, operator: str | None = None, second: str | None = None, boolean: str = "and") -> "Builder":
        if second is None:
            operator, second = "=", operator
        this.wheres.append({"type": "Column", "first": first, "operator": operator, "second": second, "boolean": boolean})
        return this

    def orWhereColumn(this, first: str, operator: str | None = None, second: str | None = None) -> "Builder":
        return this.whereColumn(first, operator, second, "or")

    def whereIn(this, column: str, values: Any, boolean: str = "and", negate: bool = False) -> "Builder":
        whereType = "NotIn" if negate else "In"
        if isinstance(values, Builder):
            this.wheres.append({"type": whereType + "Sub", "column": column, "query": values, "boolean": boolean})
            this.bindings["where"] += values.getBindings()
            return this
        if callable(values):
            subquery = this.newQuery()
            values(subquery)
            return this.whereIn(column, subquery, boolean, negate)
        values = list(values)
        this.wheres.append({"type": whereType, "column": column, "values": values, "boolean": boolean})
        this.bindings["where"] += values
        return this

    def orWhereIn(this, column: str, values: Any) -> "Builder":
        return this.whereIn(column, values, "or")

    def whereNotIn(this, column: str, values: Any, boolean: str = "and") -> "Builder":
        return this.whereIn(column, values, boolean, negate=True)

    def orWhereNotIn(this, column: str, values: Any) -> "Builder":
        return this.whereIn(column, values, "or", negate=True)

    def whereNull(this, column: str | list, boolean: str = "and", negate: bool = False) -> "Builder":
        for name in ([column] if isinstance(column, str) else column):
            this.wheres.append({"type": "NotNull" if negate else "Null", "column": name, "boolean": boolean})
        return this

    def orWhereNull(this, column: str) -> "Builder":
        return this.whereNull(column, "or")

    def whereNotNull(this, column: str | list, boolean: str = "and") -> "Builder":
        return this.whereNull(column, boolean, negate=True)

    def orWhereNotNull(this, column: str) -> "Builder":
        return this.whereNull(column, "or", negate=True)

    def whereBetween(this, column: str, values: Iterable[Any], boolean: str = "and", negate: bool = False) -> "Builder":
        low, high = list(values)[:2]
        this.wheres.append({"type": "Between", "column": column, "not": negate, "boolean": boolean})
        this.bindings["where"] += [low, high]
        return this

    def orWhereBetween(this, column: str, values: Iterable[Any]) -> "Builder":
        return this.whereBetween(column, values, "or")

    def whereNotBetween(this, column: str, values: Iterable[Any], boolean: str = "and") -> "Builder":
        return this.whereBetween(column, values, boolean, negate=True)

    def whereDate(this, column: str, operator: Any, value: Any = None, boolean: str = "and") -> "Builder":
        if value is None:
            operator, value = "=", operator
        if hasattr(value, "isoformat"):
            value = value.isoformat()[:10]
        this.wheres.append({"type": "Date", "column": column, "operator": operator, "boolean": boolean})
        this.bindings["where"].append(value)
        return this

    def whereLike(this, column: str, value: str, caseSensitive: bool = False, boolean: str = "and") -> "Builder":
        this.wheres.append({"type": "Basic", "column": column, "operator": "like", "value": value, "boolean": boolean,
                            "caseInsensitive": not caseSensitive})
        this.bindings["where"].append(value)
        return this

    def whereRaw(this, sql: str, bindings: Iterable[Any] = (), boolean: str = "and") -> "Builder":
        this.wheres.append({"type": "Raw", "sql": sql, "boolean": boolean})
        this.bindings["where"] += list(bindings)
        return this

    def orWhereRaw(this, sql: str, bindings: Iterable[Any] = ()) -> "Builder":
        return this.whereRaw(sql, bindings, "or")

    def whereNested(this, callback: Callable[["Builder"], Any], boolean: str = "and") -> "Builder":
        nested = this.forNestedWhere()
        callback(nested)
        return this.addNestedWhereQuery(nested, boolean)

    def forNestedWhere(this) -> "Builder":
        nested = this.newQuery()
        nested.fromTable = this.fromTable
        return nested

    def addNestedWhereQuery(this, nested: "Builder", boolean: str = "and") -> "Builder":
        if nested.wheres:
            this.wheres.append({"type": "Nested", "query": nested, "boolean": boolean})
            this.bindings["where"] += nested.bindings["where"]
        return this

    def whereExists(this, callback: Callable[["Builder"], Any] | "Builder", boolean: str = "and", negate: bool = False) -> "Builder":
        subquery = callback if isinstance(callback, Builder) else this.newQuery()
        if not isinstance(callback, Builder):
            callback(subquery)
        this.wheres.append({"type": "NotExists" if negate else "Exists", "query": subquery, "boolean": boolean})
        this.bindings["where"] += subquery.getBindings()
        return this

    def whereNotExists(this, callback: Any, boolean: str = "and") -> "Builder":
        return this.whereExists(callback, boolean, negate=True)

    def when(this, condition: Any, callback: Callable[["Builder", Any], Any], default: Callable | None = None) -> "Builder":
        if condition:
            callback(this, condition)
        elif default is not None:
            default(this, condition)
        return this

    def unless(this, condition: Any, callback: Callable[["Builder", Any], Any], default: Callable | None = None) -> "Builder":
        return this.when(not condition, callback, default)

    def tap(this, callback: Callable[["Builder"], Any]) -> "Builder":
        callback(this)
        return this

    # Ordering, grouping, limits -------------------------------------------

    def groupBy(this, *columns: Any) -> "Builder":
        this.groups += list(_flatten(columns))
        return this

    def having(this, column: str, operator: Any = None, value: Any = None, boolean: str = "and") -> "Builder":
        if value is None:
            operator, value = "=", operator
        this.havings.append({"type": "Basic", "column": column, "operator": operator, "value": value, "boolean": boolean})
        this.bindings["having"].append(value)
        return this

    def orHaving(this, column: str, operator: Any = None, value: Any = None) -> "Builder":
        return this.having(column, operator, value, "or")

    def havingRaw(this, sql: str, bindings: Iterable[Any] = (), boolean: str = "and") -> "Builder":
        this.havings.append({"type": "Raw", "sql": sql, "boolean": boolean})
        this.bindings["having"] += list(bindings)
        return this

    def orderBy(this, column: Any, direction: str = "asc") -> "Builder":
        direction = direction.lower()
        if direction not in ("asc", "desc"):
            raise QueryException(f'Order direction must be "asc" or "desc", not "{direction}".')
        target = this.unionOrders if this.unions else this.orders
        target.append({"column": column, "direction": direction})
        return this

    def orderByDesc(this, column: Any) -> "Builder":
        return this.orderBy(column, "desc")

    def orderByRaw(this, sql: str, bindings: Iterable[Any] = ()) -> "Builder":
        target = this.unionOrders if this.unions else this.orders
        target.append({"type": "Raw", "sql": sql})
        this.bindings["order"] += list(bindings)
        return this

    def latest(this, column: str = "created_at") -> "Builder":
        return this.orderBy(column, "desc")

    def oldest(this, column: str = "created_at") -> "Builder":
        return this.orderBy(column, "asc")

    def inRandomOrder(this) -> "Builder":
        return this.orderByRaw("random()" if this.connection.driver != "mysql" else "rand()")

    def reorder(this, column: Any = None, direction: str = "asc") -> "Builder":
        this.orders = []
        this.unionOrders = []
        this.bindings["order"] = []
        return this.orderBy(column, direction) if column else this

    def limit(this, value: int) -> "Builder":
        if this.unions:
            this.unionLimit = max(0, int(value))
        else:
            this.limitValue = max(0, int(value))
        return this

    def take(this, value: int) -> "Builder":
        return this.limit(value)

    def offset(this, value: int) -> "Builder":
        if this.unions:
            this.unionOffset = max(0, int(value))
        else:
            this.offsetValue = max(0, int(value))
        return this

    def skip(this, value: int) -> "Builder":
        return this.offset(value)

    def forPage(this, page: int, perPage: int = 15) -> "Builder":
        return this.offset((page - 1) * perPage).limit(perPage)

    def lockForUpdate(this) -> "Builder":
        this.lock = True
        return this

    def sharedLock(this) -> "Builder":
        this.lock = False
        return this

    # Unions --------------------------------------------------------------

    def union(this, query: "Builder", all: bool = False) -> "Builder":
        this.unions.append({"query": query, "all": all})
        this.bindings["union"] += query.getBindings()
        return this

    def unionAll(this, query: "Builder") -> "Builder":
        return this.union(query, all=True)

    # SQL -----------------------------------------------------------------

    def toSql(this) -> str:
        return this.grammar.compileSelect(this)

    def toRawSql(this) -> str:
        """The SQL with bindings substituted, for debugging only. Never run this string."""
        sql = this.toSql()
        for value in this.getBindings():
            shown = f"'{value}'" if isinstance(value, str) else str(value)
            sql = sql.replace("?", shown, 1)
        return sql

    def getBindings(this) -> list[Any]:
        ordered = []
        for key in ("select", "from", "join", "where", "groupBy", "having", "order", "union"):
            ordered += this.bindings[key]
        return ordered

    def dump(this) -> "Builder":
        print(this.toSql(), this.getBindings())
        return this

    # Reading -------------------------------------------------------------

    def get(this, *columns: Any) -> Collection:
        if columns:
            this.select(*columns)
        rows = this.connection.select(this.toSql(), this.getBindings())
        return this._process(rows)

    def _process(this, rows: list[dict[str, Any]]) -> Collection:
        if this.rowProcessor is not None:
            return this.rowProcessor(rows)
        return Collection(rows)

    def first(this, *columns: Any) -> Any:
        results = this.take(1).get(*columns)
        return results[0] if results else None

    def firstOrFail(this, *columns: Any) -> Any:
        result = this.first(*columns)
        if result is None:
            raise QueryException("No record found for the query.", this.toSql(), this.getBindings())
        return result

    def find(this, id: Any, *columns: Any) -> Any:
        return this.where("id", "=", id).first(*columns)

    def value(this, column: str) -> Any:
        row = this.first(column)
        if row is None:
            return None
        return row[column] if isinstance(row, dict) else getattr(row, column, None)

    def pluck(this, column: str, key: str | None = None) -> Collection:
        rows = this.connection.select(this.newQuery()._copyFor(this).select(*[column] + ([key] if key else [])).toSql(), this.getBindings())
        columnName = _aliasOf(column)
        if key is None:
            return Collection([row[columnName] for row in rows])
        keyName = _aliasOf(key)
        return Collection({row[keyName]: row[columnName] for row in rows})

    def exists(this) -> bool:
        row = this.connection.selectOne(this.grammar.compileExists(this), this.getBindings())
        if not row:
            return False
        return bool(next(iter(row.values())))

    def doesntExist(this) -> bool:
        return not this.exists()

    def count(this, column: str = "*") -> int:
        return int(this._aggregate("count", [column]) or 0)

    def sum(this, column: str) -> Any:
        return this._aggregate("sum", [column]) or 0

    def avg(this, column: str) -> Any:
        return this._aggregate("avg", [column])

    def average(this, column: str) -> Any:
        return this.avg(column)

    def max(this, column: str) -> Any:
        return this._aggregate("max", [column])

    def min(this, column: str) -> Any:
        return this._aggregate("min", [column])

    def _aggregate(this, function: str, columns: list[str]) -> Any:
        clone = this.cloneWithout(["columns", "orders", "limitValue", "offsetValue"])
        clone.bindings["select"] = []
        clone.bindings["order"] = []
        clone.aggregate = {"function": function, "columns": columns}
        row = clone.connection.selectOne(clone.toSql(), clone.getBindings())
        return None if not row else row.get("aggregate")

    def chunk(this, size: int, callback: Callable[[Collection, int], Any]) -> bool:
        page = 1
        while True:
            results = this.clone().forPage(page, size).get()
            if not results:
                break
            if callback(results, page) is False:
                return False
            if len(results) < size:
                break
            page += 1
        return True

    def each(this, callback: Callable[[Any, int], Any], size: int = 1000) -> bool:
        def onChunk(results: Collection, page: int):
            for index, item in enumerate(results):
                if callback(item, (page - 1) * size + index) is False:
                    return False
        return this.chunk(size, onChunk)

    def paginate(this, perPage: int = 15, columns: Iterable[str] = ("*",), pageName: str = "page", page: int | None = None) -> LengthAwarePaginator:
        page = max(1, int(page or LengthAwarePaginator.resolveCurrentPage(pageName)))
        total = this.cloneWithout(["columns", "orders", "limitValue", "offsetValue"]).count()
        items = this.forPage(page, perPage).get(*this._paginationColumns(columns)) if total else Collection([])
        return LengthAwarePaginator(items, total, perPage, page, pageName)

    def simplePaginate(this, perPage: int = 15, columns: Iterable[str] = ("*",), pageName: str = "page", page: int | None = None) -> Paginator:
        page = max(1, int(page or Paginator.resolveCurrentPage(pageName)))
        items = this.forPage(page, perPage + 1).get(*this._paginationColumns(columns))
        return Paginator(items, perPage, page, pageName)

    def _paginationColumns(this, columns: Iterable[str]) -> tuple:
        """As in Laravel, paginate()'s columns apply only when the query selects nothing yet,
        so a select() or withCount() before it is kept."""
        columns = tuple(columns)
        return () if this.columns or columns == ("*",) else columns

    # Writing -------------------------------------------------------------

    def insert(this, values: dict | list[dict]) -> bool:
        rows = [values] if isinstance(values, dict) else list(values)
        if not rows:
            return True
        columns = list(rows[0].keys())
        rows = [{column: row.get(column) for column in columns} for row in rows]
        bindings = _withoutExpressions(value for row in rows for value in row.values())
        return this.connection.insert(this.grammar.compileInsert(this, rows), bindings)

    def insertOrIgnore(this, values: dict | list[dict]) -> bool:
        rows = [values] if isinstance(values, dict) else list(values)
        if not rows:
            return True
        bindings = [value for row in rows for value in row.values()]
        return this.connection.insert(this.grammar.compileInsertOrIgnore(this, rows), bindings)

    def insertGetId(this, values: dict, sequence: str | None = None) -> Any:
        sql = this.grammar.compileInsertGetId(this, values, sequence)
        return this.connection.insertGetId(sql, _withoutExpressions(values.values()), sequence)

    def upsert(this, values: dict | list[dict], uniqueBy: str | list[str], update: list[str] | None = None) -> int:
        rows = [values] if isinstance(values, dict) else list(values)
        if not rows:
            return 0
        uniqueBy = [uniqueBy] if isinstance(uniqueBy, str) else list(uniqueBy)
        update = update or [column for column in rows[0] if column not in uniqueBy]
        bindings = [value for row in rows for value in row.values()]
        return this.connection.update(this.grammar.compileUpsert(this, rows, uniqueBy, update), bindings)

    def update(this, values: dict[str, Any]) -> int:
        sql = this.grammar.compileUpdate(this, values)
        bindings = _withoutExpressions(values.values()) + this.bindings["join"] + this.bindings["where"]
        return this.connection.update(sql, bindings)

    def updateOrInsert(this, attributes: dict[str, Any], values: dict[str, Any] | None = None) -> bool:
        values = values or {}
        if not this.clone().where(attributes).exists():
            return this.insert({**attributes, **values})
        if values:
            this.where(attributes).update(values)
        return True

    def increment(this, column: str, amount: int | float = 1, extra: dict | None = None) -> int:
        from venomorm.connection import Expression

        wrapped = this.grammar.wrap(column)
        return this.update({column: Expression(f"{wrapped} + {amount}"), **(extra or {})})

    def decrement(this, column: str, amount: int | float = 1, extra: dict | None = None) -> int:
        from venomorm.connection import Expression

        wrapped = this.grammar.wrap(column)
        return this.update({column: Expression(f"{wrapped} - {amount}"), **(extra or {})})

    def delete(this, id: Any = None) -> int:
        if id is not None:
            this.where("id", "=", id)
        return this.connection.delete(this.grammar.compileDelete(this), this.bindings["join"] + this.bindings["where"])

    def truncate(this) -> None:
        for statement in this.grammar.compileTruncate(this):
            bindings = [str(this.fromTable)] if "sqlite_sequence" in statement else []
            this.connection.statement(statement, bindings)

    # Copies --------------------------------------------------------------

    def newQuery(this) -> "Builder":
        return Builder(this.connection)

    def clone(this) -> "Builder":
        duplicate = copy.copy(this)
        duplicate.bindings = {key: list(values) for key, values in this.bindings.items()}
        duplicate.columns = list(this.columns)
        duplicate.joins = list(this.joins)
        duplicate.wheres = list(this.wheres)
        duplicate.groups = list(this.groups)
        duplicate.havings = list(this.havings)
        duplicate.orders = list(this.orders)
        duplicate.unions = list(this.unions)
        duplicate.unionOrders = list(this.unionOrders)
        return duplicate

    def cloneWithout(this, properties: Iterable[str]) -> "Builder":
        duplicate = this.clone()
        for name in properties:
            setattr(duplicate, name, [] if isinstance(getattr(duplicate, name), list) else None)
            if name == "columns":
                # values bound inside selected subqueries (withCount) leave with the columns
                duplicate.bindings["select"] = []
        return duplicate

    def _copyFor(this, other: "Builder") -> "Builder":
        copyOf = other.clone()
        copyOf.columns = []
        return copyOf

    def _addBinding(this, value: Any) -> None:
        from venomorm.connection import Expression

        if not isinstance(value, Expression):
            this.bindings["where"].append(value)

    def __repr__(this) -> str:
        return f"<Builder {this.toSql()} {this.getBindings()}>"


def _withoutExpressions(values: Iterable[Any]) -> list[Any]:
    """Raw expressions are already inside the SQL text, so they are not bindings."""
    from venomorm.connection import Expression

    return [value for value in values if not isinstance(value, Expression)]


def _isOperator(value: Any) -> bool:
    return isinstance(value, str) and value.lower() in OPERATORS


def _flatten(items: Iterable[Any]) -> Iterable[Any]:
    for item in items:
        if isinstance(item, (list, tuple)):
            yield from _flatten(item)
        else:
            yield item


def _aliasOf(column: str) -> str:
    lowered = column.lower()
    if " as " in lowered:
        return column[lowered.index(" as ") + 4:].strip()
    return column.split(".")[-1]
