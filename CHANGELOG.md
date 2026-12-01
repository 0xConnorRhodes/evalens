# Changelog

All notable changes to this project are documented here. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- M0: repository skeleton (package layers, tooling, CI) and the Claude
  Agent SDK spike findings in `docs/spike-auth.md`.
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
  recorded in `docs/parity.md`: every difference is in a named,
  intended category.
- M4: the datasheet cache and the research agent. One Fetcher for all
  downloads (honest request first, browser impersonation only on a
  403, Wayback Machine fallback, SSRF guard, per-domain rate limit);
  cached datasheets are verified PDFs with page text extracted once.
  The research orchestrator works the queue through an AgentRunner:
  the Claude Agent SDK runner (the supported route), a fake runner
  for tests, and a debug-only Pi runner. Every researched value
  carries a datasheet quote that is verified against the page text
  before it can be approved.
- M5: manufacturer knowledge files for ten manufacturers, the
  research procedure prompt, `camdb research verkada` (syncs the
  published Verkada lineup and MSRP prices from verbatim page
  evidence), and the eval set with `camdb research eval` (30 audited
  cameras, field accuracy and cost per camera). Schema is now v12.
- M6: the web UI. `camdb serve` (and bare `camdb review`) opens a
  local UI with the review queue (dual pane, keyboard flow,
  page-quote jump), research progress, reports, HCL, config,
  database, and doctor pages. Every service operation has a CLI
  command and a web route, enforced by a parity test.
- M7: publication hardening. `examples/example-inventory.xlsx`, a
  fully synthetic spreadsheet that runs the whole path, guarded by
  `tests/test_examples.py`; the full-history publication scan in
  `docs/publication-scan.md`; a dependency license audit (no AGPL
  or GPL dependencies); and the README quickstart with a review
  page screenshot.
