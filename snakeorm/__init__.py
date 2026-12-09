"""SnakeORM: Eloquent for Python."""

from snakeorm.casts import useDateClass, useNow
from snakeorm.collection import Collection
from snakeorm.connection import DB, Connection, DatabaseManager, Expression
from snakeorm.eloquent import EloquentBuilder
from snakeorm.exceptions import MassAssignmentException, ModelNotFound, QueryException, RelationNotFound
from snakeorm.migrations import Migration, Migrator
from snakeorm.model import Attribute, Model, Scope, SoftDeletes
from snakeorm.pagination import LengthAwarePaginator, Paginator
from snakeorm.query.builder import Builder
from snakeorm.relations import BelongsTo, BelongsToMany, HasMany, HasOne, Pivot
from snakeorm.schema import Blueprint, Schema

__version__ = "0.0.1"

__all__ = [
    "Attribute", "BelongsTo", "BelongsToMany", "Builder", "Collection", "Connection", "DB", "DatabaseManager",
    "EloquentBuilder", "Expression", "HasMany", "HasOne", "LengthAwarePaginator", "MassAssignmentException",
    "Blueprint", "Migration", "Migrator", "Model", "ModelNotFound", "Paginator", "Pivot", "QueryException",
    "RelationNotFound", "Schema", "Scope", "SoftDeletes", "useDateClass", "useNow", "__version__",
]
