# External data: datasheet cache and HCL sync

## Datasheet cache

Datasheets are downloaded deterministically, cached on the user's
machine, and never downloaded twice.

- Location: `<data dir>/datasheets/<manufacturer-slug>/`, with a
  `datasheets_dir` config override (a shared drive lets a team
  share PDFs across separate databases).
- File name: `<original-filename-slug>-<sha256[:8]>.pdf`. Not
  model-based: one series datasheet serves many models, and the
  database maps models to files. Two URLs whose bytes are
  identical share one file on disk while remaining two datasheet
  rows.
- The cache always wins. A datasheet row means "this URL as
  fetched on this date"; there is no automatic refetch, ever. A
  refetch command is v1.1, not v1.
- No eviction. A few hundred PDFs is on the order of 1-2 GB.
  `camdb datasheet prune` removes files and rows no camera
  references. `camdb db check` verifies cached files exist and
  match their hashes: a missing file with a known URL is
  re-downloaded lazily; a hash mismatch is reported, never
  silently accepted.

## Fetch rules

All retrieval goes through one Fetcher implementation (research.md
defines the test seam).

- http/https only. Refuse private and loopback addresses (the
  agent chooses URLs; this is the SSRF guard).
- Try an honest request first. Fall back to a browser-impersonating
  request only when the honest one is refused. Rate-limit per
  domain. A config switch disables impersonation entirely. This
  behavior is documented in the README.
- Wayback Machine fallback when the direct fetch fails; record
  the snapshot URL actually used in `fetched_via` / the row.
- Writes are atomic: download to a temp file, verify, then rename
  into place.
- Verification before a download counts as a datasheet: `%PDF`
  magic bytes and at least one parseable page. A PDF with no text
  layer is recorded and reported as "scanned, no text", not as a
  success. Size cap 100 MB, with timeouts.
- Page text is extracted once, at download time, into
  `datasheet_page`. Extraction uses a pure-wheel library
  (pypdfium2 or pdfplumber; the M4 milestone picks one and
  records why). No system `pdftotext` binary: it would break the
  one-command install. No PyMuPDF: its AGPL license is
  incompatible with this project's distribution.

## HCL sync

The HCL mirror (schema.md) is refreshed from Verkada's public HCL
page, `https://www.verkada.com/security-cameras/command-connector/hcl/`.

- The page's server-sent HTML embeds the complete compatibility
  list as JSON data (model name, manufacturer, minimum firmware,
  notes): 1,057 entries from 65 manufacturers as of 2026-11-30.
  The sync is one plain HTTP GET plus extraction of that embedded
  list. No headless browser, no Playwright, no CSV button.
  (Verified by the owner before this spec was written.)
- The parser is strict: if the embedded list is not found or does
  not parse, the sync fails with the raw error and changes
  nothing. It never imports an empty or partial list silently.
- Sync replaces the mirror wholesale in one transaction and
  records the sync in `hcl_sync` (time, source URL, entry count).
- Reports auto-sync when the mirror has never synced or is stale
  past a configurable age, warning and proceeding on the stale
  data when offline (cli.md).
