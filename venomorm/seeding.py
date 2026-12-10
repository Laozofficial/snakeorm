"""Seeders fill the database with starting data.

    class DatabaseSeeder(Seeder):
        def run(this):
            this.call(UserSeeder, PostSeeder)
            User.factory().count(10).create()   # arrives with factories
"""

from __future__ import annotations

from typing import Any


class WithoutModelEvents:
    """Mix into a seeder to mute model events while it runs, as Laravel's trait of the same name:
    class DatabaseSeeder(Seeder, WithoutModelEvents)."""


# Seeders already run by callOnce(), across the whole seeding run
_calledOnce: set[type] = set()


class Seeder:
    command: Any = None

    def run(this) -> None:
        pass

    def __call__(this, *arguments: Any, **keywordArguments: Any) -> Any:
        """Run the seeder, with model events muted when it uses WithoutModelEvents."""
        if isinstance(this, WithoutModelEvents):
            from venomorm.model import Model

            return Model.withoutEvents(lambda: this.run(*arguments, **keywordArguments))
        return this.run(*arguments, **keywordArguments)

    def call(this, *seeders: type["Seeder"] | list[type["Seeder"]], silent: bool = False,
             parameters: dict[str, Any] | None = None) -> None:
        """Run other seeders, in order. Accepts classes or a list of classes, as Laravel does."""
        flattened: list[type[Seeder]] = []
        for item in seeders:
            flattened.extend(item if isinstance(item, (list, tuple)) else [item])
        for seederClass in flattened:
            seeder = seederClass() if isinstance(seederClass, type) else seederClass
            seeder.command = this.command
            name = type(seeder).__name__
            if this.command is not None and not silent:
                this.command.comment(f"Seeding: {name}")
            seeder(**(parameters or {}))
            if this.command is not None and not silent:
                this.command.info(f"Seeded:  {name}")

    def callWith(this, seeders: Any, parameters: dict[str, Any]) -> None:
        """Run seeders whose run() takes arguments: this.callWith(UserSeeder, {'count': 10})."""
        this.call(*(seeders if isinstance(seeders, (list, tuple)) else [seeders]), parameters=parameters)

    def callOnce(this, seeders: Any, parameters: dict[str, Any] | None = None) -> None:
        """Run each seeder only the first time it is asked for in this seeding run."""
        for seederClass in (seeders if isinstance(seeders, (list, tuple)) else [seeders]):
            if seederClass in _calledOnce:
                continue
            _calledOnce.add(seederClass)
            this.call(seederClass, parameters=parameters)

    @staticmethod
    def forgetCalledOnce() -> None:
        _calledOnce.clear()

    def callSilent(this, *seeders: type["Seeder"], parameters: dict[str, Any] | None = None) -> None:
        this.call(*seeders, silent=True, parameters=parameters)
