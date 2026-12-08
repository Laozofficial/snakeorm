"""Relationships, declared on a model as class attributes:

    class Post(Model):
        author   = BelongsTo('User')
        comments = HasMany('Comment')
        tags     = BelongsToMany('Tag').withTimestamps()

Reading `post.comments` runs the query once and caches the Collection on the
instance. Calling `post.comments()` returns the relationship itself, for
`post.comments().where(...)` or `post.comments().create(...)`. Related models can
be named by string so files do not need to import each other in a circle.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from snakeorm.casts import now
from snakeorm.collection import Collection
from snakeorm.support import snake

if TYPE_CHECKING:
    from snakeorm.eloquent import EloquentBuilder
    from snakeorm.model import Model


class RelationDeclaration:
    """The class attribute. Builds a Relation bound to one parent instance on demand."""

    relationClass: type["Relation"]

    def __init__(this, related: Any, **options: Any) -> None:
        this.related = related
        this.options = options
        this.name: str | None = None
        this.pivotColumns: list[str] = []
        this.pivotTimestamps = False

    def __set_name__(this, owner: type, name: str) -> None:
        this.name = name

    def __get__(this, instance: "Model | None", owner: type) -> Any:
        if instance is None:
            return this
        return instance._relationValue(this.name)

    def __set__(this, instance: "Model", value: Any) -> None:
        instance.setRelation(this.name, value)

    def resolveRelated(this) -> type["Model"]:
        from snakeorm.model import Model

        if isinstance(this.related, str):
            return Model._resolveModelName(this.related)
        return this.related

    def bind(this, parent: "Model", parentClass: type["Model"] | None = None) -> "Relation":
        relation = this.relationClass(this, parent, parentClass or type(parent))
        return relation

    # Chainable declaration options, as in Laravel

    def withPivot(this, *columns: str) -> "RelationDeclaration":
        this.pivotColumns += list(columns)
        return this

    def withTimestamps(this) -> "RelationDeclaration":
        this.pivotTimestamps = True
        return this

    def withDefault(this, attributes: dict | Callable | bool = True) -> "RelationDeclaration":
        this.options["default"] = attributes
        return this


class Relation:
    """Base: a query against the related model constrained by one parent."""

    def __init__(this, declaration: RelationDeclaration, parent: "Model", parentClass: type["Model"]) -> None:
        this.declaration = declaration
        this.parent = parent
        this.parentClass = parentClass
        this.relatedClass = declaration.resolveRelated()
        this.query: EloquentBuilder = this.relatedClass.query()
        this.addConstraints()

    # Each kind fills these in

    def addConstraints(this) -> None:
        raise NotImplementedError

    def addEagerConstraints(this, models: Collection) -> None:
        raise NotImplementedError

    def match(this, models: Collection, results: Collection, name: str) -> None:
        raise NotImplementedError

    def getResults(this) -> Any:
        raise NotImplementedError

    def existenceQuery(this, parentClass: type["Model"]) -> "EloquentBuilder":
        raise NotImplementedError

    def defaultValue(this) -> Any:
        return None

    # Shared machinery

    def eagerLoad(this, models: Collection, name: str, constraint: Callable | None, nested: dict) -> None:
        this.addEagerConstraints(models)
        if constraint is not None:
            constraint(this.query)
        if nested:
            this.query.with_(nested)
        results = this.query.get()
        this.match(models, results, name)

    def get(this, *columns: Any) -> Collection:
        return this.query.get(*columns)

    def getQuery(this) -> "EloquentBuilder":
        return this.query

    def getRelated(this) -> type["Model"]:
        return this.relatedClass

    def __getattr__(this, name: str) -> Any:
        target = getattr(this.query, name)
        if not callable(target):
            return target

        def forward(*arguments: Any, **keywordArguments: Any) -> Any:
            result = target(*arguments, **keywordArguments)
            return this if result is this.query else result
        return forward

    def __repr__(this) -> str:
        return f"<{type(this).__name__} {this.parentClass.__name__}.{this.declaration.name} -> {this.relatedClass.__name__}>"


def _keysOf(models: Collection, key: str) -> list[Any]:
    seen: list[Any] = []
    for model in models:
        value = model.getAttribute(key)
        if value is not None and value not in seen:
            seen.append(value)
    return seen


class HasOneOrMany(Relation):
    def foreignKey(this) -> str:
        return this.declaration.options.get("foreignKey") or f"{snake(this.parentClass.__name__)}_id"

    def localKey(this) -> str:
        return this.declaration.options.get("localKey") or this.parentClass.primaryKey

    def addConstraints(this) -> None:
        if this.parent is not None:
            this.query.where(this.relatedClass.qualifyColumn(this.foreignKey()), "=", this.parent.getAttribute(this.localKey()))
            this.query.whereNotNull(this.relatedClass.qualifyColumn(this.foreignKey()))

    def addEagerConstraints(this, models: Collection) -> None:
        this.query.query.wheres = []
        this.query.query.bindings["where"] = []
        this.query.whereIn(this.relatedClass.qualifyColumn(this.foreignKey()), _keysOf(models, this.localKey()))

    def existenceQuery(this, parentClass: type["Model"]) -> "EloquentBuilder":
        query = this.relatedClass.query()
        query.whereColumn(this.relatedClass.qualifyColumn(this.foreignKey()), "=", parentClass.qualifyColumn(this.localKey()))
        return query

    def _groupResults(this, results: Collection) -> dict[Any, Collection]:
        grouped: dict[Any, Collection] = {}
        for related in results:
            grouped.setdefault(related.getAttribute(this.foreignKey()), Collection()).append(related)
        return grouped

    # Writing through the relation

    def make(this, attributes: dict | None = None) -> "Model":
        instance = this.relatedClass(attributes or {})
        instance.setAttribute(this.foreignKey(), this.parent.getAttribute(this.localKey()))
        return instance

    def create(this, attributes: dict | None = None) -> "Model":
        instance = this.make(attributes)
        instance.save()
        return instance

    def createMany(this, records: list[dict]) -> Collection:
        return Collection([this.create(record) for record in records])

    def save(this, model: "Model") -> "Model":
        model.setAttribute(this.foreignKey(), this.parent.getAttribute(this.localKey()))
        model.save()
        return model

    def saveMany(this, models: list["Model"]) -> Collection:
        return Collection([this.save(model) for model in models])

    def firstOrCreate(this, attributes: dict, values: dict | None = None) -> "Model":
        found = this.query.clone().where(attributes).first()
        return found if found is not None else this.create({**attributes, **(values or {})})

    def updateOrCreate(this, attributes: dict, values: dict | None = None) -> "Model":
        found = this.query.clone().where(attributes).first()
        if found is None:
            return this.create({**attributes, **(values or {})})
        found.fill(values or {}).save()
        return found


class HasManyRelation(HasOneOrMany):
    def getResults(this) -> Collection:
        return this.query.get()

    def match(this, models: Collection, results: Collection, name: str) -> None:
        grouped = this._groupResults(results)
        for model in models:
            model.setRelation(name, grouped.get(model.getAttribute(this.localKey()), Collection()))

    def defaultValue(this) -> Collection:
        return Collection()


class HasOneRelation(HasOneOrMany):
    def getResults(this) -> Any:
        return this.query.first() or this._default()

    def match(this, models: Collection, results: Collection, name: str) -> None:
        grouped = this._groupResults(results)
        for model in models:
            matches = grouped.get(model.getAttribute(this.localKey()))
            model.setRelation(name, matches[0] if matches else this._default())

    def _default(this) -> Any:
        default = this.declaration.options.get("default")
        if not default:
            return None
        instance = this.relatedClass({} if default is True else (default(this.parent) if callable(default) else dict(default)))
        return instance


class BelongsToRelation(Relation):
    def foreignKey(this) -> str:
        return this.declaration.options.get("foreignKey") or f"{snake(this.declaration.name or this.relatedClass.__name__)}_id"

    def ownerKey(this) -> str:
        return this.declaration.options.get("ownerKey") or this.relatedClass.primaryKey

    def addConstraints(this) -> None:
        if this.parent is not None:
            this.query.where(this.relatedClass.qualifyColumn(this.ownerKey()), "=", this.parent.getAttribute(this.foreignKey()))

    def addEagerConstraints(this, models: Collection) -> None:
        this.query.query.wheres = []
        this.query.query.bindings["where"] = []
        this.query.whereIn(this.relatedClass.qualifyColumn(this.ownerKey()), _keysOf(models, this.foreignKey()))

    def existenceQuery(this, parentClass: type["Model"]) -> "EloquentBuilder":
        query = this.relatedClass.query()
        query.whereColumn(this.relatedClass.qualifyColumn(this.ownerKey()), "=", parentClass.qualifyColumn(this.foreignKey()))
        return query

    def getResults(this) -> Any:
        if this.parent.getAttribute(this.foreignKey()) is None:
            return this._default()
        return this.query.first() or this._default()

    def match(this, models: Collection, results: Collection, name: str) -> None:
        byKey = {related.getAttribute(this.ownerKey()): related for related in results}
        for model in models:
            model.setRelation(name, byKey.get(model.getAttribute(this.foreignKey()), this._default()))

    def _default(this) -> Any:
        default = this.declaration.options.get("default")
        if not default:
            return None
        return this.relatedClass({} if default is True else (default(this.parent) if callable(default) else dict(default)))

    def associate(this, model: "Model | Any") -> "Model":
        key = model.getAttribute(this.ownerKey()) if hasattr(model, "getAttribute") else model
        this.parent.setAttribute(this.foreignKey(), key)
        if hasattr(model, "getAttribute"):
            this.parent.setRelation(this.declaration.name, model)
        return this.parent

    def dissociate(this) -> "Model":
        this.parent.setAttribute(this.foreignKey(), None)
        this.parent.setRelation(this.declaration.name, None)
        return this.parent


class Pivot:
    """The row from the pivot table, reachable as `tag.pivot`."""

    def __init__(this, attributes: dict[str, Any]) -> None:
        this.attributes = attributes

    def __getattr__(this, name: str) -> Any:
        try:
            return this.attributes[name]
        except KeyError as missing:
            raise AttributeError(name) from missing

    def toDict(this) -> dict[str, Any]:
        return dict(this.attributes)

    def __repr__(this) -> str:
        return f"Pivot({this.attributes!r})"


class BelongsToManyRelation(Relation):
    def table(this) -> str:
        if this.declaration.options.get("table"):
            return this.declaration.options["table"]
        names = sorted([snake(this.parentClass.__name__), snake(this.relatedClass.__name__)])
        return "_".join(names)

    def foreignPivotKey(this) -> str:
        return this.declaration.options.get("foreignPivotKey") or f"{snake(this.parentClass.__name__)}_id"

    def relatedPivotKey(this) -> str:
        return this.declaration.options.get("relatedPivotKey") or f"{snake(this.relatedClass.__name__)}_id"

    def parentKey(this) -> str:
        return this.declaration.options.get("parentKey") or this.parentClass.primaryKey

    def relatedKey(this) -> str:
        return this.declaration.options.get("relatedKey") or this.relatedClass.primaryKey

    def pivotColumns(this) -> list[str]:
        columns = [this.foreignPivotKey(), this.relatedPivotKey()] + list(this.declaration.pivotColumns)
        if this.declaration.pivotTimestamps:
            columns += ["created_at", "updated_at"]
        return list(dict.fromkeys(columns))

    def _selectWithPivot(this) -> None:
        relatedTable = this.relatedClass.getTable()
        pivotTable = this.table()
        this.query.query.columns = [f"{relatedTable}.*"] + [f"{pivotTable}.{column} as pivot_{column}" for column in this.pivotColumns()]

    def addConstraints(this) -> None:
        this.query.join(this.table(), this.relatedClass.qualifyColumn(this.relatedKey()), "=", f"{this.table()}.{this.relatedPivotKey()}")
        this._selectWithPivot()
        if this.parent is not None:
            this.query.where(f"{this.table()}.{this.foreignPivotKey()}", "=", this.parent.getAttribute(this.parentKey()))

    def addEagerConstraints(this, models: Collection) -> None:
        this.query.query.wheres = []
        this.query.query.bindings["where"] = []
        this.query.whereIn(f"{this.table()}.{this.foreignPivotKey()}", _keysOf(models, this.parentKey()))

    def existenceQuery(this, parentClass: type["Model"]) -> "EloquentBuilder":
        query = this.relatedClass.query()
        query.join(this.table(), this.relatedClass.qualifyColumn(this.relatedKey()), "=", f"{this.table()}.{this.relatedPivotKey()}")
        query.whereColumn(f"{this.table()}.{this.foreignPivotKey()}", "=", parentClass.qualifyColumn(this.parentKey()))
        return query

    def _hydratePivot(this, results: Collection) -> Collection:
        for related in results:
            pivotAttributes = {}
            for key in list(related.attributes.keys()):
                if key.startswith("pivot_"):
                    pivotAttributes[key[6:]] = related.attributes.pop(key)
            related.pivot = Pivot(pivotAttributes)
        return results

    def get(this, *columns: Any) -> Collection:
        return this._hydratePivot(this.query.get(*columns))

    def getResults(this) -> Collection:
        return this.get()

    def eagerLoad(this, models: Collection, name: str, constraint: Callable | None, nested: dict) -> None:
        this.addEagerConstraints(models)
        if constraint is not None:
            constraint(this.query)
        if nested:
            this.query.with_(nested)
        this.match(models, this.get(), name)

    def match(this, models: Collection, results: Collection, name: str) -> None:
        grouped: dict[Any, Collection] = {}
        for related in results:
            grouped.setdefault(related.pivot.attributes.get(this.foreignPivotKey()), Collection()).append(related)
        for model in models:
            model.setRelation(name, grouped.get(model.getAttribute(this.parentKey()), Collection()))

    def defaultValue(this) -> Collection:
        return Collection()

    # Pivot writes

    def _pivotQuery(this):
        return this.relatedClass.getConnection().table(this.table()).where(this.foreignPivotKey(), this.parent.getAttribute(this.parentKey()))

    def _idsFrom(this, ids: Any) -> dict[Any, dict]:
        if hasattr(ids, "getKey"):
            return {ids.getKey(): {}}
        if isinstance(ids, dict):
            return {key: dict(value) for key, value in ids.items()}
        result: dict[Any, dict] = {}
        for item in (ids if isinstance(ids, (list, tuple, set, Collection)) else [ids]):
            result[item.getKey() if hasattr(item, "getKey") else item] = {}
        return result

    def attach(this, ids: Any, attributes: dict | None = None) -> None:
        rows = []
        stamp = now().strftime("%Y-%m-%d %H:%M:%S")
        for relatedId, extra in this._idsFrom(ids).items():
            row = {this.foreignPivotKey(): this.parent.getAttribute(this.parentKey()), this.relatedPivotKey(): relatedId,
                   **(attributes or {}), **extra}
            if this.declaration.pivotTimestamps:
                row.setdefault("created_at", stamp)
                row.setdefault("updated_at", stamp)
            rows.append(row)
        if rows:
            this.relatedClass.getConnection().table(this.table()).insert(rows)

    def detach(this, ids: Any = None) -> int:
        query = this._pivotQuery()
        if ids is not None:
            query.whereIn(this.relatedPivotKey(), list(this._idsFrom(ids).keys()))
        return query.delete()

    def sync(this, ids: Any, detaching: bool = True) -> dict[str, list]:
        wanted = this._idsFrom(ids)
        current = set(this._pivotQuery().pluck(this.relatedPivotKey()))
        changes: dict[str, list] = {"attached": [], "detached": [], "updated": []}
        toDetach = [relatedId for relatedId in current if relatedId not in wanted]
        if detaching and toDetach:
            this.detach(toDetach)
            changes["detached"] = toDetach
        for relatedId, extra in wanted.items():
            if relatedId not in current:
                this.attach({relatedId: extra})
                changes["attached"].append(relatedId)
            elif extra:
                this._pivotQuery().where(this.relatedPivotKey(), relatedId).update(extra)
                changes["updated"].append(relatedId)
        return changes

    def syncWithoutDetaching(this, ids: Any) -> dict[str, list]:
        return this.sync(ids, detaching=False)

    def toggle(this, ids: Any) -> dict[str, list]:
        wanted = this._idsFrom(ids)
        current = set(this._pivotQuery().pluck(this.relatedPivotKey()))
        changes: dict[str, list] = {"attached": [], "detached": []}
        for relatedId, extra in wanted.items():
            if relatedId in current:
                this.detach(relatedId)
                changes["detached"].append(relatedId)
            else:
                this.attach({relatedId: extra})
                changes["attached"].append(relatedId)
        return changes

    def updateExistingPivot(this, relatedId: Any, attributes: dict) -> int:
        return this._pivotQuery().where(this.relatedPivotKey(), relatedId).update(attributes)

    def create(this, attributes: dict | None = None, pivot: dict | None = None) -> "Model":
        instance = this.relatedClass.create(attributes or {})
        this.attach(instance.getKey(), pivot)
        return instance

    def save(this, model: "Model", pivot: dict | None = None) -> "Model":
        model.save()
        this.attach(model.getKey(), pivot)
        return model


class HasOne(RelationDeclaration):
    relationClass = HasOneRelation


class HasMany(RelationDeclaration):
    relationClass = HasManyRelation


class BelongsTo(RelationDeclaration):
    relationClass = BelongsToRelation


class BelongsToMany(RelationDeclaration):
    relationClass = BelongsToManyRelation
