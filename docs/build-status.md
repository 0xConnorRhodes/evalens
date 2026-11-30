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
  branch in. The continuation is running on GLM 5.4 (thread
  mcp:b6ee2d8a-9ed4-4f89-bec0-3ab70a1df329, branch
  t3/m3-parity-finish): it merged t3/m3-reports cleanly and is
  doing the parity run, docs/parity.md, and the landing (merge
  to main, tag `m3`).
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
