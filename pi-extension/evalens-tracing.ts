/**
 * The evalens Pi tracing extension: OpenInference-shaped spans from the Pi
 * harness to the same Arize AX ingest as evalens's own spans.
 *
 * Loaded only when tracing is on (PiRunner passes it with `-e` and the
 * EVALENS_OTLP_* environment). Without the environment the extension is
 * inert: no spans, no network.
 *
 * It replicates the trace shape observed from the Claude Code CLI's own
 * OpenTelemetry export (the reference specification, captured 2026-12-29):
 *
 *   <remote parent: evalens.camera AGENT span, shared trace>
 *   └── pi.interaction              (AGENT)  one per agent run
 *       ├── pi.llm_request          (LLM)    one per turn
 *       └── pi.tool                 (TOOL)   one per tool call
 *           └── pi.tool.execution   (TOOL)
 *
 * Span names keep the harness prefix (pi. vs claude_code.); kinds,
 * attribute names, and parenting match the reference. Content stays
 * redacted: tool input and output are truncated snippets, never page
 * text. The evalens tools themselves (fetch_datasheet, set_fields, ...)
 * are spanned by evalens's Python tracer in the tool-host process, which
 * joins the same trace — this extension spans the harness around them.
 */

import { appendFileSync } from "node:fs";
import { type Span, spansToOtlp, Tracer } from "./otlp.ts";
const DBG = (m: string) => { try { appendFileSync("/tmp/ext-debug.log", m + "\n"); } catch {} };

interface PiApi {
  on(event: string, handler: (event: any, ctx: any) => Promise<void> | void): void;
}

const config = {
  url: process.env.EVALENS_OTLP_TRACES_URL ?? "",
  apiKey: process.env.EVALENS_OTLP_API_KEY ?? "",
  spaceId: process.env.EVALENS_OTLP_SPACE_ID ?? "",
  project: process.env.EVALENS_OTLP_PROJECT ?? "evalens",
  traceparent: process.env.EVALENS_TRACEPARENT ?? "",
  meta: safeJson(process.env.EVALENS_RUN_META ?? "{}"),
};

function safeJson(text: string): Record<string, string> {
  try {
    const parsed = JSON.parse(text);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

const buffered: Span[] = [];
const tracer = new Tracer("pi", (span) => buffered.push(span));

export default function (pi: PiApi) {
  if (!config.url) return; // tracing off: inert

  let interaction: Span | null = null;
  let session: Record<string, string> = {};

  let exporting = false;

  async function flush(): Promise<void> {
    if (exporting || buffered.length === 0) return;
    exporting = true;
    const batch = buffered.splice(0);
    try {
      DBG(`flush: posting ${batch.length} spans to ${config.url}`);
      const response = await fetch(config.url, {
        method: "POST",
        headers: {
          "content-type": "application/x-protobuf",
          api_key: config.apiKey,
          space_id: config.spaceId,
        },
        body: spansToOtlp(batch, config.project),
      });
      DBG(`flush: response ${response.status}`);
      if (!response.ok) {
        const text = await response.text().catch(() => "");
        DBG(`flush: error body ${text.slice(0, 300)}`);
        process.stderr.write(`evalens tracing: otlp export ${response.status}\n`);
      }
    } catch (error) {
      DBG(`flush: threw ${String(error)}`);
      process.stderr.write(`evalens tracing: export failed: ${String(error)}\n`);
    }
    exporting = false;
    if (buffered.length > 0) void flush();
  }

  function baseAttrs(): Record<string, string | number | boolean> {
    const attrs: Record<string, string | number | boolean> = {
      ...session,
      "evalens.runner": String(config.meta.runner ?? "pi"),
      "evalens.mode": String(config.meta.mode ?? ""),
      "evalens.model": String(config.meta.model ?? ""),
      "evalens.camera": `${config.meta.manufacturer ?? ""} ${config.meta.camera_model ?? ""}`.trim(),
    };
    return attrs;
  }

  pi.on("session_start", async (_event: any, ctx: any) => {
    const model = ctx.model ? `${ctx.model.provider}/${ctx.model.id}` : "";
    session = { "session.id": safeSessionId(ctx) };
    if (model && !config.meta.model) config.meta.model = model;
  });

  pi.on("agent_start", async () => {
    if (interaction) return;
    // one interaction per agent run
    interaction = tracer.start({
      name: "pi.interaction",
      kind: "AGENT",
      parent: remoteParent(config.traceparent),
      attributes: {
        ...baseAttrs(),
        "span.type": "interaction",
        "interaction.sequence": 1,
        "terminal.type": "headless",
      },
    });
  });

  pi.on("turn_start", async () => {
    if (!interaction) return;
    const turn = tracer.start({
      name: "pi.llm_request",
      kind: "LLM",
      parent: interaction,
      attributes: {
        ...baseAttrs(),
        "span.type": "llm_request",
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": String(config.meta.model ?? "").split("/")[0],
        "gen_ai.request.model": String(config.meta.model ?? ""),
        "llm.model_name": String(config.meta.model ?? ""),
      },
    });
    openTurns.push(turn);
  });

  pi.on("turn_end", async (event: any) => {
    const turn = openTurns.find((span) => !span.ended);
    if (!turn) return;
    const message = event.message ?? {};
    const usage = message.usage ?? {};
    const model = [message.provider, message.model].filter(Boolean).join("/");
    const attributes: Record<string, string | number | boolean> = {
      "gen_ai.response.model": model || String(config.meta.model ?? ""),
      "gen_ai.response.finish_reasons": String(message.stopReason ?? ""),
      duration_ms: turn.elapsedMs(),
    };
    if (Number.isFinite(usage.input)) {
      attributes["gen_ai.usage.input_tokens"] = usage.input;
      attributes["llm.token_count.prompt"] = usage.input;
    }
    if (Number.isFinite(usage.output)) {
      attributes["gen_ai.usage.output_tokens"] = usage.output;
      attributes["llm.token_count.completion"] = usage.output;
    }
    if (Number.isFinite(usage.totalTokens)) attributes["llm.token_count.total"] = usage.totalTokens;
    if (Number.isFinite(usage.cacheRead)) attributes["gen_ai.usage.cache_read.input_tokens"] = usage.cacheRead;
    if (Number.isFinite(usage.cacheWrite)) attributes["gen_ai.usage.cache_write.input_tokens"] = usage.cacheWrite;
    if (usage.cost && Number.isFinite(usage.cost.total)) {
      attributes["llm.cost.total"] = usage.cost.total;
      if (Number.isFinite(usage.cost.input)) attributes["llm.cost.prompt"] = usage.cost.input;
      if (Number.isFinite(usage.cost.output)) attributes["llm.cost.completion"] = usage.cost.output;
    }
    if (message.errorMessage) {
      attributes["error.message"] = String(message.errorMessage).slice(0, 200);
    }
    turn.end({ attributes, status: message.stopReason === "error" ? "ERROR" : "OK" });
  });

  const openTurns: Span[] = [];

  pi.on("tool_execution_start", async (event: any) => {
    if (!interaction) return;
    const tool = tracer.start({
      name: "pi.tool",
      kind: "TOOL",
      parent: interaction,
      attributes: {
        ...baseAttrs(),
        "span.type": "tool",
        "tool.name": String(event.toolName ?? ""),
        "gen_ai.tool.name": String(event.toolName ?? ""),
        "gen_ai.operation.name": "execute_tool",
      },
    });
    const execution = tracer.start({
      name: "pi.tool.execution",
      kind: "TOOL",
      parent: tool,
      attributes: {
        ...baseAttrs(),
        "span.type": "tool.execution",
        "tool.name": String(event.toolName ?? ""),
        "tool.id": String(event.toolCallId ?? ""),
        // Redaction parity with the CLI default: a short snippet, never content.
        "input.value": snippet(event.args),
      },
    });
    openTools.set(String(event.toolCallId ?? ""), { tool, execution });
  });

  const openTools = new Map<string, { tool: Span; execution: Span }>();

  pi.on("tool_execution_end", async (event: any) => {
    const open = openTools.get(String(event.toolCallId ?? ""));
    if (!open) return;
    openTools.delete(String(event.toolCallId ?? ""));
    const duration = Number.isFinite(event.durationMs) ? event.durationMs : undefined;
    open.execution.end({
      attributes: {
        "output.value": snippet(event.result),
        ...(duration !== undefined ? { duration_ms: duration } : {}),
      },
      status: event.isError ? "ERROR" : "OK",
    });
    open.tool.end({
      attributes: duration !== undefined ? { duration_ms: duration } : {},
      status: event.isError ? "ERROR" : "OK",
    });
  });

  pi.on("agent_settled", async (event: any) => {
    if (interaction && !interaction.ended) {
      interaction.end({
        attributes: { ...baseAttrs(), aborted: event?.aborted === true },
        status: event?.aborted ? "ERROR" : "OK",
      });
      interaction = null;
    }
    // Nested model work reported by tool results is not a separate turn;
    // close any turn still open so the trace has no dangling spans.
    for (const turn of openTurns) {
      if (!turn.ended) turn.end({ attributes: { "pi.turn.dangling": true } });
    }
    openTurns.length = 0;
    await flush();
  });

  pi.on("session_shutdown", async () => {
    if (interaction && !interaction.ended) {
      interaction.end({ status: "OK" });
      interaction = null;
    }
    for (const [, open] of openTools) {
      if (!open.execution.ended) open.execution.end({ status: "OK" });
      if (!open.tool.ended) open.tool.end({ status: "OK" });
    }
    openTools.clear();
    for (const turn of openTurns) {
      if (!turn.ended) turn.end({});
    }
    openTurns.length = 0;
    await flush();
  });
}

function safeSessionId(ctx: any): string {
  try {
    return String(ctx?.sessionManager?.getSessionId?.() ?? "");
  } catch {
    return "";
  }
}

/** The evalens.camera span as a remote parent, from a W3C traceparent. */
function remoteParent(traceparent: string): { traceId: string; spanId: string } | null {
  const parts = traceparent.split("-");
  if (parts.length !== 4) return null;
  return { traceId: parts[1], spanId: parts[2] };
}

function snippet(value: unknown): string {
  let text: string;
  try {
    text = typeof value === "string" ? value : JSON.stringify(value ?? null);
  } catch {
    text = String(value);
  }
  text = text ?? "";
  if (text.length > 300) text = text.slice(0, 300) + `…(+${text.length - 300} chars)`;
  return text;
}
