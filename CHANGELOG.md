# Changelog

Every release of venomorm is listed here, newest first. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/). Releases live on the branch of their line
(`0.x` now, `1.x` after 1.0) and each one is tagged, so any version can be installed,
read and patched:

    pip install "venom-orm==0.0.2"   # imported as venomorm
    git checkout v0.0.1

## [Unreleased]

## [0.0.5] - 2026-12-10

### Added

- Under `venom serve`, model types follow your models: when the server starts or reloads after a file in `app/Models` changed, the stubs in `.venom/types` are written again. Only in a project that already ran `venom model:types`, and only under the reloading development server.

## [0.0.4] - 2026-12-10

### Added

- `venom model:types` writes type stubs for the app's models into a hidden `.venom/types` folder. An editor then knows each model's columns (typed from the table and the casts), its relationships (`post.author` is a User, `post.comments` a collection of Comments), and that `Post.find()` returns a Post. A name that is neither a column nor a relationship, such as `post.author_id`, is flagged. It is opt-in: nothing is written until the command runs, and Python never reads the stubs.
- The command points pyright and Pylance at the folder (`[tool.pyright] stubPath` in pyproject.toml) and keeps the folder out of git. `venom migrate` refreshes the stubs, but only in an app that already uses them.
- `Schema.getColumns(table)` lists each column with its type and whether it takes NULL.
- `Collection` is generic: `Collection[Post]` in a type hint. `RelatedCollection` is what a to-many relationship reads as, and is now public.

## [0.0.2] - 2026-12-09

### Added

- A model that sets neither `fillable` nor `guarded` takes its columns from its table, as the migration built it. Every column except the primary key and the timestamps can be mass assigned, and keys that are not columns (`_token`, `_method`, a typo) are left out.
- Such a model also gets casts from its column types: boolean, date, datetime, timestamp and json columns come back typed. Casts written on the model win.
- `Model.columns()` and `Model.columnTypes()` list the table's columns, read once and read again after any schema change.
- `SchemaBuilder.getColumnTypes(table)`.

### Changed

- Reading a column the instance has not loaded returns `None` instead of raising.

## [0.0.1] - 2026-12-09

The first release. The ORM.

[Unreleased]: https://github.com/Laozofficial/venom-orm/compare/v0.0.5...0.x
[0.0.5]: https://github.com/Laozofficial/venom-orm/compare/v0.0.4...v0.0.5
[0.0.4]: https://github.com/Laozofficial/venom-orm/compare/v0.0.2...v0.0.4
[0.0.2]: https://github.com/Laozofficial/venom-orm/compare/v0.0.1...v0.0.2
[0.0.1]: https://github.com/Laozofficial/venom-orm/releases/tag/v0.0.1
