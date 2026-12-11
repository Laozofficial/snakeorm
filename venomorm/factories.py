"""Model factories, Laravel's way.

    # database/factories/UserFactory.py
    class UserFactory(Factory):
        def definition(this):
            return {'name': fake().name(), 'email': fake().unique().safeEmail(), 'password': bcrypt('password')}

        def unverified(this):
            return this.state(lambda attributes: {'email_verified_at': None})

    User.factory().count(3).create()
    User.factory().unverified().make()
    Post.factory().for_(user).has(Comment.factory().count(2)).create()
    User.factory().sequence({'role': 'admin'}, {'role': 'editor'}).count(4).create()

fake() hands out Faker when it is installed and a small built-in generator otherwise; both answer
Laravel's camelCase names (firstName, safeEmail, numberBetween) as well as Faker's snake_case ones.
"""

from __future__ import annotations

import datetime
import importlib
import random
import re
import string
import uuid
from typing import Any, Callable, Iterable

from venomorm.casts import _asDateClass, now


class Sequence:
    """Cycles through its values, one per model made: Sequence({'role': 'admin'}, {'role': 'editor'})."""

    def __init__(this, *values: Any) -> None:
        this.values = list(values)
        this.index = 0
        this.count = len(values)

    def __call__(this, attributes: dict[str, Any] | None = None) -> Any:
        if not this.values:
            return {}
        value = this.values[this.index % len(this.values)]
        result = value(this) if callable(value) and not isinstance(value, dict) else value
        this.index += 1
        return result


class CrossJoinSequence(Sequence):
    def __init__(this, *sequences: Iterable[Any]) -> None:
        import itertools

        combined = [dict(item for part in combination for item in part.items()) for combination in itertools.product(*sequences)]
        super().__init__(*combined)


# Where factories and models are looked up by name, as Laravel's Factory::useNamespace() and
# guessModelNamesUsing() set them. A Venom app sets both from [tool.venom.paths].
_namespaces = {"factories": "database.factories", "models": "app.Models"}
_guessers: dict[str, Callable[..., Any] | None] = {"factory": None, "model": None}


class Factory:
    model: type | None = None
    count_: int | None = None

    @staticmethod
    def useNamespace(namespace: str) -> None:
        """The package factories live in: Factory.useNamespace('db.factories'). PostFactory for the
        Post model is then db.factories.PostFactory."""
        _namespaces["factories"] = namespace.strip(".")

    @staticmethod
    def useModelNamespace(namespace: str) -> None:
        """The package models live in, for a factory without `model = ...`: PostFactory builds
        <namespace>.Post. Default app.Models."""
        _namespaces["models"] = namespace.strip(".")

    @staticmethod
    def guessFactoryNamesUsing(callback: Callable[[str], Any] | None) -> None:
        """callback(modelName) returns the factory class, or its dotted path, for a model."""
        _guessers["factory"] = callback

    @staticmethod
    def guessModelNamesUsing(callback: Callable[["Factory"], Any] | None) -> None:
        """callback(factory) returns the model class, or its dotted path, for a factory without `model`."""
        _guessers["model"] = callback

    @staticmethod
    def namespaces() -> dict[str, str]:
        return dict(_namespaces)

    def __init__(this, count: int | None = None, states: list[Callable] | None = None, has: list[tuple] | None = None,
                 for_: list[tuple] | None = None, afterMaking: list[Callable] | None = None, afterCreating: list[Callable] | None = None,
                 connection: str | None = None, recycled: dict[type, list[Any]] | None = None) -> None:
        this.countValue = count
        this.states = list(states or [])
        this.hasList = list(has or [])
        this.forList = list(for_ or [])
        this.afterMakingCallbacks = list(afterMaking or [])
        this.afterCreatingCallbacks = list(afterCreating or [])
        this.connectionName = connection
        this.recycled = dict(recycled or {})
        this.fakerInstance = None

    # What a factory defines --------------------------------------------------------------------------

    def definition(this) -> dict[str, Any]:
        return {}

    def configure(this) -> "Factory":
        return this

    @classmethod
    def new(cls, attributes: dict[str, Any] | Callable | None = None) -> "Factory":
        factory = cls().configure()
        return factory.state(attributes) if attributes else factory

    @classmethod
    def times(cls, count: int) -> "Factory":
        return cls.new().count(count)

    @property
    def faker(this) -> Any:
        return fake()

    # Building up --------------------------------------------------------------------------------------

    def _copy(this, **changes: Any) -> "Factory":
        attributes = {"count": this.countValue, "states": this.states, "has": this.hasList, "for_": this.forList,
                      "afterMaking": this.afterMakingCallbacks, "afterCreating": this.afterCreatingCallbacks,
                      "connection": this.connectionName, "recycled": this.recycled}
        attributes.update(changes)
        copy = type(this)(**attributes)
        return copy

    def count(this, count: int | None) -> "Factory":
        return this._copy(count=count)

    def state(this, state: dict[str, Any] | Callable[[dict[str, Any]], dict[str, Any]] | None) -> "Factory":
        if state is None:
            return this
        callback = state if callable(state) else (lambda attributes, fixed=state: fixed)
        return this._copy(states=[*this.states, callback])

    def set(this, key: str, value: Any) -> "Factory":
        return this.state({key: value})

    def sequence(this, *values: Any) -> "Factory":
        return this.state(Sequence(*values))

    def forEachSequence(this, *values: Any) -> "Factory":
        return this.sequence(*values).count(len(values))

    def crossJoinSequence(this, *sequences: Iterable[Any]) -> "Factory":
        return this.state(CrossJoinSequence(*sequences))

    def has(this, factory: "Factory", relationship: str | None = None) -> "Factory":
        return this._copy(has=[*this.hasList, (factory, relationship)])

    def hasAttached(this, factory: Any, pivot: dict[str, Any] | Callable | None = None, relationship: str | None = None) -> "Factory":
        return this._copy(has=[*this.hasList, (factory, relationship, pivot or {})])

    def for_(this, factory: Any, relationship: str | None = None) -> "Factory":
        """Named for_ because `for` is a keyword: Post.factory().for_(user).create()."""
        return this._copy(for_=[*this.forList, (factory, relationship)])

    def recycle(this, models: Any) -> "Factory":
        recycled = {key: list(value) for key, value in this.recycled.items()}
        for model in (models if isinstance(models, (list, tuple)) else [models]):
            recycled.setdefault(type(model), []).append(model)
        return this._copy(recycled=recycled)

    def afterMaking(this, callback: Callable[[Any], Any]) -> "Factory":
        return this._copy(afterMaking=[*this.afterMakingCallbacks, callback])

    def afterCreating(this, callback: Callable[[Any], Any]) -> "Factory":
        return this._copy(afterCreating=[*this.afterCreatingCallbacks, callback])

    def connection(this, name: str) -> "Factory":
        return this._copy(connection=name)

    def __getattr__(this, name: str) -> Any:
        """has<Relation>(count, state) and for<Relation>(model_or_factory) magic, as in Laravel."""
        if name.startswith("has") and len(name) > 3 and name[3].isupper():
            relation = name[3].lower() + name[4:]

            def hasRelation(count: Any = 1, state: Any = None) -> "Factory":
                if isinstance(count, Factory):
                    return this.has(count, relation)
                related = this._relatedFactory(relation)
                return this.has(related.count(count).state(state), relation)

            return hasRelation
        if name.startswith("for") and len(name) > 3 and name[3].isupper():
            relation = name[3].lower() + name[4:]

            def forRelation(target: Any = None) -> "Factory":
                if target is None:
                    target = this._relatedFactory(relation, singular=True)
                return this.for_(target, relation)

            return forRelation
        raise AttributeError(f"{type(this).__name__} has no attribute {name}")

    def _relatedFactory(this, relation: str, singular: bool = False) -> "Factory":
        from venomorm.support import singular as toSingular

        modelName = relation[:1].upper() + relation[1:]
        if not singular:
            modelName = toSingular(modelName)
        return resolveFactory(modelName)

    # Making and creating ------------------------------------------------------------------------------

    def modelName(this) -> type:
        if this.model is not None:
            return this.model
        if _guessers["model"] is not None:
            return _importDotted(_guessers["model"](this))
        name = re.sub(r"Factory$", "", type(this).__name__)
        namespace = _namespaces["models"]
        try:
            # One file per model, as app/Models/Post.py
            return getattr(importlib.import_module(f"{namespace}.{name}"), name)
        except ModuleNotFoundError as error:
            if error.name != f"{namespace}.{name}":
                raise
        # Every model in one module or package, as models.py
        model = getattr(importlib.import_module(namespace), name, None)
        if model is None:
            raise LookupError(f"{type(this).__name__} has no `model = ...` and {namespace} has no {name}. "
                              f"Set model on the factory, or Factory.useModelNamespace() to where the models live.")
        return model

    def newModel(this, attributes: dict[str, Any]) -> Any:
        # Factories skip the fillable guard, as Laravel's do: a factory writes columns like
        # imageable_type that a form must never set
        model = this.modelName()()
        model.forceFill(attributes)
        if this.connectionName:
            model.setConnection(this.connectionName) if hasattr(model, "setConnection") else None
        return model

    def raw(this, attributes: dict[str, Any] | Callable | None = None, parent: Any = None) -> dict[str, Any] | list[dict[str, Any]]:
        if this.countValue is None:
            return this.state(attributes).getRawAttributes(parent)
        return [this.state(attributes).getRawAttributes(parent) for _ in range(this.countValue)]

    def getRawAttributes(this, parent: Any = None) -> dict[str, Any]:
        attributes = dict(this.definition())
        for state in this.states:
            attributes = {**attributes, **(state(attributes) or {})}
        attributes = this._withParents(attributes)
        return this._expand(attributes)

    def _expand(this, attributes: dict[str, Any]) -> dict[str, Any]:
        expanded = {}
        for key, value in attributes.items():
            if isinstance(value, Factory):
                value = value.create() if not isinstance(value.countValue, int) else value.create()
                value = getattr(value, "getKey", lambda: value)()
            elif callable(value) and not isinstance(value, type) and not hasattr(value, "save"):
                value = value(attributes)
            elif hasattr(value, "getKey") and hasattr(value, "exists"):
                value = value.getKey()
            expanded[key] = value
        return expanded

    def _withParents(this, attributes: dict[str, Any]) -> dict[str, Any]:
        for entry in this.forList:
            target, relation = entry
            parent = target.create() if isinstance(target, Factory) else target
            relationName = relation or _camel(type(parent).__name__)
            foreignKey = this._foreignKeyFor(relationName, parent)
            attributes[foreignKey] = parent.getKey() if hasattr(parent, "getKey") else parent
        return attributes

    def _foreignKeyFor(this, relationName: str, parent: Any) -> str:
        from venomorm.support import snake

        modelClass = this.modelName()
        declarations = getattr(modelClass, "_relationDeclarations", {})
        if relationName in declarations:
            relationObject = declarations[relationName].bind(modelClass(), modelClass)
            if hasattr(relationObject, "foreignKey"):
                return relationObject.foreignKey()
        return f"{snake(relationName)}_{getattr(parent, 'getKeyName', lambda: 'id')()}"

    def makeOne(this, attributes: dict[str, Any] | Callable | None = None) -> Any:
        return this.count(None).make(attributes)

    def make(this, attributes: dict[str, Any] | Callable | None = None, parent: Any = None) -> Any:
        if attributes:
            return this.state(attributes).make(None, parent)
        if this.countValue is None:
            model = this._makeInstance(parent)
            for callback in this.afterMakingCallbacks:
                callback(model)
            return model
        if this.countValue < 1:
            return this._collection([])
        models = []
        for _ in range(this.countValue):
            model = this._makeInstance(parent)
            for callback in this.afterMakingCallbacks:
                callback(model)
            models.append(model)
        return this._collection(models)

    def _makeInstance(this, parent: Any = None) -> Any:
        return this.newModel(this.getRawAttributes(parent))

    def createOne(this, attributes: dict[str, Any] | Callable | None = None) -> Any:
        return this.count(None).create(attributes)

    def createOneQuietly(this, attributes: dict[str, Any] | Callable | None = None) -> Any:
        return this.count(None).createQuietly(attributes)

    def createMany(this, records: Iterable[dict[str, Any]] | int) -> Any:
        if isinstance(records, int):
            return this.count(records).create()
        return this._collection([this.count(None).create(record) for record in records])

    def createQuietly(this, attributes: dict[str, Any] | Callable | None = None, parent: Any = None) -> Any:
        return this.create(attributes, parent, quietly=True)

    def create(this, attributes: dict[str, Any] | Callable | None = None, parent: Any = None, quietly: bool = False) -> Any:
        if attributes:
            return this.state(attributes).create(None, parent, quietly)
        results = this.make(None, parent)
        models = [results] if this.countValue is None else list(results)
        for model in models:
            this._store(model, quietly)
        for model in models:
            this._createChildren(model)
            for callback in this.afterCreatingCallbacks:
                callback(model)
        return results

    def _store(this, model: Any, quietly: bool) -> None:
        if quietly and hasattr(model, "saveQuietly"):
            model.saveQuietly()
        else:
            model.save()

    def _createChildren(this, model: Any) -> None:
        for entry in this.hasList:
            factory, relation = entry[0], entry[1]
            pivot = entry[2] if len(entry) > 2 else None
            relationName = relation or _guessRelation(factory, model)
            relationObject = model.relation(relationName)
            kind = type(relationObject).__name__
            if kind in {"BelongsToManyRelation", "MorphToManyRelation"}:
                children = factory.create() if isinstance(factory, Factory) else factory
                children = list(children) if isinstance(children, (list, tuple)) else [children]
                for child in children:
                    pivotValues = pivot(child) if callable(pivot) else (pivot or {})
                    relationObject.attach(child.getKey(), pivotValues)
                continue
            foreignKey = relationObject.foreignKey()
            localKey = relationObject.localKey() if hasattr(relationObject, "localKey") else model.getKeyName()
            parentValue = model.getAttribute(localKey)
            extra = {foreignKey: parentValue}
            morphType = getattr(relationObject, "morphType", None)
            if callable(morphType):
                extra[morphType()] = getattr(model, "getMorphClass", lambda: type(model).__name__)()
            if isinstance(factory, Factory):
                factory.state(extra).create()
            else:
                for child in (factory if isinstance(factory, (list, tuple)) else [factory]):
                    child.forceFill(extra).save()

    def _collection(this, models: list[Any]) -> Any:
        from venomorm.collection import Collection

        modelClass = this.modelName()
        newCollection = getattr(modelClass, "newCollection", None)
        try:
            return newCollection(models) if callable(newCollection) else Collection(models)
        except TypeError:
            return Collection(models)

    def lazy(this, attributes: dict[str, Any] | None = None, parent: Any = None) -> Callable[[], Any]:
        return lambda: this.create(attributes, parent)

    def trashed(this) -> "Factory":
        return this.state(lambda attributes: {"deleted_at": _now()})

    # Naming -------------------------------------------------------------------------------------------

    @classmethod
    def factoryForModel(cls, modelClass: type) -> "Factory":
        return resolveFactory(modelClass.__name__)


def _importDotted(value: Any) -> Any:
    """A class as given, or the class a dotted path such as 'db.factories.PostFactory' names."""
    if not isinstance(value, str):
        return value
    moduleName, _, className = value.rpartition(".")
    module = importlib.import_module(moduleName)
    found = getattr(module, className, None)
    if found is None:
        found = getattr(importlib.import_module(value), className, None)
    return found


def resolveFactory(modelName: str) -> Factory:
    if _guessers["factory"] is not None:
        return _importDotted(_guessers["factory"](modelName)).new()
    namespace = _namespaces["factories"]
    moduleName = f"{namespace}.{modelName}Factory"
    parents = {".".join(namespace.split(".")[:index]) for index in range(1, namespace.count(".") + 2)}
    folder = namespace.replace(".", "/")
    try:
        module = importlib.import_module(moduleName)
    except ModuleNotFoundError as error:
        if error.name not in {moduleName, *parents}:
            raise
        raise LookupError(f"No factory found for {modelName}: expected {folder}/{modelName}Factory.py. "
                          f"Create one with: venom make:factory {modelName}Factory") from None
    factoryClass = getattr(module, f"{modelName}Factory", None)
    if factoryClass is None:
        for value in vars(module).values():
            if isinstance(value, type) and issubclass(value, Factory) and value is not Factory:
                factoryClass = value
                break
    if factoryClass is None:
        raise LookupError(f"{folder}/{modelName}Factory.py does not define class {modelName}Factory(Factory).")
    return factoryClass.new()


class HasFactory:
    """Mixed into a model: User.factory(), User.factory(3), User.factory({'name': 'Ada'})."""

    @classmethod
    def factory(cls, count: Any = None, state: dict[str, Any] | None = None) -> Factory:
        newFactory = getattr(cls, "newFactory", None)
        factory = newFactory() if callable(newFactory) else resolveFactory(cls.__name__)
        if factory.model is None:
            factory.model = cls
        if isinstance(count, dict):
            state, count = count, None
        if count is not None:
            factory = factory.count(int(count))
        if state:
            factory = factory.state(state)
        return factory


def _now() -> Any:
    """The ORM's clock (useNow), as the date class the app chose (useDateClass)."""
    return _asDateClass(now())


_UNIT_SECONDS = {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 7 * 86400,
                 "month": 30 * 86400, "year": 365 * 86400}


def _parseDate(value: Any) -> datetime.datetime:
    """'now', '-30 years', '+2 weeks', an ISO string, a date or a datetime, as a naive datetime."""
    if value is None or value == "now":
        return now()
    if isinstance(value, datetime.datetime):
        return value.replace(tzinfo=None)
    if isinstance(value, datetime.date):
        return datetime.datetime(value.year, value.month, value.day)
    text = str(value).strip().lower()
    match = re.fullmatch(r"([+-]?\d+)\s*(second|minute|hour|day|week|month|year)s?(\s+ago)?", text)
    if match:
        amount = int(match.group(1)) * (-1 if match.group(3) else 1)
        return now() + datetime.timedelta(seconds=amount * _UNIT_SECONDS[match.group(2)])
    if text in ("today", "yesterday", "tomorrow"):
        midnight = now().replace(hour=0, minute=0, second=0)
        return midnight + datetime.timedelta(days={"today": 0, "yesterday": -1, "tomorrow": 1}[text])
    return datetime.datetime.fromisoformat(str(value)).replace(tzinfo=None)


def _camel(name: str) -> str:
    return name[:1].lower() + name[1:]


def _guessRelation(factory: Any, parent: Any) -> str:
    from venomorm.support import plural

    modelClass = factory.modelName() if isinstance(factory, Factory) else type(factory)
    name = _camel(modelClass.__name__)
    declarations = getattr(type(parent), "_relationDeclarations", {})
    for candidate in (plural(name), name):
        if candidate in declarations:
            return candidate
    return plural(name)


# fake() ------------------------------------------------------------------------------------------------

_fakers: dict[str | None, Any] = {}


def fake(locale: str | None = None) -> Any:
    """Faker when it is installed (pip install faker), otherwise the built-in generator."""
    key = locale
    if key in _fakers:
        return _fakers[key]
    try:
        from faker import Faker  # type: ignore[import-not-found]

        generator: Any = _CamelCaseFaker(Faker(locale) if locale else Faker())
    except ImportError:
        generator = SimpleFaker()
    _fakers[key] = generator
    return generator


def forgetFakers() -> None:
    """Start every fake() over, unique() memory included. A framework calls it for each new
    application, as Laravel builds a new Faker per test, so unique values do not run out
    across a long test run."""
    _fakers.clear()


class _CamelCaseFaker:
    """Lets Laravel's camelCase calls reach Python Faker's snake_case providers."""

    def __init__(this, faker: Any) -> None:
        this.faker = faker

    def __getattr__(this, name: str) -> Any:
        if hasattr(this.faker, name):
            return getattr(this.faker, name)
        snakeName = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()
        if hasattr(this.faker, snakeName):
            return getattr(this.faker, snakeName)
        if name == "safeEmail":
            return this.faker.safe_email
        raise AttributeError(f"Faker has no provider {name}")

    def unique(this) -> "_CamelCaseFaker":
        return _CamelCaseFaker(this.faker.unique)

    def optional(this, weight: float = 0.5, default: Any = None) -> "_CamelCaseFaker":
        return _CamelCaseFaker(this.faker.optional(weight, default))

    def seed(this, seed: Any) -> None:
        this.faker.seed_instance(seed)


_FIRST_NAMES = ["Ada", "Alan", "Grace", "Linus", "Guido", "Margaret", "Dennis", "Barbara", "Ken", "Radia", "Tim", "Hedy", "Edsger", "Frances",
                "Donald", "Katherine", "Niklaus", "Adele", "Brian", "Shafi", "Bjarne", "Mary", "James", "Sophie", "Yukihiro", "Ngozi"]
_LAST_NAMES = ["Lovelace", "Turing", "Hopper", "Torvalds", "van Rossum", "Hamilton", "Ritchie", "Liskov", "Thompson", "Perlman", "Berners-Lee",
               "Lamarr", "Dijkstra", "Allen", "Knuth", "Johnson", "Wirth", "Goldberg", "Kernighan", "Goldwasser", "Stroustrup", "Shaw",
               "Gosling", "Wilson", "Matsumoto", "Okafor"]
_WORDS = ("lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor incididunt ut labore et dolore magna aliqua enim ad "
          "minim veniam quis nostrud exercitation ullamco laboris nisi aliquip ex ea commodo consequat duis aute irure in reprehenderit "
          "voluptate velit esse cillum fugiat nulla pariatur excepteur sint occaecat cupidatat non proident sunt culpa qui officia deserunt "
          "mollit anim id est laborum").split()
_CITIES = ["Lagos", "Abuja", "Accra", "Nairobi", "London", "Paris", "Berlin", "Lisbon", "Toronto", "Austin", "Kyoto", "Sydney", "Cape Town"]
_COUNTRIES = ["Nigeria", "Ghana", "Kenya", "United Kingdom", "France", "Germany", "Portugal", "Canada", "United States", "Japan", "Australia"]
_STREETS = ["Oak Street", "Maple Avenue", "Broad Street", "Marina Road", "Allen Avenue", "High Street", "Park Lane", "Rue de Rivoli"]
_DOMAINS = ["example.com", "example.org", "example.net"]
_COMPANY_SUFFIXES = ["Ltd", "Inc", "Group", "Labs", "Studio", "Partners", "and Sons"]


class SimpleFaker:
    """A dependency-free stand-in for Faker that covers what factories usually need."""

    def __init__(this, randomSource: random.Random | None = None, uniqueMode: bool = False, optionalWeight: float | None = None, optionalDefault: Any = None) -> None:
        this.random = randomSource or random.Random()
        this.uniqueMode = uniqueMode
        this.seen: set[Any] = set()
        this.optionalWeight = optionalWeight
        this.optionalDefault = optionalDefault

    def seed(this, seed: Any) -> None:
        this.random.seed(seed)

    def unique(this, reset: bool = False) -> "SimpleFaker":
        if reset:
            this.seen.clear()
        twin = SimpleFaker(this.random, uniqueMode=True)
        twin.seen = this.seen
        return twin

    def optional(this, weight: float = 0.5, default: Any = None) -> "SimpleFaker":
        return SimpleFaker(this.random, this.uniqueMode, weight, default)

    def __getattr__(this, name: str) -> Any:
        snakeName = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()
        camelName = re.sub(r"_([a-z])", lambda match: match.group(1).upper(), name)
        for candidate in (snakeName, camelName):
            method = type(this).__dict__.get(candidate)
            if method is not None and candidate != name:
                return getattr(this, candidate)
        raise AttributeError(f"SimpleFaker has no provider {name}")

    def __getattribute__(this, name: str) -> Any:
        attribute = object.__getattribute__(this, name)
        if name.startswith("_") or name in {"random", "uniqueMode", "seen", "optionalWeight", "optionalDefault", "seed", "unique", "optional"}:
            return attribute
        if callable(attribute):
            def generate(*args: Any, **kwargs: Any) -> Any:
                if this.optionalWeight is not None and this.random.random() > this.optionalWeight:
                    return this.optionalDefault
                for _ in range(1000):
                    value = attribute(*args, **kwargs)
                    if not this.uniqueMode:
                        return value
                    marker = (name, repr(value))
                    if marker not in this.seen:
                        this.seen.add(marker)
                        return value
                raise RuntimeError(f"Could not find a unique value for {name} after 1000 tries.")
            return generate
        return attribute

    # People
    def firstName(this) -> str:
        return this.random.choice(_FIRST_NAMES)

    def lastName(this) -> str:
        return this.random.choice(_LAST_NAMES)

    def name(this) -> str:
        return f"{this.firstName()} {this.lastName()}"

    def userName(this) -> str:
        return f"{this.firstName().lower()}.{this.lastName().lower().replace(' ', '').replace('-', '')}{this.random.randint(1, 999)}"

    def email(this) -> str:
        return f"{this.userName()}@{this.random.choice(_DOMAINS)}"

    def safeEmail(this) -> str:
        return this.email()

    def freeEmail(this) -> str:
        return this.email()

    def companyEmail(this) -> str:
        return f"{this.userName()}@{this.domainWord()}.com"

    def password(this, length: int = 12) -> str:
        return "".join(this.random.choice(string.ascii_letters + string.digits + "!@#$%") for _ in range(length))

    def phoneNumber(this) -> str:
        return f"+234{this.random.randint(700, 909)}{this.random.randint(1000000, 9999999)}"

    def e164PhoneNumber(this) -> str:
        return this.phoneNumber()

    def title(this) -> str:
        return this.random.choice(["Mr.", "Ms.", "Dr.", "Prof."])

    # Text
    def word(this) -> str:
        return this.random.choice(_WORDS)

    def words(this, count: int = 3, asText: bool = False) -> Any:
        chosen = [this.word() for _ in range(count)]
        return " ".join(chosen) if asText else chosen

    def sentence(this, wordCount: int = 6, variable: bool = True) -> str:
        count = max(1, wordCount + (this.random.randint(-2, 2) if variable else 0))
        text = " ".join(this.word() for _ in range(count))
        return text[:1].upper() + text[1:] + "."

    def sentences(this, count: int = 3, asText: bool = False) -> Any:
        chosen = [this.sentence() for _ in range(count)]
        return " ".join(chosen) if asText else chosen

    def paragraph(this, sentenceCount: int = 3, variable: bool = True) -> str:
        count = max(1, sentenceCount + (this.random.randint(-1, 1) if variable else 0))
        return " ".join(this.sentence() for _ in range(count))

    def paragraphs(this, count: int = 3, asText: bool = False) -> Any:
        chosen = [this.paragraph() for _ in range(count)]
        return "\n\n".join(chosen) if asText else chosen

    def text(this, maxCharacters: int = 200) -> str:
        text = ""
        while len(text) < maxCharacters:
            text += this.sentence() + " "
        trimmed = text[:maxCharacters].rsplit(" ", 1)[0].rstrip(".,")
        return trimmed + "."

    def realText(this, maxCharacters: int = 200) -> str:
        return this.text(maxCharacters)

    def slug(this, wordCount: int = 4) -> str:
        return "-".join(this.word() for _ in range(wordCount))

    def lexify(this, pattern: str = "????") -> str:
        return "".join(this.random.choice(string.ascii_lowercase) if character == "?" else character for character in pattern)

    def numerify(this, pattern: str = "###") -> str:
        return "".join(str(this.random.randint(0, 9)) if character == "#" else character for character in pattern)

    def bothify(this, pattern: str = "## ??") -> str:
        return this.lexify(this.numerify(pattern))

    def regexify(this, pattern: str = "") -> str:
        return this.bothify(pattern)

    # Numbers and booleans
    def randomDigit(this) -> int:
        return this.random.randint(0, 9)

    def randomDigitNotNull(this) -> int:
        return this.random.randint(1, 9)

    def randomNumber(this, digits: int | None = None, strict: bool = False) -> int:
        digits = digits or this.random.randint(1, 9)
        low = 10 ** (digits - 1) if strict else 0
        return this.random.randint(low, 10**digits - 1)

    def numberBetween(this, minimum: int = 0, maximum: int = 2147483647) -> int:
        return this.random.randint(minimum, maximum)

    def randomInt(this, minimum: int = 0, maximum: int = 9999) -> int:
        return this.random.randint(minimum, maximum)

    def randomFloat(this, decimals: int | None = None, minimum: float = 0, maximum: float | None = None) -> float:
        maximum = 10**6 if maximum is None else maximum
        value = this.random.uniform(minimum, maximum)
        return round(value, decimals if decimals is not None else 2)

    def pyfloat(this, leftDigits: int | None = None, rightDigits: int | None = None, positive: bool = False, minValue: float = 0, maxValue: float = 1000) -> float:
        return this.randomFloat(rightDigits or 2, minValue, maxValue)

    def boolean(this, chanceOfGettingTrue: int = 50) -> bool:
        return this.random.randint(1, 100) <= chanceOfGettingTrue

    def randomElement(this, elements: Iterable[Any] = ("a", "b", "c")) -> Any:
        return this.random.choice(list(elements))

    def randomElements(this, elements: Iterable[Any] = ("a", "b", "c"), count: int = 1, allowDuplicates: bool = False) -> list[Any]:
        values = list(elements)
        if allowDuplicates:
            return [this.random.choice(values) for _ in range(count)]
        return this.random.sample(values, min(count, len(values)))

    def randomKey(this, mapping: dict[Any, Any]) -> Any:
        return this.random.choice(list(mapping.keys()))

    def shuffle(this, items: Iterable[Any]) -> list[Any]:
        values = list(items)
        this.random.shuffle(values)
        return values

    def randomLetter(this) -> str:
        return this.random.choice(string.ascii_lowercase)

    def randomAscii(this) -> str:
        return chr(this.random.randint(33, 126))

    # Internet
    def domainWord(this) -> str:
        return this.lastName().lower().replace(" ", "").replace("-", "")

    def domainName(this) -> str:
        return f"{this.domainWord()}.{this.tld()}"

    def tld(this) -> str:
        return this.random.choice(["com", "net", "org", "io", "dev", "africa"])

    def url(this) -> str:
        return f"https://{this.domainName()}/{this.slug(2)}"

    def ipv4(this) -> str:
        return ".".join(str(this.random.randint(1, 254)) for _ in range(4))

    def ipv6(this) -> str:
        return ":".join(f"{this.random.randint(0, 65535):x}" for _ in range(8))

    def macAddress(this) -> str:
        return ":".join(f"{this.random.randint(0, 255):02x}" for _ in range(6))

    def userAgent(this) -> str:
        return "Mozilla/5.0 (compatible; SimpleFaker/1.0)"

    def imageUrl(this, width: int = 640, height: int = 480, category: str | None = None) -> str:
        return f"https://picsum.photos/{width}/{height}"

    def uuid(this) -> str:
        return str(uuid.UUID(int=this.random.getrandbits(128), version=4))

    def uuid4(this) -> str:
        return this.uuid()

    def sha1(this) -> str:
        return "".join(this.random.choice("0123456789abcdef") for _ in range(40))

    def sha256(this) -> str:
        return "".join(this.random.choice("0123456789abcdef") for _ in range(64))

    def md5(this) -> str:
        return "".join(this.random.choice("0123456789abcdef") for _ in range(32))

    def hexColor(this) -> str:
        return "#" + "".join(this.random.choice("0123456789abcdef") for _ in range(6))

    def safeColorName(this) -> str:
        return this.random.choice(["red", "green", "blue", "black", "white", "gray", "purple", "orange", "teal"])

    def colorName(this) -> str:
        return this.safeColorName()

    def mimeType(this) -> str:
        return this.random.choice(["text/plain", "image/png", "image/jpeg", "application/pdf", "application/json"])

    def fileExtension(this) -> str:
        return this.random.choice(["txt", "png", "jpg", "pdf", "json", "csv"])

    def emoji(this) -> str:
        return this.random.choice(["🙂", "🚀", "🐍", "✨", "📦", "🎉"])

    # Places
    def city(this) -> str:
        return this.random.choice(_CITIES)

    def country(this) -> str:
        return this.random.choice(_COUNTRIES)

    def countryCode(this) -> str:
        return this.random.choice(["NG", "GH", "KE", "GB", "FR", "DE", "PT", "CA", "US", "JP", "AU"])

    def streetName(this) -> str:
        return this.random.choice(_STREETS)

    def streetAddress(this) -> str:
        return f"{this.random.randint(1, 250)} {this.streetName()}"

    def buildingNumber(this) -> str:
        return str(this.random.randint(1, 250))

    def postcode(this) -> str:
        return str(this.random.randint(10000, 99999))

    def address(this) -> str:
        return f"{this.streetAddress()}, {this.city()}, {this.country()}"

    def latitude(this) -> float:
        return round(this.random.uniform(-90, 90), 6)

    def longitude(this) -> float:
        return round(this.random.uniform(-180, 180), 6)

    def timezone(this) -> str:
        return this.random.choice(["UTC", "Africa/Lagos", "Europe/London", "America/New_York", "Asia/Tokyo"])

    def locale(this) -> str:
        return this.random.choice(["en_US", "en_GB", "fr_FR", "de_DE", "pt_PT"])

    def languageCode(this) -> str:
        return this.random.choice(["en", "fr", "de", "pt", "yo", "ha", "ig"])

    def currencyCode(this) -> str:
        return this.random.choice(["NGN", "USD", "GBP", "EUR", "GHS", "KES"])

    # Business
    def company(this) -> str:
        return f"{this.lastName()} {this.random.choice(_COMPANY_SUFFIXES)}"

    def jobTitle(this) -> str:
        return this.random.choice(["Engineer", "Designer", "Product Manager", "Analyst", "Accountant", "Teacher", "Nurse", "Chef"])

    def catchPhrase(this) -> str:
        return this.sentence(4, False).rstrip(".")

    def bs(this) -> str:
        return this.words(3, True)

    def ean13(this) -> str:
        return this.numerify("#############")

    def isbn13(this) -> str:
        return "978" + this.numerify("##########")

    def creditCardNumber(this) -> str:
        return "4" + this.numerify("###############")

    def iban(this) -> str:
        return "GB" + this.numerify("##") + "BANK" + this.numerify("##############")

    def swiftBicNumber(this) -> str:
        return this.lexify("????").upper() + "GB2L"

    # Dates
    def dateTime(this, maximum: Any = "now", tz: Any = None) -> Any:
        end = _parseDate(maximum)
        return _asDateClass(end - datetime.timedelta(seconds=this.random.randint(0, 30 * 365 * 86400)))

    def dateTimeBetween(this, start: Any = "-30 years", end: Any = "now", tz: Any = None) -> Any:
        low = _parseDate(start)
        high = _parseDate(end)
        seconds = max(int((high - low).total_seconds()), 0)
        return _asDateClass(low + datetime.timedelta(seconds=this.random.randint(0, seconds)))

    def dateTimeThisYear(this, tz: Any = None) -> Any:
        return this.dateTimeBetween(_parseDate("now").replace(month=1, day=1, hour=0, minute=0, second=0), "now", tz)

    def dateTimeThisMonth(this, tz: Any = None) -> Any:
        return this.dateTimeBetween(_parseDate("now").replace(day=1, hour=0, minute=0, second=0), "now", tz)

    def dateTimeThisDecade(this, tz: Any = None) -> Any:
        return this.dateTimeBetween("-10 years", "now", tz)

    def date(this, phpFormat: str = "Y-m-d", maximum: Any = "now") -> str:
        return this.dateTime(maximum).format(phpFormat)

    def time(this, phpFormat: str = "H:i:s", maximum: Any = "now") -> str:
        return this.dateTime(maximum).format(phpFormat)

    def unixTime(this, maximum: Any = "now") -> int:
        return this.dateTime(maximum).timestamp

    def iso8601(this, maximum: Any = "now") -> str:
        return this.dateTime(maximum).toIso8601String()

    def year(this) -> str:
        return str(this.random.randint(1970, 2026))

    def month(this) -> str:
        return f"{this.random.randint(1, 12):02d}"

    def monthName(this) -> str:
        import calendar

        return calendar.month_name[this.random.randint(1, 12)]

    def dayOfMonth(this) -> str:
        return f"{this.random.randint(1, 28):02d}"

    def dayOfWeek(this) -> str:
        import calendar

        return calendar.day_name[this.random.randint(0, 6)]

    def century(this) -> str:
        return this.random.choice(["XIX", "XX", "XXI"])

    def amPm(this) -> str:
        return this.random.choice(["am", "pm"])


__all__ = ["CrossJoinSequence", "Factory", "HasFactory", "Sequence", "SimpleFaker", "fake", "forgetFakers", "resolveFactory"]
