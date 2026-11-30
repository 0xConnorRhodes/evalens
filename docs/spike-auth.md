# Agent SDK spike: auth, isolation, tools, cost (M0)

Observed behavior from running the real Claude Agent SDK on the build
host. Every claim below comes from a run of `spike/run_all.py`; the
experiment name that produced it is given in brackets so it can be
re-run (`uv run python spike/run_all.py <name>`). Nothing here is
quoted from documentation. Personal identifiers (email, org id, org
name) are redacted.

## Setup

- `claude-agent-sdk==0.2.189` (pinned in `pyproject.toml`). The wheel
  bundles the Claude Code CLI at `claude_agent_sdk/_bundled/claude`,
  version `2.1.332`; the SDK prefers it over any `claude` on `PATH`.
  The host's own `claude` was the same version and gave identical
  `auth status` output [`auth_status`: `login_system_cli`].
- Host: Linux (NixOS), Python 3.12, an existing Claude Enterprise
  login (`claude.ai` OAuth). Auth state was never changed.
- Each probe runs in a child process with a constructed environment:
  only `HOME`, `PATH`, `USER`, `LANG`, `TERM` from a normal terminal,
  plus whatever the experiment adds. (The build session itself runs
  inside Claude Code, whose session variables were deliberately not
  passed through.)
- Model `claude-haiku-5-5`, one-line prompts, `max_turns` 1 to 3.
  Whole spike: 17 model invocations, about USD 0.01 at list price.
- "No login" is simulated by pointing `HOME` at an empty temp
  directory. On Linux the login lives under `~/.claude`, so this
  hides it fully.

## 1. Auth route detection

**Answer: `claude auth status` (JSON by default) is the detection
surface. Exit 0 = some auth exists, exit 1 = none. It must be run with
the scrubbed environment, because env credentials mask the login.**

Observed `claude auth status` results [`auth_status`]:

| Environment | exit | `authMethod` | `apiProvider` | account fields |
|---|---|---|---|---|
| login only | 0 | `claude.ai` | `firstParty` | `email`, `orgId`, `orgName`, `subscriptionType` (`enterprise`), `planTier`, `loginExpiresAt`, `storedClaudeAiLogin: true` |
| login + `ANTHROPIC_API_KEY` | 0 | `api_key` | `firstParty` | none; `apiKeySource: "ANTHROPIC_API_KEY"`; login not mentioned |
| login + `ANTHROPIC_AUTH_TOKEN` | 0 | `oauth_token` | `firstParty` | none |
| login + `CLAUDE_CODE_USE_BEDROCK=1` | 0 | `third_party` | `bedrock` | none |
| login + `CLAUDE_CODE_USE_VERTEX=1` | 0 | `third_party` | `vertex` | none |
| no login | 1 | `none` | `firstParty` | `loggedIn: false` |
| no login + `ANTHROPIC_API_KEY` | 0 | `api_key` | `firstParty` | `apiKeySource` |

- `auth status` does **not** validate credentials: a fabricated API
  key reports `loggedIn: true` with exit 0. Validity is only learned
  on the first model call (item 6).
- `claude auth status --text` prints a human summary: login method
  ("Claude Enterprise account"), organization, email, sign-in expiry.
  With no login it prints `Not logged in. Run claude auth login to
  authenticate.` and exits 1.
- The SDK also exposes the account after connect:
  `ClaudeSDKClient.get_server_info()["account"]` returned `email`,
  `organization`, `subscriptionType` ("Claude Enterprise"),
  `apiProvider` [`query_login`]. That requires starting a session, so
  `auth status` is the cheaper preflight.
- The `system`/`init` message of every run carries `apiKeySource`:
  `"none"` on the login route, `"ANTHROPIC_API_KEY"` when the key is in
  use [`query_login`, `query_key_inherited`]. This is the
  authoritative per-run confirmation of the route actually taken.

Printable account info on the login route: email, organization name,
subscription type, login expiry. No credential material appears in any
output.

## 2. Env scrubbing

**Answer: confirmed both ways. An inherited `ANTHROPIC_API_KEY`
outranks the login; removing it from the child environment makes the
login win.**

- Key inherited, login present [`query_key_inherited`]: init
  `apiKeySource: "ANTHROPIC_API_KEY"`, the call fails with
  `Invalid API key · Fix external API key` (HTTP 401). The login was
  not used as a fallback. The CLI also warned on stderr:
  `claude.ai connectors are disabled because ANTHROPIC_API_KEY or
  another auth source is set and takes precedence over your claude.ai
  login`.
- `ANTHROPIC_AUTH_TOKEN` inherited, login present
  [`query_authtoken_inherited`]: same precedence; fails with
  `API Error: 401 Invalid bearer token`.
- Key removed from the child env [`query_key_scrubbed_from_child_env`]:
  `apiKeySource: "none"`, call succeeds on the login.
- Key overridden with an empty string through
  `ClaudeAgentOptions(env={"ANTHROPIC_API_KEY": ""})` while still
  present in the parent env [`query_key_blanked_via_options_env`]:
  `apiKeySource: "none"`, call succeeds on the login.

How the SDK builds the child env (read in the installed SDK and
consistent with the runs above): `os.environ` minus `CLAUDECODE`, then
`options.env` on top. `options.env` can override but not delete a
variable, so the scrub for M4 is: set each scrubbed variable to `""`
in `options.env` (observed to work for `ANTHROPIC_API_KEY`), or remove
it from the environment passed to the process. Setting
`CLAUDE_CODE_USE_BEDROCK`/`VERTEX` flips `auth status` to
`third_party` (table above), so the `auto`/`login` scrub list must
include the cloud provider switches as research.md says.

## 3. Settings isolation and the tool allowlist

**Answer: `setting_sources=[]` removes user/project settings,
CLAUDE.md files, personal skills, user plugins, and project hooks and
MCP servers, but is not sufficient on its own. Three more options are
needed: `tools=[...]` (the real allowlist), `strict_mcp_config=True`
(claude.ai account connectors), and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`
(auto memory). `allowed_tools` is not an allowlist.**

Canary setup: a temp project dir as `cwd` with `CLAUDE.md` (canary
word), `.claude/settings.json` with `SessionStart` and
`UserPromptSubmit` hooks that touch a marker file, `.mcp.json` with a
stdio server, and `.claude/skills/canary-skill`. User level (not
modified): the owner's real `~/.claude/CLAUDE.md` (a "Persona"
section), 36 personal skills, one marketplace plugin, and the
account's claude.ai connectors.

| Observed in `init` / behavior | SDK defaults [`iso_defaults`] | `setting_sources=[]` + `tools` [`iso_none`] |
|---|---|---|
| project CLAUDE.md canary | model quoted it | `NONE` |
| user CLAUDE.md [`iso_user_claudemd_*`] | model quoted `# Persona` | `NONE` |
| project hooks | marker written; `hook_started`/`hook_response` messages | marker not written |
| skills listed | 66 (personal + project + bundled) | 20 bundled CLI skills only |
| plugins | user plugin + 5 builtin | 5 builtin only |
| MCP servers | project `.mcp.json` + 34 claude.ai connectors | only the SDK server passed in |
| tools | 28 built-ins | exactly the `tools` list plus SDK MCP tools |
| auto memory | n/a | `memory_paths.auto` under `~/.claude/projects/...` |

Details:

- **claude.ai connectors leak** with `setting_sources=[]` when no
  `mcp_servers` are passed: 34 servers with `source: "claudeai"`
  (one `pending`, rest `needs-auth`) [`iso_user_claudemd_none`].
  They disappeared when an SDK MCP server was passed, and with
  `strict_mcp_config=True` the list was exactly the SDK server
  [`iso_none_strict_mcp`, `iso_full_lockdown`]. M4 should always pass
  `strict_mcp_config=True`.
- **Auto memory** stays on with `setting_sources=[]`: `init` reports
  a memory directory under the user's `~/.claude/projects/`. Passing
  `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` in `options.env` removed it
  (`memory_paths: null`) [`iso_full_lockdown`]. With no write tools
  the agent cannot write memory, but the directory is user state and
  should be off.
- **Bundled skills, subagent types, and slash commands** remain
  *listed* in `init` even with `setting_sources=[]` and `skills=[]`
  (20 skills, 6 agents, 56 commands). They are unreachable because
  the `Skill` and `Task` tools are absent from `tools`; the model's
  self-reported tool list matched `tools` exactly
  (`WebFetch, WebSearch, mcp__camdb__lookup_camera`).
- **`tools` is the allowlist; `allowed_tools` is not.** With
  `tools=["WebFetch"]`, asked to run Bash, the model replied
  `NO_BASH`; `init.tools == ["WebFetch"]`
  [`allowlist_bash_attempt_tools_restricted`]. With only
  `allowed_tools=["WebFetch"]` (no `tools`), all 27 built-ins were
  present and the model **ran `echo spike` through Bash** without any
  denial [`allowlist_bash_attempt_allowed_tools_only`].
- **Custom tools must also be in `allowed_tools`.** With the SDK tool
  in `tools` (via the MCP server) but not in `allowed_tools`, the call
  was denied without prompting: tool result `Claude requested
  permissions to use mcp__camdb__lookup_camera, but you haven't
  granted it yet.`, and the result message's `permission_denials`
  listed it [`custom_tool_not_in_allowed_tools`]. So M4 passes the
  same list in both `tools` (built-ins) and `allowed_tools`
  (built-ins + `mcp__camdb__*`).
- Not verified: user-level hooks and user-level MCP servers in
  `~/.claude.json`, because the host has none configured and the
  spike does not modify `~/.claude`. Project-level hooks and MCP were
  verified with the canary; the same `setting_sources` gate governs
  the user level, but that is inferred, not observed.

## 4. In-process custom tools

**Answer: works. An SDK custom tool runs a plain Python function in
the same process and receives structured values.** [`custom_tool`]

- Defined with `@tool(name, description, json_schema)` and served via
  `create_sdk_mcp_server("camdb", tools=[...])` in
  `ClaudeAgentOptions.mcp_servers`. `init` shows it as
  `{"name": "camdb", "status": "connected", "source": "sdk"}` and the
  tool as `mcp__camdb__lookup_camera`.
- The handler recorded `os.getpid()` equal to the parent process pid:
  same process, no subprocess. It appended to a module-level list that
  the caller read afterwards, so shared in-process state works.
- Arguments arrived as a Python dict with native types:
  `{"manufacturer": str, "model": str, "fields": list}`.
- Return value: the handler returned both MCP `content` (text JSON)
  and `structuredContent`. The model received the text block
  (`[{"type": "text", "text": "{...}"}]`) and answered from it
  correctly (`8`). Whether `structuredContent` reaches the model was
  not distinguishable; M4 should return JSON text in `content`.
- Tool name is namespaced: `mcp__<server>__<tool>`.

## 5. Cost and turns

**Answer: the `ResultMessage` carries `num_turns`, `total_cost_usd`,
`duration_ms`, `usage`, and per-model `model_usage`. On the login
route the cost is a client-side estimate at API list price, labeled
`costBasis: "list"`; nothing is billed per token on a seat.**

- `num_turns`: 1 for a single reply, 2 for tool call + answer
  [`custom_tool`, `allowlist_*`].
- `total_cost_usd` was non-zero on the Enterprise login (e.g.
  `0.0002449` for "Reply with exactly: ok") [`query_login`] and equals
  the sum of `model_usage[*].costUSD`.
- `model_usage["claude-haiku-5-5"]` includes `costBasis: "list"`,
  `provider: "firstParty"`, token counts split by input, output,
  cache read, and 5m/1h cache creation.
- The figure is reproducible from tokens: both runs fit the same
  per-token rates (implied 0.10 USD/MTok input, 0.50 output, cache
  read 0.1x input, 1h cache write 2x input). It is computed by the
  CLI from token counts, not reported by a billing system.
- `model_usage` token totals can exceed `usage` (1176 vs 2 input
  tokens in `query_login`): the CLI makes auxiliary calls that are
  counted in `model_usage` and in `total_cost_usd`. Use
  `total_cost_usd`, not `usage`, for per-camera cost.
- Failed auth calls report `total_cost_usd: 0`, `num_turns: 1`.
- Not verified: cost on the API-key route (no valid key was used).
  M4 labels login-route costs as API-equivalent estimates, as
  research.md specifies; the `costBasis: "list"` field is the signal.

## 6. No-login and invalid-key behavior

**Answer: neither case raises an exception. The SDK yields an
`AssistantMessage` with `error="authentication_failed"` and a
`ResultMessage` with `is_error=True` but `subtype="success"`. M4 must
check `is_error`, not `subtype`, and should preflight with
`claude auth status`.**

No auth at all [`query_no_login`]:

- `AssistantMessage.error == "authentication_failed"`, text
  `Not logged in · Please run /login`.
- `ResultMessage`: `subtype="success"`, `is_error=True`,
  `result="Not logged in · Please run /login"`,
  `api_error_status=None` (no HTTP call made),
  `terminal_reason="api_error"`, `num_turns=1`, `total_cost_usd=0`,
  `duration_ms` about 100.
- `init.apiKeySource == "none"` (same value as a working login, so it
  cannot be used to detect "no login").
- No exception, no stderr. The probe process exited 0.

Invalid API key, with or without a login [`query_no_login_bad_key`,
`query_key_inherited`]:

- `AssistantMessage.error == "authentication_failed"`, text
  `Invalid API key · Fix external API key`.
- `ResultMessage`: `subtype="success"`, `is_error=True`,
  `api_error_status=401`, `terminal_reason="api_error"`,
  `total_cost_usd=0`.
- With a login also present, stderr adds the "connectors are
  disabled ... takes precedence over your claude.ai login" warning.

Invalid `ANTHROPIC_AUTH_TOKEN`: `API Error: 401 Invalid bearer token`,
otherwise the same shape [`query_authtoken_inherited`].

`claude auth status` for no login: exit 1, `loggedIn: false`,
`authMethod: "none"` (item 1). This is the preflight signal for the
"run `claude` once and sign in" message.

## What M4 takes from this

1. Preflight: run `claude auth status` (bundled CLI) with the scrubbed
   env. Exit 1 → the no-auth message. Otherwise print `authMethod`
   and, for `claude.ai`, `orgName`/`email`.
2. Scrub by setting `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
   `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX` (and other
   provider switches) to `""` in `options.env` for `auto`/`login`.
3. Options: `setting_sources=[]`, `strict_mcp_config=True`,
   `skills=[]`, `tools=[built-ins]`, `allowed_tools=[built-ins +
   mcp__camdb__*]`, `env` with `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`,
   `cwd` a dedicated empty directory.
4. Confirm the route per run from `init.apiKeySource`.
5. Treat `ResultMessage.is_error` (plus `AssistantMessage.error` and
   `api_error_status`) as failure; `subtype` stays `"success"` on auth
   errors. Distinguish `rate_limit` via `AssistantMessage.error`
   (enumerated in the SDK; not triggered in this spike).
6. Record `total_cost_usd` and `num_turns` per camera; label the cost
   by `model_usage[*].costBasis`.

## Not verified

- User-level hooks and `~/.claude.json` MCP servers (none exist on the
  host; not planted, to leave `~/.claude` untouched).
- macOS: the login lives in the Keychain, so an empty `HOME` may not
  simulate "no login" there. Linux only.
- Any successful API-key run, and cost on that route (no valid key
  used).
- Rate-limit failure shape (not triggered).
