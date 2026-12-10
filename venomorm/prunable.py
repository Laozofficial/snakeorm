"""Prunable and MassPrunable: models that delete their own stale rows.

    class Flight(Model, Prunable):
        def prunable(this):
            return Flight.where('created_at', '<=', Carbon.now().subMonth())

        def pruning(this):
            ...  # runs before each model is deleted, for files and other clean up

`venomorm model:prune` (or `venom model:prune` in a Venom app) calls Flight.pruneAll().
Prunable deletes model by model, so events and pruning() run. MassPrunable deletes with one
query per chunk and skips both, which is much faster on a big table.
"""

from __future__ import annotations

from typing import Any


class Prunable:
    def prunable(this) -> Any:
        raise NotImplementedError(f"Define prunable() on {type(this).__name__} to return the query of rows to prune.")

    def pruning(this) -> None:
        """Called before the model is deleted."""

    def prune(this) -> Any:
        this.pruning()
        return this.forceDelete() if type(this).usesSoftDeletes() else this.delete()

    @classmethod
    def pruneAll(cls, chunkSize: int = 1000) -> int:
        """Delete every prunable row and return how many were deleted."""
        total = 0
        query = cls().prunable()
        if cls.usesSoftDeletes():
            query = query.withTrashed()
        while True:
            models = query.clone().limit(chunkSize).get()
            if len(models) == 0:
                return total
            for model in models:
                model.prune()
            total += len(models)


class MassPrunable(Prunable):
    @classmethod
    def pruneAll(cls, chunkSize: int = 1000) -> int:
        total = 0
        query = cls().prunable()
        if cls.usesSoftDeletes():
            query = query.withTrashed()
        keyName = cls().getKeyName()
        while True:
            keys = list(query.clone().limit(chunkSize).pluck(keyName))
            if not keys:
                return total
            deleted = cls.query().withTrashed().whereIn(keyName, keys).forceDelete() if cls.usesSoftDeletes() \
                else cls.query().whereIn(keyName, keys).delete()
            total += int(deleted or 0)
