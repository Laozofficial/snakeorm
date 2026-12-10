"""The Schema facade.

    with Schema.create('posts') as table:
        table.id()
        table.string('title')

    with Schema.table('posts') as table:
        table.string('slug').nullable()

    Schema.dropIfExists('posts')
    Schema.hasTable('posts')
    Schema.hasColumn('posts', 'slug')
    Schema.getIndexes('posts')
    Schema.hasIndex('posts', ['user_id', 'published'])

A callback style also works for people porting Laravel code directly:

    Schema.create('posts', lambda table: (table.id(), table.string('title')))
"""

from __future__ import annotations

import re
from typing import Any, Callable

from venomorm.schema.blueprint import Blueprint
from venomorm.schema.grammar import SchemaGrammar, grammarFor


class SchemaBuilder:
    def __init__(this, connection: Any) -> None:
        this.connection = connection
        this.grammar: SchemaGrammar = grammarFor(connection.driver)

    def create(this, table: str, callback: Callable[[Blueprint], Any] | None = None) -> Blueprint:
        blueprint = Blueprint(table, creating=True)
        blueprint._builder = this
        if callback is not None:
            callback(blueprint)
            this.build(blueprint)
        return blueprint

    def table(this, table: str, callback: Callable[[Blueprint], Any] | None = None) -> Blueprint:
        blueprint = Blueprint(table, creating=False)
        blueprint._builder = this
        if callback is not None:
            callback(blueprint)
            this.build(blueprint)
        return blueprint

    def build(this, blueprint: Blueprint) -> None:
        statements = this.grammar.compileCreate(blueprint) if blueprint.creating else this.grammar.compileAlter(blueprint)
        for item in statements:
            if isinstance(item, str):
                this.connection.statement(item)
            else:
                item.run(this.connection)  # a step that reads the live table first (SQLite rebuilds)
        _schemaChanged()

    def toSql(this, blueprint: Blueprint) -> list[str]:
        compiled = this.grammar.compileCreate(blueprint) if blueprint.creating else this.grammar.compileAlter(blueprint)
        statements: list[str] = []
        for item in compiled:
            statements.extend([item] if isinstance(item, str) else item.statements(this.connection))
        return statements

    def drop(this, table: str) -> None:
        this.connection.statement(this.grammar.compileDrop(table))
        _schemaChanged()

    def dropIfExists(this, table: str) -> None:
        this.connection.statement(this.grammar.compileDropIfExists(table))
        _schemaChanged()

    def dropAllTables(this) -> None:
        tables = this.getTables()
        if not tables:
            return
        if this.connection.driver == "sqlite":
            this.connection.statement("pragma foreign_keys = off")
            for table in tables:
                this.connection.statement(this.grammar.compileDrop(table))
            this.connection.statement("pragma foreign_keys = on")
        elif this.connection.driver in ("mysql", "mariadb"):
            this.connection.statement("set foreign_key_checks = 0")
            for table in tables:
                this.connection.statement(this.grammar.compileDrop(table))
            this.connection.statement("set foreign_key_checks = 1")
        else:
            for table in tables:
                this.connection.statement(f"drop table if exists {this.grammar.wrapTable(table)} cascade")

    def dropAllViews(this) -> None:
        views = [view["name"] for view in this.getViews()]
        if not views:
            return
        driver = this.connection.driver
        if driver in ("mysql", "mariadb"):
            this.connection.statement(f"drop view {', '.join(this.grammar.wrapTable(view) for view in views)}")
        elif driver == "sqlite":
            for view in views:
                this.connection.statement(f"drop view if exists {this.grammar.wrapTable(view)}")
        else:
            this.connection.statement(f"drop view if exists {', '.join(this.grammar.wrapTable(view) for view in views)} cascade")
        _schemaChanged()

    def rename(this, fromName: str, toName: str) -> None:
        blueprint = Blueprint(fromName)
        blueprint.rename(toName)
        this.build(blueprint)

    def hasTable(this, table: str) -> bool:
        return table in this.getTableListing()

    def hasView(this, view: str) -> bool:
        return any(row["name"] == view for row in this.getViews())

    def hasColumn(this, table: str, column: str) -> bool:
        return column in this.getColumnListing(table)

    def hasColumns(this, table: str, columns: list[str]) -> bool:
        existing = set(this.getColumnListing(table))
        return all(column in existing for column in columns)

    def getTableListing(this) -> list[str]:
        """The table names, sorted: ['migrations', 'posts', 'users']."""
        driver = this.connection.driver
        if driver == "sqlite":
            rows = this.connection.select("select name from sqlite_master where type = 'table' and name not like 'sqlite_%' order by name")
        elif driver in ("mysql", "mariadb"):
            rows = this.connection.select("select table_name as name from information_schema.tables where table_schema = database() and table_type = 'BASE TABLE' order by table_name")
        else:
            rows = this.connection.select("select tablename as name from pg_catalog.pg_tables where schemaname = current_schema() order by tablename")
        return [row["name"] for row in rows]

    def getTables(this) -> list["TableDescription"]:
        """Every table with its details, as Laravel's Schema::getTables(): table['name'], table['schema'],
        table['size'] (bytes, or None when the database cannot tell), table['comment'],
        table['collation'] and table['engine']. Each item is also the table's name as a string, so
        `'users' in Schema.getTables()` keeps working."""
        driver = this.connection.driver
        if driver == "sqlite":
            sizes = this._sqliteTableSizes()
            return [TableDescription(name, schema="main", size=sizes.get(name), comment=None, collation=None, engine=None)
                    for name in this.getTableListing()]
        if driver in ("mysql", "mariadb"):
            rows = this.connection.select(
                "select table_name as name, table_schema as `schema`, data_length + index_length as size, "
                "table_comment as comment, table_collation as collation, engine as engine "
                "from information_schema.tables where table_schema = database() and table_type = 'BASE TABLE' "
                "order by table_name")
        else:
            rows = this.connection.select(
                "select c.relname as name, n.nspname as schema, pg_total_relation_size(c.oid) as size, "
                "obj_description(c.oid, 'pg_class') as comment, null as collation, null as engine "
                "from pg_class c join pg_namespace n on n.oid = c.relnamespace "
                "where c.relkind in ('r', 'p') and n.nspname = current_schema() order by c.relname")
        return [TableDescription(row["name"], schema=row.get("schema"), size=_integerOrNone(row.get("size")),
                                 comment=row.get("comment") or None, collation=row.get("collation"), engine=row.get("engine"))
                for row in rows]

    def _sqliteTableSizes(this) -> dict[str, int]:
        """Bytes per table from the dbstat virtual table, when SQLite was built with it."""
        try:
            rows = this.connection.select("select name, sum(pgsize) as size from dbstat group by name")
        except Exception:  # noqa: BLE001  (dbstat is an optional SQLite extension)
            return {}
        return {row["name"]: int(row["size"] or 0) for row in rows}

    def getViews(this) -> list[dict[str, Any]]:
        """[{'name': 'active_users', 'schema': 'main', 'definition': 'select ...'}]"""
        driver = this.connection.driver
        if driver == "sqlite":
            rows = this.connection.select("select name, sql as definition from sqlite_master where type = 'view' order by name")
            return [{"name": row["name"], "schema": "main", "definition": row["definition"]} for row in rows]
        if driver in ("mysql", "mariadb"):
            rows = this.connection.select(
                "select table_name as name, table_schema as `schema`, view_definition as definition "
                "from information_schema.views where table_schema = database() order by table_name")
        else:
            rows = this.connection.select(
                "select viewname as name, schemaname as schema, definition from pg_views "
                "where schemaname = current_schema() order by viewname")
        return [{"name": row["name"], "schema": row.get("schema"), "definition": row.get("definition")} for row in rows]

    def getIndexes(this, table: str) -> list[dict[str, Any]]:
        """[{'name': 'posts_user_id_index', 'columns': ['user_id'], 'type': 'btree', 'unique': False, 'primary': False}]
        The type is None on SQLite, which has one kind of index."""
        driver = this.connection.driver
        if driver == "sqlite":
            return this._sqliteIndexes(table)
        if driver in ("mysql", "mariadb"):
            rows = this.connection.select(
                "select index_name as name, group_concat(column_name order by seq_in_index) as columns, "
                "index_type as type, not non_unique as `unique` from information_schema.statistics "
                "where table_schema = database() and table_name = %s "
                "group by index_name, index_type, non_unique order by index_name", [table])
            return [{"name": "primary" if row["name"] == "PRIMARY" else row["name"],
                     "columns": str(row["columns"] or "").split(","),
                     "type": str(row["type"]).lower(),
                     "unique": bool(row["unique"]),
                     "primary": row["name"] == "PRIMARY"} for row in rows]
        rows = this.connection.select(
            "select ic.relname as name, string_agg(a.attname, ',' order by indseq.ord) as columns, "
            "am.amname as type, i.indisunique as is_unique, i.indisprimary as is_primary "
            "from pg_index i "
            "join pg_class tc on tc.oid = i.indrelid "
            "join pg_namespace tn on tn.oid = tc.relnamespace "
            "join pg_class ic on ic.oid = i.indexrelid "
            "join pg_am am on am.oid = ic.relam "
            "join lateral unnest(i.indkey) with ordinality as indseq(num, ord) on true "
            "left join pg_attribute a on a.attrelid = i.indrelid and a.attnum = indseq.num "
            "where tc.relname = %s and tn.nspname = current_schema() "
            "group by ic.relname, am.amname, i.indisunique, i.indisprimary order by ic.relname", [table])
        return [{"name": row["name"], "columns": [column for column in str(row["columns"] or "").split(",") if column],
                 "type": str(row["type"]).lower(), "unique": bool(row["is_unique"]), "primary": bool(row["is_primary"])}
                for row in rows]

    def _sqliteIndexes(this, table: str) -> list[dict[str, Any]]:
        wrapped = this.grammar.wrap(table)
        indexes = []
        hasPrimaryIndex = False
        for row in this.connection.select(f"pragma index_list({wrapped})"):
            columns = [column["name"] for column in this.connection.select(f"pragma index_info({this.grammar.wrap(row['name'])})")]
            primary = row.get("origin") == "pk"
            hasPrimaryIndex = hasPrimaryIndex or primary
            indexes.append({"name": "primary" if primary else row["name"], "columns": columns, "type": None,
                            "unique": bool(row["unique"]), "primary": primary})
        if not hasPrimaryIndex:
            # An integer primary key is the rowid itself, with no index of its own: report it as Laravel does
            keyed = sorted((row for row in this.connection.select(f"pragma table_info({wrapped})") if row["pk"]),
                           key=lambda row: row["pk"])
            if keyed:
                indexes.append({"name": "primary", "columns": [row["name"] for row in keyed], "type": None,
                                "unique": True, "primary": True})
        return sorted(indexes, key=lambda index: (not index["primary"], index["name"]))

    def getIndexListing(this, table: str) -> list[str]:
        return [index["name"] for index in this.getIndexes(table)]

    def hasIndex(this, table: str, index: str | list[str], indexType: str | None = None) -> bool:
        """By name or by columns, optionally of a type: 'primary', 'unique', or the index method
        such as 'btree', 'fulltext', 'gin': Schema.hasIndex('posts', ['user_id'], 'unique')."""
        wanted = indexType.lower() if indexType else None
        target: Any = index if isinstance(index, str) else list(index)
        for description in this.getIndexes(table):
            typeMatches = (wanted is None or (wanted == "primary" and description["primary"])
                           or (wanted == "unique" and description["unique"]) or wanted == description["type"])
            if (description["name"] == target or description["columns"] == target) and typeMatches:
                return True
        return False

    def getForeignKeys(this, table: str) -> list[dict[str, Any]]:
        """[{'name': 'posts_user_id_foreign', 'columns': ['user_id'], 'foreign_schema': 'main',
        'foreign_table': 'users', 'foreign_columns': ['id'], 'on_update': 'no action', 'on_delete': 'cascade'}]"""
        driver = this.connection.driver
        if driver == "sqlite":
            return this._sqliteForeignKeys(table)
        actions: dict[str, str] = {}
        if driver in ("mysql", "mariadb"):
            rows = this.connection.select(
                "select kc.constraint_name as name, "
                "group_concat(kc.column_name order by kc.ordinal_position) as columns, "
                "kc.referenced_table_schema as foreign_schema, kc.referenced_table_name as foreign_table, "
                "group_concat(kc.referenced_column_name order by kc.ordinal_position) as foreign_columns, "
                "rc.update_rule as on_update, rc.delete_rule as on_delete "
                "from information_schema.key_column_usage kc join information_schema.referential_constraints rc "
                "on kc.constraint_schema = rc.constraint_schema and kc.constraint_name = rc.constraint_name "
                "where kc.table_schema = database() and kc.table_name = %s and kc.referenced_table_name is not null "
                "group by kc.constraint_name, kc.referenced_table_schema, kc.referenced_table_name, "
                "rc.update_rule, rc.delete_rule", [table])
        else:
            from venomorm.schema.grammar import POSTGRES_FOREIGN_ACTIONS

            actions = POSTGRES_FOREIGN_ACTIONS
            rows = this.connection.select(
                "select c.conname as name, string_agg(la.attname, ',' order by conseq.ord) as columns, "
                "fn.nspname as foreign_schema, fc.relname as foreign_table, "
                "string_agg(fa.attname, ',' order by conseq.ord) as foreign_columns, "
                "c.confupdtype as on_update, c.confdeltype as on_delete "
                "from pg_constraint c "
                "join pg_class tc on c.conrelid = tc.oid "
                "join pg_namespace tn on tn.oid = tc.relnamespace "
                "join pg_class fc on c.confrelid = fc.oid "
                "join pg_namespace fn on fn.oid = fc.relnamespace "
                "join lateral unnest(c.conkey) with ordinality as conseq(num, ord) on true "
                "join pg_attribute la on la.attrelid = c.conrelid and la.attnum = conseq.num "
                "join pg_attribute fa on fa.attrelid = c.confrelid and fa.attnum = c.confkey[conseq.ord] "
                "where c.contype = 'f' and tc.relname = %s and tn.nspname = current_schema() "
                "group by c.conname, fn.nspname, fc.relname, c.confupdtype, c.confdeltype", [table])
        return [{"name": row["name"], "columns": str(row["columns"]).split(","), "foreign_schema": row["foreign_schema"],
                 "foreign_table": row["foreign_table"], "foreign_columns": str(row["foreign_columns"]).split(","),
                 "on_update": actions.get(str(row["on_update"]), str(row["on_update"]).lower()),
                 "on_delete": actions.get(str(row["on_delete"]), str(row["on_delete"]).lower())} for row in rows]

    def _sqliteForeignKeys(this, table: str) -> list[dict[str, Any]]:
        """SQLite keeps no names for foreign keys in its pragmas, so they are read from CREATE TABLE."""
        from venomorm.schema.sqliterebuild import (
            constraintColumns,
            constraintKind,
            constraintName,
            parseCreateTable,
            segmentColumnName,
        )

        names: dict[tuple[str, ...], str] = {}
        row = this.connection.selectOne("select sql from sqlite_master where type = 'table' and name = ?", [table])
        if row and row["sql"]:
            for segment in parseCreateTable(row["sql"])[0]:
                if segmentColumnName(segment) is None and constraintKind(segment) == "foreign" and constraintName(segment):
                    names[tuple(constraintColumns(segment))] = constraintName(segment)
        grouped: dict[int, dict[str, Any]] = {}
        for foreign in this.connection.select(f"pragma foreign_key_list({this.grammar.wrap(table)})"):
            entry = grouped.setdefault(foreign["id"], {"columns": [], "foreign_columns": [], "foreign_table": foreign["table"],
                                                       "on_update": str(foreign["on_update"]).lower(),
                                                       "on_delete": str(foreign["on_delete"]).lower()})
            entry["columns"].append(foreign["from"])
            entry["foreign_columns"].append(foreign["to"])
        keys = []
        for entry in sorted(grouped.values(), key=lambda value: value["columns"]):
            keys.append({"name": names.get(tuple(entry["columns"])), "columns": entry["columns"], "foreign_schema": "main",
                         "foreign_table": entry["foreign_table"], "foreign_columns": entry["foreign_columns"],
                         "on_update": entry["on_update"], "on_delete": entry["on_delete"]})
        return keys

    def whenTableHasColumn(this, table: str, column: str, callback: Callable[[Blueprint], Any]) -> None:
        """Change the table only when it has the column: safe to run on databases at different versions."""
        if this.hasColumn(table, column):
            this.table(table, callback)

    def whenTableDoesntHaveColumn(this, table: str, column: str, callback: Callable[[Blueprint], Any]) -> None:
        if not this.hasColumn(table, column):
            this.table(table, callback)

    def withoutForeignKeyConstraints(this, callback: Callable[[], Any]) -> Any:
        """Run the callback with foreign key checks off, and turn them back on even if it fails."""
        this.disableForeignKeyConstraints()
        try:
            return callback()
        finally:
            this.enableForeignKeyConstraints()

    def getConnection(this) -> Any:
        return this.connection

    def getColumnTypes(this, table: str) -> dict[str, str]:
        """Each column's declared type, lower case: {'id': 'integer', 'published': 'tinyint(1)', ...}."""
        driver = this.connection.driver
        if driver == "sqlite":
            rows = this.connection.select(f"pragma table_info({this.grammar.wrapTable(table)})")
            return {row["name"]: str(row["type"] or "").lower() for row in rows}
        if driver in ("mysql", "mariadb"):
            rows = this.connection.select(
                "select column_name as name, column_type as type from information_schema.columns "
                "where table_schema = database() and table_name = %s order by ordinal_position", [table])
            return {row["name"]: str(row["type"]).lower() for row in rows}
        rows = this.connection.select(
            "select column_name as name, data_type as type from information_schema.columns "
            "where table_schema = current_schema() and table_name = %s order by ordinal_position", [table])
        return {row["name"]: str(row["type"]).lower() for row in rows}

    def getColumns(this, table: str) -> list[dict[str, Any]]:
        """Each column with its type and whether it takes NULL, plus Laravel's other details:
        [{'name': 'id', 'type': 'integer', 'type_name': 'integer', 'nullable': False, 'default': None,
          'auto_increment': True, 'comment': None, 'collation': None, 'generation': None}, ...].
        generation is None, or {'type': 'stored' or 'virtual', 'expression': ...}."""
        driver = this.connection.driver
        if driver == "sqlite":
            return this._sqliteColumns(table)
        if driver in ("mysql", "mariadb"):
            rows = this.connection.select(
                "select column_name as name, column_type as type, data_type as type_name, is_nullable as nullable, "
                "column_default as default_value, extra as extra, column_comment as comment, collation_name as collation, "
                "generation_expression as expression from information_schema.columns "
                "where table_schema = database() and table_name = %s order by ordinal_position", [table])
            columns = []
            for row in rows:
                extra = str(row.get("extra") or "").lower()
                generation = None
                if "generated" in extra:
                    generation = {"type": "stored" if "stored" in extra else "virtual", "expression": row.get("expression")}
                columns.append({"name": row["name"], "type": str(row["type"]).lower(), "type_name": str(row.get("type_name") or "").lower(),
                                "nullable": str(row["nullable"]).upper() == "YES", "default": row.get("default_value"),
                                "auto_increment": "auto_increment" in extra, "comment": row.get("comment") or None,
                                "collation": row.get("collation"), "generation": generation})
            return columns
        rows = this.connection.select(
            "select c.column_name as name, c.data_type as type, c.udt_name as type_name, c.is_nullable as nullable, "
            "c.column_default as default_value, c.collation_name as collation, c.is_generated as is_generated, "
            "c.generation_expression as expression, pgd.description as comment "
            "from information_schema.columns c "
            "left join pg_catalog.pg_statio_all_tables st on st.schemaname = c.table_schema and st.relname = c.table_name "
            "left join pg_catalog.pg_description pgd on pgd.objoid = st.relid and pgd.objsubid = c.ordinal_position "
            "where c.table_schema = current_schema() and c.table_name = %s order by c.ordinal_position", [table])
        columns = []
        for row in rows:
            default = row.get("default_value")
            sequenced = default is not None and str(default).startswith("nextval(")
            generation = None
            if str(row.get("is_generated") or "").upper() == "ALWAYS":
                generation = {"type": "stored", "expression": row.get("expression")}
            columns.append({"name": row["name"], "type": str(row["type"]).lower(), "type_name": str(row.get("type_name") or "").lower(),
                            "nullable": str(row["nullable"]).upper() == "YES", "default": None if sequenced else default,
                            "auto_increment": sequenced, "comment": row.get("comment"), "collation": row.get("collation"),
                            "generation": generation})
        return columns

    def _sqliteColumns(this, table: str) -> list[dict[str, Any]]:
        from venomorm.schema.sqliterebuild import parseCreateTable, segmentColumnName

        createRow = this.connection.selectOne("select sql from sqlite_master where type = 'table' and name = ?", [table])
        createSql = createRow["sql"] if createRow and createRow["sql"] else ""
        segments = {segmentColumnName(segment): segment for segment in parseCreateTable(createSql)[0]} if createSql else {}
        try:
            rows = this.connection.select(f"pragma table_xinfo({this.grammar.wrapTable(table)})")
        except Exception:  # noqa: BLE001  (SQLite before 3.26 has no table_xinfo)
            rows = this.connection.select(f"pragma table_info({this.grammar.wrapTable(table)})")
        primaryKeys = [row for row in rows if row["pk"]]
        columns = []
        for row in rows:
            hidden = row.get("hidden", 0)
            if hidden == 1:
                continue
            segment = segments.get(row["name"], "")
            collation = re.search(r"\bcollate\s+[\"'`\[]?(\w+)", segment, flags=re.IGNORECASE)
            generation = None
            if hidden in (2, 3):
                expression = re.search(r"\bas\s*\((.*)\)\s*(stored|virtual)?\s*", segment, flags=re.IGNORECASE | re.DOTALL)
                generation = {"type": "stored" if hidden == 3 else "virtual", "expression": expression.group(1) if expression else None}
            columnType = str(row["type"] or "").lower()
            columns.append({"name": row["name"], "type": columnType, "type_name": columnType.split("(")[0],
                            "nullable": not row["notnull"] and not row["pk"], "default": row["dflt_value"],
                            "auto_increment": bool(row["pk"]) and len(primaryKeys) == 1 and columnType == "integer",
                            "comment": None, "collation": collation.group(1) if collation else None, "generation": generation})
        return columns

    def getColumnListing(this, table: str) -> list[str]:
        driver = this.connection.driver
        if driver == "sqlite":
            rows = this.connection.select(f"pragma table_info({this.grammar.wrapTable(table)})")
            return [row["name"] for row in rows]
        if driver in ("mysql", "mariadb"):
            rows = this.connection.select(
                "select column_name as name from information_schema.columns where table_schema = database() and table_name = %s order by ordinal_position", [table])
            return [row["name"] for row in rows]
        rows = this.connection.select(
            "select column_name as name from information_schema.columns where table_schema = current_schema() and table_name = %s order by ordinal_position", [table])
        return [row["name"] for row in rows]

    def disableForeignKeyConstraints(this) -> None:
        driver = this.connection.driver
        if driver == "sqlite":
            this.connection.statement("pragma foreign_keys = off")
        elif driver in ("mysql", "mariadb"):
            this.connection.statement("set foreign_key_checks = 0")
        else:
            this.connection.statement("set constraints all deferred")

    def enableForeignKeyConstraints(this) -> None:
        driver = this.connection.driver
        if driver == "sqlite":
            this.connection.statement("pragma foreign_keys = on")
        elif driver in ("mysql", "mariadb"):
            this.connection.statement("set foreign_key_checks = 1")
        else:
            this.connection.statement("set constraints all immediate")


class TableDescription(str):
    """A table from Schema.getTables(): its name as a string, and its details by key, as Laravel's
    arrays: table['name'], table['size']."""

    details: dict[str, Any]

    def __new__(cls, name: str, **details: Any) -> "TableDescription":
        description = super().__new__(cls, name)
        description.details = {"name": name, **details}
        return description

    def __getitem__(this, key: Any) -> Any:
        if isinstance(key, str):
            return this.details[key]
        return str.__getitem__(this, key)

    def get(this, key: str, default: Any = None) -> Any:
        return this.details.get(key, default)

    def keys(this) -> Any:
        return this.details.keys()

    def items(this) -> Any:
        return this.details.items()

    def toDict(this) -> dict[str, Any]:
        return dict(this.details)


def _integerOrNone(value: Any) -> int | None:
    try:
        return None if value is None else int(value)
    except (TypeError, ValueError):
        return None


def _schemaChanged() -> None:
    """A table was created, changed or dropped: models read their columns again."""
    from venomorm.model import flushColumnCache

    flushColumnCache()


class _SchemaFacade:
    """`Schema.create(...)` on the default connection; `Schema.connection('pgsql').create(...)` on another."""

    def connection(this, name: str | None = None) -> SchemaBuilder:
        from venomorm.connection import DB

        return DB.connection(name).getSchemaBuilder()

    def __getattr__(this, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(this.connection(), name)


Schema = _SchemaFacade()
