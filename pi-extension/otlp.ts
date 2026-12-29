/** Minimal OTLP span emitter for the evalens Pi tracing extension.
 * No dependencies: Pi extensions run in Node with global fetch, and the
 * ExportTraceServiceRequest protobuf is encoded by hand (the field
 * numbers below follow opentelemetry/proto/trace/v1/trace.proto).
 *
 * Protobuf is required, not OTLP/JSON: Arize AX's JSON ingest re-roots
 * spans whose parent is not in the same payload, splitting the trace
 * from evalens's own spans. The protobuf ingest preserves client trace
 * ids and assembles late parents (observed 2026-12-29).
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

/** Encode a batch of spans (one trace) as an OTLP
 * ExportTraceServiceRequest protobuf body. Field numbers follow
 * opentelemetry/proto/trace/v1/trace.proto; the local test suite
 * decodes this encoder's output with the Python protobuf classes. */
export function spansToOtlp(spans: Span[], project: string): Uint8Array {
  // AnyValue: string_value=1 (len), bool_value=2 (varint),
  // int_value=3 (varint), double_value=4 (fixed64)
  const anyValue = (value: string | number | boolean): Uint8Array => {
    if (typeof value === "boolean") return vint(2, value ? 1 : 0);
    if (typeof value === "number") {
      return Number.isInteger(value) ? vint(3, value) : f64dbl(4, value);
    }
    return ld(1, str(value));
  };
  // KeyValue: key=1 (len), value=2 (len)
  const keyValue = (key: string, value: string | number | boolean): Uint8Array =>
    cat(ld(1, str(key)), ld(2, anyValue(value)));
  const attrs = (number: number, a: Record<string, string | number | boolean>): Uint8Array[] =>
    Object.entries(a)
      .filter(([, v]) => v !== undefined && v !== null && v !== "")
      .map(([key, v]) => ld(number, keyValue(key, v)));

  const spansBytes = spans.map((span) => {
    const parent = span.parent && "spanId" in span.parent ? span.parent : null;
    const parts: Uint8Array[] = [
      ld(1, bytes(span.traceId)), // Span.trace_id = 1
      ld(2, bytes(span.spanId)), // Span.span_id = 2
    ];
    if (parent) parts.push(ld(4, bytes(parent.spanId))); // Span.parent_span_id = 4
    parts.push(
      ld(5, str(span.name)), // Span.name = 5
      vint(6, 1), // Span.kind = 6, SPAN_KIND_INTERNAL
      f64(7, BigInt(span.startNs)), // Span.start_time_unix_nano = 7
      f64(8, BigInt(span.endNs ?? span.startNs)), // Span.end_time_unix_nano = 8
      ...attrs(9, span.attributes), // Span.attributes = 9
    );
    const code = span.status === "ERROR" ? 2 : span.status === "OK" ? 1 : 0;
    if (code !== 0) {
      // Span.status = 15; Status.code = 3
      parts.push(ld(15, vint(3, code)));
    }
    return cat(...parts);
  });

  const resource = cat(...attrs(1, {
    // Resource.attributes = 1
    "service.name": "pi",
    "openinference.project.name": project,
  }));
  const scope = cat(ld(1, str("evalens-pi-tracing")), ld(2, str("1"))); // name=1, version=2
  const scopeSpans = cat(ld(1, scope), ...spansBytes.map((b) => ld(2, b))); // scope=1, spans=2
  return ld(1, cat(ld(1, resource), ld(2, scopeSpans))); // request.resource_spans=1;
  // ResourceSpans.resource=1, ResourceSpans.scope_spans=2
}

// ------------------------------------------------------------------ wire

/** Length-delimited field: tag (wire type 2), length, payload. */
function ld(number: number, payload: Uint8Array): Uint8Array {
  return cat(vintRaw((number << 3) | 2), vintRaw(payload.length), payload);
}

/** Varint field (wire type 0). */
function vint(number: number, value: number | bigint): Uint8Array {
  return cat(vintRaw((number << 3) | 0), vintRaw(BigInt(value)));
}

/** IEEE754 double attribute value as a fixed64 field (wire type 1). */
function f64dbl(number: number, value: number): Uint8Array {
  const payload = new Uint8Array(8);
  new DataView(payload.buffer).setFloat64(0, value, true);
  return cat(vintRaw((number << 3) | 1), payload);
}

/** Fixed64 field (wire type 1), little-endian. */
function f64(number: number, value: number | bigint): Uint8Array {
  const out = new Uint8Array(9);
  let at = 0;
  for (const byte of vintRaw((number << 3) | 1)) out[at++] = byte;
  const v = BigInt(value);
  for (let i = 0; i < 8; i++) out[at++] = Number((v >> BigInt(i * 8)) & 0xffn);
  return out.subarray(0, at);
}

function vintRaw(value: number | bigint): Uint8Array {
  let v = BigInt(value);
  const out: number[] = [];
  do {
    let byte = Number(v & 0x7fn);
    v >>= 7n;
    if (v > 0n) byte |= 0x80;
    out.push(byte);
  } while (v > 0n);
  return Uint8Array.from(out);
}

function str(text: string): Uint8Array {
  return new TextEncoder().encode(text);
}

function bytes(hex: string): Uint8Array {
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  return out;
}

function cat(...parts: Uint8Array[]): Uint8Array {
  const total = parts.reduce((n, part) => n + part.length, 0);
  const out = new Uint8Array(total);
  let at = 0;
  for (const part of parts) {
    out.set(part, at);
    at += part.length;
  }
  return out;
}

function hexToBytes(hex: string): Uint8Array {
  const out = new Uint8Array(hex.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  return out;
}
