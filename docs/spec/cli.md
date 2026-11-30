# CLI

Typer. Noun groups with verbs. One name means one thing everywhere.
stdout carries data; stderr carries progress and logs. No command
ever prompts, for anything, under any circumstances: missing input
is a usage error raised before work starts, naming the flag and the
config key that could supply it. A test runs every command with
stdin closed (quality.md).

## Command tree

- `camdb import FILE...`: ingest spreadsheets. `--spec a,b`,
  `--no-research`, `-n`.
- `camdb import --bundle FILE`: load an export bundle. `-n`.
- `camdb export [FILE]`: NDJSON bundle of cameras, manufacturers,
  aliases, datasheet records, and change history. `-w`, `-m`.
- `camdb research run`: run the managed agent with live progress.
  `-m`, `--spec`, `--limit N`, `--max-cost USD`, `--camera MFR
  MODEL`, `--format json` (NDJSON events).
- `camdb research queue`: what is flagged. `-m`, `--format`.
- `camdb research request MFR MODEL`: flag one camera, or a filter
  set with `-w`. `--spec a,b`.
- `camdb research clear`: drop flags. `-m`, `-w`, `-y`.
- `camdb research status [RUN]`: current or past run. `--format`.
- `camdb research stop`: set cancel_requested; the run ends after
  the current camera.
- `camdb research verkada`: the Verkada catalog function
  (research.md).
- `camdb review`: open the web UI on the review queue.
- `camdb review list | show | approve`: pending cameras, one
  camera's changes old to new, approve (with `--set field=value`
  edits applied as human changes first).
- `camdb camera list` (alias `camdb list`): filter and list. `-w`,
  `-m`, `-k`, `--status`, `--input FILE`, `--columns`, `--format`,
  `-o`.
- `camdb camera show | add | set | history | undo | rm`: one
  camera. `add` takes `--set field=value`; kind comes from the
  manufacturer. `rm` and `undo` require `-y`.
- `camdb report bom | compatibility | ccq | equivalents INPUT`:
  the four reports over one shared pipeline and flag set.
  Report-specific flags: bom takes `--encoder-mp`, `--missing-mp`,
  and `--replace MFR,...|all` (the rip-and-replace designation:
  those manufacturers' cameras are replaced by their Verkada
  equivalents instead of counted as connector cameras).
  Equivalents takes `--msrp / --no-msrp` (default `--msrp`): the
  sheet lists each third-party model, its Verkada equivalent, and
  that model's MSRP (schema.md); a model with no known price shows
  a blank. The same flag applies to the equivalents sheet inside
  the bom report when `--replace` produces one. The web UI
  exposes the same toggle (parity).
- `camdb hcl sync | status`.
- `camdb manufacturer list | add | alias | merge`. `add` takes
  `--kind`.
- `camdb datasheet prune`: remove unreferenced cached files and
  rows.
- `camdb serve`: the web UI. `--port` (default 8765), `--host`
  (default 127.0.0.1), `--open` / `--no-open`.
- `camdb config show | path | set`.
- `camdb db path | backup | check`.
- `camdb doctor`: SQLite version, data dir and config paths, Claude
  auth state, datasheet cache health. Troubleshooting only; no
  command requires running doctor first (each command runs its own
  preflight: research checks auth, reports auto-sync HCL when it
  has never synced or is stale past a configurable age, warning and
  proceeding when offline).

Camera addressing: two positionals, `MFR MODEL`, resolved through
the same alias normalization as import. `--id N` is the escape
hatch.

## Flag conventions

- `-o, --output PATH`: output file; report default is
  `<input-stem>.<report>.xlsx` beside the input.
- `-n, --dry-run`: everything except commit; print what would
  change. (Not `-d`.)
- `-y, --yes`: confirm a destructive action. Without it the command
  errors; it never asks.
- `-m, --manufacturer NAME`: repeatable or comma-separated,
  alias-resolved.
- `-k, --kind third_party|verkada`: a filter flag only. Default
  `third_party` where a default is needed.
- `-w, --where EXPR`: filter term, repeatable, ANDed.
- `--format table|json|csv` on read commands; `--json` shorthand.
- `--open / --no-open`: reports default to no-open (config can
  restore auto-open); `serve` defaults to opening the browser.
- `--count-column NAME|N`: quantity column. Its presence alone
  selects column counting; absence means count rows. (The old
  `--count-method` is gone.)
- `--strict`: exit 3 when any input row is unmatched.
- Exit codes: 0 ok, 1 runtime failure, 2 usage or config error,
  3 completed with unmatched rows under `--strict`.

## Behaviors

- Reports import implicitly. `camdb report bom customer.xlsx` on
  an empty or partial database adds the unknown models, flags them
  for research, still writes the report with those rows marked
  unresearched, and prints the follow-up command
  (`camdb research run`). `import` remains for loading without
  reporting.
- Unknown manufacturers at import: auto-create by default, listed
  in the summary. If a name is a near match to a known manufacturer,
  skip the row and print the suggestion instead (it is almost
  always a typo). `manufacturer merge` repairs mistakes.
- Every report writes an "Assumptions" sheet into the workbook:
  the effective values (count column, encoder and missing
  megapixels, replace list) and where each came from. Answers
  travel with the output, never in a hidden cache file.
- Import is idempotent: re-importing the same sheet changes
  nothing.
- Reports print the output path as the only stdout line.
- Ctrl-C during a research run finishes the current camera and
  marks the run cancelled.

## Filter language

One term per `-w`, ANDed. Grammar: `FIELD OP VALUE`, operators
`= != > >= < <= ~` (contains, case-insensitive), and `FIELD?`
(is set) / `!FIELD?` (is not set). A comma in the value means
any-of. On multi-valued fields, `=` means contains. No OR and no
nesting in v1. Field names come from the registry; unknown fields
error with suggestions. Terms compile through the registry
whitelist to parameterized SQL; user text is never interpolated.
The web filter builder emits the same term structure.

## Config

Precedence, highest first: flags; environment (`CAMDB_*`); a
`./camdb.toml` in the working directory (read-only, never written
by the tool; per-customer-folder settings are a real workflow);
the user config at the platform config dir (`~/.config/camdb/` on
Linux) via platformdirs; built-in defaults. `camdb config show`
prints each effective value with its source.

The data dir (platformdirs; `~/.local/share/camdb/` on Linux)
holds `camdb.db`, `datasheets/<manufacturer-slug>/`, `backups/`,
and `logs/`. A `datasheets_dir` config override exists so a team
can share PDFs across separate databases on a shared drive.
Credentials are never in config, in any file, at any layer.
