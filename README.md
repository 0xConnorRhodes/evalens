# CamDB

A local database of security camera specifications. CamDB researches
camera specs from manufacturer datasheets with a managed AI agent and
produces spreadsheets for solutions engineering work: bills of
materials, compatibility reports, CCQ form inventories, and Verkada
equivalents.

This is not an official Verkada or Anthropic product.

![The review page, showing the synthetic example cameras queued for review](docs/images/review.png)

The screenshot shows the review page over the synthetic example
inventory from `examples/` (invented manufacturers and models, no
real camera list).

## Quickstart

```sh
uv tool install git+https://github.com/0xConnorRhodes/camdb-public
camdb serve
```

`camdb serve` needs zero configuration. It creates the database,
loads the manufacturer seeds, and opens the web UI in your browser.

To run the full path from the command line, use the synthetic
example spreadsheet in `examples/`:

```sh
camdb import examples/example-inventory.xlsx
camdb camera list
camdb report bom examples/example-inventory.xlsx
camdb report compatibility examples/example-inventory.xlsx
camdb report ccq examples/example-inventory.xlsx
camdb report equivalents examples/example-inventory.xlsx
```

No command prompts, ever. Every command works with stdin closed.
Imported cameras start unresearched and flagged for research. Run
`camdb research run` to research them (see "How authentication
works"), then approve the results in the review page or with
`camdb review approve`.

## How authentication works

CamDB never handles, stores, or asks for Claude credentials. Research
runs the unmodified Claude Code CLI through the Claude Agent SDK, and
that CLI owns authentication: either your own Claude Code login (run
`claude` once and sign in) or your own `ANTHROPIC_API_KEY`. The
`research.auth` setting picks the route explicitly.

Before a run starts, `camdb research run` prints the route it will
take. Detection runs `claude auth status` through the CLI itself;
CamDB never reads credential or keychain files. With
`research.auth = auto` (the default) or `login`, the child
environment scrubs `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, and
the cloud provider variables, so a stray key cannot silently outrank
a login and bill the wrong account. `api_key` requires the key
route; `inherit` scrubs nothing, for Bedrock, Vertex, and other
managed setups. The route actually taken is confirmed per run from
the Agent SDK init message. Costs on the login route are labeled as
list-price estimates; no per-seat charge exists there to report.

A debug alternative exists for pipeline testing: setting
`research.runner = pi` and `research.pi_model` to a model in your
local Pi catalog (for example `muse/muse-coding`) drives the same
tools and task package through a headless Pi process instead. It is
not the supported route for real research, and the command prints a
warning line naming the model before it starts.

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
the cache, not the network. `camdb datasheet prune` removes cached
datasheets no camera references.

## License

MIT. See [LICENSE](LICENSE).
