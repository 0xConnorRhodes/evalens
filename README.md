# Evalens

Custom agent harness for research and comparing security cameras.

![The review page, showing the synthetic example cameras queued for review](assets/review.png)

The screenshot shows the review page over the synthetic example
inventory from `examples/` (invented manufacturers and models, no
real camera list).

## Quickstart

```sh
uv tool install git+https://github.com/0xConnorRhodes/evalens
evalens serve
```

`evalens serve` needs zero configuration. It creates the database,
loads the manufacturer seeds, and opens the web UI in your browser.

To run the full path from the command line, use the synthetic
example spreadsheet in `examples/`:

```sh
evalens import examples/example-inventory.xlsx --spec all
evalens camera list
evalens report bom examples/example-inventory.xlsx --spec all
evalens report compatibility examples/example-inventory.xlsx --spec all
evalens report ccq examples/example-inventory.xlsx --spec all
evalens report equivalents examples/example-inventory.xlsx --spec all
```

Research fields are explicit. `import`, `research request`,
`research run`, and the reports require `--spec a,b` (or `--spec all`
for every researchable field except the datasheet, which the agent
always records). On a real terminal, omitting `--spec` opens an fzf
multi-select menu (Tab toggles, Enter confirms) with the
`research.spec` setting marked as suggested, then shows a summary
and asks yes or no before anything changes; `--yes` skips that
confirmation. Off a terminal, or with `--json`, nothing prompts: a
missing `--spec` is an error, and an explicit `--spec` is the
approval, so every command still works with stdin closed when
`--spec` is given. That yes/no question and the spec menu are the
only prompts, and they never read credentials.

Imported cameras start unresearched and flagged for research. Run
`evalens research run --spec all` to research them (see "How
authentication works"), then approve the results in the review page
or with `evalens review approve`. `--max-cost` counts model cost
plus external search and fetch fees; it is checked before each
camera starts, so a camera already in progress can overshoot.

## How authentication works

Evalens never handles, stores, or asks for credentials. Research runs
through one of two agent runners, and each runner's own tooling owns
authentication. Set `research.runner` to pick one:

- `claude` (the default) runs the Claude Code CLI through the Claude
  Agent SDK. Sign in once with `claude`, or set your own
  `ANTHROPIC_API_KEY`; the `research.auth` setting picks the route
  (login, api_key, or inherit, for Bedrock, Vertex, and other managed
  setups). On the login route the child environment scrubs stray API
  key variables, so a login cannot be silently outranked by a key.
- `pi` drives the same tools and task package through a headless Pi
  process, with any model from your local Pi catalog
  (`research.pi_model`, in the form `provider/model`). Pi's own
  configuration owns its credentials.

Before a run starts, `evalens research run` prints the runner and route
it will take.

## What the fetcher does

Every download goes through one Fetcher. It tries an honest request
first, and falls back to a browser-impersonating request only when
the honest one is refused (403); the `fetch.impersonate` setting
disables impersonation entirely. Requests are rate-limited per
domain. When a direct fetch fails, the Fetcher tries the Wayback
Machine and records the snapshot URL actually used. Only http and
https URLs are fetched, and hosts that resolve to private or
loopback addresses are refused.

Downloaded datasheets live in the datasheet cache at
`<data dir>/datasheets/<manufacturer-slug>/` (the `datasheets_dir`
setting can point it at a shared drive). Files are named with a
content hash, verified as real PDFs with at least one parseable
page before they count, and never downloaded twice: the cache
always wins and there is no automatic refetch. Page text is
extracted once at download time, so research and review work from
the cache, not the network. `evalens datasheet prune` removes cached
datasheets no camera references.

## License

MIT. See [LICENSE](LICENSE).
