"""The model query builder: the query builder plus hydration, scopes, eager loading.

    Post.where('published', True).with_('author').latest().paginate(15)

Every method the plain query builder has is available here. Reading methods
return Model instances instead of dict rows. Anything not defined on this
class is forwarded to the underlying query builder, and the chain continues.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Iterable

from venomorm.collection import Collection
from venomorm.exceptions import ModelNotFound, RelationNotFound
from venomorm.pagination import LengthAwarePaginator, Paginator
from venomorm.query.builder import Builder
from venomorm.support import snake

if TYPE_CHECKING:
    from venomorm.model import Model

PASS_THROUGH = {
    "toSql", "toRawSql", "getBindings", "dump", "exists", "doesntExist", "count", "sum", "avg", "average", "max", "min",
    "insert", "insertGetId", "insertOrIgnore", "upsert", "increment", "decrement", "truncate", "value", "pluck",
}


class EloquentBuilder:
    def __init__(this, query: Builder, modelClass: type["Model"]) -> None:
        this.query = query
        this.modelClass = modelClass
        this.eagerLoad: dict[str, Callable | None] = {}
        this.withoutGlobalScopes: set[str] = set()
        this.query.rowProcessor = this.hydrate

    # Forwarding ------------------------------------------------------------

    def __getattr__(this, name: str) -> Any:
        scopeMethod = this.modelClass._findScope(name)
        if scopeMethod is not None:
            def applyScope(*arguments: Any, **keywordArguments: Any) -> "EloquentBuilder":
                result = scopeMethod(this, *arguments, **keywordArguments)
                return result if isinstance(result, EloquentBuilder) else this
            return applyScope
        target = getattr(this.query, name, None)
        if target is None:
            raise AttributeError(f"{this.modelClass.__name__} query has no method or scope named \"{name}\".")
        if not callable(target):
            return target
        if name in PASS_THROUGH:
            return target

        def forward(*arguments: Any, **keywordArguments: Any) -> Any:
            result = target(*arguments, **keywordArguments)
            return this if result is this.query else result
        return forward

    def getQuery(this) -> Builder:
        return this.query

    def getModel(this) -> type["Model"]:
        return this.modelClass

    def newModelInstance(this, attributes: dict | None = None) -> "Model":
        return this.modelClass(attributes or {})

    # Hydration -------------------------------------------------------------

    def hydrate(this, rows: list[dict[str, Any]]) -> Collection:
        models = Collection([this.modelClass._fromRow(row) for row in rows])
        if models and this.eagerLoad:
            this.eagerLoadRelations(models)
        return models

    def eagerLoadRelations(this, models: Collection) -> Collection:
        for name, constraint in this.eagerLoad.items():
            if "." in name:
                continue
            nested = {key.split(".", 1)[1]: value for key, value in this.eagerLoad.items() if key.startswith(name + ".")}
            this._eagerLoadRelation(models, name, constraint, nested)
        return models

    def _eagerLoadRelation(this, models: Collection, name: str, constraint: Callable | None, nested: dict) -> None:
        relation = this.modelClass._relationFor(name)
        if relation is None:
            raise RelationNotFound(this.modelClass.__name__, name)
        relation.eagerLoad(models, name, constraint, nested)

    # Eager loading ---------------------------------------------------------

    def with_(this, *relations: Any) -> "EloquentBuilder":
        for relation in relations:
            if isinstance(relation, dict):
                for name, constraint in relation.items():
                    this._addEager(name, constraint)
            elif isinstance(relation, (list, tuple)):
                this.with_(*relation)
            else:
                this._addEager(str(relation), None)
        return this

    def load(this, *relations: Any) -> "EloquentBuilder":
        return this.with_(*relations)

    def without(this, *relations: str) -> "EloquentBuilder":
        for name in relations:
            this.eagerLoad.pop(name, None)
        return this

    def _addEager(this, name: str, constraint: Callable | None) -> None:
        parts = name.split(".")
        for depth in range(1, len(parts) + 1):
            prefix = ".".join(parts[:depth])
            this.eagerLoad.setdefault(prefix, None)
        this.eagerLoad[name] = constraint

    def withCount(this, *relations: Any) -> "EloquentBuilder":
        from venomorm.connection import Expression

        if not this.query.columns:
            this.query.columns = [this.modelClass.getTable() + ".*"]
        for relation in relations:
            items = relation.items() if isinstance(relation, dict) else [(relation, None)]
            for name, constraint in items:
                alias = name
                if " as " in name:
                    name, alias = [part.strip() for part in name.split(" as ")]
                else:
                    alias = f"{snake(name)}_count"  # as Laravel names it: thickVolumes -> thick_volumes_count
                relationObject = this.modelClass._relationFor(name)
                if relationObject is None:
                    raise RelationNotFound(this.modelClass.__name__, name)
                related = relationObject.existenceQueryWithConstraints(this.modelClass)
                related._applyGlobalScopes()
                subquery = related.query
                subquery.columns = [Expression("count(*)")]
                if constraint is not None:
                    constraint(subquery)
                # An orderBy in the relationship means nothing to a count, and PostgreSQL refuses it.
                subquery.orders, subquery.bindings["order"] = [], []
                this.query.columns.append(Expression(f"({subquery.toSql()}) as {this.query.grammar.wrapValue(alias)}"))
                this.query.bindings["select"] += subquery.getBindings()
        return this

    # Relationship existence ------------------------------------------------

    def has(this, relation: str, operator: str = ">=", count: int = 1, boolean: str = "and",
            callback: Callable | None = None) -> "EloquentBuilder":
        relationObject = this.modelClass._relationFor(relation)
        if relationObject is None:
            raise RelationNotFound(this.modelClass.__name__, relation)
        subquery = relationObject.existenceQueryWithConstraints(this.modelClass)
        if callback is not None:
            callback(subquery)
        subquery._applyGlobalScopes()
        subquery.query.orders, subquery.query.bindings["order"] = [], []
        if operator == ">=" and count == 1:
            this.query.whereExists(subquery.query, boolean)
        elif operator == "<" and count == 1:
            this.query.whereNotExists(subquery.query, boolean)
        else:
            from venomorm.connection import Expression

            counting = subquery.query
            counting.columns = [Expression("count(*)")]
            this.query.whereRaw(f"({counting.toSql()}) {operator} ?", counting.getBindings() + [count], boolean)
        return this

    def orHas(this, relation: str, operator: str = ">=", count: int = 1) -> "EloquentBuilder":
        return this.has(relation, operator, count, "or")

    def doesntHave(this, relation: str, boolean: str = "and", callback: Callable | None = None) -> "EloquentBuilder":
        return this.has(relation, "<", 1, boolean, callback)

    def whereHas(this, relation: str, callback: Callable | None = None, operator: str = ">=", count: int = 1) -> "EloquentBuilder":
        return this.has(relation, operator, count, "and", callback)

    def orWhereHas(this, relation: str, callback: Callable | None = None, operator: str = ">=", count: int = 1) -> "EloquentBuilder":
        return this.has(relation, operator, count, "or", callback)

    def whereDoesntHave(this, relation: str, callback: Callable | None = None) -> "EloquentBuilder":
        return this.doesntHave(relation, "and", callback)

    def whereRelation(this, relation: str, column: str, operator: Any = None, value: Any = None) -> "EloquentBuilder":
        return this.whereHas(relation, lambda query: query.where(column, operator, value))

    # Global scopes ---------------------------------------------------------

    def withoutGlobalScope(this, name: str) -> "EloquentBuilder":
        this.withoutGlobalScopes.add(name)
        return this

    def withTrashed(this) -> "EloquentBuilder":
        return this.withoutGlobalScope("softDeletes")

    def onlyTrashed(this) -> "EloquentBuilder":
        this.withoutGlobalScope("softDeletes")
        return this.whereNotNull(this.modelClass.getQualifiedDeletedAtColumn())

    def withoutTrashed(this) -> "EloquentBuilder":
        this.withoutGlobalScopes.discard("softDeletes")
        return this

    def _applyGlobalScopes(this) -> None:
        if this.modelClass.usesSoftDeletes() and "softDeletes" not in this.withoutGlobalScopes:
            column = this.modelClass.getQualifiedDeletedAtColumn()
            if not any(where.get("column") == column and where["type"] == "Null" for where in this.query.wheres):
                this.query.whereNull(column)

    # Reading ---------------------------------------------------------------

    def get(this, *columns: Any) -> Collection:
        this._applyGlobalScopes()
        return this.query.get(*columns)

    def all(this, *columns: Any) -> Collection:
        return this.get(*columns)

    def first(this, *columns: Any) -> "Model | None":
        this._applyGlobalScopes()
        return this.query.first(*columns)

    def firstOrFail(this, *columns: Any) -> "Model":
        model = this.first(*columns)
        if model is None:
            raise ModelNotFound(this.modelClass.__name__)
        return model

    def firstOr(this, callback: Callable[[], Any] | Any, *columns: Any) -> Any:
        model = this.first(*columns)
        if model is not None:
            return model
        return callback() if callable(callback) else callback

    def find(this, key: Any, *columns: Any) -> Any:
        keyName = this.modelClass.getQualifiedKeyName()
        if isinstance(key, (list, tuple, set, Collection)):
            return this.whereIn(keyName, list(key)).get(*columns)
        return this.where(keyName, "=", key).first(*columns)

    def findMany(this, keys: Iterable[Any], *columns: Any) -> Collection:
        return this.whereIn(this.modelClass.getQualifiedKeyName(), list(keys)).get(*columns)

    def findOrFail(this, key: Any, *columns: Any) -> Any:
        result = this.find(key, *columns)
        if isinstance(key, (list, tuple, set)):
            if len(result) != len(set(key)):
                missing = [value for value in key if value not in {model.getKey() for model in result}]
                raise ModelNotFound(this.modelClass.__name__, missing)
            return result
        if result is None:
            raise ModelNotFound(this.modelClass.__name__, [key])
        return result

    def findOr(this, key: Any, callback: Callable[[], Any] | Any) -> Any:
        model = this.find(key)
        if model is not None:
            return model
        return callback() if callable(callback) else callback

    def firstWhere(this, column: Any, operator: Any = None, value: Any = None) -> "Model | None":
        return this.where(column, operator, value).first()

    def pluck(this, column: str, key: str | None = None) -> Collection:
        this._applyGlobalScopes()
        return this.query.pluck(column, key)

    def value(this, column: str) -> Any:
        this._applyGlobalScopes()
        return this.query.value(column)

    def count(this, column: str = "*") -> int:
        this._applyGlobalScopes()
        return this.query.count(column)

    def exists(this) -> bool:
        this._applyGlobalScopes()
        return this.query.exists()

    def doesntExist(this) -> bool:
        return not this.exists()

    def sum(this, column: str) -> Any:
        this._applyGlobalScopes()
        return this.query.sum(column)

    def avg(this, column: str) -> Any:
        this._applyGlobalScopes()
        return this.query.avg(column)

    def max(this, column: str) -> Any:
        this._applyGlobalScopes()
        return this.query.max(column)

    def min(this, column: str) -> Any:
        this._applyGlobalScopes()
        return this.query.min(column)

    def paginate(this, perPage: int | None = None, columns: Iterable[str] = ("*",), pageName: str = "page", page: int | None = None) -> LengthAwarePaginator:
        this._applyGlobalScopes()
        return this.query.paginate(perPage or this.modelClass.perPage, columns, pageName, page)

    def simplePaginate(this, perPage: int | None = None, columns: Iterable[str] = ("*",), pageName: str = "page", page: int | None = None) -> Paginator:
        this._applyGlobalScopes()
        return this.query.simplePaginate(perPage or this.modelClass.perPage, columns, pageName, page)

    def chunk(this, size: int, callback: Callable) -> bool:
        this._applyGlobalScopes()
        return this.query.chunk(size, callback)

    def each(this, callback: Callable, size: int = 1000) -> bool:
        this._applyGlobalScopes()
        return this.query.each(callback, size)

    def cursor(this) -> Iterable["Model"]:
        for model in this.get():
            yield model

    # Writing ---------------------------------------------------------------

    def create(this, attributes: dict[str, Any] | None = None) -> "Model":
        model = this.newModelInstance(attributes)
        model.save()
        return model

    def forceCreate(this, attributes: dict[str, Any]) -> "Model":
        model = this.newModelInstance()
        model.forceFill(attributes)
        model.save()
        return model

    def make(this, attributes: dict[str, Any] | None = None) -> "Model":
        return this.newModelInstance(attributes)

    def firstOrNew(this, attributes: dict[str, Any], values: dict[str, Any] | None = None) -> "Model":
        model = this.where(attributes).first()
        if model is not None:
            return model
        return this.newModelInstance({**attributes, **(values or {})})

    def firstOrCreate(this, attributes: dict[str, Any], values: dict[str, Any] | None = None) -> "Model":
        model = this.where(attributes).first()
        if model is not None:
            return model
        return this.create({**attributes, **(values or {})})

    def updateOrCreate(this, attributes: dict[str, Any], values: dict[str, Any] | None = None) -> "Model":
        model = this.firstOrNew(attributes)
        model.fill(values or {})
        model.save()
        return model

    def update(this, values: dict[str, Any]) -> int:
        this._applyGlobalScopes()
        if this.modelClass.timestamps and this.modelClass.UPDATED_AT and this.modelClass.UPDATED_AT not in values:
            from venomorm.casts import now

            values = {**values, this.modelClass.UPDATED_AT: now().strftime("%Y-%m-%d %H:%M:%S")}
        return this.query.update(this.modelClass._castForDatabase(values))

    def delete(this) -> int:
        this._applyGlobalScopes()
        if this.modelClass.usesSoftDeletes():
            from venomorm.casts import now

            return this.query.update({this.modelClass.DELETED_AT: now().strftime("%Y-%m-%d %H:%M:%S")})
        return this.query.delete()

    def forceDelete(this) -> int:
        return this.query.delete()

    def restore(this) -> int:
        this.withTrashed()
        return this.query.update({this.modelClass.DELETED_AT: None})

    # Copies ----------------------------------------------------------------

    def clone(this) -> "EloquentBuilder":
        duplicate = EloquentBuilder(this.query.clone(), this.modelClass)
        duplicate.eagerLoad = dict(this.eagerLoad)
        duplicate.withoutGlobalScopes = set(this.withoutGlobalScopes)
        return duplicate

    def __repr__(this) -> str:
        return f"<{this.modelClass.__name__}Query {this.query.toSql()} {this.query.getBindings()}>"
