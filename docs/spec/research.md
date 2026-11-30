# Research: the managed agent

The tool runs the research agent itself, end to end, inside the
`camdb research run` command. There is no separate agent session,
no skill folder the user manages, and no human message bus.

## Authentication

The tool never handles, collects, stores, or intermediates Claude
credentials. It drives the unmodified Claude Code CLI through the
Claude Agent SDK (Python), and that CLI owns authentication.

- `research.auth` setting: `auto` (default), `login`, `api_key`,
  `inherit`.
  - `auto`: if a Claude Code login is present, use it, and scrub
    `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, and cloud provider
    variables from the child environment so a stray key cannot
    silently outrank the login and bill the wrong account. Print
    one line saying what it did. (M0 spike, verified: scrubbing is
    done by setting each variable to an empty string in the SDK
    options env, because options env can override but not delete;
    an inherited key otherwise outranks the login and the login is
    not used as a fallback.)
  - `login`: require the login route; scrub as above.
  - `api_key`: require the key route.
  - `inherit`: scrub nothing. The escape hatch for Bedrock, Vertex,
    and other managed setups.
- Detection uses only the CLI/SDK surface, never reading
  credential or keychain files directly. (M0 spike, verified:
  preflight is `claude auth status` run under the scrubbed
  environment; exit 1 means no auth. The route actually taken is
  confirmed per run from the init message's `apiKeySource`.
  Authentication failure does not raise: it arrives as a result
  message with `is_error` set while the subtype still reads
  "success", so failure checks key on `is_error`.)
- Before a run starts, print the route and, for a login, the
  account or organization the CLI reports. When no auth exists,
  the message names the exact command to run (`claude` once, sign
  in) and the API key alternative, and nothing else.
- Isolation: the agent runs with no user Claude Code configuration.
  No `~/.claude` settings, no CLAUDE.md, no personal skills, no
  hooks, no MCP servers from the user's setup. Every teammate's
  research behaves identically regardless of their personal setup.
  The verified recipe (M0 spike, docs/spike-auth.md): settings
  sources set to none, `strict_mcp_config` on (without it the
  account's claude.ai connectors leak in), skills set to none,
  auto memory disabled via the child env, a dedicated empty
  working directory, and the tool allowlist expressed through the
  SDK's `tools` option, which is the real allowlist; the
  permission list alone does not restrict anything (verified: with
  only a permission list set, the model ran shell commands). The
  tool's own SDK tools are listed in both places, as the spike
  found they are denied otherwise.
- Costs on the login route are labeled as API-equivalent
  estimates; no per-seat charge exists there to report.
- `research.model` is a config value, defaulting to the current
  Sonnet tier for cost reasons. Cheaper tiers are adopted only
  after measurement against the eval set (below).

## Orchestration

Plain Python owns control flow and all status transitions. The
agent is invoked fresh, once per camera:

- Context isolation (one camera's sources never pollute another's
  prompt), failure isolation, and clean accounting: turns, cost,
  and duration land on `research_run_item`.
- Resume is rerunning the command; the queue is the database.
- Queue order: manufacturer, then model (series datasheets and
  prompt caching reuse well in that order).
- Each `set_fields` call commits immediately as unreviewed
  changes, so partial progress survives a mid-camera failure.
- Two failed attempts on a camera send it to review with the
  agent's failure note and no changes (see web.md, failed-research
  review).
- `--limit` and `--max-cost` bound a run. No confirmation prompt.
- The orchestrator stops cleanly on a rate limit and reports it as
  such; a seat's allowance is shared with interactive Claude Code
  use, so exhaustion mid-run is an expected, handled case.
- Transcripts are written to `logs/runs/<run>/<camera>.jsonl` and
  pruned after 30 days. A running average over finished items
  produces the ETA and projected cost shown during the run.

Deterministic pre-steps run before any model call for a camera:

1. Manufacturer URL templates (from the manufacturer knowledge
   file) are tried directly for a datasheet.
2. Already-cached series datasheets are full-text searched
   (`datasheet_page`) for the model string and offered as
   candidates.

## Agent tools

An explicit allowlist; nothing else exists in the agent's world.
There is deliberately no shell and no file access: web and PDF
text is untrusted input, and the worst case of a successful
prompt injection is a wrong field value that a reviewer sees next
to its evidence quote.

- Built-in web search and web fetch.
- `fetch_datasheet(url)`: the datasheet pipeline (datasheets.md).
- `read_datasheet(id, pages)`: extracted page text.
- `search_datasheet(id, query)`: full-text search over a cached
  datasheet.
- `set_fields(values)`: each value carries a datasheet page
  number and a short verbatim quote. The service mechanically
  verifies the quote appears in that page's extracted text and
  records `quote_verified` with the change. The database's two
  hard rules (schema.md) apply to every call.
- `finish(outcome, note)`: ends the camera's invocation.

## Knowledge packaging

Knowledge is injected deterministically from Python, not loaded
as Agent SDK skills (skill loading is model-discretionary and
conflicts with the settings isolation above). Three sources:

1. One procedure prompt, `camdb/agent/prompts/research.md`:
   workflow and judgment only (how to find a datasheet, what
   counts as evidence, when to give up). The old open-websearch
   skill folds into this prompt and the `fetch_datasheet` tool.
2. Field guidance generated from the field registry: each entry's
   `research_hint`, rendered for only the fields requested for
   this camera.
3. One file per manufacturer, `camdb/agent/manufacturers/<name>.md`:
   YAML front matter the code uses (domains, datasheet URL
   templates, search hints) plus prose sections for naming,
   series structure, and known traps. Users may add or override
   files in `<config dir>/camdb/manufacturers/`.

The refactor of the old 11 skills into this shape is gated on a
trap inventory: before refactoring, extract a numbered list of
every distinct quirk, URL pattern, and warning in the old skills;
after refactoring, every item is mapped to its new location or
explicitly marked dropped. The owner reviews the inventory, not
the prose. Database rules restated in the old skills are deleted,
not moved: the tools and the database enforce them now.

## The Verkada catalog function

`camdb research verkada` keeps the Verkada camera catalog
populated and current. Verkada releases new cameras periodically,
so the catalog is maintained by research, never by a seed file or
an import.

- A dedicated Verkada knowledge file (same format as the other
  manufacturer files, specific to Verkada's own site, naming, and
  product lines) drives a special flow: enumerate Verkada's
  current camera lineup from Verkada's public pages, create
  camera rows for models not yet present, and flag Verkada
  cameras for research (new models fully; existing models for
  fields affected by a newer datasheet).
- The per-camera research then runs through the same orchestrator
  and tools as third-party research, with the Verkada knowledge
  file injected.
- The Verkada flow also captures each model's MSRP from Verkada's
  published pricing (their public store and pricing pages), with
  the same page-and-quote evidence discipline as any other field,
  and refreshes it on re-research. A model with no published price
  keeps a NULL `msrp_usd`; prices are never estimated.
- Acceptance: the owner's test runs this function and compares
  the populated specs for the current Verkada line against the
  old CouchDB Verkada collection; mismatches are defects.

## Eval set and test seams

- An eval set of about 30 cameras with known-correct specs, drawn
  from the old audited data across all nine researched
  manufacturers, in bundle form. Run after the knowledge refactor
  and before any prompt or model-default change; it reports field
  accuracy and cost per camera.
- `AgentRunner` protocol: `run(task, tools) -> result`. The real
  implementation wraps the Agent SDK; the fake takes a script of
  (tool, args) calls and executes them against the same tool
  functions, so tests exercise the real service paths with no
  model.
- `Fetcher` protocol for all network retrieval, with fixture PDFs
  and failure cases (HTML instead of PDF, 403, timeout).
- One opt-in live test (`pytest -m live`), excluded from CI.

## Pi runner (debug and testing only)

A third `AgentRunner` implementation, the Pi runner, exists so
the research pipeline can be exercised against a real model
without spending Claude credits. The Claude runner (Agent SDK)
remains the default and the only supported route for real
research; the Pi runner changes nothing about it.

- Selection: config `research.runner = claude | pi` (default
  `claude`), with a per-run override on the research commands.
  `research.pi_model` names the model in the form the user's
  local Pi install uses (`<provider>/<model>`, for example
  `muse/muse-coding` or `zai/glm-5.4`). Any model in the local
  Pi catalog must work; no model is hardcoded or special-cased.
- Same contract as the Claude runner: the same task package
  (procedure prompt, registry-generated field guidance,
  manufacturer knowledge), the same tool surface
  (`fetch_datasheet`, `read_datasheet`, `search_datasheet`,
  `set_fields` with page and quote per value, `finish`), and the
  same `research_run` / `research_run_item` recording, with the
  Pi model id recorded as the run's model and the auth route
  recorded as `pi`. The tool implementations stay single Python
  implementations behind the seam, shared by every runner. Web
  search and fetch map to whatever the local Pi setup provides,
  and the run records what was used.
- Mechanism: the build verifies against the local Pi install how
  a headless Pi run exposes custom tools (extension or MCP) and
  documents the choice in the repo. The shim is a driver around
  the Pi process, not a second agent implementation.
- Guardrails: selecting the Pi runner prints a clear line that
  it is a debug runner, not the supported Claude route, naming
  the model about to run. The eval set may run on it for pipeline
  testing, but the accuracy bar in the definition of done is
  judged on the Claude runner. A Pi run consumes no Claude
  credits unless the chosen Pi model itself routes through
  Claude, which is the user's explicit choice and is printed
  before the run starts.
