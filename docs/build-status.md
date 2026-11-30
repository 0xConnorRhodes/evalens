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
- M3 HCL sync, equivalents, reports, parity: session launched
  2026-11-30 (thread mcp:fa8935bd-fefe-4748-8d97-73d09fb972d7,
  branch t3/m3-reports), then FAILED on Claude credit exhaustion
  before landing. Salvage state, verified by Winter: the main
  implementation is committed in the worktree (b0f1a55, reports,
  HCL, equivalents, sizing; worktree suite 940 tests passing);
  the parity tools (tools/parity/) are written but uncommitted;
  the parity run itself, docs/parity.md, the merge, and the `m3`
  tag are still owed. Owner directed continuation on GLM 5.4
  (provider pi, model zai/glm-5.4). First GLM attempt launched
  2026-11-30 13:45 CST (thread
  mcp:577c20b6-e28b-4f1b-b67a-24123b94d658) failed immediately,
  attributed at the time to Z.ai quota exhaustion. Relaunch
  2026-11-30 14:11 CST (thread
  mcp:5792aecd-38b3-4b0c-9226-2653e2f75eb0, same title and
  branch) also FAILED instantly at provider start: run failed
  about 0.2 s after request, startedAt null, executedModel
  null, no model executed, and the MCP read exposes no error
  item. Z.ai quota checked by Winter around this relaunch was
  NOT exhausted (5-hour TOKENS_LIMIT 18 percent used before
  launch, 29 percent after; window resets 19:05 CST), so quota
  exhaustion is not supported as the cause of this second
  failure; the actual cause is unresolved from the MCP read.
  No further retry was made, per the relaunch instructions.
  M3 is still not landed: the parity run, docs/parity.md, the
  merge, and the `m3` tag are still owed, and M4 has not been
  launched.
- M4 datasheet cache and research agent: not started. Applies the
  M0 spike answers in docs/spike-auth.md and the verified recipes
  in docs/spec/research.md.
- M5 knowledge files, Verkada catalog function, eval set: not
  started. Populates `msrp_usd` (the M3 equivalents column reads
  it; blank until M5).
- M6 web UI: not started.
- M7 hardening and publication: not started. The repo flips
  public only on the owner's explicit word after the publication
  gate in docs/spec/quality.md.

## After the milestones

Winter personally tests every feature end to end (CLI, web UI,
and a real research run under the owner's Claude login), per the
definition of done in docs/acceptance.md, and sends failures back
to a dev session until they pass.
