"""Grammars turn a Builder's parts into SQL for one database.

The base grammar writes standard SQL with `?` placeholders. Each subclass changes
only what its database does differently: identifier quoting, RETURNING, boolean
literals, LIMIT/OFFSET spelling. Nothing outside this module writes SQL text.
"""

from __future__ import annotations

import datetime
import decimal
import json
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from snakeorm.query.builder import Builder


class Grammar:
    quoteCharacter = '"'
    supportsReturning = False
    placeholder = "?"
    # (attribute on the Builder, method on the grammar), in the order SQL wants them
    selectComponents = [
        ("aggregate", "compileAggregate"), ("columns", "compileColumns"), ("fromTable", "compileFrom"),
        ("joins", "compileJoins"), ("wheres", "compileWheres"), ("groups", "compileGroups"),
        ("havings", "compileHavings"), ("orders", "compileOrders"), ("limitValue", "compileLimit"),
        ("offsetValue", "compileOffset"), ("lock", "compileLock"),
    ]

    def __init__(this, tablePrefix: str = "") -> None:
        this.tablePrefix = tablePrefix

    # Quoting --------------------------------------------------------------

    def wrap(this, value: Any) -> str:
        from snakeorm.connection import Expression

        if isinstance(value, Expression):
            return str(value)
        text = str(value)
        lowered = text.lower()
        if " as " in lowered:
            left, _, right = text.partition(" as ") if " as " in text else text.partition(" AS ")
            return f"{this.wrap(left.strip())} as {this.wrapValue(right.strip())}"
        if "." in text:
            return ".".join(this.wrapSegment(segment, index == 0) for index, segment in enumerate(text.split(".")))
        return this.wrapValue(text)

    def wrapSegment(this, segment: str, isTable: bool) -> str:
        if isTable:
            return this.wrapTable(segment)
        return this.wrapValue(segment)

    def wrapValue(this, value: str) -> str:
        if value == "*":
            return value
        quote = this.quoteCharacter
        return quote + value.replace(quote, quote + quote) + quote

    def wrapTable(this, table: Any) -> str:
        from snakeorm.connection import Expression

        if isinstance(table, Expression):
            return str(table)
        text = str(table)
        if " as " in text.lower():
            name, _, alias = text.partition(" as ") if " as " in text else text.partition(" AS ")
            return f"{this.wrapValue(this.tablePrefix + name.strip())} as {this.wrapValue(this.tablePrefix + alias.strip())}"
        return this.wrapValue(this.tablePrefix + text)

    def columnize(this, columns: list[Any]) -> str:
        return ", ".join(this.wrap(column) for column in columns)

    def parameter(this, value: Any) -> str:
        from snakeorm.connection import Expression

        return str(value) if isinstance(value, Expression) else this.placeholder

    def parameterize(this, values: list[Any]) -> str:
        return ", ".join(this.parameter(value) for value in values)

    def placeholders(this, sql: str) -> str:
        """Rewrite `?` for drivers that use another style. The base grammar keeps `?`."""
        return sql

    def prepareBindings(this, bindings: list[Any]) -> list[Any]:
        prepared = []
        for value in bindings:
            if isinstance(value, bool):
                prepared.append(this.booleanBinding(value))
            elif isinstance(value, (datetime.datetime, datetime.date)):
                prepared.append(value.isoformat(sep=" ") if isinstance(value, datetime.datetime) else value.isoformat())
            elif isinstance(value, decimal.Decimal):
                prepared.append(str(value))
            elif isinstance(value, (dict, list)):
                prepared.append(json.dumps(value))
            else:
                prepared.append(value)
        return prepared

    def booleanBinding(this, value: bool) -> Any:
        return 1 if value else 0

    # Select ---------------------------------------------------------------

    def compileSelect(this, query: "Builder") -> str:
        if query.unions:
            return this.compileUnions(query)
        originalColumns = query.columns
        if not query.columns:
            query.columns = ["*"]
        pieces = []
        for attribute, method in this.selectComponents:
            value = getattr(query, attribute)
            if value is None or value == [] or value == {} or (value is False and attribute != "lock"):
                continue
            compiled = getattr(this, method)(query, value)
            if compiled:
                pieces.append(compiled)
        query.columns = originalColumns
        return " ".join(pieces)

    def compileUnions(this, query: "Builder") -> str:
        unions = query.unions
        query.unions = []
        sql = "(" + this.compileSelect(query) + ")"
        query.unions = unions
        for union in unions:
            keyword = " union all " if union["all"] else " union "
            sql += keyword + "(" + union["query"].toSql() + ")"
        orders = this.compileOrders(query, query.unionOrders) if query.unionOrders else ""
        if orders:
            sql += " " + orders
        if query.unionLimit is not None:
            sql += " " + this.compileLimit(query, query.unionLimit)
        if query.unionOffset is not None:
            sql += " " + this.compileOffset(query, query.unionOffset)
        return sql

    def compileAggregate(this, query: "Builder", aggregate: dict) -> str:
        column = this.columnize(aggregate["columns"])
        if query.isDistinct and column != "*":
            column = "distinct " + column
        return f"select {aggregate['function']}({column}) as aggregate"

    def compileColumns(this, query: "Builder", columns: list) -> str:
        if query.aggregate:
            return ""
        select = "select distinct " if query.isDistinct else "select "
        return select + this.columnize(columns)

    def compileFrom(this, query: "Builder", table: Any) -> str:
        return "from " + this.wrapTable(table)

    def compileJoins(this, query: "Builder", joins: list) -> str:
        parts = []
        for join in joins:
            table = this.wrapTable(join.table)
            conditions = this.compileWheres(join, join.wheres, prefix="on")
            parts.append(f"{join.type} join {table} {conditions}".strip())
        return " ".join(parts)

    def compileWheres(this, query: "Builder", wheres: list, prefix: str = "where") -> str:
        if not wheres:
            return ""
        clauses = []
        for index, where in enumerate(wheres):
            compiled = getattr(this, "where" + where["type"])(query, where)
            boolean = "" if index == 0 else where["boolean"] + " "
            clauses.append(boolean + compiled)
        return f"{prefix} " + " ".join(clauses)

    def whereBasic(this, query, where) -> str:
        return f"{this.wrap(where['column'])} {where['operator']} {this.parameter(where['value'])}"

    def whereColumn(this, query, where) -> str:
        return f"{this.wrap(where['first'])} {where['operator']} {this.wrap(where['second'])}"

    def whereIn(this, query, where) -> str:
        if not where["values"]:
            return "0 = 1"
        return f"{this.wrap(where['column'])} in ({this.parameterize(where['values'])})"

    def whereNotIn(this, query, where) -> str:
        if not where["values"]:
            return "1 = 1"
        return f"{this.wrap(where['column'])} not in ({this.parameterize(where['values'])})"

    def whereInSub(this, query, where) -> str:
        return f"{this.wrap(where['column'])} in ({where['query'].toSql()})"

    def whereNotInSub(this, query, where) -> str:
        return f"{this.wrap(where['column'])} not in ({where['query'].toSql()})"

    def whereNull(this, query, where) -> str:
        return f"{this.wrap(where['column'])} is null"

    def whereNotNull(this, query, where) -> str:
        return f"{this.wrap(where['column'])} is not null"

    def whereBetween(this, query, where) -> str:
        keyword = "not between" if where["not"] else "between"
        return f"{this.wrap(where['column'])} {keyword} {this.placeholder} and {this.placeholder}"

    def whereNested(this, query, where) -> str:
        inner = this.compileWheres(where["query"], where["query"].wheres, prefix="")
        return f"({inner.strip()})"

    def whereExists(this, query, where) -> str:
        return f"exists ({where['query'].toSql()})"

    def whereNotExists(this, query, where) -> str:
        return f"not exists ({where['query'].toSql()})"

    def whereRaw(this, query, where) -> str:
        return where["sql"]

    def whereDate(this, query, where) -> str:
        return f"date({this.wrap(where['column'])}) {where['operator']} {this.placeholder}"

    def whereJsonContains(this, query, where) -> str:
        raise NotImplementedError("JSON contains is not supported by this database grammar.")

    def compileGroups(this, query, groups: list) -> str:
        return "group by " + this.columnize(groups)

    def compileHavings(this, query, havings: list) -> str:
        clauses = []
        for index, having in enumerate(havings):
            boolean = "" if index == 0 else having["boolean"] + " "
            if having["type"] == "Raw":
                clauses.append(boolean + having["sql"])
            else:
                clauses.append(f"{boolean}{this.wrap(having['column'])} {having['operator']} {this.parameter(having['value'])}")
        return "having " + " ".join(clauses)

    def compileOrders(this, query, orders: list) -> str:
        if not orders:
            return ""
        parts = []
        for order in orders:
            if order.get("type") == "Raw":
                parts.append(order["sql"])
            else:
                parts.append(f"{this.wrap(order['column'])} {order['direction']}")
        return "order by " + ", ".join(parts)

    def compileLimit(this, query, limit: int) -> str:
        return f"limit {int(limit)}"

    def compileOffset(this, query, offset: int) -> str:
        return f"offset {int(offset)}"

    def compileLock(this, query, lock: Any) -> str:
        return ""

    def compileExists(this, query: "Builder") -> str:
        return f"select exists({this.compileSelect(query)}) as {this.wrapValue('exists')}"

    # Writes ---------------------------------------------------------------

    def compileInsert(this, query: "Builder", values: list[dict[str, Any]]) -> str:
        table = this.wrapTable(query.fromTable)
        if not values:
            return f"insert into {table} default values"
        columns = this.columnize(list(values[0].keys()))
        rows = ", ".join("(" + this.parameterize(list(row.values())) + ")" for row in values)
        return f"insert into {table} ({columns}) values {rows}"

    def compileInsertGetId(this, query: "Builder", values: dict[str, Any], sequence: str | None) -> str:
        return this.compileInsert(query, [values])

    def compileInsertOrIgnore(this, query: "Builder", values: list[dict[str, Any]]) -> str:
        return this.compileInsert(query, values).replace("insert into", "insert or ignore into", 1)

    def compileUpdate(this, query: "Builder", values: dict[str, Any]) -> str:
        table = this.wrapTable(query.fromTable)
        columns = ", ".join(f"{this.wrap(column)} = {this.parameter(value)}" for column, value in values.items())
        wheres = this.compileWheres(query, query.wheres)
        return f"update {table} set {columns} {wheres}".strip()

    def compileDelete(this, query: "Builder") -> str:
        table = this.wrapTable(query.fromTable)
        wheres = this.compileWheres(query, query.wheres)
        return f"delete from {table} {wheres}".strip()

    def compileTruncate(this, query: "Builder") -> list[str]:
        return [f"truncate table {this.wrapTable(query.fromTable)}"]

    def compileUpsert(this, query: "Builder", values: list[dict], uniqueBy: list[str], update: list[str]) -> str:
        sql = this.compileInsert(query, values)
        conflict = this.columnize(uniqueBy)
        assignments = ", ".join(f"{this.wrap(column)} = excluded.{this.wrap(column)}" for column in update)
        return f"{sql} on conflict ({conflict}) do update set {assignments}"


class SQLiteGrammar(Grammar):
    def compileTruncate(this, query: "Builder") -> list[str]:
        table = this.wrapTable(query.fromTable)
        return [f"delete from sqlite_sequence where name = {this.placeholder}", f"delete from {table}"]

    def whereDate(this, query, where) -> str:
        return f"strftime('%Y-%m-%d', {this.wrap(where['column'])}) {where['operator']} cast({this.placeholder} as text)"


class MySQLGrammar(Grammar):
    quoteCharacter = "`"
    placeholder = "%s"

    def placeholders(this, sql: str) -> str:
        return sql.replace("?", "%s")

    def compileInsertOrIgnore(this, query: "Builder", values: list[dict[str, Any]]) -> str:
        return this.compileInsert(query, values).replace("insert into", "insert ignore into", 1)

    def compileUpsert(this, query: "Builder", values: list[dict], uniqueBy: list[str], update: list[str]) -> str:
        sql = this.compileInsert(query, values)
        assignments = ", ".join(f"{this.wrap(column)} = values({this.wrap(column)})" for column in update)
        return f"{sql} on duplicate key update {assignments}"

    def compileLock(this, query, lock: Any) -> str:
        if lock is True:
            return "for update"
        if lock is False:
            return "lock in share mode"
        return str(lock)


class PostgresGrammar(Grammar):
    supportsReturning = True
    placeholder = "%s"

    def placeholders(this, sql: str) -> str:
        return sql.replace("?", "%s")

    def booleanBinding(this, value: bool) -> Any:
        return value

    def compileInsertGetId(this, query: "Builder", values: dict[str, Any], sequence: str | None) -> str:
        return f"{this.compileInsert(query, [values])} returning {this.wrap(sequence or 'id')}"

    def compileInsertOrIgnore(this, query: "Builder", values: list[dict[str, Any]]) -> str:
        return f"{this.compileInsert(query, values)} on conflict do nothing"

    def compileTruncate(this, query: "Builder") -> list[str]:
        return [f"truncate {this.wrapTable(query.fromTable)} restart identity cascade"]

    def compileLock(this, query, lock: Any) -> str:
        if lock is True:
            return "for update"
        if lock is False:
            return "for share"
        return str(lock)

    def whereBasic(this, query, where) -> str:
        operator = where["operator"]
        if operator.lower() == "like" and where.get("caseInsensitive"):
            operator = "ilike"
        return f"{this.wrap(where['column'])} {operator} {this.parameter(where['value'])}"
