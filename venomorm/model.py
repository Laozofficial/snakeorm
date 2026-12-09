"""The active record.

    class Post(Model, SoftDeletes):
        fillable = ['title', 'body', 'published']
        casts = {'published': 'bool'}

        author   = BelongsTo('User')
        comments = HasMany('Comment')
        published = Scope(lambda query: query.where('published', True))

    Post.published().with_('author').latest().get()
    post = Post.findOrFail(1)
    post.update({'title': 'New'})

A model is a dict of attributes with behaviour around it. Reading `post.title`
reads the attribute (through its cast and accessor); reading `post.comments`
loads the relationship. Static calls like `Post.where(...)` start a query.
"""

from __future__ import annotations

import datetime
import json
from typing import Any, Callable, ClassVar, Iterable

from venomorm.casts import castFromDatabase, castToDatabase, now
from venomorm.collection import Collection
from venomorm.connection import DB, Connection
from venomorm.eloquent import EloquentBuilder
from venomorm.exceptions import MassAssignmentException, ModelNotFound
from venomorm.relations import Relation, RelationDeclaration
from venomorm.support import plural, snake

EVENTS = ("retrieved", "creating", "created", "updating", "updated", "saving", "saved", "deleting", "deleted",
          "restoring", "restored", "forceDeleting", "forceDeleted")


class Scope:
    """A declarative query scope: `published = Scope(lambda query: query.where('published', True))`.
    Extra arguments pass through: `byAuthor = Scope(lambda query, user: query.where('user_id', user.id))`."""

    def __init__(this, callback: Callable[..., Any]) -> None:
        this.callback = callback
        this.name: str | None = None

    def __set_name__(this, owner: type, name: str) -> None:
        this.name = name

    def __get__(this, instance: Any, owner: type) -> Any:
        if instance is None:
            def startScope(*arguments: Any, **keywordArguments: Any) -> EloquentBuilder:
                query = owner.query()
                result = this.callback(query, *arguments, **keywordArguments)
                return result if isinstance(result, EloquentBuilder) else query
            return startScope
        raise AttributeError(f"Scope [{this.name}] is called on the class: {owner.__name__}.{this.name}()")

    def apply(this, query: EloquentBuilder, *arguments: Any, **keywordArguments: Any) -> EloquentBuilder:
        result = this.callback(query, *arguments, **keywordArguments)
        return result if isinstance(result, EloquentBuilder) else query


class Attribute:
    """An accessor and/or mutator: `fullName = Attribute(get=lambda value, attributes: ...)`.
    `get` receives (storedValue, attributesDict); `set` receives the assigned value and returns
    either the stored value or a dict of columns to set."""

    def __init__(this, get: Callable[[Any, dict], Any] | None = None, set: Callable[[Any], Any] | None = None) -> None:
        this.getter = get
        this.setter = set
        this.name: str | None = None

    def __set_name__(this, owner: type, name: str) -> None:
        this.name = name

    def __get__(this, instance: "Model | None", owner: type) -> Any:
        if instance is None:
            return this
        column = snake(this.name)
        stored = instance.attributes.get(column, instance.attributes.get(this.name))
        if this.getter is None:
            return instance._castAttribute(column, stored)
        return this.getter(instance._castAttribute(column, stored), instance.attributes)

    def __set__(this, instance: "Model", value: Any) -> None:
        column = snake(this.name)
        if this.setter is None:
            instance.attributes[column] = instance._castForDatabaseValue(column, value)
            return
        result = this.setter(value)
        if isinstance(result, dict):
            for key, item in result.items():
                instance.attributes[key] = instance._castForDatabaseValue(key, item)
        else:
            instance.attributes[column] = instance._castForDatabaseValue(column, result)


class SoftDeletes:
    """Mix in to soft delete: `class Post(Model, SoftDeletes):`. delete() stamps deleted_at,
    queries hide stamped rows, withTrashed()/onlyTrashed()/restore()/forceDelete() do the rest."""

    DELETED_AT: ClassVar[str] = "deleted_at"


class ModelMeta(type):
    """Lets `Post.where(...)` start a query and keeps a registry so relationships can name
    models by string."""

    registry: dict[str, type] = {}

    def __new__(metaclass, name, bases, namespace, **keywordArguments):
        cls = super().__new__(metaclass, name, bases, namespace, **keywordArguments)
        if name != "Model":
            ModelMeta.registry[name] = cls
        cls._relationDeclarations = {
            attributeName: attribute for attributeName, attribute in _allClassAttributes(cls).items()
            if isinstance(attribute, RelationDeclaration)
        }
        cls._scopeDeclarations = {
            attributeName: attribute for attributeName, attribute in _allClassAttributes(cls).items()
            if isinstance(attribute, Scope)
        }
        cls._accessorDeclarations = {
            attributeName: attribute for attributeName, attribute in _allClassAttributes(cls).items()
            if isinstance(attribute, Attribute)
        }
        cls._listeners = {}
        return cls

    def __getattr__(cls, name: str) -> Any:
        if name.startswith("_") or name.startswith("scope"):
            raise AttributeError(name)
        if name in EVENTS:
            def register(callback: Callable[[Any], Any]) -> None:
                cls._listeners.setdefault(name, []).append(callback)
            return register
        query = cls.query()
        target = getattr(query, name, None)
        if target is None:
            raise AttributeError(f"type object '{cls.__name__}' has no attribute '{name}'")
        return target


def _allClassAttributes(cls: type) -> dict[str, Any]:
    collected: dict[str, Any] = {}
    for base in reversed(cls.__mro__):
        collected.update(vars(base))
    return collected


class Model(metaclass=ModelMeta):
    # Configuration a subclass may override, named as Laravel names them
    table: ClassVar[str | None] = None
    connection: ClassVar[str | None] = None
    primaryKey: ClassVar[str] = "id"
    keyType: ClassVar[str] = "int"
    incrementing: ClassVar[bool] = True
    timestamps: ClassVar[bool] = True
    CREATED_AT: ClassVar[str | None] = "created_at"
    UPDATED_AT: ClassVar[str | None] = "updated_at"
    DELETED_AT: ClassVar[str] = "deleted_at"
    dateFormat: ClassVar[str] = "%Y-%m-%d %H:%M:%S"
    fillable: ClassVar[list[str]] = []
    guarded: ClassVar[list[str]] = ["*"]
    hidden: ClassVar[list[str]] = []
    visible: ClassVar[list[str]] = []
    appends: ClassVar[list[str]] = []
    casts: ClassVar[dict[str, str]] = {}
    attributesDefault: ClassVar[dict[str, Any]] = {}
    alwaysLoad: ClassVar[list[str]] = []
    perPage: ClassVar[int] = 15

    _relationDeclarations: ClassVar[dict[str, RelationDeclaration]]
    _scopeDeclarations: ClassVar[dict[str, Scope]]
    _accessorDeclarations: ClassVar[dict[str, Attribute]]
    _listeners: ClassVar[dict[str, list[Callable]]]

    def __init__(this, attributes: dict[str, Any] | None = None) -> None:
        object.__setattr__(this, "attributes", dict(this.attributesDefault))
        object.__setattr__(this, "original", {})
        object.__setattr__(this, "relations", {})
        object.__setattr__(this, "exists", False)
        object.__setattr__(this, "wasRecentlyCreated", False)
        object.__setattr__(this, "pivot", None)
        if attributes:
            this.fill(attributes)

    # Class-level helpers ---------------------------------------------------

    @classmethod
    def getTable(cls) -> str:
        return cls.table or plural(snake(cls.__name__))

    @classmethod
    def getKeyName(cls) -> str:
        return cls.primaryKey

    @classmethod
    def getQualifiedKeyName(cls) -> str:
        return cls.qualifyColumn(cls.primaryKey)

    @classmethod
    def qualifyColumn(cls, column: str) -> str:
        return column if "." in column else f"{cls.getTable()}.{column}"

    @classmethod
    def getMorphClass(cls) -> str:
        """The value stored in a `*_type` column for this model: its alias in
        Relation.morphMap() when it has one, otherwise the class name."""
        for alias, target in Relation.morphMap().items():
            if target is cls or target == cls.__name__:
                return alias
        return cls.__name__

    @classmethod
    def getConnection(cls) -> Connection:
        return DB.connection(cls.connection)

    @classmethod
    def getConnectionName(cls) -> str | None:
        return cls.connection

    @classmethod
    def usesSoftDeletes(cls) -> bool:
        return SoftDeletes in cls.__mro__

    @classmethod
    def getQualifiedDeletedAtColumn(cls) -> str:
        return cls.qualifyColumn(cls.DELETED_AT)

    @classmethod
    def query(cls) -> EloquentBuilder:
        builder = EloquentBuilder(cls.getConnection().table(cls.getTable()), cls)
        if cls.alwaysLoad:
            builder.with_(*cls.alwaysLoad)
        return builder

    @classmethod
    def newQuery(cls) -> EloquentBuilder:
        return cls.query()

    @classmethod
    def on(cls, connectionName: str) -> EloquentBuilder:
        builder = EloquentBuilder(DB.connection(connectionName).table(cls.getTable()), cls)
        return builder

    @classmethod
    def all(cls, *columns: Any) -> Collection:
        return cls.query().get(*columns)

    @classmethod
    def create(cls, attributes: dict[str, Any] | None = None) -> "Model":
        return cls.query().create(attributes)

    @classmethod
    def make(cls, attributes: dict[str, Any] | None = None) -> "Model":
        return cls(attributes or {})

    @classmethod
    def find(cls, key: Any, *columns: Any) -> Any:
        return cls.query().find(key, *columns)

    @classmethod
    def findOrFail(cls, key: Any, *columns: Any) -> Any:
        return cls.query().findOrFail(key, *columns)

    @classmethod
    def destroy(cls, ids: Any) -> int:
        keys = list(ids) if isinstance(ids, (list, tuple, set, Collection)) else [ids]
        count = 0
        for model in cls.query().whereIn(cls.getQualifiedKeyName(), keys).get():
            if model.delete():
                count += 1
        return count

    @classmethod
    def observe(cls, observer: Any) -> None:
        """Register an observer object whose methods are named after events: created(model), deleting(model)..."""
        instance = observer() if isinstance(observer, type) else observer
        for event in EVENTS:
            handler = getattr(instance, event, None)
            if callable(handler):
                cls._listeners.setdefault(event, []).append(handler)

    @classmethod
    def _resolveModelName(cls, name: str) -> type["Model"]:
        shortName = name.rsplit(".", 1)[-1]
        if shortName in ModelMeta.registry:
            return ModelMeta.registry[shortName]
        if "." in name:
            import importlib

            modulePath, className = name.rsplit(".", 1)
            module = importlib.import_module(modulePath)
            return getattr(module, className)
        raise LookupError(
            f"No model named [{name}] has been defined yet. Define `class {name}(Model)` or import the module "
            f"that defines it before this relationship is used.")

    @classmethod
    def _findScope(cls, name: str) -> Callable | None:
        declared = cls._scopeDeclarations.get(name)
        if declared is not None:
            return declared.apply
        methodName = "scope" + name[:1].upper() + name[1:]
        method = None
        for base in cls.__mro__:
            if methodName in vars(base):
                method = vars(base)[methodName]
                break
        if method is None:
            return None
        if isinstance(method, (classmethod, staticmethod)):
            method = method.__func__
        return lambda query, *arguments, **keywordArguments: method(cls, query, *arguments, **keywordArguments)

    @classmethod
    def _relationFor(cls, name: str) -> Relation | None:
        declaration = cls._relationDeclarations.get(name)
        if declaration is None:
            return None
        return declaration.bind(None, cls)

    @classmethod
    def _fromRow(cls, row: dict[str, Any]) -> "Model":
        model = cls()
        object.__setattr__(model, "attributes", dict(row))
        object.__setattr__(model, "original", dict(row))
        object.__setattr__(model, "exists", True)
        model._fireEvent("retrieved")
        return model

    @classmethod
    def _castForDatabase(cls, values: dict[str, Any]) -> dict[str, Any]:
        prepared = {}
        for key, value in values.items():
            castType = cls.getCasts().get(key)
            prepared[key] = castToDatabase(value, castType) if castType else _plainForDatabase(value, cls.dateFormat)
        return prepared

    # Attribute access ------------------------------------------------------

    def __getattr__(this, name: str) -> Any:
        if name.startswith("_") or name in ("attributes", "original", "relations", "exists", "wasRecentlyCreated", "pivot"):
            raise AttributeError(name)
        attributes = object.__getattribute__(this, "attributes")
        if name in attributes:
            return this._castAttribute(name, attributes[name])
        relations = object.__getattribute__(this, "relations")
        if name in relations:
            return relations[name]
        if name in type(this).columnTypes():
            # A column of the table that this instance has not loaded or set yet
            return None
        raise AttributeError(f"{type(this).__name__} has no attribute or relationship named \"{name}\".")

    def __setattr__(this, name: str, value: Any) -> None:
        if name in ("attributes", "original", "relations", "exists", "wasRecentlyCreated", "pivot") or name.startswith("_"):
            object.__setattr__(this, name, value)
            return
        classAttribute = getattr(type(this), name, None)
        if isinstance(classAttribute, (Attribute, RelationDeclaration)) or hasattr(classAttribute, "__set__"):
            object.__setattr__(this, name, value)
            return
        this.setAttribute(name, value)

    def __getitem__(this, key: str) -> Any:
        return this.getAttribute(key)

    def __setitem__(this, key: str, value: Any) -> None:
        this.setAttribute(key, value)

    def __contains__(this, key: str) -> bool:
        return key in this.attributes

    def __call__(this) -> Any:
        """`post.author()` after `post.author` loaded it: the relationship the value came from.
        The cached value is forgotten so the next `post.author` reads fresh data."""
        via = this.__dict__.get("_loadedVia")
        if via is None:
            raise TypeError(f"{type(this).__name__} instances are not callable. Did you mean to read an attribute?")
        relation, parent, name = via
        parent.unsetRelation(name)
        return relation

    def getAttribute(this, key: str, default: Any = None) -> Any:
        accessor = type(this)._accessorDeclarations.get(key)
        if accessor is not None:
            return accessor.__get__(this, type(this))
        if key in this.attributes:
            return this._castAttribute(key, this.attributes[key])
        if key in type(this)._relationDeclarations:
            return this._relationValue(key)
        return this.relations.get(key, default)

    def getRawAttribute(this, key: str, default: Any = None) -> Any:
        return this.attributes.get(key, default)

    def setAttribute(this, key: str, value: Any) -> "Model":
        accessor = type(this)._accessorDeclarations.get(key)
        if accessor is not None:
            accessor.__set__(this, value)
            return this
        this.attributes[key] = this._castForDatabaseValue(key, value)
        return this

    def setRawAttributes(this, attributes: dict[str, Any], sync: bool = False) -> "Model":
        object.__setattr__(this, "attributes", dict(attributes))
        if sync:
            this.syncOriginal()
        return this

    def getAttributes(this) -> dict[str, Any]:
        return {key: this._castAttribute(key, value) for key, value in this.attributes.items()}

    def getOriginal(this, key: str | None = None, default: Any = None) -> Any:
        if key is None:
            return dict(this.original)
        return this.original.get(key, default)

    def _castAttribute(this, key: str, value: Any) -> Any:
        castType = type(this).getCasts().get(key)
        if castType:
            return castFromDatabase(value, castType)
        # SQLite hands timestamps back as text, MySQL and PostgreSQL as datetimes: both go through the cast
        if key in (this.CREATED_AT, this.UPDATED_AT, this.DELETED_AT) and isinstance(value, (str, datetime.datetime)):
            return castFromDatabase(value, "datetime")
        return value

    def _castForDatabaseValue(this, key: str, value: Any) -> Any:
        castType = type(this).getCasts().get(key)
        if castType:
            return castToDatabase(value, castType)
        return _plainForDatabase(value, this.dateFormat)

    # Mass assignment -------------------------------------------------------

    def fill(this, attributes: dict[str, Any]) -> "Model":
        if type(this).usesTableColumns():
            # No fillable or guarded on the model: its table's columns decide, and anything else
            # (_token, _method, a typo) is left out, as Laravel leaves out keys not in $fillable.
            for key, value in attributes.items():
                if this.isFillable(key):
                    this.setAttribute(key, value)
            return this
        totallyGuarded = this.isTotallyGuarded()
        for key, value in attributes.items():
            if this.isFillable(key):
                this.setAttribute(key, value)
            elif totallyGuarded or key in this.guarded:
                raise MassAssignmentException(type(this).__name__, key)
        return this

    def forceFill(this, attributes: dict[str, Any]) -> "Model":
        for key, value in attributes.items():
            this.setAttribute(key, value)
        return this

    def isFillable(this, key: str) -> bool:
        if type(this).usesTableColumns():
            return key in type(this).columns() and key not in type(this).protectedColumns()
        if key in this.fillable:
            return True
        if this.guarded == ["*"] and not this.fillable:
            return False
        if this.fillable:
            return False
        return key not in this.guarded

    def isTotallyGuarded(this) -> bool:
        return not this.fillable and this.guarded == ["*"] and not type(this).usesTableColumns()

    # Columns from the migration ---------------------------------------------

    @classmethod
    def columnTypes(cls) -> dict[str, str]:
        """The table's columns and their types, read from the database the migrations built.
        Read once and remembered until a migration changes a table."""
        try:
            connection = cls.getConnection()
        except Exception:  # noqa: BLE001  (no database configured: no columns)
            return {}
        key = (id(connection), cls.getTable())
        if key not in _columnCache:
            try:
                types = connection.getSchemaBuilder().getColumnTypes(cls.getTable())
            except Exception:  # noqa: BLE001  (the table does not exist yet)
                return {}
            if not types:
                return {}
            _columnCache[key] = types
        return _columnCache[key]

    @classmethod
    def columns(cls) -> list[str]:
        """The table's column names: Post.columns() is ['id', 'title', 'body', ...]."""
        return list(cls.columnTypes())

    @classmethod
    def declaresMassAssignment(cls) -> bool:
        """True when the model, or a parent of it, sets fillable or guarded itself."""
        return any("fillable" in vars(klass) or "guarded" in vars(klass)
                   for klass in cls.__mro__ if klass is not Model and issubclass(klass, Model))

    @classmethod
    def usesTableColumns(cls) -> bool:
        """With no fillable or guarded on the model, mass assignment follows the table's columns."""
        return not cls.declaresMassAssignment() and bool(cls.columns())

    @classmethod
    def protectedColumns(cls) -> set[str]:
        """Never mass assigned from the table: the primary key and the timestamps the model keeps."""
        return {column for column in (cls.primaryKey, cls.CREATED_AT, cls.UPDATED_AT, cls.DELETED_AT) if column}

    @classmethod
    def getCasts(cls) -> dict[str, str]:
        """The casts written on the model. A model that takes its columns from its table (no fillable
        or guarded) also gets casts read from the column types: a boolean column reads as True or
        False, a date column as a date, a datetime column as a datetime. Casts written here win."""
        if cls.declaresMassAssignment():
            return cls.casts
        types = cls.columnTypes()
        if not types:
            return cls.casts
        key = (cls, id(types))
        if key not in _castCache:
            inferred = {column: cast for column, columnType in types.items()
                        if (cast := _castForColumnType(columnType))}
            _castCache[key] = {**inferred, **cls.casts}
        return _castCache[key]

    # Dirty tracking ----------------------------------------------------------

    def getDirty(this) -> dict[str, Any]:
        return {key: value for key, value in this.attributes.items() if key not in this.original or this.original[key] != value}

    def isDirty(this, *keys: str) -> bool:
        dirty = this.getDirty()
        if not keys:
            return bool(dirty)
        return any(key in dirty for key in keys)

    def isClean(this, *keys: str) -> bool:
        return not this.isDirty(*keys)

    def wasChanged(this, *keys: str) -> bool:
        changed = this.__dict__.get("_changes", {})
        return bool(changed) if not keys else any(key in changed for key in keys)

    def getChanges(this) -> dict[str, Any]:
        return dict(this.__dict__.get("_changes", {}))

    def syncOriginal(this) -> "Model":
        object.__setattr__(this, "original", dict(this.attributes))
        return this

    # Keys ------------------------------------------------------------------

    def getKey(this) -> Any:
        return this.attributes.get(this.primaryKey)

    def getRouteKey(this) -> Any:
        return this.getAttribute(this.getRouteKeyName())

    @classmethod
    def getRouteKeyName(cls) -> str:
        return cls.primaryKey

    @classmethod
    def resolveRouteBinding(cls, value: Any, field: str | None = None) -> "Model | None":
        return cls.query().where(cls.qualifyColumn(field or cls.getRouteKeyName()), "=", value).first()

    # Persistence -----------------------------------------------------------

    def save(this) -> bool:
        if this._fireEvent("saving") is False:
            return False
        if this.exists:
            saved = this._performUpdate()
        else:
            saved = this._performInsert()
        if saved:
            this._fireEvent("saved")
            this.syncOriginal()
        return saved

    def saveQuietly(this) -> bool:
        listeners = type(this)._listeners
        type(this)._listeners = {}
        try:
            return this.save()
        finally:
            type(this)._listeners = listeners

    def _performInsert(this) -> bool:
        if this._fireEvent("creating") is False:
            return False
        if this.timestamps:
            stamp = now().strftime(this.dateFormat)
            if this.CREATED_AT and this.CREATED_AT not in this.attributes:
                this.attributes[this.CREATED_AT] = stamp
            if this.UPDATED_AT and this.UPDATED_AT not in this.attributes:
                this.attributes[this.UPDATED_AT] = stamp
        query = this._newQueryWithoutScopes().query
        if this.incrementing and this.attributes.get(this.primaryKey) is None:
            values = {key: value for key, value in this.attributes.items() if key != this.primaryKey}
            this.attributes[this.primaryKey] = query.insertGetId(values, this.primaryKey)
        else:
            query.insert(dict(this.attributes))
        object.__setattr__(this, "exists", True)
        object.__setattr__(this, "wasRecentlyCreated", True)
        object.__setattr__(this, "_changes", dict(this.attributes))
        this._fireEvent("created")
        return True

    def _performUpdate(this) -> bool:
        dirty = this.getDirty()
        if not dirty:
            return True
        if this._fireEvent("updating") is False:
            return False
        if this.timestamps and this.UPDATED_AT and this.UPDATED_AT not in dirty:
            this.attributes[this.UPDATED_AT] = now().strftime(this.dateFormat)
            dirty = this.getDirty()
        this._newQueryWithoutScopes().query.where(this.primaryKey, "=", this._originalKey()).update(dirty)
        object.__setattr__(this, "_changes", dirty)
        this._fireEvent("updated")
        return True

    def _originalKey(this) -> Any:
        return this.original.get(this.primaryKey, this.getKey())

    def _newQueryWithoutScopes(this) -> EloquentBuilder:
        return EloquentBuilder(type(this).getConnection().table(type(this).getTable()), type(this)).withoutGlobalScope("softDeletes")

    def update(this, attributes: dict[str, Any] | None = None) -> bool:
        if not this.exists:
            return False
        this.fill(attributes or {})
        return this.save()

    def increment(this, column: str, amount: int | float = 1, extra: dict | None = None) -> int:
        affected = this._newQueryWithoutScopes().query.where(this.primaryKey, "=", this.getKey()).increment(column, amount, extra)
        this.attributes[column] = (this.attributes.get(column) or 0) + amount
        for key, value in (extra or {}).items():
            this.attributes[key] = value
        this.syncOriginal()
        return affected

    def decrement(this, column: str, amount: int | float = 1, extra: dict | None = None) -> int:
        return this.increment(column, -amount, extra)

    def touch(this) -> bool:
        if not this.timestamps or not this.UPDATED_AT:
            return False
        this.attributes[this.UPDATED_AT] = now().strftime(this.dateFormat)
        return this.save()

    def delete(this) -> bool | None:
        if not this.exists:
            return None
        if this._fireEvent("deleting") is False:
            return False
        if this.usesSoftDeletes():
            this.attributes[this.DELETED_AT] = now().strftime(this.dateFormat)
            if this.timestamps and this.UPDATED_AT:
                this.attributes[this.UPDATED_AT] = this.attributes[this.DELETED_AT]
            this._newQueryWithoutScopes().query.where(this.primaryKey, "=", this.getKey()).update(this.getDirty())
            this.syncOriginal()
        else:
            this._newQueryWithoutScopes().query.where(this.primaryKey, "=", this.getKey()).delete()
            object.__setattr__(this, "exists", False)
        this._fireEvent("deleted")
        return True

    def forceDelete(this) -> bool | None:
        if not this.exists:
            return None
        this._fireEvent("forceDeleting")
        this._newQueryWithoutScopes().query.where(this.primaryKey, "=", this.getKey()).delete()
        object.__setattr__(this, "exists", False)
        this._fireEvent("forceDeleted")
        return True

    def restore(this) -> bool:
        if not this.usesSoftDeletes():
            return False
        if this._fireEvent("restoring") is False:
            return False
        this.attributes[this.DELETED_AT] = None
        saved = this.save()
        this._fireEvent("restored")
        return saved

    def trashed(this) -> bool:
        return this.usesSoftDeletes() and this.attributes.get(this.DELETED_AT) is not None

    def fresh(this, *relations: str) -> "Model | None":
        if not this.exists:
            return None
        query = this._newQueryWithoutScopes().where(this.primaryKey, "=", this.getKey())
        if relations:
            query.with_(*relations)
        return query.first()

    def refresh(this) -> "Model":
        fresh = this.fresh()
        if fresh is not None:
            object.__setattr__(this, "attributes", dict(fresh.attributes))
            object.__setattr__(this, "relations", {})
            this.syncOriginal()
        return this

    def replicate(this, exclude: Iterable[str] = ()) -> "Model":
        skipped = set(exclude) | {this.primaryKey, this.CREATED_AT, this.UPDATED_AT, this.DELETED_AT}
        copy = type(this)()
        copy.forceFill({key: value for key, value in this.attributes.items() if key not in skipped})
        return copy

    def is_(this, other: Any) -> bool:
        """Laravel's is(); `is` is a Python keyword."""
        return other is not None and type(other) is type(this) and other.getKey() == this.getKey()

    def isNot(this, other: Any) -> bool:
        return not this.is_(other)

    # Relationships -----------------------------------------------------------

    def _relationValue(this, name: str) -> Any:
        if name in this.relations:
            return this.relations[name]
        relation = type(this)._relationDeclarations[name].bind(this)
        value = relation.getResults()
        this.setRelation(name, value)
        return this.relations[name]

    def relation(this, name: str) -> Relation:
        """The relationship object itself: post.relation('comments').create({...})."""
        declaration = type(this)._relationDeclarations.get(name)
        if declaration is None:
            from venomorm.exceptions import RelationNotFound

            raise RelationNotFound(type(this).__name__, name)
        return declaration.bind(this)

    def setRelation(this, name: str, value: Any) -> "Model":
        declaration = type(this)._relationDeclarations.get(name)
        if declaration is not None and isinstance(value, Model):
            value.__dict__["_loadedVia"] = (declaration.bind(this), this, name)
        elif declaration is not None and isinstance(value, Collection):
            value = _RelatedCollection(value, declaration.bind(this), this, name)
        this.relations[name] = value
        return this

    def unsetRelation(this, name: str) -> "Model":
        this.relations.pop(name, None)
        return this

    def relationLoaded(this, name: str) -> bool:
        return name in this.relations

    def getRelations(this) -> dict[str, Any]:
        return dict(this.relations)

    def load(this, *relations: Any) -> "Model":
        builder = type(this).query().with_(*relations)
        builder.eagerLoadRelations(Collection([this]))
        return this

    def loadMissing(this, *relations: str) -> "Model":
        missing = [name for name in relations if not this.relationLoaded(name.split(".")[0])]
        return this.load(*missing) if missing else this

    def loadCount(this, *relations: str) -> "Model":
        counted = type(this).query().withCount(*relations).where(this.primaryKey, "=", this.getKey()).first()
        for name in relations:
            alias = f"{name}_count"
            this.attributes[alias] = counted.attributes.get(alias) if counted else 0
        return this

    # Serialisation -----------------------------------------------------------

    def toDict(this) -> dict[str, Any]:
        data: dict[str, Any] = {}
        for key, value in this.attributes.items():
            if this.visible and key not in this.visible:
                continue
            if key in this.hidden:
                continue
            data[key] = _serialisable(this._castAttribute(key, value))
        for key in this.appends:
            data[key] = _serialisable(this.getAttribute(key))
        for name, value in this.relations.items():
            if name in this.hidden:
                continue
            if value is None:
                data[name] = None
            elif isinstance(value, Collection):
                data[name] = value.toDict()
            elif hasattr(value, "toDict"):
                data[name] = value.toDict()
            else:
                data[name] = value
        if this.pivot is not None:
            data["pivot"] = this.pivot.toDict()
        return data

    def toArray(this) -> dict[str, Any]:
        return this.toDict()

    def toJson(this, **options: Any) -> str:
        return json.dumps(this.toDict(), default=str, **options)

    def only(this, *keys: str) -> dict[str, Any]:
        return {key: this.getAttribute(key) for key in keys}

    def makeHidden(this, *keys: str) -> "Model":
        object.__setattr__(this, "hidden", list(this.hidden) + list(keys))
        return this

    def makeVisible(this, *keys: str) -> "Model":
        object.__setattr__(this, "hidden", [key for key in this.hidden if key not in keys])
        return this

    def __eq__(this, other: Any) -> bool:
        return isinstance(other, Model) and this.is_(other) and (this.getKey() is not None or this.attributes == other.attributes)

    def __hash__(this) -> int:
        return hash((type(this).__name__, this.getKey()))

    def __repr__(this) -> str:
        return f"{type(this).__name__}({this.toDict()!r})"

    # Events --------------------------------------------------------------------

    def _fireEvent(this, event: str) -> Any:
        for listener in type(this)._listeners.get(event, []):
            if listener(this) is False:
                return False
        hook = getattr(this, "on" + event[:1].upper() + event[1:], None)
        if callable(hook) and hook() is False:
            return False
        return True


class _RelatedCollection(Collection):
    """A Collection that remembers the relationship it came from, so `post.comments()` works."""

    def __init__(this, items: Iterable[Any], relation: Relation, parent: "Model", name: str) -> None:
        super().__init__(items)
        this.relation = relation
        this.parent = parent
        this.name = name

    def __call__(this) -> Relation:
        this.parent.unsetRelation(this.name)
        return this.relation


def _plainForDatabase(value: Any, dateFormat: str) -> Any:
    if isinstance(value, datetime.datetime):
        return value.strftime(dateFormat)
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)
    if isinstance(value, Model):
        return value.getKey()
    return value


def _serialisable(value: Any) -> Any:
    if isinstance(value, datetime.datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%S")
    if isinstance(value, datetime.date):
        return value.isoformat()
    return value


# Make a model with no results raise the right thing when iterated by mistake
ModelNotFound.__module__ = "venomorm"


_columnCache: dict[tuple[int, str], dict[str, str]] = {}
_castCache: dict[tuple[type, int], dict[str, str]] = {}


def flushColumnCache() -> None:
    """Forget the columns read so far; the schema builder calls this after every change."""
    _columnCache.clear()
    _castCache.clear()


def _castForColumnType(columnType: str) -> str | None:
    if columnType in ("boolean", "bool", "tinyint(1)"):
        return "boolean"
    if columnType in ("json", "jsonb"):
        return "array"
    if columnType == "date":
        return "date"
    if columnType.startswith(("datetime", "timestamp")):
        return "datetime"
    return None
