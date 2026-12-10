"""A migration. Two ways to write one, both first class.

Declarative, the Venom default:

    class CreatePostsTable(Migration):
        create = 'posts'
        columns = {
            'id':        id(),
            'user_id':   foreignId().constrained().cascadeOnDelete(),
            'title':     string(),
            'body':      text().nullable(),
            'timestamps': timestamps(),
        }

Imperative, like Laravel:

    class AddSlugToPosts(Migration):
        def up(this):
            with Schema.table('posts') as table:
                table.string('slug').nullable()

        def down(this):
            with Schema.table('posts') as table:
                table.dropColumn('slug')

A declarative migration knows how to reverse itself (drop the table it created, or drop the
columns it added with `table = 'posts'` instead of `create`).
"""

from __future__ import annotations

from typing import Any, ClassVar

from venomorm.schema.builder import Schema, SchemaBuilder

MORPH_HELPERS = ("morphs", "nullableMorphs", "uuidMorphs", "nullableUuidMorphs", "ulidMorphs", "nullableUlidMorphs")


class Migration:
    connection: ClassVar[str | None] = None
    withinTransaction: ClassVar[bool] = True

    # Declarative form
    create: ClassVar[str | None] = None
    table: ClassVar[str | None] = None
    columns: ClassVar[dict[str, Any] | list[Any] | None] = None

    def schema(this) -> SchemaBuilder:
        return Schema.connection(this.connection)

    def up(this) -> None:
        if this.create:
            blueprint = this.schema().create(this.create)
            blueprint.addDeclared(this.columns or {})
            this.schema().build(blueprint)
            return
        if this.table:
            blueprint = this.schema().table(this.table)
            blueprint.addDeclared(this.columns or {})
            this.schema().build(blueprint)
            return
        raise NotImplementedError(
            f"{type(this).__name__} needs either `create = 'table'` with `columns`, or an up() method.")

    def down(this) -> None:
        if this.create:
            this.schema().dropIfExists(this.create)
            return
        if this.table:
            blueprint = this.schema().table(this.table)
            for name in this._declaredColumnNames():
                blueprint.dropColumn(name)
            this.schema().build(blueprint)
            return
        raise NotImplementedError(f"{type(this).__name__} has nothing to reverse: add a down() method.")

    def _declaredColumnNames(this) -> list[str]:
        from venomorm.schema.columns import DeclaredColumn

        names: list[str] = []
        declared = this.columns or {}
        items = declared.items() if isinstance(declared, dict) else [(None, item) for item in declared]
        for key, item in items:
            if not isinstance(item, DeclaredColumn):
                continue
            if item.method in ("timestamps", "nullableTimestamps", "timestampsTz", "nullableTimestampsTz"):
                names.extend(["created_at", "updated_at"])
            elif item.method == "rememberToken":
                names.append("remember_token")
            elif item.method in ("softDeletes", "softDeletesTz"):
                names.append(item.columnName or key or "deleted_at")
            elif item.method in MORPH_HELPERS:
                positional = item.arguments[0] if item.arguments and isinstance(item.arguments[0], str) else None
                morphName = item.columnName or positional or key
                names.extend([f"{morphName}_type", f"{morphName}_id"])
            else:
                positional = item.arguments[0] if item.arguments and isinstance(item.arguments[0], str) else None
                names.append(item.columnName or key or positional)
        return names
