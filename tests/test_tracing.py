"""Phoenix tracing: flag off means no spans and unchanged runs; flag on with
an in-memory exporter produces the expected span tree for a mode 1/2 camera
run and a mode 3 answer-product run. No network anywhere."""

import json
import sqlite3
from pathlib import Path

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from evalens import tracing
from evalens.agent import answer_products as products
from evalens.agent.answer_runner import AnswerRunner
from evalens.agent.fake import FakeRunner
from evalens.agent.orchestrator import Orchestrator
from evalens.services import cameras, fetching, manufacturers, research
from tests.test_agent_orchestrator import FETCH, FINISH_OK, SET_RES, run_orchestrator
from tests.test_answer_products import (
    FIELDS as ANSWER_FIELDS,
)
from tests.test_answer_products import (
    GOOD_CONTENT,
    PAGE_URL,
    client,
    parallel_http,
)
from tests.test_answer_products import (
    PDF as ANSWER_PDF,
)
from tests.test_answer_products import (
    PDF_URL as ANSWER_PDF_URL,
)

DUMMY = {"ARIZE_API_KEY": "test", "ARIZE_SPACE_ID": "test"}


@pytest.fixture
def cam(conn: sqlite3.Connection) -> int:
    manufacturers.add(conn, "Acme")
    camera_id = cameras.add(conn, "Acme", "C100", {}).id
    research.request(conn, [camera_id], ["resolution_mp"])
    return camera_id


@pytest.fixture
def traced(monkeypatch: pytest.MonkeyPatch) -> InMemorySpanExporter:
    """Tracing on, pointed at an in-memory exporter: nothing leaves the process."""
    exporter = InMemorySpanExporter()
    monkeypatch.setenv("EVALENS_PHOENIX", "1")
    for key, value in DUMMY.items():
        monkeypatch.setenv(key, value)
    tracing.configure(exporter)
    yield exporter
    tracing.reset()


def span_names(exporter: InMemorySpanExporter) -> dict[str, list]:
    out: dict[str, list] = {}
    for span in exporter.get_finished_spans():
        out.setdefault(span.name, []).append(span)
    return out


def agent_span(exporter: InMemorySpanExporter):
    spans = span_names(exporter).get("evalens.camera", [])
    assert len(spans) == 1
    return spans[0]


# ----------------------------------------------------------------- flag off


def test_flag_off_is_a_no_op(
    monkeypatch: pytest.MonkeyPatch, conn, tmp_path: Path, cam: int
) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("EVALENS_PHOENIX", raising=False)
    assert tracing.enabled() is False
    summary = run_orchestrator(conn, tmp_path, FakeRunner({cam: [FETCH, SET_RES, FINISH_OK]}))
    assert (summary.status, summary.done) == ("completed", 1)
    # No provider was ever built: no OpenTelemetry work happened for the run.
    assert tracing._state is None
    assert tracing.claude_telemetry_env() == {}
    assert tracing.pi_extension_env({"runner": "pi"}) == {}


def test_flag_without_credentials_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EVALENS_PHOENIX", "1")
    monkeypatch.delenv("ARIZE_API_KEY", raising=False)
    assert tracing.enabled() is False


# ------------------------------------------------------------------ mode 1/2


def test_camera_run_span_tree(traced: InMemorySpanExporter, conn, tmp_path: Path, cam: int) -> None:  # type: ignore[no-untyped-def]
    summary = run_orchestrator(conn, tmp_path, FakeRunner({cam: [FETCH, SET_RES, FINISH_OK]}))
    tracing.flush()
    assert summary.status == "completed"
    agent = agent_span(traced)
    attrs = dict(agent.attributes)
    assert attrs["openinference.span.kind"] == "AGENT"
    assert attrs["evalens.mode"] == "1"  # no provider tools
    assert attrs["evalens.manufacturer"] == "Acme"
    assert attrs["evalens.camera_model"] == "C100"
    assert len(attrs["evalens_prompt_hash"]) == 64
    assert attrs["evalens_outcome"] == "success"
    names = span_names(traced)
    for tool in ("fetch_datasheet", "set_fields", "finish"):
        assert tool in names, tool
        for span in names[tool]:
            assert span.parent.span_id == agent.context.span_id
    # set_fields carries the verification outcome, kept small.
    set_fields = names["set_fields"][0]
    output = json.loads(set_fields.attributes["output.value"])
    assert output["quote_verified"] == {"resolution_mp": True}


def test_page_text_never_reaches_a_span(
    traced: InMemorySpanExporter, conn, tmp_path: Path, cam: int
) -> None:  # type: ignore[no-untyped-def]
    read = ("read_datasheet", {"datasheet_id": 1, "pages": [2]})
    run_orchestrator(conn, tmp_path, FakeRunner({cam: [FETCH, read, FINISH_OK]}))
    tracing.flush()
    read_spans = span_names(traced)["read_datasheet"]
    payload = read_spans[0].attributes["output.value"]
    assert "Acme C100 datasheet" not in payload  # datasheet text stays out
    assert "page_numbers" in payload  # only page numbers survive


def test_tool_span_input_is_truncated(traced: InMemorySpanExporter) -> None:
    long = "x" * 5000
    tracing.tool("web_search", {"query": long}, {"hits": [{"excerpt": long}]})
    tracing.flush()
    span = span_names(traced)["web_search"][0]
    assert len(span.attributes["input.value"]) <= tracing.MAX_JSON
    assert "(+4600 chars)" in span.attributes["input.value"]


# ------------------------------------------------------------------- mode 3


@pytest.fixture
def answer_cam(conn: sqlite3.Connection) -> int:
    manufacturers.add(conn, "Acme")
    camera_id = cameras.add(conn, "Acme", "C100", {}).id
    research.request(conn, [camera_id], ANSWER_FIELDS)
    return camera_id


def run_answer(conn, tmp_path: Path, http, product: str = "parallel-task"):  # type: ignore[no-untyped-def]
    cfg = products.resolve(product, env={products.KEY_VARS[product]: "k"})
    runner = AnswerRunner(cfg, client(cfg, http))
    fetcher = fetching.FakeFetcher(
        {ANSWER_PDF_URL: ANSWER_PDF, PAGE_URL: b"<html>not a pdf</html>"}
    )
    return Orchestrator(
        conn,
        data_dir=tmp_path / "data",
        datasheets_dir=tmp_path / "data" / "datasheets",
        fetcher=fetcher,
        runner=runner,
        runner_name="answer",
    ).run()


def test_answer_run_span_tree(
    traced: InMemorySpanExporter, conn, tmp_path: Path, answer_cam: int
) -> None:  # type: ignore[no-untyped-def]
    summary = run_answer(conn, tmp_path, parallel_http(GOOD_CONTENT))
    tracing.flush()
    assert summary.status == "completed"
    agent = agent_span(traced)
    assert agent.attributes["evalens.mode"] == "3"
    names = span_names(traced)
    provider = names["parallel-task"]
    assert len(provider) == 1
    assert provider[0].attributes["openinference.span.kind"] == "CHAIN"
    assert provider[0].parent.span_id == agent.context.span_id
    verification = names["verification"]
    assert len(verification) == 1
    assert verification[0].parent.span_id == agent.context.span_id
    # One span per per-field verify, nested under the verification pass.
    fields = names["verify_field"]
    assert len(fields) == len(ANSWER_FIELDS)
    for span in fields:
        assert span.parent.span_id == verification[0].context.span_id
    statuses = {json.loads(s.attributes["output.value"])["status"] for s in fields}
    assert "verified" in statuses and "unverified" in statuses


# ------------------------------------------------------- subprocess wiring


def test_subprocess_env_and_traceparent(
    traced: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("ARIZE_OTLP_ENDPOINT", "https://otlp.arize.com/v1")
    monkeypatch.setenv("ARIZE_PROJECT_NAME", "evalens")
    env = tracing.claude_telemetry_env({"evalens.runner": "claude"})
    assert env["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"
    assert env["CLAUDE_CODE_ENHANCED_TELEMETRY_BETA"] == "1"
    assert env["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"] == "https://otlp.arize.com/v1/traces"
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "https://otlp.arize.com"
    assert env["OTEL_EXPORTER_OTLP_HEADERS"].startswith("api_key=")
    assert "TRACEPARENT" not in env  # no ambient span yet
    assert (
        env["OTEL_RESOURCE_ATTRIBUTES"]
        == "openinference.project.name=evalens,evalens.runner=claude"
    )
    camera = tracing.start_camera(1, 2, "Acme", "C100", runner="pi", mode="1", model_name="m")
    parent = camera.traceparent()
    assert parent is not None and parent.startswith("00-")
    assert tracing.claude_telemetry_env()["TRACEPARENT"] == parent
    assert tracing.pi_extension_env({"runner": "pi"})["EVALENS_TRACEPARENT"] == parent
    camera.finish("success")
