# CamDB (camdb-public): overview and settled decisions

## What this is

A from-scratch reimplementation of the CamDB camera database tool as a
public-ready open source project. The old implementation lives at
`/home/connor/code/camdb` (CouchDB-backed). It is a read-only behavior
reference: nothing is copied from it, it is never edited, and no code,
test, fixture, or text moves from it into this repo. Where this spec and
the old tool's behavior disagree, this spec wins; the disagreements are
deliberate and recorded here.

The tool maintains a database of security cameras (third-party cameras
and Verkada's own cameras), researches their specifications from
manufacturer datasheets with a managed AI agent, and produces
spreadsheets used in solutions engineering work: bills of materials,
compatibility reports, CCQ form inventories, and Verkada equivalents.

## Form

- One Python package, `camdb`, managed with uv, installed with a single
  `uv tool install` command. Python 3.12+.
- Local SQLite database file per user. No server, no shared state.
  Every user runs an independent local instance.
- A CLI (Typer) and a local web UI (Flask) over one shared service
  layer. The web UI does everything the CLI does.
- License: MIT.
- The repo is private during the build and flips public only at the
  publication milestone, after the history scan in quality.md passes.

## Architecture

Layers, enforced by an import-linter contract (see quality.md):

- `camdb.db`: SQLite connection handling, migrations. The only module
  that imports `sqlite3`.
- `camdb.services`: all business logic. Services never print, prompt,
  exit, read environment or config, or open files in a viewer. Settings
  are resolved once at the edge and passed in. Every write takes an
  explicit `actor` argument (`human`, `agent`, `import`).
- `camdb.cli` and `camdb.web`: thin front ends. Each user-visible
  operation is one service function taking a typed request and
  returning a typed result. The CLI renders it; the web serializes it.
- `camdb.agent`: the research orchestrator and the agent tool
  implementations. Agent tools are plain Python functions that call
  the service layer; a thin adapter exposes them to the Claude Agent
  SDK. The agent never touches the database directly.

A Python field registry is the single definition of every camera spec
field: name, type, validator, label, filter operators, whether the
agent may write it, and a research hint. The CLI `set` command, the web
forms, the filter compiler, the agent tool schemas, the bundle format,
and the research prompt's field guidance all derive from it. A
consistency test asserts the registry, the `spec_field` table, and the
actual schema agree.

## Settled decisions (do not relitigate)

- Fully relational SQLite schema, no EAV, no JSON for specs
  (schema.md). JSON appears only in `field_change` old/new values.
- `kind` (third_party / verkada) lives on the manufacturer table, not
  on camera. A view exposes it per camera.
- Date fields accept `YYYY-MM-DD` and `YYYY-MM`.
- Everyone starts with an empty database. No CouchDB migration, no
  seed data file. The Verkada camera catalog is populated and kept
  current by a dedicated Verkada research function (research.md).
- Export/import bundles (NDJSON) ship in v1 (cli.md). Connor's old
  CouchDB data reaches this system only as test data: a dev-only
  converter (not shipped, not in this repo's package) writes a bundle,
  and the bundle is loaded through the normal import command.
- Auth: the tool never handles credentials. Research runs through the
  user's own Claude Code login or their own API key, selected by an
  explicit setting (research.md).
- The five Verkada-facing features are all in scope for the public
  version, as decided by the owner after item-by-item review: the CCQ
  report (with the form's layout and values), the compatibility
  classification ladder, the equivalents matching rules, the BOM
  rip-and-replace logic (flag renamed to `--replace`), and HCL sync.
- HCL sync downloads the list from the embedded JSON data in Verkada's
  public HCL web page with a plain HTTP fetch. No headless browser
  anywhere in this project.
- No interactive terminal review loop. Review is the web dual pane;
  the CLI provides list/show/approve primitives.
- No bulk approval of reviewed changes.
- Errors are shown raw, with structure (quality.md and cli.md).

## Non-goals for v1

- No shared or server-hosted database; no multi-user sync. Bundles are
  the sharing mechanism.
- No Windows support commitment (best effort only).
- No datasheet refetch command (planned v1.1; the cache always wins).
- No parallel research workers (`--jobs` is later; runs are
  sequential).

## Gates outside the build

These are the owner's, and none of them block building:

- Rotate the old CouchDB password (it is committed in the old repo's
  history and is treated as leaked).
- Confirm headless/SDK seat use with the Claude Enterprise admin
  before the team rollout.
- The publication milestone's history scan and disclaimer checks
  (quality.md) gate the public flip.
