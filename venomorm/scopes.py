"""GlobalScope: Laravel's Scope interface for constraints every query of a model gets.

    class ActiveScope(GlobalScope):
        def apply(this, builder, model):
            builder.where('active', True)

    class Product(Model):
        globalScopes = [ActiveScope]          # or cls.addGlobalScope(ActiveScope()) in booted()
"""

from __future__ import annotations

from typing import Any


class GlobalScope:
    def apply(this, builder: Any, model: type) -> None:
        raise NotImplementedError(f"{type(this).__name__} must define apply(builder, model).")
