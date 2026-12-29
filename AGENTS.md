# Evalens agent guidance

Evalens is a CLI and web UI for importing camera inventory spreadsheets,
researching camera specifications, reviewing the proposed changes, and
writing inventory reports. When the user asks you to test the CLI or to
research a sheet, run the commands and report what they actually did. Do
not stop at describing the commands you would run.

Read `README.md` for the product overview, `examples/README.md` for the
synthetic example sheet, and `CONTRIBUTING.md` before changing code. The
installed help is the authority for exact flags:

```sh
uv run evalens --help
uv run evalens research run --help
```

Check the nested `--help` before using an unfamiliar subcommand. Do not
guess a flag from a similar command.

## Pick the database first

Without `--data-dir`, Evalens uses the user's real data directory. For
CLI tests, examples, and experiments, use a scratch directory and pass it
on every command. It is a root option, so it goes before the subcommand:

```sh
DATA=$(mktemp -d)
uv run evalens --data-dir "$DATA" doctor --json
uv run evalens --data-dir "$DATA" import --json path/to/inventory.xlsx
uv run evalens --data-dir "$DATA" camera list --json
```

Reuse the same `$DATA` for the whole task. Report its path when you
finish, and do not delete it unless the user asks. The research results
and reports from a test run may be the point of the run.

Use the default database only when the user asks for their real database
or the task plainly calls for updating it. If a real inventory sheet
arrives with no destination stated, a scratch database is the safe
default for a test. Say that you used one. Ask before importing into or
researching against the real database when the destination is unclear.

`--data-dir` isolates the database, backups, logs, and datasheet cache.
It does not isolate the user config file or a local `./evalens.toml`.
Check what is in effect before a run that depends on settings:

```sh
uv run evalens --data-dir "$DATA" config show --json
```

Each setting reports its source. Precedence is flags, then `EVALENS_*`
environment variables, then `./evalens.toml`, then the user config file,
then defaults. For a one-off test, prefer a flag or an environment
variable. Do not use `config set` for a temporary value. It writes the
user config file and changes later runs outside the scratch database.

Evalens never stores credentials. The `claude` and `pi` research
runners own their own sign-in. The Exa and Parallel providers and the
answer runner read `EXA_API_KEY` and `PARALLEL_API_KEY` from the
environment only, and Phoenix tracing (on `EVALENS_PHOENIX=1`) reads
`ARIZE_API_KEY`, `ARIZE_SPACE_ID`, `ARIZE_OTLP_ENDPOINT`, and
`ARIZE_PROJECT_NAME` the same way. On the maintainer's machines,
`scripts/bin/with-provider-keys COMMAND...` decrypts them from the
SOPS-encrypted `secrets.yaml` into that one command's environment.
Never ask the user to paste a password or API key into chat, never
print a key, and never put one in a command, file, or commit.

## Import a sheet and research it

This is the main workflow. The input is an `.xlsx` or `.csv` inventory
sheet.

1. Confirm the file exists. Do not edit the user's sheet unless they ask
   you to. Run a dry import first and read the JSON:

   ```sh
   uv run evalens --data-dir "$DATA" import --dry-run --spec all --json "$SHEET"
   ```

   `--spec` is required for `import`, `research request`, `research run`,
   and every `report` command: it names the fields to flag for research,
   as a comma list or `--spec all` for every agent-writable field. Pass
   it explicitly in agent runs. When it is omitted on a terminal, an fzf
   multi-select menu picks the fields and a yes/no confirmation follows;
   with stdin closed or piped, a missing `--spec` is a usage error, not
   a prompt.

   Check `rows`, `added`, `flagged`, `unmatched`, `near_matches`,
   `generic_skipped`, `blank_rows`, and `manufacturers_created`. A dry
   run against a fresh scratch directory still creates the scratch
   database. It does not add the cameras.

   If the manufacturer or model columns are not detected, pass
   `--manufacturer-column NAME|N` or `--model-column NAME|N`. Use the
   header name or column number from the sheet. Do not rename columns in
   the source file to make detection work.

2. Import for real, then look at what landed:

   ```sh
   uv run evalens --data-dir "$DATA" import --spec all --json "$SHEET"
   uv run evalens --data-dir "$DATA" camera list --input "$SHEET" --json
   uv run evalens --data-dir "$DATA" research queue --json
   ```

   Importing the same sheet again changes nothing. Imported cameras start
   unresearched, with the fields named by `--spec` flagged. That state is
   expected. It is not an import failure.

3. Before starting research, check the queue size, the effective runner
   settings, and the environment:

   ```sh
   uv run evalens --data-dir "$DATA" doctor --json
   uv run evalens --data-dir "$DATA" config show --json
   uv run evalens --data-dir "$DATA" research queue --json
   ```

   `research run` uses the network and can spend Claude credits or API
   budget. It works the queue one camera at a time. Use the limits the
   user gave you. For an open-ended CLI test, start with `--limit 1`,
   inspect the result, and only then continue within the scope the user
   asked for. Useful bounds are `--limit N`, `--max-cost USD`,
   `--manufacturer NAME`, and `--camera 'MFR,MODEL'` for one camera.
   Do not invent a budget the user did not set. If they asked you to
   research the whole sheet, run the whole queue for that sheet.

   `--max-cost` counts model cost plus external provider fees.
   `research run` can also choose the search and fetch providers with
   `--search` and `--fetch` (`anthropic`, `exa`, `parallel`, or
   `open-websearch`; fetch also accepts `none`), and override the
   prompts with `--prompt-file`, `--no-procedure-prompt`,
   `--manufacturer-prompt-dir`, or `--no-manufacturer-prompt`. Use
   those only when the user names a provider or a prompt variant.

   `--runner answer` replaces the agent loop with an answer product:
   `--answer-product parallel-task` (Parallel Task, processor from
   `--parallel-processor`, default `core`) or `--answer-product
   exa-agent` (Exa Agent, effort from `--exa-agent-effort`, default
   `medium`). One provider run per camera returns the fields with
   provenance; a verification pass then fetches each cited datasheet
   and searches its pages for the provenance excerpt. Only verified
   values reach the camera as pending changes; every value, verified
   or not, is kept in the run's answer record. Inspect it with
   `research answers [RUN] --json` (`--responses` adds the raw provider
   requests and responses). These runs are marked as answer products
   and graded separately from agent runs. Use them only when the user
   asks for an answer product.

   The cameras in `examples/example-inventory.xlsx` are invented. Do not
   spend research on them unless the user explicitly wants to test that
   failure path.

4. Run the research and watch it through the CLI:

   ```sh
   uv run evalens --data-dir "$DATA" research run --spec all --limit 1 --json
   uv run evalens --data-dir "$DATA" research status --json
   ```

   A long run needs a generous command timeout. While it runs,
   `research status` shows per-camera progress. If the user asks you to
   stop, or the run is clearly outside the agreed scope, use
   `research stop`. It stops after the current camera. Do not kill the
   process or edit the database to stop a run.

5. Inspect the outcome before reporting it:

   ```sh
   uv run evalens --data-dir "$DATA" research status --json
   uv run evalens --data-dir "$DATA" review list --json
   uv run evalens --data-dir "$DATA" review show 'MANUFACTURER' 'MODEL' --json
   uv run evalens --data-dir "$DATA" camera list --input "$SHEET" --json
   ```

   Research proposes changes. Pending review items are not approved
   facts, and a camera in the queue has not been researched yet. Report
   those states as they are. Do not approve your own research results
   unless the user explicitly asks you to approve them. Approval is the
   human review step. When approval is requested, show the pending
   changes and their evidence first, then approve one camera at a time
   with `review approve`. Use `--set FIELD=VALUE` only for a correction
   the user supplied or approved.

To flag more work without re-importing, use `research request` for one
camera or a filtered set; `--spec field,field` is required there too,
and `--note` passes a hint the user gave you. To test research quality itself rather than a
sheet, `research eval` runs the packaged eval set in a scratch database
and scores field accuracy. It also spends runner budget, so use
`--limit` for a quick check.

## Reports

Four reports read an inventory sheet and write an `.xlsx` file:

```sh
uv run evalens --data-dir "$DATA" report bom "$SHEET" --spec all --output "$OUT/bom.xlsx" --no-open
uv run evalens --data-dir "$DATA" report compatibility "$SHEET" --spec all --output "$OUT/compatibility.xlsx" --no-open
uv run evalens --data-dir "$DATA" report ccq "$SHEET" --spec all --output "$OUT/ccq.xlsx" --no-open
uv run evalens --data-dir "$DATA" report equivalents "$SHEET" --spec all --output "$OUT/equivalents.xlsx" --no-open
```

Always pass `--output` and `--no-open` in agent runs, so the file lands
where you expect and no viewer opens. The output path is the only stdout
line. Warnings go to stderr. Read them and pass them on. A warning that
models are unresearched means the report was written from incomplete
specs, not that the report failed.

Reports are not read-only. Each one imports its input implicitly, so
unknown models are added and flagged for research, and it syncs the
Verkada HCL mirror over the network when the mirror is missing or stale.
Use the same `$DATA` as the import and research steps, or the report
will describe a different database.

Use `--strict` when unmatched rows should fail the command. It exits 3
when any input row is unmatched. Pass `--count-column`, `--encoder-mp`,
`--missing-mp`, or `--replace` only from values in the sheet or values
the user gave you. Do not invent camera counts or resolutions to fill a
report. If `equivalents` warns that no Verkada cameras are marked
latest, the equivalents are blank. `research verkada` syncs the Verkada
catalog over the network and writes to the database. Run it only when
it is inside the task scope.

## Command map

- Inspect: `doctor`, `version`, `config show`, `camera list`,
  `camera show`, `manufacturer list`, `research queue`,
  `research status`, `research answers`, `review list`, `review show`, `db path`,
  `db check`, `hcl status`, `export`.
- Write: `import`, `camera add`, `camera set`, `manufacturer add`,
  `manufacturer alias`, `research request`, `research run`,
  `research verkada`, `review approve`, `config set`, `db backup`,
  `hcl sync`, and every `report` command.
- Delete or clear: `camera rm`, `manufacturer merge`, `research clear`,
  `datasheet prune`. These take `--yes` instead of prompting. Where a
  `--dry-run` exists, run it first and check the scope. Pass `--yes`
  only for a deletion the user asked for, with the target verified.
  Before a destructive command against the real database, take a backup
  with `db backup` and report the backup path.
- Serve: `serve` runs the web UI in the foreground. Bare `review` also
  starts the UI. The review page renders the datasheet itself, one page
  at a time with page and zoom controls; clicking a change row shows
  that page with the row's evidence quote highlighted, or a plain
  not-found message when the quote is not on the page. `Open raw PDF`
  serves the original file. In agent runs, pass `--no-open` and an explicit
  `--port`, run it in the background with a way to stop it, check that
  it answers, and stop it when done. Do not leave a server running.

Filters on `camera list`, `export`, and `research request` use repeatable
`-w` terms that are ANDed, for example `-w 'resolution_mp>3'`, plus
`-m NAME` for manufacturer. Prefer `--json` whenever you will read the
output yourself. Do not parse the table format.

## Output, exit codes, and failures

Almost no command prompts. The one exception is the spec menu above:
omitting `--spec` on a terminal opens the fzf picker and a yes/no
confirmation for `import`, `research request`, `research run`, and the
reports. Every other confirmation is a `--yes` flag, not a question,
and every command works with stdin closed (where a missing `--spec`
is an error). Stdout carries data.
Stderr carries progress, warnings, and the line that names the next step.
When scripting, capture them separately so JSON on stdout stays parseable.

Exit codes: 0 is success, 1 is a runtime failure, 2 is a usage or
config error, and 3 is a completed report with unmatched rows under
`--strict`. Check the exit code. A report file existing does not prove
the command succeeded, and a warning on stderr does not prove it failed.

When a command fails, keep the input sheet and the scratch database,
reproduce with the smallest command that still fails, and gather
`doctor --json` and `db check --json` from the same `$DATA`. Rerun with
the root `-v` flag when you need a traceback:

```sh
uv run evalens -v --data-dir "$DATA" camera list --json
```

Report the exact command, exit code, and stderr. Do not work around a
CLI failure by editing SQLite directly or calling the service layer from
Python. The point of these runs is to exercise the CLI as a user would.
Only go below the CLI when the user asks you to fix the code.

## Changing code

When the task is a code change rather than a CLI run, follow
`CONTRIBUTING.md`. The checks are:

```sh
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports
```

The layering is CLI and web over agent over services over db. Only
`evalens.db` touches SQLite. Released migration files are never edited.
Add a spec field or a manufacturer knowledge file by the procedures in
`CONTRIBUTING.md`, not by copying a nearby file and hoping the registry
tests pass.

## Data safety and reporting

Inventory sheets can name real customers and sites. Keep them, the
scratch database, generated reports, and cached datasheets out of git.
Do not copy sheet contents into commits, issues, or code. Write outputs
to the path the user asked for, or to a scratch directory you name in
your report. Check `git status` before finishing a task that generated
files in the repo.

Finish with observed facts, not intentions:

- which database you used, scratch path or the real one
- the commands you ran, in order
- import counts, unmatched rows, and manufacturers created
- queue size before and after, and the research run id, status, and
  cost when the CLI reports them
- what is pending review, and what you did not approve
- report file paths and the warnings printed while writing them
- failures with exit codes, and anything you left undone
