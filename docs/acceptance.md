# Build staging and acceptance

The build runs as milestones M0 to M7. Each milestone is a fresh
dev session that reads this spec from the repo (docs/spec/ and this
file), works in a worktree on a `t3/` branch off `main`, and lands
by merging to `main` and pushing. Each milestone ends with: CI
green, a git tag (`m0`, `m1`, ...), and the owner's acceptance
pass (run by Winter) before the next milestone begins. A milestone
is not done because its session says so; it is done when its
checks below are observed passing.

## M0: skeleton and the Agent SDK spike

Repo skeleton around the already-committed spec: package layout
with the layer boundaries as real packages, pyproject (uv, Python
3.12+), ruff and type checker config, the import-linter contract,
pre-commit (ruff, gitleaks), GitHub Actions per quality.md, MIT
LICENSE, README / CONTRIBUTING / SECURITY.md / CHANGELOG skeletons
including the not-an-official-product disclaimer, and a pytest
skeleton including the stdin-closed harness.

Plus a throwaway spike (code under `spike/`, not packaged) that
answers every item below in writing in `docs/spike-auth.md`,
against the real Claude Agent SDK and the host's existing Claude
login. The spike's answers gate M4's design details.

- Auth route detection through the CLI/SDK surface only: how the
  tool knows whether a login exists, which route would be used,
  and what account/org information is available to print.
- Env scrubbing: confirm a set `ANTHROPIC_API_KEY` outranks a
  login when inherited, and that scrubbing the child environment
  makes the login route win.
- Settings isolation: confirm the agent runs with no user settings,
  CLAUDE.md, personal skills, hooks, or MCP servers when settings
  sources are set to none, and that the tool allowlist is exactly
  what the agent can call.
- In-process custom tools: an SDK custom tool calling a plain
  Python function in the same process, receiving and returning
  structured values.
- Cost and turns: confirm the result message carries turn count
  and cost, and what the cost figure means on the login route.
- No-login behavior: the exact failure shape when no auth exists
  at all, and when an API key is invalid.

Acceptance: repo exists and is private; `uv run pytest` passes;
CI green on the skeleton; `docs/spike-auth.md` answers every item
with observed behavior, not documentation quotes.

## M1: store

Migrations runner, the full schema (schema.md), connection
handling, the field registry, and seed loading (manufacturers and
aliases). Acceptance: constraint, migration, and consistency
tests green, including tests that try to violate both hard agent
rules; migrating a v0 database to head and opening a head database
with older code both behave as specified.

## M2: core services and CLI, no agent

Manufacturers, camera add/show/set/list with the filter language,
history, undo, import, export/import bundles, config, doctor.
A user can maintain a database entirely by hand. Acceptance: the
ported behavior checklist for these areas passes; every command
runs with stdin closed; `camdb config show` attributes every value
to its source; importing the same spreadsheet twice changes
nothing the second time.

## M3: HCL, equivalents, reports, parity

HCL sync (embedded-JSON fetch, datasheets.md), equivalents
matching, the Command Connector sizing math, and the four reports
over the shared pipeline, including implicit import, the
Assumptions sheet, and the CCQ form layout. The equivalents report
includes the MSRP column under its `--msrp / --no-msrp` flag
(blank until M5 populates prices; the column and flag are M3
deliverables). The dev-only
CouchDB-to-bundle converter (kept outside the shipped package)
loads the old data as a bundle through the normal import.
Acceptance: the parity check. Old tool and new tool run on the
same inputs over the converted data; report outputs are diffed;
every difference is either fixed or documented in
`docs/parity.md` as intended, with the reason.

## M4: datasheet cache and the research agent

The Fetcher, the datasheet cache with page-text extraction, the
agent tools, the orchestrator, the fake AgentRunner, then the
real SDK behind the seam (applying the M0 spike's answers), and
the Pi runner (docs/spec/research.md, "Pi runner"): a debug-only
AgentRunner implementation driving any model from the host's Pi
catalog through the same tools and task package. Acceptance:
the fake-agent suite passes; a real research run on five cameras
under the host's Claude login completes, with route printed,
evidence quotes recorded and verified, and per-camera cost on
the run items; and a run on the same five cameras through the
Pi runner with a named Pi model completes through the same
pipeline, with evidence verified and the run's model and route
recorded as the Pi model and `pi`.

## M5: knowledge

The manufacturer knowledge files and procedure prompt, built from
the old skills under the trap-inventory gate (research.md), and
the Verkada catalog function. Acceptance: every trap-inventory
item is mapped or explicitly dropped; the eval set runs and
reports field accuracy at or above the old workflow's accuracy on
the same cameras, with cost per camera; the owner's Verkada
verification (research.md) passes against the old CouchDB data,
and populated MSRP values spot-check correctly against Verkada's
published prices (the old data has no prices to compare).

## M6: web UI

Read-only pages first, then review, then research progress, then
the remaining parity routes. Acceptance: parity test green; the
Playwright browser tests pass (review happy path including a
page-quote jump, the keyboard flow end to end, research progress
during a run); `camdb serve` on a clean data dir opens the
browser on a working UI with the Verkada catalog flow reachable.

## M7: hardening and publication

Docs completed, the publication gate in quality.md executed
(history scan, deny-list grep, license audit), install tested
from a clean user account, examples/ synthetic spreadsheet runs
the full path. Acceptance: the definition of done below holds;
the repo flips public only on the owner's explicit word after
the gate report.

## Definition of done for v1

1. A clean-account install plus `camdb serve` works with zero
   configuration: database created, seeds loaded, browser opens.
2. The example spreadsheet runs the full path (import, research,
   review, report) with no stdin prompt anywhere.
3. A real research run completes under a Claude login and under
   an API key, printing the correct route for each.
4. Every CLI command has a test; every service operation has a
   CLI command and a web route.
5. Reports match the old tool on the parity inputs, or each
   difference is documented as intended in docs/parity.md.
6. The eval set meets the accuracy bar set at M5.
7. CI is green on Linux and macOS with no network access.
8. The publication gate passes and the employer-scope decisions
   recorded in the spec are reflected in what ships.
9. A second team member has installed it and produced a report
   without help.
