# Changelog

All notable changes to this project are documented here. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- Phoenix tracing on Arize AX, off by default: with `EVALENS_PHOENIX=1`
  and the `ARIZE_*` values in the environment (the provider-keys wrapper
  exports them from `secrets.yaml`), research runs emit OpenInference
  spans — one agent span per camera, one tool span per tool call, chain
  spans for the mode 3 provider call and verification pass, and one span
  per per-field verify — to the `ARIZE_OTLP_ENDPOINT` ingest. Tracing
  never affects a run's behavior; payloads carry no datasheet text.
- The Claude runner passes the CLI its own OTel environment (traces need
  the enhanced telemetry beta flag; content stays redacted) and a
  `TRACEPARENT`, so the CLI's interaction, model-request, and tool spans
  land in the same AX project and trace as evalens's spans.
- `pi-extension/`: a Pi extension that replicates the observed Claude
  trace shape (interaction, llm_request, tool, tool.execution spans) for
  Pi runs, loaded by the Pi runner only when tracing is on. See its
  README.

### Changed

- The agent loop's write-time evidence check now uses the same matcher
  as the answer-product verification pass, and when the quoted page
  misses it also searches the pages immediately before and after
  before storing ``quote_verified`` false.

### Added

- Answer-product research runs. `research run` and `research eval`
  take `--runner answer --answer-product parallel-task|exa-agent`,
  with `--parallel-processor` (default `core`) and
  `--exa-agent-effort` (default `medium`), and the matching
  research.answer_product, research.parallel_processor and
  research.exa_agent_effort settings. One Parallel Task or Exa Agent
  run per camera answers the flagged fields through a structured
  output schema built from the field definitions and the research
  prompt's evidence standard. Migration 0014 stores each raw response
  and every returned value with its provenance, and marks the run
  with research_run.answer_product. A separate verification pass
  fetches each cited datasheet (one retry after a short delay for a
  failed fetch) and searches its pages for the provenance excerpt
  with tiered matching — exact spacing, whitespace-free,
  punctuation-insensitive, then a token window — recording each value
  as verified (with the page and the matching tier in the note),
  unverified (a document was fetched and searched and the excerpt is
  not in it), or unverifiable (no cited source could be searched at
  all: no excerpt, no citation, or every fetch failed). Only verified
  values reach the camera as pending changes.
  `research answers [RUN]` shows a run's
  values, provenance and verification; `--responses` adds the raw
  provider requests and responses. `research eval` scores answer
  runs from the answer record and reports the verified, unverified,
  unverifiable and no-value split. Migration 0015 widens the
  answer_field verification check to fit.
- The provider API keys are kept SOPS-encrypted in `secrets.yaml`,
  and `scripts/bin/with-provider-keys COMMAND...` runs one command
  with them decrypted into its environment. Keys exported in the
  environment keep working and take precedence.

### Fixed

- The Pi runner starts Pi with `--no-extensions`. A host with user
  extensions that register `web_search` or `web_fetch` (for example a
  desktop shell's web tools) conflicted with the evalens extension's
  registrations on Exa and Parallel runs, and Pi aborted before the
  first turn, failing every camera as "pi run ended without a finish
  call".
- Commands that take `--spec` no longer crash when run with stdin
  closed.
- `--max-cost` counts external fees on cameras whose outcome the
  evidence check reclassified.
- On the Claude runner, each Exa or Parallel search and fetch call is
  counted once. Earlier calls were re-added to the run item on every
  new call, inflating stored call counts and external cost and
  stopping `--max-cost` runs early.
- The Parallel search provider sends `max_results` under
  `advanced_settings`; the Search API rejected the top-level field
  with HTTP 422, so every Parallel search failed. Parallel extract
  asks for full page content up to the fetch limit explicitly.

### Changed

- Research run outcomes are checked against the changes the run
  actually recorded. A claimed success with no recorded fields is a
  failure, a claimed failure with every specified field recorded is
  a success, and a partial recording completes with only the
  recorded fields cleared from the queue; each run item's note
  carries the evidence count. When the Pi runner settles without a
  finish call, the failure note carries the model's closing text,
  and the research prompt states that every run must end with a
  finish call.

- The review datasheet pane renders pages as images that fill the
  pane width, with zoom and page navigation and a link to the raw
  PDF. Selecting a spec row shows its evidence page with the quoted
  text highlighted, or says plainly when the quote is not found on
  that page.

- Research spec selection is explicit. `import`, `research request`,
  `research run`, and the reports require `--spec a,b` or `--spec all`
  (every researchable field except the datasheet, which the agent
  always records). On a terminal, omitting `--spec` opens an fzf
  multi-select menu with the `research.spec` setting marked as
  suggested, followed by a summary and a yes/no confirmation
  (`--yes` skips it). Off a terminal or with `--json`, nothing
  prompts and a missing `--spec` is an error. `research.spec` no
  longer silently supplies fields. `research run --spec` now adds
  the selected fields as research requests for the cameras it will
  work. `--max-cost` counts model cost plus external search and
  fetch fees, checked before each camera starts.

- The project is renamed: CamDB is now Evalens. The Python package, the
  CLI command, and the GitHub repository are all `evalens`, and the
  project description is "Custom agent harness for research and
  comparing security cameras." Existing local state carries over on the
  first run after the rename: the platform config and data directories
  move from their camdb locations to the evalens ones, a database file
  named camdb.db is renamed to evalens.db in place, CAMDB_* environment
  variables are still honored when the matching EVALENS_* variable is
  unset, a ./camdb.toml local config file is still read when no
  ./evalens.toml is present, and bundles and eval sets written before
  the rename (format ids camdb-bundle and camdb-eval-set) still import.

### Added

- Agent guidance for running the CLI in `AGENTS.md` (with `CLAUDE.md`
  pointing at it): scratch-database isolation, the import, research,
  and review workflow, research cost bounds, report side effects,
  the command map, exit codes, and destructive-command rules.

- Selectable Exa and Parallel search and fetch providers, prompt
  overrides for research runs and evals, and run configuration and
  external tool cost telemetry.

- M0: repository skeleton (package layers, tooling, CI) and the Claude
  Agent SDK spike.
- M1: the store. SQLite schema v9 as numbered migrations applied on
  open (backup first, refusal of newer databases), the field registry,
  and packaged manufacturer seeds.
- M2: the core service layer and CLI without the agent. Spreadsheet
  import (auto-created manufacturers, typo detection, research flags,
  idempotent), NDJSON export and `import --bundle`, `camera
  list/show/add/set/history/undo/rm` with the `-w` filter language,
  `manufacturer list/add/alias/merge`, research queue bookkeeping
  (`queue/request/clear/status/stop`), `review list/show/approve`,
  `config show/path/set` with per-value source attribution, `db
  path/backup/check`, and `doctor`.
- M3: HCL sync from Verkada's published compatibility page, the
  equivalents matcher, Command Connector sizing, and the four reports
  (`report bom`, `report compatibility`, `report ccq`, `report
  equivalents`) over one shared pipeline with implicit import and an
  Assumptions sheet in every workbook. Parity against the old tool is
  every difference is in a named,
  intended category.
- M4: the datasheet cache and the research agent. One Fetcher for all
  downloads (honest request first, browser impersonation only on a
  403, Wayback Machine fallback, SSRF guard, per-domain rate limit);
  cached datasheets are verified PDFs with page text extracted once.
  The research orchestrator works the queue through an AgentRunner:
  the Claude Agent SDK runner, a fake runner
  for tests, and a Pi runner. Every researched value
  carries a datasheet quote that is verified against the page text
  before it can be approved.
- M5: manufacturer knowledge files for ten manufacturers, the
  research procedure prompt, `evalens research verkada` (syncs the
  published Verkada lineup and MSRP prices from verbatim page
  evidence), and the eval set with `evalens research eval` (30 audited
  cameras, field accuracy and cost per camera). Schema is now v12.
- M6: the web UI. `evalens serve` (and bare `evalens review`) opens a
  local UI with the review queue (dual pane, keyboard flow,
  page-quote jump), research progress, reports, HCL, config,
  database, and doctor pages. Every service operation has a CLI
  command and a web route, enforced by a parity test.
- M7: publication hardening. `examples/example-inventory.xlsx`, a
  fully synthetic spreadsheet that runs the whole path, guarded by
  `tests/test_examples.py`; a full-history publication scan; a dependency license audit (no AGPL
  or GPL dependencies); and the README quickstart with a review
  page screenshot.
