"""Where a Venom app keeps its models, migrations, seeders and factories.

The app says so in [tool.venom.paths] in pyproject.toml, read by the framework
(venom.support.paths). A framework from before that setting existed has Laravel's folders.
"""

from __future__ import annotations

from pathlib import Path

DEFAULT_PATHS = {
    "models": "app/Models",
    "migrations": "database/migrations",
    "seeders": "database/seeders",
    "factories": "database/factories",
    "schema": "database/schema",
}


def folderFor(kind: str, root: Path | str) -> Path:
    root = Path(root)
    try:
        from venom.support.paths import pathFor
    except ImportError:
        return root.joinpath(*DEFAULT_PATHS[kind].split("/"))
    return pathFor(kind, root=root)


def moduleFor(kind: str, root: Path | str) -> str:
    try:
        from venom.support.paths import moduleFor as frameworkModuleFor
    except ImportError:
        return DEFAULT_PATHS[kind].replace("/", ".")
    return frameworkModuleFor(kind, root=Path(root))
