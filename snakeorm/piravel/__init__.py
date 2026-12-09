"""SnakeORM inside a Piravel app: the bridge, as illuminate/database's DatabaseServiceProvider is
Laravel's. Piravel's core knows nothing about SnakeORM; this provider tells it where the database is.

Installing snakeorm next to piravel is enough: the provider is discovered through the
piravel.providers entry point, the way Laravel discovers a package's providers. To use another ORM,
leave snakeorm out (or list it in dontDiscover in bootstrap/providers.py) and register your own.

What it wires up:
    config/database.py          becomes DB.configure(...), with relative SQLite paths inside the project
    model dates                 come back as Carbon in the app timezone, and timestamps follow Carbon.now()
    Database.connection()       the cache, session, queue, notification and exists/unique rules use it
    NotFound                    Post.findOrFail(7) in a controller answers 404
    model events                every SnakeORM model event also reaches Event as eloquent.<event>: <Model>
    pagination                  paginators read ?page= and the URL from the current request
    RefreshDatabase             migrate:fresh on the test database, then DatabaseSeeder when seed = True
    notifications()             Notifiable models read the notifications table through DatabaseNotification
    piravel tinker              DB, Schema, Model and the rest are already imported
"""

from __future__ import annotations

import datetime
import importlib
from pathlib import Path
from typing import Any

from snakeorm.casts import useDateClass, useNow
from snakeorm.connection import DB
from snakeorm.exceptions import ModelNotFound
from snakeorm.factories import forgetFakers
from snakeorm.migrations import Migrator
from snakeorm.model import Model
from snakeorm.pagination import Paginator


class DatabaseNotification(Model):
    """A row of the notifications table: $user->notifications in Laravel."""

    table = "notifications"
    keyType = "string"
    incrementing = False
    guarded: list[str] = []
    casts = {"data": "json", "read_at": "datetime"}

    def markAsRead(this) -> None:
        if this.getAttribute("read_at") is None:
            this.forceFill({"read_at": datetime.datetime.now()}).save()

    def markAsUnread(this) -> None:
        if this.getAttribute("read_at") is not None:
            this.forceFill({"read_at": None}).save()

    def read(this) -> bool:
        return this.getAttribute("read_at") is not None

    def unread(this) -> bool:
        return this.getAttribute("read_at") is None


class SnakeormRefresher:
    """RefreshDatabase's work: every table dropped, every migration run, DatabaseSeeder if asked."""

    def refresh(this, app: Any, seed: bool) -> None:
        Migrator(app.databasePath("migrations"), output=lambda *_messages: None).fresh()
        if seed:
            # In this process, on this connection: an in-memory database lives only here
            seeders = importlib.import_module("database.seeders.DatabaseSeeder")
            seeders.DatabaseSeeder().run()


class DatabaseServiceProvider:
    def __init__(this, app: Any) -> None:
        this.app = app

    def register(this) -> None:
        from piravel.database import Database
        from piravel.http.exceptions import NotFound
        from piravel.notifications import useDatabaseNotificationModel

        this.configureConnections()
        this.useCarbonDates()
        Database.resolveConnectionsUsing(lambda name=None: DB.connection(name))
        Database.refreshUsing(SnakeormRefresher())
        NotFound.register(ModelNotFound)
        useDatabaseNotificationModel(DatabaseNotification)
        bridgeModelEvents()
        connectPaginators()
        # A new app gets a new fake(), as Laravel's does: unique() starts over for every test
        forgetFakers()

    def boot(this) -> None:
        pass

    def tinkerNames(this) -> dict[str, Any]:
        """What `piravel tinker` has imported already: DB, Schema, Model, the relations, factories."""
        import snakeorm

        return {name: getattr(snakeorm, name) for name in snakeorm.__all__ if not name.startswith("_")}

    def configureConnections(this) -> None:
        """config/database.py in, DB.connection() out. A relative SQLite path is inside the project."""
        from piravel.support.config import config
        from piravel.support.env import env

        settings = config("database")
        if not isinstance(settings, dict) or not settings.get("connections"):
            # No config/database.py: SQLite, still steered by DB_DATABASE like the published config
            settings = {"default": "sqlite", "connections": {"sqlite": {
                "driver": "sqlite", "database": env("DB_DATABASE", "database/database.sqlite")}}}
        connections = {}
        for name, options in settings["connections"].items():
            options = dict(options)
            if options.get("driver") == "sqlite":
                database = str(options.get("database", "database/database.sqlite"))
                if database != ":memory:" and not Path(database).is_absolute():
                    options["database"] = str(this.app.path(database))
            connections[name] = options
        DB.purge()
        DB.configure({**settings, "connections": connections})

    def useCarbonDates(this) -> None:
        """Model dates are Carbon in the app timezone, as in Laravel: $post->created_at->diffForHumans().
        Timestamps come from Carbon.now(), so Carbon.setTestNow() freezes them too."""
        from piravel.support.carbon import Carbon, fromStorage

        useDateClass(fromStorage)
        useNow(Carbon.now)


_modelEventsBridged = False


def bridgeModelEvents() -> None:
    """SnakeORM fires its own model events; every one also reaches Piravel's dispatcher as
    `eloquent.<event>: <module>.<Model>` and, when the model lists `dispatchesEvents`, as that class."""
    global _modelEventsBridged
    if _modelEventsBridged:
        return
    from piravel.events import Event

    original = Model._fireEvent

    def fireEvent(this: Any, eventKind: str) -> Any:
        result = original(this, eventKind)
        if result is False:
            return False
        modelClass = type(this)
        mapped = (getattr(modelClass, "dispatchesEvents", None) or {}).get(eventKind)
        if mapped is not None:
            if Event.until(mapped(this)) is False:
                return False
        if Event.until(f"eloquent.{eventKind}: {modelClass.__module__}.{modelClass.__name__}", this) is False:
            return False
        return result

    Model._fireEvent = fireEvent
    _modelEventsBridged = True


def connectPaginators() -> None:
    """Paginators read the page, path and query string of the request being handled."""
    from piravel.http.resources import currentPage, currentPath, currentQueryString

    Paginator.currentPageResolver(currentPage)
    Paginator.currentPathResolver(currentPath)
    Paginator.queryStringResolver(currentQueryString)


__all__ = ["DatabaseNotification", "DatabaseServiceProvider", "SnakeormRefresher", "bridgeModelEvents",
           "connectPaginators"]
