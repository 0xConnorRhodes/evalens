"""Phoenix tracing on Arize AX: spans for research runs, off by default.

Enabled only when ``EVALENS_PHOENIX=1`` and the Arize AX values are in the
environment (``scripts/bin/with-provider-keys`` exports them from
``secrets.yaml``: ``ARIZE_API_KEY``, ``ARIZE_SPACE_ID``,
``ARIZE_OTLP_ENDPOINT``, ``ARIZE_PROJECT_NAME``). With the flag off every
function here is a no-op: no OpenTelemetry import, no network, no span,
and no change to how runs behave. Spans use the OpenInference semantic
conventions the Phoenix/AX UI renders natively, and stay small: excerpts,
page numbers, URLs, field names, verdicts — never datasheet text.
"""

import json
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

FLAG = "EVALENS_PHOENIX"
#: Environment values tracing needs besides the flag (with-provider-keys exports them).
REQUIRED_ENV = ("ARIZE_API_KEY", "ARIZE_SPACE_ID")
#: Result keys whose values are datasheet or page text: never spanned.
DROP_KEYS = frozenset({"text", "pages_text", "content"})
MAX_STRING = 400
MAX_JSON = 2000

_EXTENSION = Path(__file__).resolve().parents[2] / "pi-extension" / "evalens-tracing.ts"


def enabled() -> bool:
    """True when the flag is set and the Arize values are present."""
    return os.environ.get(FLAG, "") == "1" and all(
        os.environ.get(name, "").strip() for name in REQUIRED_ENV
    )


class _State:
    """The tracer provider, built once, on the first span of a traced run."""

    def __init__(self, exporter: Any = None) -> None:
        from openinference.semconv.resource import ResourceAttributes
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider

        if exporter is not None:  # tests: in-memory, no network
            from opentelemetry.sdk.trace.export import SimpleSpanProcessor

            self.provider = TracerProvider(
                resource=Resource.create({ResourceAttributes.PROJECT_NAME: "evalens"})
            )
            self.provider.add_span_processor(SimpleSpanProcessor(exporter))
        else:
            from arize.otel import Transport, register

            self.provider = register(
                endpoint=os.environ["ARIZE_OTLP_ENDPOINT"].rstrip("/") + "/traces",
                space_id=os.environ["ARIZE_SPACE_ID"],
                api_key=os.environ["ARIZE_API_KEY"],
                project_name=os.environ.get("ARIZE_PROJECT_NAME", "evalens"),
                transport=Transport.HTTP,
                batch=False,
            )
        self.tracer = self.provider.get_tracer("evalens")


_state: _State | None = None
_warned = False


def _tracer() -> Any:
    global _state, _warned
    if _state is None:
        if not enabled():
            return None
        try:
            _state = _State()
        except Exception as exc:  # telemetry must never break a research run
            _state = None
            if not _warned:
                _warned = True
                _warn(f"evalens tracing: disabled ({type(exc).__name__}: {exc})")
            return None
    return _state.tracer


def _warn(message: str) -> None:
    sys.stderr.write(message + "\n")


def _kind(span: Any, value: str) -> None:
    span.set_attribute("openinference.span.kind", value)


def _small(value: Any) -> Any:
    """Shrink a JSON-ready value for a span attribute: drop page text,
    truncate long strings."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key in DROP_KEYS:
                out[key] = "<dropped>"
            elif key == "pages" and isinstance(item, list):
                out["page_numbers"] = [p.get("page") if isinstance(p, dict) else p for p in item]
            else:
                out[str(key)[:100]] = _small(item)
        return out
    if isinstance(value, (list, tuple)):
        return [_small(item) for item in value[:20]]
    if isinstance(value, str) and len(value) > MAX_STRING:
        return value[:MAX_STRING] + f"…(+{len(value) - MAX_STRING} chars)"
    return value


def _attrs(span: Any, **attrs: Any) -> None:
    for key, value in attrs.items():
        if value is None:
            continue
        small = _small(value)
        if isinstance(small, (dict, list, tuple, bool)):
            span.set_attribute(key, json.dumps(small, default=str)[:MAX_JSON])
        else:
            span.set_attribute(key, small)


def _guarded(call: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return call(*args, **kwargs)
    except Exception as exc:  # telemetry must never break a research run
        global _warned
        if not _warned:
            _warned = True
            _warn(f"evalens tracing: {type(exc).__name__}: {exc}")
        return None


class CameraTrace:
    """The agent span for one camera research run; its trace root.

    The span is attached to the ambient context until ``finish``, so
    tool and chain spans opened while it is active nest under it."""

    def __init__(self, span: Any) -> None:
        self._span = span
        self._token: Any = None
        if span is not None:
            from opentelemetry import context as otel_context
            from opentelemetry import trace as otel_trace

            self._token = otel_context.attach(otel_trace.set_span_in_context(span))

    @property
    def trace_id(self) -> str | None:
        if self._span is None:
            return None
        return format(self._span.get_span_context().trace_id, "032x")

    def set(self, **attrs: Any) -> None:
        if self._span is not None:
            _guarded(_attrs, self._span, **attrs)

    def traceparent(self) -> str | None:
        """W3C traceparent of this span, for a subprocess that joins the trace."""
        if self._span is None:
            return None
        ctx = self._span.get_span_context()
        return f"00-{format(ctx.trace_id, '032x')}-{format(ctx.span_id, '016x')}-01"

    def finish(self, outcome: str, note: str = "", **attrs: Any) -> None:
        if self._span is None:
            return

        def done() -> None:
            _attrs(self._span, evalens_outcome=outcome, evalens_note=note, **attrs)
            from opentelemetry import context as otel_context
            from opentelemetry.trace import Status, StatusCode

            self._span.set_status(
                Status(
                    StatusCode.ERROR if outcome == "failed" else StatusCode.OK,
                    note[:200] if outcome == "failed" else "",
                )
            )
            self._span.end()
            if self._token is not None:
                otel_context.detach(self._token)
                self._token = None

        _guarded(done)


def start_camera(
    run_id: int,
    camera_id: int,
    manufacturer: str,
    model: str,
    *,
    runner: str,
    mode: str,
    model_name: str | None = None,
    search: str | None = None,
    fetch: str | None = None,
    auth_route: str | None = None,
) -> CameraTrace:
    """Open the agent span for one camera; None (a no-op) unless tracing is on."""
    tracer = _tracer()
    if tracer is None:
        return CameraTrace(None)
    span = _guarded(
        tracer.start_span,
        "evalens.camera",
        attributes={
            "openinference.span.kind": "AGENT",
            "evalens.run_id": run_id,
            "evalens.camera_id": camera_id,
            "evalens.mode": mode,
            "evalens.manufacturer": manufacturer,
            "evalens.camera_model": model,
            "evalens.runner": runner,
            "evalens.model": model_name,
            "evalens.search_provider": search,
            "evalens.fetch_provider": fetch,
            "evalens.auth_route": auth_route,
        },
    )
    return CameraTrace(None if span is None else span)


@contextmanager
def chain(name: str, **attrs: Any) -> Iterator[Any]:
    """A CHAIN span around a deterministic multi-step section (a mode 3
    provider call, the verification pass). No-op unless tracing is on."""
    tracer = _tracer()
    if tracer is None:
        yield None
        return
    with tracer.start_as_current_span(name) as span:
        _kind(span, "CHAIN")
        _attrs(span, **attrs)
        yield span


def _remote_parent() -> Any:
    """A remote-parent context from ``EVALENS_TRACEPARENT`` (the Pi tool
    host joins the camera's trace from another process), or None when the
    current span already provides a parent."""
    from opentelemetry import trace as otel_trace
    from opentelemetry.trace.span import TraceFlags

    if otel_trace.get_current_span().get_span_context().is_valid:
        return None
    parts = os.environ.get("EVALENS_TRACEPARENT", "").split("-")
    if len(parts) != 4:
        return None
    try:
        # The flags byte matters: without the sampled flag the SDK's
        # ParentBased sampler makes every child non-recording and it is
        # silently never exported.
        parent = otel_trace.SpanContext(
            trace_id=int(parts[1], 16),
            span_id=int(parts[2], 16),
            trace_flags=TraceFlags(int(parts[3], 16) & TraceFlags.SAMPLED),
            is_remote=True,
        )
    except ValueError:
        return None
    if not parent.is_valid:
        return None
    return otel_trace.set_span_in_context(otel_trace.NonRecordingSpan(parent))


def tool(name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
    """One TOOL span for one tool call (``AgentTools._done``, the answer
    product call, one per-field verify). No-op unless tracing is on."""
    tracer = _tracer()
    if tracer is None:
        return
    error = result.get("error") if isinstance(result, dict) else None

    def emit() -> None:
        from openinference.semconv.trace import SpanAttributes

        with tracer.start_as_current_span(name, context=_remote_parent()) as span:
            _kind(span, "TOOL")
            _attrs(span, tool_name=name)
            _attrs(span, **{SpanAttributes.INPUT_VALUE: args, SpanAttributes.OUTPUT_VALUE: result})
            if error:
                from opentelemetry.trace import Status, StatusCode

                span.set_status(Status(StatusCode.ERROR, str(error)[:200]))

    _guarded(emit)


def _origin() -> str:
    url = os.environ["ARIZE_OTLP_ENDPOINT"].rstrip("/")
    if url.endswith("/v1"):
        url = url[: -len("/v1")]
    return url


def _headers() -> str:
    """The OTLP auth headers, raw: the Claude CLI exports header values
    verbatim (no URL decoding), so encoding here would corrupt them."""
    pairs = [
        ("api_key", os.environ["ARIZE_API_KEY"]),
        ("space_id", os.environ["ARIZE_SPACE_ID"]),
    ]
    return ",".join(f"{key}={value}" for key, value in pairs)


def _current_traceparent() -> str | None:
    """W3C traceparent of the ambient span (the camera span), if any."""
    try:
        from opentelemetry import trace as otel_trace

        ctx = otel_trace.get_current_span().get_span_context()
    except Exception:  # telemetry must never break a research run
        return None
    if not ctx.is_valid:
        return None
    return f"00-{format(ctx.trace_id, '032x')}-{format(ctx.span_id, '016x')}-01"


def claude_telemetry_env(meta: dict[str, Any] | None = None) -> dict[str, str]:
    """The telemetry environment for the Claude Code CLI subprocess.

    Enables the CLI's own OTel export (traces need the enhanced telemetry
    beta flag) pointed at the same AX ingest, with content redaction left
    at its default (prompts, responses, and tool content stay out). With
    the camera span active, ``TRACEPARENT`` joins the CLI's interaction
    span to evalens's trace. Disabled: an empty dict, so nothing changes.
    """
    if not enabled():
        return {}
    env = {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "1",
        "OTEL_TRACES_EXPORTER": "otlp",
        "OTEL_METRICS_EXPORTER": "otlp",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_ENDPOINT": _origin(),
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": os.environ["ARIZE_OTLP_ENDPOINT"].rstrip("/")
        + "/traces",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
        "OTEL_EXPORTER_OTLP_HEADERS": _headers(),
    }
    parent = _current_traceparent()
    if parent:
        env["TRACEPARENT"] = parent
    # Arize AX routes spans to a project by this resource attribute; the
    # CLI's own resource only carries service.name. Resource attribute
    # values are URL-escaped per the OTel spec (the CLI decodes them).
    attrs = {"openinference.project.name": os.environ.get("ARIZE_PROJECT_NAME", "evalens")}
    attrs.update(meta or {})
    from urllib.parse import quote

    env["OTEL_RESOURCE_ATTRIBUTES"] = ",".join(
        f"{key}={quote(str(value), safe='')}" for key, value in attrs.items()
    )
    return env


def pi_extension_env(meta: dict[str, Any], camera: CameraTrace | None = None) -> dict[str, str]:
    """The environment for the Pi tracing extension: the OTLP ingest plus
    run metadata (mode, runner, model, camera) and the trace to join."""
    if not enabled():
        return {}
    env = {
        "EVALENS_OTLP_TRACES_URL": os.environ["ARIZE_OTLP_ENDPOINT"].rstrip("/") + "/traces",
        "EVALENS_OTLP_API_KEY": os.environ["ARIZE_API_KEY"],
        "EVALENS_OTLP_SPACE_ID": os.environ["ARIZE_SPACE_ID"],
        "EVALENS_RUN_META": json.dumps(meta),
    }
    parent = camera.traceparent() if camera is not None else _current_traceparent()
    if parent:
        env["EVALENS_TRACEPARENT"] = parent
    return env


def extension_path() -> Path | None:
    """The Pi tracing extension, when this checkout has one."""
    return _EXTENSION if _EXTENSION.is_file() else None


def flush() -> None:
    """Export any buffered spans (no-op when tracing is off)."""
    if _state is not None:
        _guarded(_state.provider.force_flush)


def configure(exporter: Any) -> None:
    """Point tracing at a given exporter (tests pass an in-memory one; a
    real run builds the Arize exporter itself on first use)."""
    global _state
    _state = _State(exporter)


def reset() -> None:
    """Drop the provider (tests build their own from an exporter)."""
    global _state, _warned
    _state = None
    _warned = False
