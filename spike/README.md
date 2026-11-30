# Agent SDK spike (M0, throwaway)

Not part of the package. Answers the M0 spike items; findings are in
`docs/spike-auth.md`.

- `probe.py`: one SDK `query()` with options from a JSON argument; prints a
  JSON summary (init message, tool calls, result, exception). Redacts email
  and org id.
- `run_all.py`: drives every experiment, each `probe.py` run in its own child
  process with a deliberately constructed environment. Writes
  `spike/out/<experiment>.json` (gitignored).

Run: `uv run python spike/run_all.py [experiment ...]`
