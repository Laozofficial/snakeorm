"""The Blueprint: a table being created or changed.

    with Schema.create('posts') as table:
        table.id()
        table.foreignId('user_id').constrained().cascadeOnDelete()
        table.string('title')
        table.text('body').nullable()
        table.boolean('published').default(False)
        table.timestamps()
        table.softDeletes()

Every column method returns a ColumnDefinition so modifiers chain exactly as in Laravel.
"""

from __future__ import annotations

from typing import Any

from snakeorm.support import plural, singular


class ColumnDefinition:
    def __init__(this, columnType: str, name: str, **parameters: Any) -> None:
        this.columnType = columnType
        this.name = name
        this.parameters = parameters
        this.isNullable = False
        this.defaultValue: Any = _NOTHING
        this.isUnsigned = False
        this.isAutoIncrement = False
        this.isPrimary = False
        this.isUnique = False
        this.hasIndex = False
        this.useCurrentDefault = False
        this.useCurrentOnUpdateFlag = False
        this.commentText: str | None = None
        this.afterColumn: str | None = None
        this.isFirst = False
        this.isChange = False
        this.blueprint: Blueprint | None = None

    def nullable(this, value: bool = True) -> "ColumnDefinition":
        this.isNullable = value
        return this

    def default(this, value: Any) -> "ColumnDefinition":
        this.defaultValue = value
        return this

    def unsigned(this) -> "ColumnDefinition":
        this.isUnsigned = True
        return this

    def autoIncrement(this) -> "ColumnDefinition":
        this.isAutoIncrement = True
        return this

    def primary(this) -> "ColumnDefinition":
        this.isPrimary = True
        return this

    def unique(this, indexName: str | None = None) -> "ColumnDefinition":
        this.isUnique = True
        if this.blueprint is not None:
            this.blueprint.unique(this.name, indexName)
        return this

    def index(this, indexName: str | None = None) -> "ColumnDefinition":
        this.hasIndex = True
        if this.blueprint is not None:
            this.blueprint.index(this.name, indexName)
        return this

    def useCurrent(this) -> "ColumnDefinition":
        this.useCurrentDefault = True
        return this

    def useCurrentOnUpdate(this) -> "ColumnDefinition":
        this.useCurrentOnUpdateFlag = True
        return this

    def comment(this, text: str) -> "ColumnDefinition":
        this.commentText = text
        return this

    def after(this, column: str) -> "ColumnDefinition":
        this.afterColumn = column
        return this

    def first(this) -> "ColumnDefinition":
        this.isFirst = True
        return this

    def change(this) -> "ColumnDefinition":
        this.isChange = True
        return this

    def constrained(this, table: str | None = None, column: str = "id", indexName: str | None = None) -> "ForeignKeyDefinition":
        """foreignId('user_id').constrained() guesses the users table from the column name."""
        if this.blueprint is None:
            raise RuntimeError("constrained() needs the column to belong to a Blueprint.")
        guessedTable = table or plural(this.name[:-3] if this.name.endswith("_id") else this.name)
        return this.blueprint.foreign(this.name, indexName).references(column).on(guessedTable)

    def references(this, column: str) -> "ForeignKeyDefinition":
        if this.blueprint is None:
            raise RuntimeError("references() needs the column to belong to a Blueprint.")
        return this.blueprint.foreign(this.name).references(column)

    def hasDefault(this) -> bool:
        return this.defaultValue is not _NOTHING

    def __repr__(this) -> str:
        return f"ColumnDefinition({this.columnType} {this.name})"


class ForeignKeyDefinition:
    def __init__(this, blueprint: "Blueprint", columns: list[str], indexName: str | None = None) -> None:
        this.blueprint = blueprint
        this.columns = columns
        this.indexName = indexName
        this.referencedColumns: list[str] = ["id"]
        this.referencedTable: str | None = None
        this.onDeleteAction: str | None = None
        this.onUpdateAction: str | None = None

    def references(this, *columns: str) -> "ForeignKeyDefinition":
        this.referencedColumns = list(columns)
        return this

    def on(this, table: str) -> "ForeignKeyDefinition":
        this.referencedTable = table
        return this

    def onDelete(this, action: str) -> "ForeignKeyDefinition":
        this.onDeleteAction = action
        return this

    def onUpdate(this, action: str) -> "ForeignKeyDefinition":
        this.onUpdateAction = action
        return this

    def cascadeOnDelete(this) -> "ForeignKeyDefinition":
        return this.onDelete("cascade")

    def nullOnDelete(this) -> "ForeignKeyDefinition":
        return this.onDelete("set null")

    def restrictOnDelete(this) -> "ForeignKeyDefinition":
        return this.onDelete("restrict")

    def noActionOnDelete(this) -> "ForeignKeyDefinition":
        return this.onDelete("no action")

    def cascadeOnUpdate(this) -> "ForeignKeyDefinition":
        return this.onUpdate("cascade")

    def restrictOnUpdate(this) -> "ForeignKeyDefinition":
        return this.onUpdate("restrict")

    def nullable(this, value: bool = True) -> "ForeignKeyDefinition":
        """Lets `foreignId('x').constrained().nullable()` read naturally."""
        for column in this.blueprint.columns:
            if column.name == this.columns[0]:
                column.nullable(value)
        return this

    def name(this) -> str:
        if this.indexName:
            return this.indexName
        return f"{this.blueprint.table}_{'_'.join(this.columns)}_foreign"


class IndexDefinition:
    def __init__(this, indexType: str, columns: list[str], indexName: str | None, table: str) -> None:
        this.indexType = indexType
        this.columns = columns
        this.indexName = indexName or f"{table}_{'_'.join(columns)}_{indexType}"


class Command:
    """Something to do to the table that is not a column: drop a column, rename, add an index..."""

    def __init__(this, name: str, **parameters: Any) -> None:
        this.name = name
        this.parameters = parameters


class Blueprint:
    def __init__(this, table: str, creating: bool = False) -> None:
        this.table = table
        this.creating = creating
        this.columns: list[ColumnDefinition] = []
        this.indexes: list[IndexDefinition] = []
        this.foreignKeys: list[ForeignKeyDefinition] = []
        this.commands: list[Command] = []
        this.engineName: str | None = None
        this.charsetName: str | None = None
        this.collationName: str | None = None
        this.isTemporary = False
        this.commentText: str | None = None

    # Table-level ---------------------------------------------------------------

    def engine(this, name: str) -> None:
        this.engineName = name

    def charset(this, name: str) -> None:
        this.charsetName = name

    def collation(this, name: str) -> None:
        this.collationName = name

    def temporary(this) -> None:
        this.isTemporary = True

    def comment(this, text: str) -> None:
        this.commentText = text

    # Adding columns --------------------------------------------------------------

    def addColumn(this, columnType: str, name: str, **parameters: Any) -> ColumnDefinition:
        column = ColumnDefinition(columnType, name, **parameters)
        column.blueprint = this
        this.columns.append(column)
        return column

    def id(this, name: str = "id") -> ColumnDefinition:
        return this.bigIncrements(name)

    def increments(this, name: str) -> ColumnDefinition:
        return this.addColumn("integer", name).unsigned().autoIncrement().primary()

    def bigIncrements(this, name: str) -> ColumnDefinition:
        return this.addColumn("bigInteger", name).unsigned().autoIncrement().primary()

    def uuid(this, name: str = "uuid") -> ColumnDefinition:
        return this.addColumn("uuid", name)

    def ulid(this, name: str = "ulid") -> ColumnDefinition:
        return this.addColumn("char", name, length=26)

    def string(this, name: str, length: int = 255) -> ColumnDefinition:
        return this.addColumn("string", name, length=length)

    def char(this, name: str, length: int = 255) -> ColumnDefinition:
        return this.addColumn("char", name, length=length)

    def text(this, name: str) -> ColumnDefinition:
        return this.addColumn("text", name)

    def mediumText(this, name: str) -> ColumnDefinition:
        return this.addColumn("mediumText", name)

    def longText(this, name: str) -> ColumnDefinition:
        return this.addColumn("longText", name)

    def integer(this, name: str) -> ColumnDefinition:
        return this.addColumn("integer", name)

    def tinyInteger(this, name: str) -> ColumnDefinition:
        return this.addColumn("tinyInteger", name)

    def smallInteger(this, name: str) -> ColumnDefinition:
        return this.addColumn("smallInteger", name)

    def mediumInteger(this, name: str) -> ColumnDefinition:
        return this.addColumn("mediumInteger", name)

    def bigInteger(this, name: str) -> ColumnDefinition:
        return this.addColumn("bigInteger", name)

    def unsignedInteger(this, name: str) -> ColumnDefinition:
        return this.integer(name).unsigned()

    def unsignedTinyInteger(this, name: str) -> ColumnDefinition:
        return this.tinyInteger(name).unsigned()

    def unsignedSmallInteger(this, name: str) -> ColumnDefinition:
        return this.smallInteger(name).unsigned()

    def unsignedBigInteger(this, name: str) -> ColumnDefinition:
        return this.bigInteger(name).unsigned()

    def foreignId(this, name: str) -> ColumnDefinition:
        return this.unsignedBigInteger(name)

    def foreignIdFor(this, model: Any, column: str | None = None) -> ColumnDefinition:
        from snakeorm.support import snake

        name = column or f"{snake(model.__name__)}_{model.primaryKey}"
        return this.foreignId(name)

    def foreignUuid(this, name: str) -> ColumnDefinition:
        return this.uuid(name)

    def float_(this, name: str, precision: int = 53) -> ColumnDefinition:
        return this.addColumn("float", name, precision=precision)

    def double(this, name: str) -> ColumnDefinition:
        return this.addColumn("double", name)

    def decimal(this, name: str, total: int = 8, places: int = 2) -> ColumnDefinition:
        return this.addColumn("decimal", name, total=total, places=places)

    def unsignedDecimal(this, name: str, total: int = 8, places: int = 2) -> ColumnDefinition:
        return this.decimal(name, total, places).unsigned()

    def boolean(this, name: str) -> ColumnDefinition:
        return this.addColumn("boolean", name)

    def enum(this, name: str, allowed: list[str]) -> ColumnDefinition:
        return this.addColumn("enum", name, allowed=list(allowed))

    def json(this, name: str) -> ColumnDefinition:
        return this.addColumn("json", name)

    def jsonb(this, name: str) -> ColumnDefinition:
        return this.addColumn("jsonb", name)

    def date(this, name: str) -> ColumnDefinition:
        return this.addColumn("date", name)

    def dateTime(this, name: str, precision: int = 0) -> ColumnDefinition:
        return this.addColumn("dateTime", name, precision=precision)

    def time(this, name: str) -> ColumnDefinition:
        return this.addColumn("time", name)

    def timestamp(this, name: str, precision: int = 0) -> ColumnDefinition:
        return this.addColumn("timestamp", name, precision=precision)

    def timestamps(this, precision: int = 0) -> None:
        this.timestamp("created_at", precision).nullable()
        this.timestamp("updated_at", precision).nullable()

    def nullableTimestamps(this, precision: int = 0) -> None:
        this.timestamps(precision)

    def softDeletes(this, column: str = "deleted_at", precision: int = 0) -> ColumnDefinition:
        return this.timestamp(column, precision).nullable()

    def year(this, name: str) -> ColumnDefinition:
        return this.addColumn("year", name)

    def binary(this, name: str) -> ColumnDefinition:
        return this.addColumn("binary", name)

    def ipAddress(this, name: str = "ip_address") -> ColumnDefinition:
        return this.string(name, 45)

    def macAddress(this, name: str = "mac_address") -> ColumnDefinition:
        return this.string(name, 17)

    def rememberToken(this) -> ColumnDefinition:
        return this.string("remember_token", 100).nullable()

    def morphs(this, name: str) -> None:
        this.string(f"{name}_type")
        this.unsignedBigInteger(f"{name}_id")
        this.index([f"{name}_type", f"{name}_id"])

    def nullableMorphs(this, name: str) -> None:
        this.string(f"{name}_type").nullable()
        this.unsignedBigInteger(f"{name}_id").nullable()
        this.index([f"{name}_type", f"{name}_id"])

    # Indexes and keys ------------------------------------------------------------

    def _columnsList(this, columns: str | list[str]) -> list[str]:
        return [columns] if isinstance(columns, str) else list(columns)

    def primaryKey(this, columns: str | list[str], indexName: str | None = None) -> None:
        this.indexes.append(IndexDefinition("primary", this._columnsList(columns), indexName, this.table))

    def primary(this, columns: str | list[str], indexName: str | None = None) -> None:
        """Laravel's name: table.primary(['category_id', 'post_id']) for a composite key."""
        this.primaryKey(columns, indexName)

    def unique(this, columns: str | list[str], indexName: str | None = None) -> None:
        this.indexes.append(IndexDefinition("unique", this._columnsList(columns), indexName, this.table))

    def index(this, columns: str | list[str], indexName: str | None = None) -> None:
        this.indexes.append(IndexDefinition("index", this._columnsList(columns), indexName, this.table))

    def foreign(this, columns: str | list[str], indexName: str | None = None) -> ForeignKeyDefinition:
        definition = ForeignKeyDefinition(this, this._columnsList(columns), indexName)
        this.foreignKeys.append(definition)
        return definition

    # Changing a table -------------------------------------------------------------

    def dropColumn(this, *columns: str | list[str]) -> None:
        names: list[str] = []
        for column in columns:
            names.extend(this._columnsList(column))
        this.commands.append(Command("dropColumn", columns=names))

    def renameColumn(this, fromName: str, toName: str) -> None:
        this.commands.append(Command("renameColumn", fromName=fromName, toName=toName))

    def dropIndex(this, indexName: str | list[str]) -> None:
        name = indexName if isinstance(indexName, str) else f"{this.table}_{'_'.join(indexName)}_index"
        this.commands.append(Command("dropIndex", indexName=name))

    def dropUnique(this, indexName: str | list[str]) -> None:
        name = indexName if isinstance(indexName, str) else f"{this.table}_{'_'.join(indexName)}_unique"
        this.commands.append(Command("dropIndex", indexName=name))

    def dropPrimary(this, indexName: str | None = None) -> None:
        this.commands.append(Command("dropPrimary", indexName=indexName))

    def dropForeign(this, indexName: str | list[str]) -> None:
        name = indexName if isinstance(indexName, str) else f"{this.table}_{'_'.join(indexName)}_foreign"
        this.commands.append(Command("dropForeign", indexName=name))

    def dropTimestamps(this) -> None:
        this.dropColumn("created_at", "updated_at")

    def dropSoftDeletes(this, column: str = "deleted_at") -> None:
        this.dropColumn(column)

    def dropRememberToken(this) -> None:
        this.dropColumn("remember_token")

    def dropMorphs(this, name: str) -> None:
        this.dropIndex([f"{name}_type", f"{name}_id"])
        this.dropColumn(f"{name}_type", f"{name}_id")

    def rename(this, toName: str) -> None:
        this.commands.append(Command("rename", toName=toName))

    def dropConstrainedForeignId(this, column: str) -> None:
        this.dropForeign([column])
        this.dropColumn(column)

    # Declarative support: `columns = [id(), string('title')]` --------------------

    def addDeclared(this, declared: Any) -> None:
        """Accepts the helper objects from snakeorm.schema.columns, a dict of name -> helper,
        or another Blueprint's columns."""
        from snakeorm.schema.columns import DeclaredColumn

        if isinstance(declared, dict):
            for name, item in declared.items():
                if isinstance(item, DeclaredColumn):
                    item.applyTo(this, name)
                else:
                    raise TypeError(f"Column [{name}] must be a schema helper such as string() or integer().")
            return
        for item in declared:
            if isinstance(item, DeclaredColumn):
                item.applyTo(this)
            elif callable(item):
                item(this)
            else:
                raise TypeError(f"Unexpected column declaration: {item!r}")

    def __enter__(this) -> "Blueprint":
        return this

    def __exit__(this, exceptionType: Any, exception: Any, traceback: Any) -> bool:
        if exception is None and this._builder is not None:
            this._builder.build(this)
        return False

    _builder: Any = None


_NOTHING = object()
