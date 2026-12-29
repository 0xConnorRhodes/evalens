# Contributing

## Dev setup

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12+.

```sh
uv sync                      # create .venv with dev tools
uv run pytest                # test suite (no network, under 30 s)
uv run ruff check . && uv run ruff format --check .
uv run mypy                  # strict on evalens.services and evalens.db
uv run lint-imports          # layering contract
uvx pre-commit install       # ruff + gitleaks on every commit
```

## How to add a spec field

`src/evalens/migrations/0009_msrp_usd.sql` is the worked example.

1. Add one migration, `src/evalens/migrations/NNNN_<field>.sql`, with the
   next free number: `ALTER TABLE camera ADD COLUMN <field> <TYPE> CHECK (...)`
   (or a `camera_<field>` satellite table for a multi-valued field) plus
   `INSERT INTO spec_field (name) VALUES ('<field>');`. Released
   migration files are never edited; a data fix-up that SQL cannot
   express goes in a matching `NNNN_<field>.py` defining `migrate(conn)`.
2. Add one `Field` entry to `src/evalens/services/fields.py`: type,
   validator, label, filter operators, whether the agent may write it,
   and its research hint.
3. Add a sample value to `SAMPLES` in `tests/test_field_registry.py`.

`uv run pytest tests/test_field_registry.py` fails until the registry,
the `spec_field` rows, and the camera columns/satellites all agree.

## How to add a manufacturer file

Knowledge files live at `src/evalens/agent/manufacturers/<slug>.md`,
one per manufacturer, where `<slug>` is the manufacturer's slug (see
`evalens manufacturer list`). The file opens with YAML front matter:

```yaml
---
domains: [example.com, docs.example.com]
datasheet_url_templates: []
search_hints:
  - "Maker MODEL datasheet pdf"
---
```

`domains` lists the manufacturer's own hosts (the Fetcher and the
agent treat these as first-party sources). `datasheet_url_templates`
holds URL patterns with a `MODEL` placeholder when datasheets live at
predictable addresses; leave it empty when they do not.
`search_hints` are search query templates, also with a `MODEL`
placeholder. The body is plain markdown for the research agent: where
datasheets live, how model numbers decode, how each spec field is
derived for this maker, and known traps. Keep it to facts the agent
cannot get from a datasheet alone. `tests/test_knowledge.py` checks
that every seeded manufacturer has a knowledge file whose front
matter parses.

## Provider API keys

Evalens reads `EXA_API_KEY` and `PARALLEL_API_KEY` from the environment
and never stores them. Phoenix tracing additionally reads `ARIZE_API_KEY`,
`ARIZE_SPACE_ID`, `ARIZE_OTLP_ENDPOINT`, and `ARIZE_PROJECT_NAME` when
`EVALENS_PHOENIX=1`. The maintainer's copies are in `secrets.yaml`,
encrypted with SOPS to the admin age recipient named in `.sops.yaml`.
To run a command with them:

```sh
scripts/bin/with-provider-keys uv run evalens --data-dir "$DATA" \
    research run --runner answer --answer-product exa-agent --spec all --limit 1
```

The wrapper decrypts with `sops` (it needs the age key, in
`~/.config/sops/age/keys.txt` or `SOPS_AGE_KEY_FILE`), exports only those
keys into the command's environment, and writes nothing to disk. A
key already set in the environment wins, so a plain `export` keeps
working. To change a key, run `sops secrets.yaml`, and commit only the
encrypted file. Never commit a plaintext key or print one.

## How to run the eval

```sh
uv run evalens research eval                 # full set, Claude runner
uv run evalens research eval --limit 5       # first 5 cameras only
uv run evalens research eval --runner pi --pi-model provider/model
scripts/bin/with-provider-keys uv run evalens research eval --runner answer \
    --answer-product parallel-task --limit 5 --max-cost 1
```

The eval runs research against the packaged eval set
(`src/evalens/eval_set.json`: 30 audited cameras with expected field
values) in a scratch database, so it never touches your real data.
It prints field accuracy overall and per field, plus total cost and
cost per camera. Read accuracy per field, not just the headline: a
field that drops usually means a knowledge file or the procedure
prompt regressed. The Claude runner spends real Claude credits or
API budget; the Pi runner is the cheap pipeline check. An answer-product
eval also prints the verified and unverified split; its accuracy is a
separate arm and is never compared directly with agent runs.
