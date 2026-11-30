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
