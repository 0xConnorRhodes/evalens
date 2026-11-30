# Quality: enforced rules, tests, and the public repo

The old codebase's audit findings are not a cleanup checklist.
Nothing is copied from the old repo, so most findings never exist
here. Each remaining finding becomes an automated guard in this
repo, so the pattern cannot grow back.

## Enforced rules

- Layering contract (import-linter): the CLI and web packages
  import only the service layer; only `camdb.db` imports
  `sqlite3`; the compatibility classification ladder lives in
  exactly one module. A violation fails CI. (Old finding: a second
  database client, and the classification ladder implemented
  twice, in the CCQ and compatibility reports. In this design the
  CCQ mapping and the ladder are two views of one classification
  module.)
- No-prompt rule: a test runs every CLI command with stdin closed
  and asserts it succeeds or exits 2; a lint rule bans `input(`
  outside the CLI package, and the CLI does not use it either.
  (Old finding: commands prompting mid-work and caching answers in
  a file written to the working directory. The tool never writes
  `camdb.toml`; it only reads it.)
- One platform module: opening files in a viewer and similar OS
  calls live in exactly one module; a lint rule bans them
  elsewhere. Clipboard features are dropped; stdout is the
  clipboard interface. (Old finding: macOS `open` / `pbcopy`
  scattered through five modules.)
- Secrets: gitleaks runs in pre-commit and CI, plus GitHub push
  protection on the repo. The tool holds no credentials by design:
  there is no database server and it never touches Claude auth.
- Types: a type checker runs strict on `camdb.services` and
  `camdb.db`. Ruff for lint and format.

## Test strategy

The whole suite runs in under 30 seconds, with no network and no
live services, in public CI. The old suite's valuable tests are a
behavior checklist: old test names enumerate behaviors the new
suite must cover, with bodies written fresh against the new code.
The old tautology tests and config-self-tests are not recreated.
Single-assert groups become parametrized cases.

- Pure unit tests, table-driven: normalizers and model keys, the
  classification ladder, equivalents scoring, the filter parser,
  channel rules, config precedence, date validation.
- Store tests against a temp file database built by the real
  migrations (built once per session, copied per test; not
  `:memory:`, because WAL and multi-connection behavior need a
  file). Tests try to violate every CHECK, FK, and trigger,
  including both hard agent rules.
- Migration tests: every historical version upgrades to head; a
  fresh schema and a fully migrated schema are identical; the
  registry = `spec_field` = columns consistency test.
- Service tests: the ported behavior checklist.
- Report tests assert row data and classification, not styling,
  plus one golden-file layout test per report (including the CCQ
  form layout).
- CLI tests per command, including JSON output shape, exit codes,
  and the no-prompt test.
- Web tests through the Flask test client, including Host and
  Origin rejection, and the CLI/web parity test (every service
  operation has a CLI command and a web route).
- Agent tests through the fake AgentRunner and fake Fetcher
  (research.md).
- Concurrency tests: two writers contending; two processes
  migrating at once.
- A small Playwright browser suite (3-5 tests: review happy path,
  keyboard flow, research progress) in a separate CI job.
- One property test: normalizer idempotence.
- Coverage is reported; a floor is gated only on the service
  layer.

## Fixtures

Synthetic only. The old repo's test spreadsheets are customer
camera lists and are never copied. `examples/` ships one synthetic
spreadsheet so a new user can run the full path immediately.

## Errors

Raw errors, with structure, because the team reports problems by
sending the error text:

- Expected errors: one line saying what failed, plus the exact
  command or setting that fixes it. No traceback.
- Unexpected errors: one summary line, then the raw exception type
  and message unaltered, then the path to the log file holding the
  full traceback (`-v` prints it inline).
- Never replace, paraphrase, or swallow the underlying message.
  Never print environment variable values in diagnostics.
- The web UI shows the same content in its error banner (web.md).

## Public repo, day one

- LICENSE (MIT), README (what it is, one screenshot, quickstart,
  how authentication works, what the fetcher does, and the line
  "This is not an official Verkada or Anthropic product"),
  CONTRIBUTING (dev setup, how to add a spec field, how to add a
  manufacturer file, how to run the eval), SECURITY.md,
  CHANGELOG.md.
- `pyproject.toml` with ruff and type checker configuration,
  `uv.lock` committed, pre-commit with ruff and gitleaks.
- GitHub Actions: lint, types, and tests on Linux and macOS,
  Python 3.12 and 3.13; gitleaks; dependency update automation.
  Windows best effort.
- Install line: `uv tool install git+https://github.com/0xConnorRhodes/camdb-public`
  until a PyPI name is confirmed available; the README must not
  promise a shorter form before that check.
- Dependency license audit before the public flip: no AGPL
  dependencies (see datasheets.md on PDF extraction).

## Publication gate (milestone M7)

Before the repo flips public, all of these pass:

- Full-history gitleaks scan, clean.
- A deny-list grep over the full history: customer names, internal
  hostnames, personal email addresses. Nothing from the old repo
  was ever committed here, so this is a verification, not an
  expectation of findings.
- Dependency license audit, clean.
- The README disclaimer is present.
- If any doubt remains about any file, publish from a single
  squashed commit instead of the working history.
