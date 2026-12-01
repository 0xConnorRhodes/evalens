# Build status

State of the milestone build, kept current by Winter (the
orchestrating agent) so any session, on any model, can pick the
build up from this file plus docs/spec/ and docs/acceptance.md.
The spec is the contract; this file is only the progress record.

## Procedure

- One milestone at a time, in order. Each milestone is a fresh
  dev session (T3 project camdb-public on mainframe) that reads
  the spec from this repo, works in a worktree on a `t3/` branch
  off `main`, lands by merging to `main` and pushing, and tags
  the merge commit (`m0`, `m1`, ...). Branches are not deleted.
- Sessions so far ran on provider `claudeAgent`, model
  `claude-opus-5-5`, mode full-access. If Claude credits run out,
  Winter checks in with the owner before switching models; the
  brief for each milestone is model-agnostic and everything a new
  session needs is in this repo.
- After each session reports done, Winter runs the acceptance
  pass for that milestone (docs/acceptance.md): pull main, run
  the full test suite, confirm CI green on the tag, spot-check
  the milestone's own criteria. Only then is the next milestone
  launched.
- Briefs follow one shape: what is already landed, the spec files
  to read first, the deliverables restated concretely, the tests
  expected, the landing steps, and a final report covering what
  was built, test output, CI status, and any spec ambiguity.

## Milestones

- M0 skeleton, CI, Agent SDK spike: done, accepted 2026-11-30.
  Tag `m0`. Spike findings live in docs/spike-auth.md and the
  load-bearing ones are folded into docs/spec/research.md.
- M1 store (migrations, schema, registry, seeds): done, accepted
  2026-11-30. Tag `m1`. 351 tests passing at acceptance.
- M2 core services and CLI (no agent): done, accepted 2026-11-30.
  Tag `m2`. 693 tests passing at acceptance.
- M3 HCL sync, equivalents, reports, parity: the original Claude
  session (thread mcp:fa8935bd-fefe-4748-8d97-73d09fb972d7,
  branch t3/m3-reports) FAILED on Claude credit exhaustion before
  landing, leaving the implementation committed at b0f1a55
  (worktree suite 940 tests passing, verified by Winter) and the
  parity tools uncommitted (backed up at
  /home/connor/m3-parity-tools/ on mainframe). The owner directed
  continuing on GLM 5.4. Two relaunches onto the existing
  t3/m3-reports branch failed instantly at provider start (not a
  quota problem: the Z.ai window read 18-29% used; a probe
  session on a fresh branch completed normally). Working recipe:
  launch on a FRESH branch and have the session merge the old
  branch in. The continuation ran on GLM 5.4 (thread
  mcp:b6ee2d8a-9ed4-4f89-bec0-3ab70a1df329, branch
  t3/m3-parity-finish): it merged t3/m3-reports cleanly,
  committed the parity tools (b978040), and was most of the way
  through a substantial rewrite of the parity runner when it
  died at 15:00 CST. Cause, verified against the Z.ai quota API:
  the 5-hour window hit 100% used; it resets 19:05 CST
  2026-11-30. Its uncommitted work (run_parity.py and
  couch_to_bundle.py revisions, a pyproject change) is intact in
  its worktree. Still owed: the parity run itself,
  docs/parity.md, the landing merge, and the `m3` tag. The owner
  then switched the remainder to Muse Wonder (2026-11-30): the
  GLM thread is settled, its uncommitted files are salvaged at
  /home/connor/m3-salvage/, and the Wonder continuation is
  running (thread mcp:96697c7a-bdb8-4ff5-8e33-902b05c7b180,
  branch t3/m3-wonder-finish) with instructions to merge
  t3/m3-parity-finish, copy in the salvage, finish the parity
  run, write docs/parity.md, land on main, and tag `m3`. The
  owner also directed the same day that the dev session queue be
  generalized beyond Forge; once that lands (queue entry
  sess-e7f55a67b7a8), CamDB milestones M4 onward are enqueued
  through the queue instead of launched directly.
  LANDED and ACCEPTED (orchestrator acceptance pass, 2026-11-30):
  merged to main as 3e69e8e and tagged m3; docs/parity.md records
  969 differences, all in named intended categories, 0
  unexplained. The acceptance ran the full suite on main (940
  passed) and read parity.md in full. The one failed main CI run
  (46520687751) is explained: every job passed except the macOS
  py3.13 test job, which was cancelled by the workflow
  cancel-in-progress concurrency when the next push to main
  landed minutes later; the newest main run is green.
- M4 datasheet cache and research agent: landed on main and
  tagged m4, 2026-11-30 (branch t3/m4-datasheets-agent, kept).
  Built through the dev session queue (entries sess-c1dc22145434
  and sess-f130771813c9; the first launch failed instantly at
  provider start, a malformed first reply from the model bridge,
  not quota). Delivered: the Fetcher with honest-first and
  impersonation fallback, SSRF guard, per-domain rate limit, and
  Wayback fallback; the datasheet cache with pypdfium2 page-text
  extraction, scanned-PDF detection, and `camdb datasheet prune`;
  the agent package (tools, orchestrator, fake runner, Claude SDK
  runner applying the M0 spike answers, and the Pi runner). Full
  suite at landing: 985 passed. The brief forbade live
  Claude-runner runs (they spend the owner Claude credits), so
  acceptance here is the five-camera Pi-runner proof: five
  synthetic Acme cameras researched through `camdb research run
  --runner pi --pi-model muse/muse-coding`, both runs recorded
  with model muse/muse-coding and auth_route pi, every
  resolution_mp change carrying a verbatim quote with
  quote_verified true, all five cameras left in the review queue.
  The Claude-login acceptance run stays with the orchestrator,
  gated on the owner go-ahead. The Pi runner (directed by the
  owner 2026-11-30) is a debug-only AgentRunner implementation
  that drives any model from the host's Pi catalog through the
  same tools via a generated Pi extension whose tools shell out
  to `camdb.agent.pi_tool_host`; Claude stays the default and the
  only supported route for real research. Spec:
  docs/spec/research.md, "Pi runner".
  ACCEPTED (orchestrator acceptance pass, 2026-11-30): the full
  suite on main was run by the orchestrator (985 passed), CI is
  green on the m4 tag and the main merge, and config show,
  research status, datasheet prune -n, and the research run
  flags were exercised against a scratch database. One
  acceptance item remains open: the five-camera research run
  under the owner Claude login, gated on the owner go-ahead
  because it spends Claude credits. Disposition the same day:
  the owner runs the Claude-route test himself after his
  monthly limits reset (2026-12-01), and Winter tests research
  through the Pi runner on Muse Coding, which is also the
  build model for the remaining milestones.
- M5 knowledge files, Verkada catalog function, eval set:
  landed on main and tagged m5, 2026-11-30 (branch
  t3/m5-knowledge-catalog, kept). Enqueued through the dev
  session queue (entry sess-45b60b794035, Muse Coding).
  Delivered: docs/trap-inventory.md with 428 items from the 11
  old research skills, 394 mapped to a knowledge file or the
  research procedure prompt and 34 dropped with reasons;
  manufacturer knowledge files for the nine old-skill
  manufacturers plus Verkada, in domains /
  datasheet_url_templates / search_hints front matter;
  `camdb research verkada` syncing Verkada's published pricing
  page (migration 0012, verkada_sync), creating missing lineup
  cameras, flagging them for research, clearing `latest` for
  delisted models, and recording MSRP only from verbatim,
  quote-verified page evidence; and the eval set
  (src/camdb/eval_set.json: 30 audited cameras, 162 expected
  field values, all nine manufacturers) with the runner-agnostic
  harness and `camdb research eval`. Full suite at landing:
  1009 passed; ruff, ruff format, mypy and lint-imports clean.
  Live Verkada proof into a scratch database: lineup 49, rows
  created 49, research requests added 735, prices recorded 49
  (e.g. CD22 $799, CD32 $999, CD43 $1,199, each with a verified
  verbatim quote); a second run created 0 rows and added 0
  requests and 0 prices. Pi-runner eval proof (muse/muse-coding,
  first 5 eval cameras, no Claude runner run): field accuracy
  4/28 (14.3%), cost $0.00; AV4655DN scored 4/5 and the other
  four scored 0 because the Pi tool set has no web search and
  guessed datasheet URLs returned 404/403, which the items
  record in their failure notes. The Claude-runner eval baseline
  stays gated on the owner. Follow-up (2026-11-30, landed on
  main, no new tag): the Pi runner now bridges the owner's
  open-websearch MCP server (stdio, MODE=stdio) into the
  headless run with the same spawn-and-register extension
  mechanism the old research agent used, registering its tools
  as open_websearch_<name> alongside the five camdb tools; the
  runner probes the server for the --tools allowlist and
  records the full tool list in each run transcript. A custom
  in-tree search backend was built first and removed again on
  the owner's correction. Re-running the same 5-camera Pi eval
  subset: field accuracy 22/28 (78.6%), cost $0.00 (AV20185DN
  4/6, AV4655DN 4/5, AV1355DN 4/4, 12.0W-H5A-FE-DC1 4/7,
  12C-H5A-4MH 6/6), up from 4/28.
  Follow-up ACCEPTED (orchestrator acceptance pass,
  2026-11-30): the full suite on main was run by the
  orchestrator (1039 passed), and the custom search backend
  is confirmed removed from the tree; the Pi runner bridges
  the owner's open-websearch MCP server instead.
  ACCEPTED (orchestrator acceptance pass, 2026-11-30): the full
  suite on main was run by the orchestrator (1009 passed) and
  the CI blocking jobs are green (the windows py3.12 failure is
  the pre-existing best-effort job; macos py3.13 was still
  running at check time). One follow-up went back the same day:
  the Pi-runner eval proof scored 4 of 28 because the headless
  Pi tool set has no web search or fetch, so the agent could
  not reach sources; the session is adding both tools to the Pi
  extension and re-running the same 5-camera subset. The trap
  inventory (428 items, 394 mapped, 34 dropped with reasons) is
  the owner review gate.
- M6 web UI: landed 2026-11-30 (branch t3/m6-web-ui, Muse
  Coding). Flask + Jinja + htmx with vendored Bootstrap 5, no
  external assets; every service operation has a web route
  (parity test in tests/test_web.py); review dual-pane with
  keyboard flow, research progress polling, reports, HCL,
  config, database and doctor pages; `camdb serve` on waitress
  (127.0.0.1:8765, busy-port probe of /healthz). 1030 tests
  passed, ruff/format/mypy/lint-imports clean, Playwright suite
  4 passed in a separate CI job.
  ACCEPTED (orchestrator acceptance pass, 2026-11-30): the full
  suite on main was run by the orchestrator (1030 passed); the
  main CI run concluded success including the Playwright job
  (the windows py3.12 failure remains the pre-existing
  best-effort job). The orchestrator also served a scratch
  database himself: /healthz, home, review, and research all
  answered, a foreign Host header got 403, and the home page
  carries no external asset references. One follow-up went
  back the same day: bare `camdb review` must open the web UI
  on the review queue as docs/spec/cli.md specifies; the
  session had left it as help output. That follow-up landed
  the same day: bare `camdb review` now opens the web UI on
  the review queue through the same launch path as
  `camdb serve`; 1033 tests passed.
- M7 hardening and publication: enqueued through the dev
  session queue 2026-11-30 (entry sess-ab45fe84746f, branch
  t3/m7-hardening-publication, Muse Coding; the first launch
  failed instantly at provider start on the model bridge's
  canned first reply, and the queue retry re-enqueued the
  milestone as sess-2dba61fa750b; the
  second launch failed instantly the same way and was retried
  as sess-0f9bdb07ea0d). Preparation and
  verification only: the brief forbids flipping the repo public
  and forbids rewriting git history. The repo flips public
  only on the owner's explicit word after the publication

  gate in docs/spec/quality.md.

## After the milestones

Winter personally tests every feature end to end (CLI, web UI,
and a real research run under the owner's Claude login), per the
definition of done in docs/acceptance.md, and sends failures back
to a dev session until they pass.
