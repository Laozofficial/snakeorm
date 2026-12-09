"""Connections and the `DB` facade.

    DB.configure({'default': 'sqlite', 'connections': {'sqlite': {'driver': 'sqlite', 'database': ':memory:'}}})
    DB.table('users').where('active', True).get()
    DB.select('select * from users where id = ?', [1])
    with DB.transaction():
        ...

Each connection wraps a DB-API driver (sqlite3 from the standard library, PyMySQL,
psycopg) and a grammar that knows that database's SQL dialect. Every query goes
through `select`, `insert`, `update`, `delete` or `statement`, so the query log and
transaction handling live in one place.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator

from venomorm.exceptions import ConnectionNotConfigured, QueryException
from venomorm.query.grammar import Grammar, MySQLGrammar, PostgresGrammar, SQLiteGrammar

if TYPE_CHECKING:
    from venomorm.query.builder import Builder

GRAMMARS: dict[str, type[Grammar]] = {
    "sqlite": SQLiteGrammar,
    "mysql": MySQLGrammar,
    "mariadb": MySQLGrammar,
    "pgsql": PostgresGrammar,
    "postgres": PostgresGrammar,
    "postgresql": PostgresGrammar,
}


class Connection:
    def __init__(this, name: str, config: dict[str, Any]) -> None:
        this.name = name
        this.config = dict(config)
        this.driver = str(config.get("driver", "sqlite")).lower()
        if this.driver not in GRAMMARS:
            raise ConnectionNotConfigured(name, []) from ValueError(
                f"Unknown driver [{this.driver}]. Use one of: {', '.join(sorted(GRAMMARS))}.")
        this.grammar: Grammar = GRAMMARS[this.driver](config.get("prefix", ""))
        this._raw: Any = None
        this._transactionDepth = 0
        this.queryLog: list[dict[str, Any]] = []
        this.logging = False
        this._pretending = False
        this._lock = threading.RLock()

    # Connecting -----------------------------------------------------------

    def raw(this) -> Any:
        """The underlying DB-API connection, opened on first use."""
        if this._raw is None:
            this._raw = this._open()
        return this._raw

    def _open(this) -> Any:
        if this.driver == "sqlite":
            import sqlite3

            database = this.config.get("database", ":memory:")
            if database != ":memory:":
                Path(database).parent.mkdir(parents=True, exist_ok=True)
            raw = sqlite3.connect(database, check_same_thread=False, isolation_level=None)
            raw.row_factory = sqlite3.Row
            if this.config.get("foreign_key_constraints", True):
                raw.execute("PRAGMA foreign_keys = ON")
            return raw
        if this.driver in ("mysql", "mariadb"):
            try:
                import pymysql
                import pymysql.cursors
            except ImportError as missing:
                raise ImportError("MySQL needs the PyMySQL driver. Install it with: pip install venom-orm[mysql] (or pip install venom-framework[mysql] in a Venom app)") from missing
            return pymysql.connect(
                host=this.config.get("host", "127.0.0.1"),
                port=int(this.config.get("port", 3306)),
                user=this.config.get("username", "root"),
                password=this.config.get("password", ""),
                database=this.config.get("database"),
                charset=this.config.get("charset", "utf8mb4"),
                cursorclass=pymysql.cursors.DictCursor,
                autocommit=True,
            )
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as missing:
            raise ImportError("PostgreSQL needs the psycopg driver. Install it with: pip install venom-orm[pgsql] (or pip install venom-framework[pgsql] in a Venom app)") from missing
        return psycopg.connect(
            host=this.config.get("host", "127.0.0.1"),
            port=int(this.config.get("port", 5432)),
            user=this.config.get("username", "postgres"),
            password=this.config.get("password", ""),
            dbname=this.config.get("database"),
            autocommit=True,
            row_factory=dict_row,
        )

    def disconnect(this) -> None:
        if this._raw is not None:
            this._raw.close()
            this._raw = None

    def reconnect(this) -> Any:
        this.disconnect()
        return this.raw()

    # Running queries ------------------------------------------------------

    def _run(this, sql: str, bindings: list | tuple, operation) -> Any:
        started = time.perf_counter()
        prepared = this.grammar.prepareBindings(list(bindings))
        statement = this.grammar.placeholders(sql)
        if this._pretending:
            this.queryLog.append({"query": sql, "bindings": prepared, "time": 0.0})
            return _PRETEND_RESULTS.get(operation.__name__, None)
        with this._lock:
            raw = this.raw()  # a missing driver raises ImportError here, with the install hint, unwrapped
            try:
                cursor = raw.cursor()
                cursor.execute(statement, prepared)
                result = operation(cursor)
            except QueryException:
                raise
            except Exception as error:
                raise QueryException(str(error), sql, prepared) from error
        if this.logging:
            this.queryLog.append({"query": sql, "bindings": prepared, "time": round((time.perf_counter() - started) * 1000, 2)})
        return result

    def select(this, sql: str, bindings: list | tuple = ()) -> list[dict[str, Any]]:
        def fetchAll(cursor):
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

        return this._run(sql, bindings, fetchAll)

    def selectOne(this, sql: str, bindings: list | tuple = ()) -> dict[str, Any] | None:
        rows = this.select(sql, bindings)
        return rows[0] if rows else None

    def scalar(this, sql: str, bindings: list | tuple = ()) -> Any:
        row = this.selectOne(sql, bindings)
        if not row:
            return None
        return next(iter(row.values()))

    def insert(this, sql: str, bindings: list | tuple = ()) -> bool:
        this._run(sql, bindings, lambda cursor: None)
        return True

    def insertGetId(this, sql: str, bindings: list | tuple = (), sequence: str | None = None) -> Any:
        if this.grammar.supportsReturning:
            return this._run(sql, bindings, lambda cursor: next(iter(cursor.fetchone().values())))
        return this._run(sql, bindings, lambda cursor: cursor.lastrowid)

    def update(this, sql: str, bindings: list | tuple = ()) -> int:
        return this._run(sql, bindings, lambda cursor: cursor.rowcount)

    def delete(this, sql: str, bindings: list | tuple = ()) -> int:
        return this._run(sql, bindings, lambda cursor: cursor.rowcount)

    def statement(this, sql: str, bindings: list | tuple = ()) -> bool:
        this._run(sql, bindings, lambda cursor: None)
        return True

    def unprepared(this, sql: str) -> bool:
        with this._lock:
            try:
                if this.driver == "sqlite":
                    this.raw().executescript(sql)
                else:
                    this.raw().cursor().execute(sql)
            except Exception as error:
                raise QueryException(str(error), sql) from error
        return True

    # Transactions ---------------------------------------------------------

    def beginTransaction(this) -> None:
        with this._lock:
            if this._transactionDepth == 0:
                this.raw().cursor().execute("BEGIN")
            else:
                this.raw().cursor().execute(f"SAVEPOINT trans{this._transactionDepth + 1}")
            this._transactionDepth += 1

    def commit(this) -> None:
        with this._lock:
            if this._transactionDepth == 1:
                this.raw().cursor().execute("COMMIT")
            elif this._transactionDepth > 1:
                this.raw().cursor().execute(f"RELEASE SAVEPOINT trans{this._transactionDepth}")
            this._transactionDepth = max(0, this._transactionDepth - 1)

    def rollBack(this) -> None:
        with this._lock:
            if this._transactionDepth == 1:
                this.raw().cursor().execute("ROLLBACK")
            elif this._transactionDepth > 1:
                this.raw().cursor().execute(f"ROLLBACK TO SAVEPOINT trans{this._transactionDepth}")
            this._transactionDepth = max(0, this._transactionDepth - 1)

    def transactionLevel(this) -> int:
        return this._transactionDepth

    def transaction(this, callback: Callable[..., Any] | None = None, attempts: int = 1) -> Any:
        """Either `with connection.transaction():` or `connection.transaction(lambda: ...)`.
        The callback form returns what the callback returns and retries deadlocks `attempts` times."""
        if callback is None:
            return this._transactionContext()
        lastError: Exception | None = None
        for _ in range(max(1, attempts)):
            try:
                with this._transactionContext():
                    return callback(this) if _acceptsArgument(callback) else callback()
            except QueryException as error:
                lastError = error
                if "deadlock" not in str(error).lower():
                    raise
        raise lastError  # type: ignore[misc]

    @contextmanager
    def _transactionContext(this) -> Iterator["Connection"]:
        this.beginTransaction()
        try:
            yield this
        except BaseException:
            this.rollBack()
            raise
        this.commit()

    def pretend(this, callback: Callable[..., Any]) -> list[str]:
        """Run the callback without touching the database; return the SQL it would have sent."""
        savedLog, savedLogging = list(this.queryLog), this.logging
        this.queryLog, this.logging, this._pretending = [], True, True
        try:
            callback(this) if _acceptsArgument(callback) else callback()
            return [entry["query"] for entry in this.queryLog]
        finally:
            this.queryLog, this.logging, this._pretending = savedLog, savedLogging, False

    # Query log ------------------------------------------------------------

    def enableQueryLog(this) -> None:
        this.logging = True

    def disableQueryLog(this) -> None:
        this.logging = False

    def getQueryLog(this) -> list[dict[str, Any]]:
        return list(this.queryLog)

    def flushQueryLog(this) -> None:
        this.queryLog.clear()

    # Builders -------------------------------------------------------------

    def table(this, table: str, alias: str | None = None) -> "Builder":
        from venomorm.query.builder import Builder

        return Builder(this).from_(table if alias is None else f"{table} as {alias}")

    def query(this) -> "Builder":
        from venomorm.query.builder import Builder

        return Builder(this)

    def getSchemaBuilder(this):
        from venomorm.schema.builder import SchemaBuilder

        return SchemaBuilder(this)


class DatabaseManager:
    """Holds every configured connection. `DB` is the shared instance."""

    def __init__(this) -> None:
        this._config: dict[str, Any] = {"default": "sqlite", "connections": {}}
        this._connections: dict[str, Connection] = {}

    def configure(this, config: dict[str, Any]) -> "DatabaseManager":
        this.purge()
        this._config = {"default": config.get("default", "sqlite"), "connections": dict(config.get("connections", {}))}
        return this

    def addConnection(this, name: str, config: dict[str, Any], default: bool = False) -> "DatabaseManager":
        this._config["connections"][name] = dict(config)
        if default or len(this._config["connections"]) == 1:
            this._config["default"] = name
        this._connections.pop(name, None)
        return this

    def getDefaultConnection(this) -> str:
        return this._config.get("default", "sqlite")

    def setDefaultConnection(this, name: str) -> None:
        this._config["default"] = name

    def connection(this, name: str | None = None) -> Connection:
        name = name or this.getDefaultConnection()
        if name not in this._connections:
            config = this._config["connections"].get(name)
            if config is None:
                raise ConnectionNotConfigured(name, list(this._config["connections"]))
            this._connections[name] = Connection(name, config)
        return this._connections[name]

    def purge(this, name: str | None = None) -> None:
        names = [name] if name else list(this._connections)
        for connectionName in names:
            connection = this._connections.pop(connectionName, None)
            if connection is not None:
                connection.disconnect()

    # Everything else forwards to the default connection, like Laravel's DB facade.

    def table(this, table: str, alias: str | None = None) -> "Builder":
        return this.connection().table(table, alias)

    def query(this) -> "Builder":
        return this.connection().query()

    def select(this, sql: str, bindings: list | tuple = ()) -> list[dict[str, Any]]:
        return this.connection().select(sql, bindings)

    def selectOne(this, sql: str, bindings: list | tuple = ()) -> dict[str, Any] | None:
        return this.connection().selectOne(sql, bindings)

    def scalar(this, sql: str, bindings: list | tuple = ()) -> Any:
        return this.connection().scalar(sql, bindings)

    def insert(this, sql: str, bindings: list | tuple = ()) -> bool:
        return this.connection().insert(sql, bindings)

    def update(this, sql: str, bindings: list | tuple = ()) -> int:
        return this.connection().update(sql, bindings)

    def delete(this, sql: str, bindings: list | tuple = ()) -> int:
        return this.connection().delete(sql, bindings)

    def statement(this, sql: str, bindings: list | tuple = ()) -> bool:
        return this.connection().statement(sql, bindings)

    def unprepared(this, sql: str) -> bool:
        return this.connection().unprepared(sql)

    def transaction(this, callback: Callable[..., Any] | None = None, attempts: int = 1) -> Any:
        return this.connection().transaction(callback, attempts)

    def pretend(this, callback: Callable[..., Any]) -> list[str]:
        return this.connection().pretend(callback)

    def beginTransaction(this) -> None:
        this.connection().beginTransaction()

    def commit(this) -> None:
        this.connection().commit()

    def rollBack(this) -> None:
        this.connection().rollBack()

    def enableQueryLog(this) -> None:
        this.connection().enableQueryLog()

    def disableQueryLog(this) -> None:
        this.connection().disableQueryLog()

    def getQueryLog(this) -> list[dict[str, Any]]:
        return this.connection().getQueryLog()

    def flushQueryLog(this) -> None:
        this.connection().flushQueryLog()

    def raw(this, expression: str) -> "Expression":
        return Expression(expression)


class Expression:
    """A fragment of SQL that must not be quoted or bound: DB.raw('count(*) as total')."""

    def __init__(this, value: str) -> None:
        this.value = value

    def __str__(this) -> str:
        return this.value


DB = DatabaseManager()


_PRETEND_RESULTS = {"fetchAll": [], "rowCount": 0, "lastId": None}


def _acceptsArgument(callback: Callable[..., Any]) -> bool:
    import inspect

    try:
        parameters = inspect.signature(callback).parameters
    except (TypeError, ValueError):
        return False
    return len([p for p in parameters.values() if p.default is p.empty and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]) >= 1
