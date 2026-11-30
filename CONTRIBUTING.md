# Contributing

## Dev setup

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+.

```sh
uv sync                      # create .venv with dev tools
uv run pytest                # test suite (no network, under 30 s)
uv run ruff check . && uv run ruff format --check .
uv run mypy                  # strict on camdb.services and camdb.db
uv run lint-imports          # layering contract
uvx pre-commit install       # ruff + gitleaks on every commit
```

Design and rules live in `docs/spec/`; milestones and acceptance in
`docs/acceptance.md`. Read `docs/spec/quality.md` before sending a change.

## How to add a spec field

`src/camdb/migrations/0009_msrp_usd.sql` is the worked example.

1. Add one migration, `src/camdb/migrations/NNNN_<field>.sql`, with the
   next free number: `ALTER TABLE camera ADD COLUMN <field> <TYPE> CHECK (...)`
   (or a `camera_<field>` satellite table for a multi-valued field) plus
   `INSERT INTO spec_field (name) VALUES ('<field>');`. Released
   migration files are never edited; a data fix-up that SQL cannot
   express goes in a matching `NNNN_<field>.py` defining `migrate(conn)`.
2. Add one `Field` entry to `src/camdb/services/fields.py`: type,
   validator, label, filter operators, whether the agent may write it,
   and its research hint.
3. Add a sample value to `SAMPLES` in `tests/test_field_registry.py`.

`uv run pytest tests/test_field_registry.py` fails until the registry,
the `spec_field` rows, and the camera columns/satellites all agree.

## How to add a manufacturer file

<!-- TODO(M5): camdb/agent/manufacturers/<name>.md format. -->

## How to run the eval

<!-- TODO(M5): eval set command and how to read its report. -->
