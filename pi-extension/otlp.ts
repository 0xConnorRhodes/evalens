/** Minimal OTLP/HTTP(JSON) span emitter for the evalens Pi tracing
 * extension. No dependencies: Pi extensions run in Node with global
 * fetch, and the OTLP JSON body is written by hand. Spans carry the
 * OpenInference conventions the Arize AX (Phoenix) UI renders natively.
 */

export interface Span {
  name: string;
  kind: string; // OpenInference span kind: AGENT, CHAIN, TOOL, LLM
  traceId: string;
  spanId: string;
  parent: { traceId: string; spanId: string } | Span | null;
  startNs: string;
  endNs: string | null;
  attributes: Record<string, string | number | boolean>;
  status: "UNSET" | "OK" | "ERROR";
  ended: boolean;
  _startMs: number;
  elapsedMs(): number;
  end(patch?: { attributes?: Record<string, string | number | boolean>; status?: "OK" | "ERROR" }): void;
}

const KIND_CODES: Record<string, number> = { INTERNAL: 1, CLIENT: 3 };

export class Tracer {
  private scope: string;
  private onSpan: (span: Span) => void;

  constructor(scope: string, onSpan: (span: Span) => void = () => {}) {
    this.scope = scope;
    this.onSpan = onSpan;
  }

  start(options: {
    name: string;
    kind: string;
    parent?: { traceId: string; spanId: string } | Span | null;
    attributes?: Record<string, string | number | boolean>;
  }): Span {
    const startMs = Date.now();
    const parent = options.parent ?? null;
    const traceId = parent ? parent.traceId : randomHex(16);
    const span: Span = {
      name: options.name,
      kind: options.kind,
      traceId,
      spanId: randomHex(8),
      parent,
      startNs: `${startMs}000000`,
      endNs: null,
      attributes: {
        "openinference.span.kind": options.kind,
        ...(options.attributes ?? {}),
      },
      status: "UNSET",
      ended: false,
      _startMs: startMs,
      elapsedMs() {
        return Date.now() - startMs;
      },
      end(patch) {
        if (span.ended) return;
        span.ended = true;
        span.endNs = `${Date.now()}000000`;
        if (patch?.attributes) Object.assign(span.attributes, patch.attributes);
        span.status = patch?.status ?? "OK";
      },
    };
    this.onSpan(span);
    return span;
  }
}

function randomHex(bytes: number): string {
  let out = "";
  for (let i = 0; i < bytes; i++) {
    out += Math.floor(Math.random() * 256)
      .toString(16)
      .padStart(2, "0");
  }
  return out;
}

/** One OTLP/HTTP(JSON) request body for a batch of spans (one trace). */
export function spansToOtlp(spans: Span[], project: string): Record<string, unknown> {
  const attributes = (attrs: Record<string, string | number | boolean>) =>
    Object.entries(attrs)
      .filter(([, value]) => value !== undefined && value !== null && value !== "")
      .map(([key, value]) => ({ key, value: attrValue(value) }));

  return {
    resourceSpans: [
      {
        resource: {
          attributes: attributes({
            "service.name": "pi",
            "openinference.project.name": project,
          }),
        },
        scopeSpans: [
          {
            scope: { name: "evalens-pi-tracing", version: "1" },
            spans: spans.map((span) => ({
              traceId: span.traceId,
              spanId: span.spanId,
              parentSpanId:
                span.parent && "spanId" in span.parent ? span.parent.spanId : undefined,
              name: span.name,
              kind: KIND_CODES.INTERNAL,
              startTimeUnixNano: span.startNs,
              endTimeUnixNano: span.endNs ?? span.startNs,
              attributes: attributes(span.attributes),
              status: {
                code: span.status === "ERROR" ? 2 : span.status === "OK" ? 1 : 0,
              },
            })),
          },
        ],
      },
    ],
  };
}

function attrValue(value: string | number | boolean): Record<string, unknown> {
  if (typeof value === "number") {
    return Number.isInteger(value) ? { intValue: String(value) } : { doubleValue: value };
  }
  if (typeof value === "boolean") return { boolValue: value };
  return { stringValue: value };
}
