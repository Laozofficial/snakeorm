"""Where a project keeps its database configuration, migrations, seeders, factories and models.

The standalone `venomorm` command finds the configuration in this order:

    1. --config module:attribute
    2. the VENOMORM_CONFIG environment variable, in the same form
    3. `config = "module:attribute"` under [tool.venomorm] in the nearest pyproject.toml
    4. a database.py, or config/database.py, in the project exposing `config`

The value is a dict such as {'default': 'sqlite', 'connections': {...}}, or a callable returning
one, and DB.configure() receives it. [tool.venomorm] may also set migrations, seeders, factories,
models, schema and connection; every path in it is relative to the folder of that pyproject.toml.

    [tool.venomorm]
    config = "myapp.settings:DATABASES"
    migrations = "db/migrations"
    models = "myapp.models"
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from venomorm.console.output import ConsoleError


@dataclass
class ProjectSettings:
    root: Path
    migrations: list[Path]
    seeders: Path
    factories: Path
    schema: Path
    models: str | None = None
    connection: str | None = None
    config: str | None = None
    tool: dict[str, Any] = field(default_factory=dict)
    consoleName: str = "venomorm"  # how messages tell people to run a command: venomorm or venom

    def relative(this, path: Path | str) -> str:
        """A path as the person typed it: relative to the project, with forward slashes."""
        path = Path(path)
        try:
            return path.resolve().relative_to(this.root.resolve()).as_posix()
        except ValueError:
            return path.as_posix()

    def resolvePath(this, value: str | Path) -> Path:
        path = Path(value)
        return path if path.is_absolute() else this.root / path

    def useProjectImports(this) -> None:
        """Make `import app.models` and `import database.seeders...` work as they would in the app."""
        root = str(this.root)
        if root not in sys.path:
            sys.path.insert(0, root)


def findPyproject(start: Path) -> Path | None:
    for folder in [start, *start.parents]:
        candidate = folder / "pyproject.toml"
        if candidate.is_file():
            return candidate
    return None


def readToolSettings(pyproject: Path | None) -> dict[str, Any]:
    if pyproject is None:
        return {}
    try:
        with pyproject.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as problem:
        raise ConsoleError(f"{pyproject} could not be read: {problem}") from problem
    return dict(data.get("tool", {}).get("venomorm", {}) or {})


def loadProjectSettings(workingDirectory: Path | str | None = None, configFlag: str | None = None,
                        environment: dict[str, str] | None = None) -> ProjectSettings:
    workingDirectory = Path(workingDirectory or os.getcwd()).resolve()
    environment = os.environ if environment is None else environment
    pyproject = findPyproject(workingDirectory)
    tool = readToolSettings(pyproject)
    root = pyproject.parent if pyproject is not None and (tool or not (workingDirectory / "database.py").is_file()) else workingDirectory

    def pathSetting(key: str, default: str) -> Path:
        value = tool.get(key, default)
        path = Path(value)
        return path if path.is_absolute() else root / path

    migrations = tool.get("migrations", "database/migrations")
    migrationPaths = [Path(path) if Path(path).is_absolute() else root / path
                      for path in ([migrations] if isinstance(migrations, str) else migrations)]
    configSource = configFlag or environment.get("VENOMORM_CONFIG") or tool.get("config")
    settings = ProjectSettings(
        root=root,
        migrations=migrationPaths,
        seeders=pathSetting("seeders", "database/seeders"),
        factories=pathSetting("factories", "database/factories"),
        schema=pathSetting("schema", "database/schema"),
        models=None,
        connection=tool.get("connection"),
        config=configSource,
        tool=tool,
    )
    settings.models = modelsPackage(settings, tool.get("models"))
    if settings.config is None:
        for candidate in (workingDirectory / "database.py", root / "database.py", root / "config" / "database.py"):
            if candidate.is_file():
                settings.config = f"{candidate}:config"
                break
    return settings


def modelsPackage(settings: ProjectSettings, value: str | None) -> str | None:
    """The dotted name the models are imported from. A path such as app/models is turned into one."""
    if value:
        looksLikePath = "/" in value or "\\" in value or value.endswith(".py") or (settings.root / value).exists()
        if not looksLikePath:
            return value
        path = settings.resolvePath(value)
        try:
            relative = path.resolve().relative_to(settings.root.resolve())
        except ValueError as outside:
            raise ConsoleError(f"The models setting [{value}] is outside the project; give a dotted module name instead.") from outside
        parts = list(relative.with_suffix("").parts) if relative.suffix == ".py" else list(relative.parts)
        return ".".join(parts)
    for candidate, dotted in (("app/models", "app.models"), ("app/Models", "app.Models"), ("models", "models"),
                              ("models.py", "models")):
        if (settings.root / candidate).exists():
            return dotted
    return None


# Configuration -----------------------------------------------------------------------------

def loadConfigValue(settings: ProjectSettings) -> dict[str, Any]:
    source = settings.config
    if not source:
        raise ConsoleError(
            "No database configuration was found. Pass --config module:attribute, set VENOMORM_CONFIG, add "
            "config = \"module:attribute\" under [tool.venomorm] in pyproject.toml, or create a database.py "
            "exposing `config = {'default': 'sqlite', 'connections': {...}}`.")
    settings.useProjectImports()
    moduleName, attribute = splitConfigSource(source)
    module = importConfigModule(settings, moduleName)
    if not hasattr(module, attribute):
        raise ConsoleError(f"{moduleName} has no attribute [{attribute}] holding the database configuration.")
    value = getattr(module, attribute)
    if callable(value):
        value = value()
    if not isinstance(value, dict) or not isinstance(value.get("connections"), dict):
        raise ConsoleError(
            f"{source} must be a dict like {{'default': 'sqlite', 'connections': {{'sqlite': {{...}}}}}}, "
            f"or a callable returning one.")
    return value


def splitConfigSource(source: str) -> tuple[str, str]:
    """'myapp.settings:DATABASES' is a module and an attribute; without one the attribute is `config`.
    The colon of a Windows drive letter is not mistaken for the separator."""
    before, _, after = source.rpartition(":")
    if before and len(before) > 1 and after.isidentifier():
        return before, after
    return source, "config"


def importConfigModule(settings: ProjectSettings, moduleName: str) -> ModuleType:
    """A module by dotted name, or a .py file by path (database.py is read by path, so a database/
    package next to it never hides it)."""
    looksLikeFile = moduleName.endswith(".py") or "/" in moduleName or "\\" in moduleName
    if looksLikeFile:
        path = settings.resolvePath(moduleName)
        if not path.is_file():
            raise ConsoleError(f"The configuration file {path} does not exist.")
        uniqueName = "venomorm_project_config_" + re.sub(r"\W", "_", str(path))
        spec = importlib.util.spec_from_file_location(uniqueName, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[uniqueName] = module
        spec.loader.exec_module(module)
        return module
    try:
        return importlib.import_module(moduleName)
    except ModuleNotFoundError as missing:
        raise ConsoleError(f"The configuration module [{moduleName}] could not be imported: {missing}") from missing


def configureDatabase(settings: ProjectSettings) -> None:
    """DB.configure() with the project's configuration. A relative SQLite path is inside the project,
    so the command works from any folder of it."""
    from venomorm.connection import DB

    config = loadConfigValue(settings)
    connections = {}
    for name, options in config["connections"].items():
        options = dict(options)
        if options.get("driver") == "sqlite":
            database = str(options.get("database", ":memory:"))
            if database != ":memory:" and not database.startswith("file:") and not Path(database).is_absolute():
                options["database"] = str(settings.root / database)
        connections[name] = options
    DB.purge()
    DB.configure({**config, "connections": connections})
    if settings.connection:
        DB.setDefaultConnection(settings.connection)


# Project modules ------------------------------------------------------------------------------

def registerProjectModules(folder: Path, canonicalPackage: str, settings: ProjectSettings) -> dict[str, ModuleType]:
    """Make every .py file of a folder importable as canonicalPackage.<name>, loaded on first use.

    Seeders and factories are looked up by those names (database.seeders.UserSeeder,
    database.factories.PostFactory) wherever the folder really is, and they import each other in
    any order because each file only runs when something reads from it."""
    registered: dict[str, ModuleType] = {}
    if not folder.is_dir():
        return registered
    settings.useProjectImports()
    for file in sorted(folder.glob("*.py")):
        if file.name.startswith("_"):
            continue
        name = f"{canonicalPackage}.{file.stem}"
        if name in sys.modules:
            registered[file.stem] = sys.modules[name]
            continue
        spec = importlib.util.spec_from_file_location(name, file)
        loader = importlib.util.LazyLoader(spec.loader)
        spec.loader = loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        loader.exec_module(module)
        registered[file.stem] = module
    return registered
