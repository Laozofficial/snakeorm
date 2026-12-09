# Contributing to VenomORM

Read the Venom constitution first:
https://github.com/Laozofficial/venom/blob/main/docs/design.md

Rules that matter most here:

- Method names are Eloquent's. If Eloquent has it, spell it the same way.
- Readable variable names everywhere. No single-letter loop variables.
- SQL is produced by a grammar, never by string concatenation in a model or builder method.
- Every query takes bindings; user values never go into SQL text.
- Tests run on SQLite with no server. MySQL and PostgreSQL grammars are covered by
  `toSql()` assertions until a CI service exists.
