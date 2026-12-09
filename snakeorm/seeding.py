"""Seeders fill the database with starting data.

    class DatabaseSeeder(Seeder):
        def run(this):
            this.call(UserSeeder, PostSeeder)
            User.factory().count(10).create()   # arrives with factories
"""

from __future__ import annotations

from typing import Any


class Seeder:
    command: Any = None

    def run(this) -> None:
        pass

    def call(this, *seeders: type["Seeder"] | list[type["Seeder"]]) -> None:
        """Run other seeders, in order. Accepts classes or a list of classes, as Laravel does."""
        flattened: list[type[Seeder]] = []
        for item in seeders:
            flattened.extend(item if isinstance(item, (list, tuple)) else [item])
        for seederClass in flattened:
            seeder = seederClass()
            seeder.command = this.command
            if this.command is not None:
                this.command.comment(f"Seeding: {seederClass.__name__}")
            seeder.run()
            if this.command is not None:
                this.command.info(f"Seeded:  {seederClass.__name__}")

    def callSilent(this, *seeders: type["Seeder"]) -> None:
        saved, this.command = this.command, None
        try:
            this.call(*seeders)
        finally:
            this.command = saved
