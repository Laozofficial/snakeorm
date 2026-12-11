"""The query grammar for Microsoft SQL Server.

SQL Server differs from the other databases in a few visible ways: names are wrapped in square
brackets, a limit is `top 10` (or `offset ... fetch next` when rows are skipped), a row lock is a
table hint after the table name, and an upsert is a MERGE statement.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from venomorm.exceptions import QueryException
from venomorm.query.grammar import Grammar, _tableAlias

if TYPE_CHECKING:
    from venomorm.query.builder import Builder


class SqlServerGrammar(Grammar):
    supportsReturning = True
    # Skipped rows come before the limit here: `offset 20 rows fetch next 10 rows only`
    selectComponents = [
        ("aggregate", "compileAggregate"), ("columns", "compileColumns"), ("fromTable", "compileFrom"),
        ("joins", "compileJoins"), ("wheres", "compileWheres"), ("groups", "compileGroups"),
        ("havings", "compileHavings"), ("orders", "compileOrders"), ("offsetValue", "compileOffset"),
        ("limitValue", "compileLimit"),
    ]

    beginStatement = "begin transaction"
    commitStatement = "commit transaction"
    rollbackStatement = "rollback transaction"

    def savepointStatement(this, name: str) -> str:
        return f"save transaction {name}"

    def releaseSavepointStatement(this, name: str) -> str | None:
        """SQL Server has nothing to release: a savepoint ends with its transaction."""
        return None

    def rollbackToSavepointStatement(this, name: str) -> str:
        return f"rollback transaction {name}"

    # Quoting --------------------------------------------------------------

    def wrapValue(this, value: str) -> str:
        if value == "*":
            return value
        return "[" + value.replace("]", "]]") + "]"

    def placeholders(this, sql: str) -> str:
        """pymssql fills in `%s`, so a literal percent sign doubles and each `?` becomes `%s`."""
        return sql.replace("%", "%%").replace("?", "%s")

    def markedForInlining(this, sql: str) -> str:
        return sql              # the grammar already writes `?`

    # Select ---------------------------------------------------------------

    def _skipsRows(this, query: "Builder") -> bool:
        return bool(query.offsetValue)

    def compileColumns(this, query: "Builder", columns: list) -> str:
        if query.aggregate:
            return ""
        select = "select distinct " if query.isDistinct else "select "
        if query.limitValue is not None and not this._skipsRows(query):
            select += f"top {int(query.limitValue)} "
        return select + this.columnize(columns)

    def compileFrom(this, query: "Builder", table: Any) -> str:
        sql = "from " + this.wrapTable(table)
        if query.lock is True:
            return sql + " with(rowlock,updlock,holdlock)"
        if query.lock is False:
            return sql + " with(rowlock,holdlock)"
        if query.lock:
            return sql + " " + str(query.lock)
        return sql

    def compileOffset(this, query, offset: int) -> str:
        if not this._skipsRows(query):
            return ""
        # `offset` only works on ordered rows, so an unordered query gets an order that changes nothing
        ordering = "" if query.orders else "order by (select 0) "
        return f"{ordering}offset {int(offset)} rows"

    def compileLimit(this, query, limit: int) -> str:
        if not this._skipsRows(query):
            return ""          # written as `top` in the select list
        return f"fetch next {int(limit)} rows only"

    def compileLock(this, query, lock: Any) -> str:
        return ""              # written as a table hint by compileFrom

    def compileUnions(this, query: "Builder") -> str:
        unions = query.unions
        query.unions = []
        sql = "select * from (" + this.compileSelect(query) + ") as " + this.wrapValue("temp_table")
        query.unions = unions
        for union in unions:
            keyword = " union all " if union["all"] else " union "
            sql += keyword + "select * from (" + union["query"].toSql() + ") as " + this.wrapValue("temp_table")
        orders = this.compileOrders(query, query.unionOrders) if query.unionOrders else ""
        limited = query.unionLimit is not None or query.unionOffset is not None
        if orders:
            sql += " " + orders
        elif limited:
            sql += " order by (select 0)"
        if limited:
            sql += f" offset {int(query.unionOffset or 0)} rows"
            if query.unionLimit is not None:
                sql += f" fetch next {int(query.unionLimit)} rows only"
        return sql

    def compileOrders(this, query, orders: list) -> str:
        """SQL Server refuses a column that is ordered by twice, so the first mention wins."""
        seen: set[str] = set()
        parts = []
        for order in orders or []:
            part = order["sql"] if order.get("type") == "Raw" else f"{this.wrap(order['column'])} {order['direction']}"
            key = part.lower() if order.get("type") == "Raw" else this.wrap(order["column"]).lower()
            if key not in seen:
                seen.add(key)
                parts.append(part)
        return "order by " + ", ".join(parts) if parts else ""

    def existsColumn(this, sql: str) -> str:
        return f"case when exists({sql}) then 1 else 0 end"

    def whereLike(this, query, where) -> str:
        keyword = "not like" if where.get("not") else "like"
        column = this.wrap(where["column"])
        if where.get("caseSensitive"):
            column += " collate Latin1_General_100_BIN2"      # a binary collation compares letter case
        return f"{column} {keyword} {this.parameter(where['value'])}"

    def compileRandom(this, seed: Any = None) -> str:
        return "newid()"

    def compileExists(this, query: "Builder") -> str:
        return f"select cast(case when exists({this.compileSelect(query)}) then 1 else 0 end as bit) as {this.wrapValue('exists')}"

    def compileExplain(this, sql: str) -> str:
        raise QueryException("SQL Server has no EXPLAIN statement. Use SET SHOWPLAN_ALL ON in your own session instead.")

    def compileJoinLateral(this, join: Any, table: str) -> str:
        return ("outer apply " if str(join.type).lower().startswith("left") else "cross apply ") + table

    # Dates ------------------------------------------------------------------

    def whereDate(this, query, where) -> str:
        return f"cast({this.wrap(where['column'])} as date) {where['operator']} {this.parameter(where.get('value'))}"

    def whereTime(this, query, where) -> str:
        return f"cast({this.wrap(where['column'])} as time) {where['operator']} {this.parameter(where.get('value'))}"

    # JSON -------------------------------------------------------------------

    def wrapJsonSelector(this, selector: str) -> str:
        field, path = this.wrapJsonFieldAndPath(selector)
        return f"json_value({field}, {path})" if path else field

    def wrapJsonBooleanSelector(this, selector: str) -> str:
        return this.wrapJsonSelector(selector)

    def jsonBooleanValue(this, value: bool) -> str:
        return "'true'" if value else "'false'"

    def _openJson(this, selector: str) -> str:
        field, path = this.wrapJsonFieldAndPath(selector)
        return f"openjson({field}, {path})" if path else f"openjson({field})"

    def whereJsonContains(this, query, where) -> str:
        source = this._openJson(where["column"])
        wanted = where["value"] if isinstance(where["value"], list) else [where["value"]]
        checks = [f"{this.placeholder} in (select {this.wrapValue('value')} from {source})" for _ in wanted]
        clause = " and ".join(checks) if checks else "1 = 1"
        if len(checks) > 1:
            clause = f"({clause})"
        return f"not {clause}" if where.get("not") else clause

    def jsonContainsBindings(this, value: Any) -> list[Any]:
        if isinstance(value, dict):
            raise QueryException("whereJsonContains with an object is not supported on SQL Server; pass a value or a list.")
        values = list(value) if isinstance(value, list) else [value]
        return [("true" if item else "false") if isinstance(item, bool) else item for item in values]

    def whereJsonContainsKey(this, query, where) -> str:
        field, tokens = this.splitJsonSelector(where["column"])
        if not tokens:
            clause = f"{this.wrap(field)} is not null"
        else:
            kind, last = tokens[-1]
            parent = this.jsonPathLiteral(tokens[:-1])
            key = str(last) if kind == "index" else last
            clause = f"{this.quoteString(key)} in (select {this.wrapValue('key')} from openjson({this.wrap(field)}, {parent}))"
        return f"not {clause}" if where.get("not") else clause

    def whereJsonLength(this, query, where) -> str:
        return f"(select count(*) from {this._openJson(where['column'])}) {where['operator']} {this.parameter(where['value'])}"

    def compileJsonUpdateColumn(this, field: str, paths: list[tuple[list, Any]]) -> tuple[str, list[Any]]:
        """json_modify changes one path at a time, so several paths nest: json_modify(json_modify(...), ...)."""
        sql = f"isnull({this.wrap(field)}, '{{}}')"
        bindings: list[Any] = []
        for tokens, value in paths:
            valueSql, valueBindings = this.jsonUpdateValue(value)
            sql = f"json_modify({sql}, {this.jsonPathLiteral(tokens)}, {valueSql})"
            bindings += valueBindings
        return sql, bindings

    def jsonUpdateValue(this, value: Any) -> tuple[str, list[Any]]:
        from venomorm.connection import Expression

        if isinstance(value, Expression):
            return str(value), []
        if isinstance(value, bool):
            return f"cast({1 if value else 0} as bit)", []
        if isinstance(value, (dict, list)):
            return f"json_query({this.placeholder})", [json.dumps(value)]
        return this.placeholder, [value]

    # Full text --------------------------------------------------------------

    def whereFulltext(this, query, where) -> str:
        return f"contains(({this.columnize(where['columns'])}), {this.placeholder})"

    def fullTextBindings(this, value: str, columns: list[str], options: dict) -> list[Any]:
        return [value]

    # Writes -----------------------------------------------------------------

    def compileInsertGetId(this, query: "Builder", values: dict[str, Any], sequence: str | None) -> str:
        table = this.wrapTable(query.fromTable)
        returned = f"output inserted.{this.wrapValue(sequence or 'id')}"
        if not values:
            return f"insert into {table} {returned} default values"
        return (f"insert into {table} ({this.columnize(list(values.keys()))}) {returned} "
                f"values ({this.parameterize(list(values.values()))})")

    def compileInsertOrIgnore(this, query: "Builder", values: list[dict[str, Any]]) -> str:
        raise QueryException("SQL Server has no insert-or-ignore. Use upsert(), or check with exists() first.")

    def compileInsertOrIgnoreUsing(this, query: "Builder", columns: list[str], sql: str) -> str:
        raise QueryException("SQL Server has no insert-or-ignore. Use upsert(), or check with exists() first.")

    def compileUpsert(this, query: "Builder", values: list[dict], uniqueBy: list[str], update: list[str]) -> str:
        table = this.wrapTable(query.fromTable)
        source = this.wrapValue("venom_source")
        columnNames = list(values[0].keys())
        columns = this.columnize(columnNames)
        rows = ", ".join("(" + this.parameterize(list(row.values())) + ")" for row in values)
        matching = " and ".join(f"{source}.{this.wrap(column)} = {table}.{this.wrap(column)}" for column in uniqueBy)
        sql = f"merge {table} using (values {rows}) {source} ({columns}) on {matching} "
        if update:
            assignments = ", ".join(f"{this.wrap(column)} = {source}.{this.wrap(column)}" for column in update)
            sql += f"when matched then update set {assignments} "
        inserted = ", ".join(f"{source}.{this.wrap(column)}" for column in columnNames)
        return sql + f"when not matched then insert ({columns}) values ({inserted});"

    def compileUpdateWithJoins(this, query: "Builder", table: str, columns: str) -> str:
        alias = _tableAlias(query.fromTable)
        target = this.wrapTable(alias) if alias else table
        joins = this.compileJoins(query, query.joins)
        wheres = this.compileWheres(query, query.wheres)
        return f"update {target} set {columns} from {table} {joins} {wheres}".strip()

    def compileDeleteWithJoins(this, query: "Builder", table: str) -> str:
        alias = _tableAlias(query.fromTable)
        target = this.wrapTable(alias) if alias else table
        joins = this.compileJoins(query, query.joins)
        wheres = this.compileWheres(query, query.wheres)
        return f"delete {target} from {table} {joins} {wheres}".strip()
