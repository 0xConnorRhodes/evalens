# evalens Pi tracing extension

OpenInference-shaped spans from the Pi harness to Arize AX (Phoenix),
matching the trace shape the Claude Code CLI emits with its own
OpenTelemetry export. Loaded by the evalens Pi runner only when tracing
is on — a plain `pi` session never loads it.

## What it emits

One trace per camera research run (it joins evalens's trace through the
`EVALENS_TRACEPARENT` environment), with this shape:

```
evalens.camera                    (AGENT, emitted by evalens's Python tracer)
└── pi.interaction                (AGENT)   one per agent run
    ├── pi.llm_request            (LLM)     one per turn: model, tokens, cost
    └── pi.tool                   (TOOL)    one per tool call
        └── pi.tool.execution     (TOOL)    duration, success, redacted snippets
```

Span names carry the harness prefix (`pi.` where the CLI uses
`claude_code.`); kinds, attribute names, and parenting mirror the
Claude reference (`gen_ai.usage.*`, `llm.token_count.*`,
`llm.cost.*`, `session.id`, `openinference.span.kind`, ...). Tool
arguments and results are truncated snippets, never datasheet text.
The evalens tools themselves (fetch_datasheet, set_fields, ...) are
spanned by evalens in the tool-host process and appear as siblings of
`pi.interaction` under `evalens.camera`, the same nesting the Claude
runner shows.

Gaps against the Claude reference (Pi's extension API offers no
equivalent):

- No `blocked_on_user` span: headless Pi runs with an allowlist never
  gate on a permission decision.
- Model-call internals come from the turn boundary and the assistant
  message (`usage`, `stopReason`, `errorMessage`); request headers and
  retries are not exposed to extensions, so `pi.llm_request` has no
  per-attempt spans.

## Configuration

The extension reads its environment; with none it is inert:

| Variable | Meaning |
| --- | --- |
| `EVALENS_OTLP_TRACES_URL` | Full OTLP traces URL, e.g. `https://otlp.arize.com/v1/traces` |
| `EVALENS_OTLP_API_KEY` | Arize AX API key (sent as the `api_key` header) |
| `EVALENS_OTLP_SPACE_ID` | Arize AX space id (sent as the `space_id` header) |
| `EVALENS_OTLP_PROJECT` | Project name (resource attribute `openinference.project.name`) |
| `EVALENS_TRACEPARENT` | W3C traceparent of the evalens camera span (trace to join) |
| `EVALENS_RUN_META` | JSON: `mode`, `runner`, `model`, `manufacturer`, `camera_model` |

## Manual load (outside evalens)

```sh
set -a; source secrets-encrypted.env; set +a   # the variables above
pi -p --no-extensions -e "$(pwd)/evalens-tracing.ts" "reply with ok"
```

`evalens` does all of this itself when `EVALENS_PHOENIX=1` (see
`src/evalens/tracing.py`, `pi_extension_env`, and the PiRunner wiring);
there is nothing to install for a normal traced run.
