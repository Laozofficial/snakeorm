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


class QueryExecuted:
    """What DB.listen callbacks receive: the SQL, its bindings, the time in milliseconds and the connection."""

    def __init__(this, sql: str, bindings: list, time: float, connection: "Connection") -> None:
        this.sql = sql
        this.bindings = bindings
        this.time = time
        this.connection = connection
        this.connectionName = connection.name

    def __repr__(this) -> str:
        return f"QueryExecuted({this.sql!r}, {this.bindings!r}, {this.time}ms on {this.connectionName})"


# Messages a driver gives when the server dropped the connection (MySQL's "gone away", a
# restarted PostgreSQL). Outside a transaction the query is retried once on a new connection.
LOST_CONNECTION_MESSAGES = (
    "server has gone away", "lost connection", "no connection to the server", "connection is closed",
    "connection already closed", "server closed the connection unexpectedly", "broken pipe",
    "connection reset by peer", "the connection is lost", "cannot operate on a closed database", "terminating connection", "ssl connection has been closed",
)


class Connection:
    """One configured database. Each thread gets its own driver connection and its own
    transaction state, so web servers that answer requests on several threads (Flask,
    Django, FastAPI's sync endpoints, gunicorn threads) never share a transaction.

    An in-memory SQLite database exists only inside the connection that made it, so
    ':memory:' is the one case that keeps a single connection for every thread."""

    def __init__(this, name: str, config: dict[str, Any]) -> None:
        this.name = name
        this.config = dict(config)
        this.driver = str(config.get("driver", "sqlite")).lower()
        if this.driver not in GRAMMARS:
            raise ConnectionNotConfigured(name, []) from ValueError(
                f"Unknown driver [{this.driver}]. Use one of: {', '.join(sorted(GRAMMARS))}.")
        this.grammar: Grammar = GRAMMARS[this.driver](config.get("prefix", ""))
        this.queryLog: list[dict[str, Any]] = []
        this.logging = False
        this.listeners: list[Callable[[QueryExecuted], Any]] = []
        this._lock = threading.RLock()
        this._threadState = threading.local()
        this._sharedState = _ConnectionState() if this.isSharedAcrossThreads() else None
        this._openedConnections: list[Any] = []

    def isSharedAcrossThreads(this) -> bool:
        """True for in-memory SQLite, which must be one connection to be one database."""
        if this.driver != "sqlite":
            return False
        database = str(this.config.get("database", ":memory:"))
        return database == ":memory:" or "mode=memory" in database

    def _state(this) -> "_ConnectionState":
        if this._sharedState is not None:
            return this._sharedState
        state = getattr(this._threadState, "state", None)
        if state is None:
            state = this._threadState.state = _ConnectionState()
        return state

    # Kept for code that read the old attributes directly.
    @property
    def _raw(this) -> Any:
        return this._state().raw

    @property
    def _transactionDepth(this) -> int:
        return this._state().depth

    @property
    def _pretending(this) -> bool:
        return this._state().pretending

    # Connecting -----------------------------------------------------------

    def raw(this) -> Any:
        """This thread's DB-API connection, opened on first use."""
        state = this._state()
        if state.raw is None:
            state.raw = this._open()
            with this._lock:
                this._openedConnections.append(state.raw)
        return state.raw

    def _open(this) -> Any:
        if this.driver == "sqlite":
            import sqlite3

            database = str(this.config.get("database", ":memory:"))
            usesUri = database.startswith("file:")
            if database != ":memory:" and not usesUri:
                Path(database).parent.mkdir(parents=True, exist_ok=True)
            raw = sqlite3.connect(database, check_same_thread=False, isolation_level=None,
                                  timeout=float(this.config.get("busy_timeout", 5000)) / 1000, uri=usesUri)
            raw.row_factory = sqlite3.Row
            if this.config.get("foreign_key_constraints", True):
                raw.execute("PRAGMA foreign_keys = ON")
            if this.config.get("journal_mode"):
                raw.execute(f"PRAGMA journal_mode = {str(this.config['journal_mode']).upper()}")
            if this.config.get("synchronous"):
                raw.execute(f"PRAGMA synchronous = {str(this.config['synchronous']).upper()}")
            return raw
        if this.driver in ("mysql", "mariadb"):
            try:
                import pymysql
                import pymysql.cursors
            except ImportError as missing:
                raise ImportError("MySQL needs the PyMySQL driver. Install it with: pip install venom-orm[mysql] (or pip install venom-framework[mysql] in a Venom app)") from missing
            options = dict(
                host=this.config.get("host", "127.0.0.1"),
                port=int(this.config.get("port", 3306)),
                user=this.config.get("username", "root"),
                password=this.config.get("password", ""),
                database=this.config.get("database"),
                charset=this.config.get("charset", "utf8mb4"),
                cursorclass=pymysql.cursors.DictCursor,
                autocommit=True,
            )
            if this.config.get("unix_socket"):
                options["unix_socket"] = this.config["unix_socket"]
            if this.config.get("options"):
                options.update(this.config["options"])
            return pymysql.connect(**options)
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as missing:
            raise ImportError("PostgreSQL needs the psycopg driver. Install it with: pip install venom-orm[pgsql] (or pip install venom-framework[pgsql] in a Venom app)") from missing
        options = dict(
            host=this.config.get("host", "127.0.0.1"),
            port=int(this.config.get("port", 5432)),
            user=this.config.get("username", "postgres"),
            password=this.config.get("password", ""),
            dbname=this.config.get("database"),
            autocommit=True,
            row_factory=dict_row,
        )
        if this.config.get("sslmode"):
            options["sslmode"] = this.config["sslmode"]
        if this.config.get("options"):
            options.update(this.config["options"])
        raw = psycopg.connect(**options)
        if this.config.get("search_path"):
            raw.execute(f"set search_path to {this.config['search_path']}")
        return raw

    def disconnect(this) -> None:
        """Close this thread's connection. Call it when a request ends if you want no idle connection kept."""
        state = this._state()
        if state.raw is not None:
            raw, state.raw, state.depth = state.raw, None, 0
            with this._lock:
                if raw in this._openedConnections:
                    this._openedConnections.remove(raw)
            _closeQuietly(raw)

    def disconnectAll(this) -> None:
        """Close the connections of every thread."""
        with this._lock:
            opened, this._openedConnections = this._openedConnections, []
        for raw in opened:
            _closeQuietly(raw)
        if this._sharedState is not None:
            this._sharedState.raw, this._sharedState.depth = None, 0
        this._threadState = threading.local()

    def reconnect(this) -> Any:
        this.disconnect()
        return this.raw()

    # Running queries ------------------------------------------------------

    def _run(this, sql: str, bindings: list | tuple, operation) -> Any:
        started = time.perf_counter()
        prepared = this.grammar.prepareBindings(list(bindings))
        statement = this.grammar.placeholders(sql)
        state = this._state()
        if state.pretending:
            this.queryLog.append({"query": sql, "bindings": prepared, "time": 0.0})
            return _PRETEND_RESULTS.get(operation.__name__, None)
        try:
            result = this._execute(statement, prepared, operation, sql)
        except QueryException as error:
            if state.depth > 0 or not this._causedByLostConnection(error):
                raise
            this.reconnect()
            result = this._execute(statement, prepared, operation, sql)
        this._logQuery(sql, prepared, started)
        return result

    def _execute(this, statement: str, prepared: list, operation, sql: str) -> Any:
        with this._lock if this._sharedState is not None else _NO_LOCK:
            raw = this.raw()  # a missing driver raises ImportError here, with the install hint, unwrapped
            try:
                cursor = raw.cursor()
                cursor.execute(statement, prepared)
                return operation(cursor)
            except QueryException:
                raise
            except Exception as error:
                raise QueryException(str(error), sql, prepared) from error

    def _causedByLostConnection(this, error: Exception) -> bool:
        message = str(error).lower()
        return any(fragment in message for fragment in LOST_CONNECTION_MESSAGES)

    def _logQuery(this, sql: str, prepared: list, started: float) -> None:
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        if this.logging:
            this.queryLog.append({"query": sql, "bindings": prepared, "time": elapsed})
        if this.listeners:
            event = QueryExecuted(sql, prepared, elapsed, this)
            for listener in list(this.listeners):
                listener(event)

    def select(this, sql: str, bindings: list | tuple = ()) -> list[dict[str, Any]]:
        def fetchAll(cursor):
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

        return this._run(sql, bindings, fetchAll)

    def cursor(this, sql: str, bindings: list | tuple = (), chunkSize: int = 1000) -> Iterator[dict[str, Any]]:
        """Yield the rows of a select one at a time, fetched from the driver in chunks.
        SQLite streams them from disk. PyMySQL and psycopg read the whole result into the
        client first, as PHP's PDO does, so for a very large table use lazyById instead."""
        started = time.perf_counter()
        prepared = this.grammar.prepareBindings(list(bindings))
        statement = this.grammar.placeholders(sql)
        if this._state().pretending:
            this.queryLog.append({"query": sql, "bindings": prepared, "time": 0.0})
            return
        try:
            cursor = this.raw().cursor()
            cursor.execute(statement, prepared)
        except Exception as error:
            raise QueryException(str(error), sql, prepared) from error
        this._logQuery(sql, prepared, started)
        try:
            while True:
                rows = cursor.fetchmany(chunkSize)
                if not rows:
                    return
                for row in rows:
                    yield dict(row)
        finally:
            try:
                cursor.close()
            except Exception:
                pass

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
        started = time.perf_counter()
        if this._state().pretending:
            this.queryLog.append({"query": sql, "bindings": [], "time": 0.0})
            return True
        with this._lock if this._sharedState is not None else _NO_LOCK:
            try:
                if this.driver == "sqlite":
                    this.raw().executescript(sql)
                else:
                    this.raw().cursor().execute(sql)
            except Exception as error:
                raise QueryException(str(error), sql) from error
        this._logQuery(sql, [], started)
        return True

    def listen(this, callback: Callable[[QueryExecuted], Any]) -> None:
        """Call `callback(query)` after every query this connection runs."""
        this.listeners.append(callback)

    # Transactions ---------------------------------------------------------

    def beginTransaction(this) -> None:
        state = this._state()
        with this._lock if this._sharedState is not None else _NO_LOCK:
            if state.depth == 0:
                this.raw().cursor().execute("BEGIN")
            else:
                this.raw().cursor().execute(f"SAVEPOINT trans{state.depth + 1}")
            state.depth += 1
            state.afterCommitCallbacks.append([])

    def commit(this) -> None:
        state = this._state()
        with this._lock if this._sharedState is not None else _NO_LOCK:
            if state.depth == 1:
                this.raw().cursor().execute("COMMIT")
            elif state.depth > 1:
                this.raw().cursor().execute(f"RELEASE SAVEPOINT trans{state.depth}")
            state.depth = max(0, state.depth - 1)
            committed = state.afterCommitCallbacks.pop() if state.afterCommitCallbacks else []
            if state.depth > 0 and state.afterCommitCallbacks:
                state.afterCommitCallbacks[-1].extend(committed)
                committed = []
        for callback in committed:
            callback()

    def rollBack(this) -> None:
        state = this._state()
        with this._lock if this._sharedState is not None else _NO_LOCK:
            if state.depth == 1:
                this.raw().cursor().execute("ROLLBACK")
            elif state.depth > 1:
                this.raw().cursor().execute(f"ROLLBACK TO SAVEPOINT trans{state.depth}")
            state.depth = max(0, state.depth - 1)
            if state.afterCommitCallbacks:
                state.afterCommitCallbacks.pop()

    def transactionLevel(this) -> int:
        return this._state().depth

    def afterCommit(this, callback: Callable[[], Any]) -> None:
        """Run `callback` once the current transaction commits, or now when there is none.
        A rolled back transaction forgets the callbacks registered inside it."""
        state = this._state()
        if state.depth == 0 or not state.afterCommitCallbacks:
            callback()
            return
        state.afterCommitCallbacks[-1].append(callback)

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
        state = this._state()
        savedLog, savedLogging = list(this.queryLog), this.logging
        this.queryLog, this.logging, state.pretending = [], True, True
        try:
            callback(this) if _acceptsArgument(callback) else callback()
            return [entry["query"] for entry in this.queryLog]
        finally:
            this.queryLog, this.logging, state.pretending = savedLog, savedLogging, False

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

    def getDatabaseName(this) -> str:
        return str(this.config.get("database", ""))


class _ConnectionState:
    """What one thread holds for a connection: the driver connection, how deep in
    transactions it is, and the after-commit callbacks of each level."""

    def __init__(this) -> None:
        this.raw: Any = None
        this.depth = 0
        this.pretending = False
        this.afterCommitCallbacks: list[list[Callable[[], Any]]] = []


class _NoLock:
    def __enter__(this) -> None:
        return None

    def __exit__(this, *exception: Any) -> None:
        return None


_NO_LOCK = _NoLock()


def _closeQuietly(raw: Any) -> None:
    try:
        raw.close()
    except Exception:
        pass


class DatabaseManager:
    """Holds every configured connection. `DB` is the shared instance."""

    def __init__(this) -> None:
        this._config: dict[str, Any] = {"default": "sqlite", "connections": {}}
        this._connections: dict[str, Connection] = {}
        this._listeners: list[Callable[[QueryExecuted], Any]] = []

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
            connection = Connection(name, config)
            connection.listeners.extend(this._listeners)
            this._connections[name] = connection
        return this._connections[name]

    def purge(this, name: str | None = None) -> None:
        names = [name] if name else list(this._connections)
        for connectionName in names:
            connection = this._connections.pop(connectionName, None)
            if connection is not None:
                connection.disconnectAll()

    def disconnect(this, name: str | None = None) -> None:
        """Close the calling thread's connection, keeping the configuration. The next query reopens it."""
        name = name or this.getDefaultConnection()
        if name in this._connections:
            this._connections[name].disconnect()

    def reconnect(this, name: str | None = None) -> Connection:
        connection = this.connection(name)
        connection.reconnect()
        return connection

    def listen(this, callback: Callable[[QueryExecuted], Any]) -> None:
        """Call `callback(query)` after every query on every connection:
        DB.listen(lambda query: print(query.sql, query.bindings, query.time))"""
        this._listeners.append(callback)
        for connection in this._connections.values():
            connection.listeners.append(callback)

    def afterCommit(this, callback: Callable[[], Any]) -> None:
        this.connection().afterCommit(callback)

    def transactionLevel(this) -> int:
        return this.connection().transactionLevel()

    def cursor(this, sql: str, bindings: list | tuple = ()) -> Iterator[dict[str, Any]]:
        return this.connection().cursor(sql, bindings)

    def getConnections(this) -> dict[str, Connection]:
        return dict(this._connections)

    def getConfig(this) -> dict[str, Any]:
        return {"default": this._config.get("default"), "connections": dict(this._config["connections"])}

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
