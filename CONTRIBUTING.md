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

<!-- TODO(M1): field registry walkthrough. -->

## How to add a manufacturer file

<!-- TODO(M5): camdb/agent/manufacturers/<name>.md format. -->

## How to run the eval

<!-- TODO(M5): eval set command and how to read its report. -->
