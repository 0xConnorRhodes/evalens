# Schema

SQLite, STRICT tables, raw `sqlite3` (no ORM). `PRAGMA user_version`
is the migration authority; `schema_migration` is the readable
history. Migrations are numbered files in `camdb/migrations/`
(`NNNN_name.sql`, optional `NNNN_name.py` for data migrations),
forward-only, immutable once released, applied automatically on open
by a small hand-written runner:

1. If the database is newer than the code, refuse with a clear error.
2. Back up via the SQLite backup API to
   `backups/camdb-v{N}-{timestamp}.db` in the data dir.
3. `BEGIN IMMEDIATE`, re-read the version inside the lock, apply
   pending migrations in order, run `PRAGMA foreign_key_check`,
   commit.
4. Print one stderr line noting the migration and backup path.
   Automatic, not silent.

Per-connection pragmas on every open: `foreign_keys = ON`,
`busy_timeout = 5000`, `synchronous = NORMAL`. Journal mode WAL is
persistent. Write transactions use `BEGIN IMMEDIATE` and are never
held across a network fetch or a model call.

## Modeling rules

- One value per camera: a column on `camera`, even if sparse.
- Many values per camera: a satellite table.
- Closed enum: a CHECK. Enum that can grow: a lookup table (SQLite
  cannot alter a CHECK without a table rebuild; a lookup value is a
  plain INSERT).
- External reference data: its own table, joined (HCL).
- Derivable lists are not stored; they are queries over event rows.
- Natural key: (manufacturer, normalized model), enforced UNIQUE.
  Child tables reference the surrogate INTEGER primary key.
  `model` is display text; `model_key` is the normalized matching
  key, computed by one Python function (the same pattern for
  manufacturers).

## Tables

Lookups: `form_factor(name)`, `onvif_profile(code, description)`,
`spec_field(name)` (mirrors the Python field registry).

Manufacturers:

- `manufacturer(id, name UNIQUE, kind)` where kind is
  `third_party` or `verkada` (CHECK). Kind lives here, not on camera:
  in practice a manufacturer determines the kind (Verkada is the only
  verkada-kind manufacturer). `manufacturer add` takes `--kind`;
  `camera add` never does.
- `manufacturer_alias(alias_key PRIMARY KEY, manufacturer_id FK)`:
  every resolvable spelling including the canonical name, so a lookup
  is one probe. The old YAML alias data becomes packaged seed data,
  upserted when its hash changes.

Datasheets:

- `datasheet(id, url, local_path, sha256, downloaded_at, fetched_at,
  fetched_via, page_count, bytes, original_filename)`. `url` is
  UNIQUE when present (a URL is downloaded once), but nullable: a
  manually uploaded PDF has no URL. CHECK: at least one of `url`,
  `sha256` is present. `fetched_via` is `direct`, `wayback`, or
  `manual`.
- `datasheet_page(datasheet_id, page, text)`: the extracted text of
  every page, filled once at download time. Used for datasheet search
  and for mechanically verifying agent evidence quotes.

Cameras:

- `camera(id, manufacturer_id FK, model, model_key, status,
  datasheet_id FK, ...spec columns..., notes, created_at,
  updated_at)`, UNIQUE (manufacturer_id, model_key), plus UNIQUE
  (id, manufacturer_id) as the target for the alias composite FK.
- `status` is a stored column (deliberate denormalization) with
  values `new`, `research`, `review`, `audited`, owned by one
  transition function with invariant tests.
- Spec columns (typed, with CHECKs): `resolution_mp REAL > 0`,
  `form_factor` FK to the lookup, `channel_count INTEGER >= 1`,
  `channel_status` in (`inferred`, `verified`) with a CHECK that
  count and status are null together or set together, `environment`
  in (`indoor`, `outdoor`, `both`), `onvif_status`, `varifocal`
  INTEGER 0/1 (NULL = unknown), `rtsp` INTEGER 0/1, `release_date`,
  `discontinued_date`, `end_of_support_date`, plus columns the field
  registry defines as fields are added.
- `msrp_usd`: the manufacturer's published list price in USD, a
  registry field populated for Verkada cameras by the Verkada
  catalog function (research.md). NULL when no published price is
  known; a price is never estimated or inferred. It exists for the
  equivalents sheet (cli.md).
- Dates are ISO text in one of two shapes, `YYYY-MM-DD` or
  `YYYY-MM` (datasheets often give only a month). A CHECK enforces
  one of the two shapes; text sort orders both correctly. Document
  in code that a `YYYY-MM` value means "sometime in this month".
- `camera_v` view: camera joined to manufacturer, exposing
  `manufacturer_name` and `kind` so ordinary queries never re-derive
  them.
- Satellites: `camera_alias` (alternate model spellings; composite
  FK to `camera(id, manufacturer_id)` so an alias cannot disagree
  about the manufacturer), `camera_onvif_profile(camera_id,
  profile)`, `camera_mount(camera_id, mount)`.

HCL (mirror, never copied onto cameras):

- `hcl_entry(id, manufacturer_id FK, model, model_key,
  min_firmware, notes)`, UNIQUE (manufacturer_id, model_key).
- `hcl_sync(id, synced_at, source_url, entry_count)`.
- `camera_hcl` view: third-party cameras left-joined to `hcl_entry`
  on manufacturer + model_key, exposing `listed`, `min_firmware`,
  `notes`. A camera imported after a sync has its HCL status
  immediately. Sync replaces the mirror wholesale in one
  transaction. The fetch method is specified in datasheets.md.

Research:

- `research_request(camera_id FK, field FK to spec_field, note,
  requested_at)`, PK (camera_id, field). Replaces the old
  `to_research` list. `note` is a human hint ("the 2024 datasheet
  supersedes the 2021 one") shown to the agent on requeue.
- `research_run(id, status, pid, cancel_requested, started_at,
  heartbeat_at, finished_at, error, model, auth_route,
  max_cost_usd)`, status in (`running`, `completed`, `failed`,
  `cancelled`). A partial unique index enforces at most one running
  run. A run left `running` with a dead pid and a stale heartbeat is
  marked failed on next open.
- `research_run_item(run_id FK, camera_id FK, state, message,
  activity, turns, cost_usd, duration_s, started_at, finished_at)`,
  state in (`queued`, `running`, `done`, `failed`, `skipped`).
  `activity` is a short present-tense string overwritten on each
  agent tool call ("searching", "reading p.3 of 12"). The database
  is the progress channel: CLI and web poll these tables.

Audit and review:

- `field_change(id, camera_id FK, field FK to spec_field, old_value,
  new_value, actor, run_id FK, changed_at, reviewed_at, source_page,
  source_quote, quote_verified)`. Old/new values are JSON text
  (heterogeneous, never queried by value). `reviewed_at` NULL means
  pending review. Human edits insert rows with `actor = 'human'`
  and `reviewed_at` already set. The derived lists are queries:
  ever-changed fields are `SELECT DISTINCT field`, the review queue
  is the unreviewed rows, the latest pass is the rows of the latest
  run.
- Evidence: `source_page`, `source_quote`, `quote_verified` record
  the datasheet page and verbatim quote behind an agent-written
  value, and whether the service mechanically found the quote in
  that page's extracted text (research.md).
- Hard rule 1, enforced by a CHECK on `field_change`: an agent may
  never set `channel_status` to `verified`.
- Hard rule 2, enforced by a trigger on `field_change`: an agent
  may not write any field for a camera with no datasheet recorded
  (the datasheet write itself excepted). Datasheet-first is
  structural, not procedural.
- All writes go through one service function
  (`set_fields(camera, values, actor, run_id)`) that writes the
  camera update and the `field_change` rows in one transaction.
  Undo applies `old_value` and logs a new change.

## Adding a spec field (the worked example)

1. One migration file: `ALTER TABLE camera ADD COLUMN ...` (or a
   satellite) plus `INSERT INTO spec_field`.
2. One entry in the Python field registry: type, validator, label,
   filter operators, agent-writable, research hint.
3. The research prompt's field guidance is generated from the
   registry, so it follows automatically.
4. The consistency test (registry = `spec_field` = actual columns
   and satellites) fails CI if any step is missed.
