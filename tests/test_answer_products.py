"""The answer-product runner: request building, Parallel Task and Exa Agent
response parsing (Basis and grounding), the verification pass, and a full
orchestrator run. No network: HTTP goes through a scripted fake, and
datasheets through the FakeFetcher.
"""

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from evalens.agent import answer_products as products
from evalens.agent.answer_runner import AnswerRunner
from evalens.agent.orchestrator import Orchestrator
from evalens.services import answers, cameras, evalset, fetching, manufacturers, research, review
from evalens.services.errors import UsageError
from tests.pdf_fixtures import make_pdf

PDF_URL = "https://example.com/c100.pdf"
PAGE_URL = "https://example.com/c100-product-page"
PDF = make_pdf(
    [
        "Acme C100 datasheet",
        "Image sensor 1/2.8in CMOS, resolution 2688 x 1520 (4 MP)\nIP67 weatherproof housing",
        "ONVIF Profile S, G, T",
    ]
)
FIELDS = ["environment", "onvif_profiles", "onvif_status", "resolution_mp"]


class FakeHttp:
    """Scripted HTTP: (method, url-suffix) -> list of responses, popped in order."""

    def __init__(self, routes: dict[tuple[str, str], list[Any]]) -> None:
        self.routes = {k: list(v) for k, v in routes.items()}
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def __call__(
        self, method: str, url: str, headers: dict[str, str], body: dict[str, Any] | None
    ) -> dict[str, Any]:
        assert headers["x-api-key"] == "k"
        self.calls.append((method, url, body))
        for (m, suffix), queue in self.routes.items():
            if m == method and url.endswith(suffix) and queue:
                item = queue.pop(0) if len(queue) > 1 else queue[0]
                if isinstance(item, Exception):
                    raise item
                return dict(item)
        raise AssertionError(f"unexpected call {method} {url}")


def client(cfg: products.ProductConfig, http: FakeHttp, clock: Any = None) -> Any:
    kw: dict[str, Any] = {"env": {products.KEY_VARS[cfg.product]: "k"}, "http": http}
    kw["sleep"] = lambda s: None
    if clock is not None:
        kw["clock"] = clock
    return products.ProductClient(cfg, **kw)


def parallel_result(content: dict[str, Any], basis: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "run": {"run_id": "trun_1", "status": "completed"},
        "output": {"type": "json", "content": content, "basis": basis},
    }


GOOD_CONTENT = {
    "datasheet_url": PDF_URL,
    "resolution_mp": {"value": 4.1, "quote": "resolution 2688 x 1520 (4 MP)"},
    "environment": {"value": "outdoor", "quote": "IP67 weatherproof housing"},
    "onvif_status": {"value": "supported", "quote": "ONVIF Profile S, G, T"},
    # The quote is not on any page: the value is kept but unverified.
    "onvif_profiles": {"value": ["S", "G", "T", "M"], "quote": "ONVIF Profiles S, G, T and M"},
}


# ------------------------------------------------------------------ request


def test_output_schema_covers_exactly_the_requested_fields() -> None:
    schema = products.output_schema(
        ["datasheet", "channel_count", "channel_status", "form_factor", "onvif_profiles"],
        ["bullet", "dome"],
        ["G", "S"],
    )
    assert set(schema["properties"]) == {
        "datasheet_url",
        "channel_count",
        "form_factor",
        "onvif_profiles",
    }
    assert schema["required"] == list(schema["properties"])
    assert schema["additionalProperties"] is False
    ff = schema["properties"]["form_factor"]
    assert ff["required"] == ["value", "quote"] and ff["additionalProperties"] is False
    assert ff["properties"]["value"]["enum"] == ["bullet", "dome", None]
    assert schema["properties"]["channel_count"]["properties"]["value"]["type"] == [
        "integer",
        "null",
    ]
    profiles = schema["properties"]["onvif_profiles"]["properties"]["value"]
    assert profiles["type"] == ["array", "null"] and profiles["items"]["enum"] == ["G", "S"]


def test_requests_for_both_products_share_text_and_schema() -> None:
    par = products.resolve("parallel-task", env={"PARALLEL_API_KEY": "k"})
    exa = products.resolve("exa-agent", env={"EXA_API_KEY": "k"})
    a = products.build_request(par, "Acme", "C100", FIELDS, ["dome"], ["S"])
    b = products.build_request(exa, "Acme", "C100", FIELDS, ["dome"], ["S"])
    assert a["processor"] == "core"
    assert b["effort"] == "medium"
    assert a["task_spec"]["output_schema"]["type"] == "json"
    assert a["task_spec"]["output_schema"]["json_schema"] == b["outputSchema"]
    assert a["input"] == b["query"]
    text = a["input"]
    assert "Acme C100" in text
    assert "resolution_mp (real)" in text  # registry field guidance
    assert "verbatim quote" in text  # the evidence standard
    assert "Resolution is per sensor" in text  # the research prompt's reading rules
    assert par.label == "parallel-task:core" and exa.label == "exa-agent:medium"


def test_a_run_refuses_to_start_without_the_selected_key() -> None:
    with pytest.raises(UsageError, match="PARALLEL_API_KEY"):
        products.resolve("parallel-task", env={"EXA_API_KEY": "k"})
    with pytest.raises(UsageError, match="EXA_API_KEY"):
        products.resolve("exa-agent", env={"PARALLEL_API_KEY": "k"})
    with pytest.raises(UsageError):
        products.resolve("perplexity", env={})
    with pytest.raises(UsageError):
        products.resolve("parallel-task", parallel_processor="ultra", env={"PARALLEL_API_KEY": "k"})


# ------------------------------------------------------------------ parsing


def test_parallel_basis_is_grouped_per_field() -> None:
    result = parallel_result(
        GOOD_CONTENT,
        [
            {
                "field": "resolution_mp",
                "citations": [{"url": PDF_URL, "excerpts": ["2688 x 1520"], "title": "DS"}],
                "reasoning": "From the spec table.",
                "confidence": "high",
            },
            {
                "field": "resolution_mp.value",
                "citations": [{"url": PDF_URL, "excerpts": ["(4 MP)", "2688 x 1520"]}],
                "reasoning": "Computed.",
                "confidence": "medium",
            },
        ],
    )
    values, url = products.parse_parallel(result, FIELDS)
    assert url == PDF_URL
    res = next(v for v in values if v.field == "resolution_mp")
    assert res.value == 4.1 and res.valid
    assert res.provenance["quote"] == "resolution 2688 x 1520 (4 MP)"
    assert res.provenance["citations"] == [
        {"url": PDF_URL, "title": "DS", "excerpts": ["2688 x 1520", "(4 MP)"]}
    ]
    assert res.provenance["confidence"] == "high"  # the parent entry wins
    assert res.provenance["reasoning"] == "From the spec table. Computed."
    profiles = next(v for v in values if v.field == "onvif_profiles")
    assert profiles.value == ["G", "M", "S", "T"]  # registry-normalized


def test_exa_grounding_has_urls_but_no_excerpts() -> None:
    run = {
        "id": "agent_run_1",
        "status": "completed",
        "output": {
            "text": "...",
            "structured": {
                **GOOD_CONTENT,
                "environment": {"value": "Outside", "quote": None},  # invalid choice
                "resolution_mp": {"value": None, "quote": None},
            },
            "grounding": [
                {
                    "field": "structured.onvif_status.quote",
                    "citations": [{"url": PAGE_URL, "title": "C100"}],
                    "confidence": "high",
                },
                {
                    "field": "structured.onvif_status.value",
                    "citations": [{"url": PAGE_URL, "title": "C100"}],
                    "confidence": "low",
                },
            ],
        },
        "costDollars": {"total": 0.1},
    }
    values, _url = products.parse_exa(run, FIELDS)
    by = {v.field: v for v in values}
    assert by["onvif_status"].provenance["citations"] == [
        {"url": PAGE_URL, "title": "C100", "excerpts": []}
    ]
    assert by["onvif_status"].provenance["confidence"] == "low"
    assert by["environment"].valid is False and by["environment"].value == "Outside"
    assert by["resolution_mp"].value is None and by["resolution_mp"].valid


# ------------------------------------------------------------------ clients


def test_parallel_client_polls_then_reads_the_result() -> None:
    cfg = products.resolve("parallel-task", env={"PARALLEL_API_KEY": "k"})
    http = FakeHttp(
        {
            ("POST", "/v1/tasks/runs"): [{"run_id": "trun_1", "status": "queued"}],
            ("GET", "/trun_1"): [{"status": "running"}, {"status": "completed"}],
            ("GET", "/trun_1/result"): [parallel_result(GOOD_CONTENT, [])],
        }
    )
    result = client(cfg, http).run({"input": "x"}, FIELDS)
    assert result.status == "completed" and result.provider_run_id == "trun_1"
    assert result.cost_usd == 0.025 and result.cost_source == "price_table"
    assert [c[0] for c in http.calls] == ["POST", "GET", "GET", "GET"]
    assert len(result.values) == 4


def test_exa_client_takes_cost_from_the_api() -> None:
    cfg = products.resolve("exa-agent", env={"EXA_API_KEY": "k"})
    done = {
        "id": "agent_run_1",
        "status": "completed",
        "output": {"text": "", "structured": GOOD_CONTENT, "grounding": []},
        "costDollars": {"total": 0.1, "agentCompute": 0.1, "search": 0.0},
    }
    http = FakeHttp(
        {
            ("POST", "/agent/runs"): [{"id": "agent_run_1", "status": "queued"}],
            ("GET", "/agent_run_1"): [{"id": "agent_run_1", "status": "running"}, done],
        }
    )
    result = client(cfg, http).run({"query": "x"}, FIELDS)
    assert result.status == "completed"
    assert result.cost_usd == 0.1 and result.cost_source == "api"
    assert result.datasheet_url == PDF_URL


def test_http_errors_map_to_run_stopping_kinds() -> None:
    cfg = products.resolve("exa-agent", env={"EXA_API_KEY": "k"})
    for status, kind in ((402, "auth"), (401, "auth"), (429, "rate_limit"), (500, None)):
        http = FakeHttp({("POST", "/agent/runs"): [products.ProductHttpError(status, "no")]})
        result = client(cfg, http).run({"query": "x"}, FIELDS)
        assert result.status == "error" and result.error_kind == kind
        assert result.cost_usd == 0.0


def test_a_run_that_never_finishes_times_out_and_is_cancelled() -> None:
    cfg = products.ProductConfig("exa-agent", timeout_s=10, poll_interval_s=4)
    ticks = iter(range(0, 1000, 4))
    http = FakeHttp(
        {
            ("POST", "/agent/runs"): [{"id": "r", "status": "queued"}],
            ("GET", "/agent/runs/r"): [{"id": "r", "status": "running"}],
            ("POST", "/agent/runs/r/cancel"): [
                {"id": "r", "status": "cancelled", "costDollars": {"total": 0.02}}
            ],
        }
    )
    result = client(cfg, http, clock=lambda: next(ticks)).run({"query": "x"}, FIELDS)
    assert result.status == "timeout"
    assert result.cost_usd == 0.02  # billed for usage before cancellation
    assert http.calls[-1][1].endswith("/cancel")


# ------------------------------------------------------------------ verification


def test_find_excerpt_handles_ellipses_spacing_and_unicode() -> None:
    pages = [(1, "Intro"), (2, "Resolution: 2688\u00d71520 pixels\nFrame rate 30 fps")]
    assert answers.find_excerpt(pages, ["resolution: 2688x1520"]) == (
        2,
        "resolution: 2688x1520",
        "exact_spacing",
    )
    assert answers.find_excerpt(pages, ["Resolution: 2688x1520 ... 30 fps"])[0] == 2  # type: ignore[index]
    assert answers.find_excerpt(pages, ["**Frame rate** 30 fps"])[0] == 2  # type: ignore[index]
    assert answers.find_excerpt(pages, ["## Resolution: _2688x1520_"])[0] == 2  # type: ignore[index]
    hit = answers.find_excerpt(pages, ["Frame rate30fps"])
    assert hit is not None and hit[2] == "ignoring_whitespace"
    assert answers.find_excerpt(pages, ["Resolution 12 MP"]) is None
    assert answers.find_excerpt(pages, ["fps"]) is None  # too short to count


def test_find_excerpt_reports_punctuation_tier() -> None:
    """Real mode 3 failure shapes: grounding markdown the PDF text lacks."""
    # Pipe-separated label/value, and the ONVIF line with its registered sign.
    pages = [
        (3, 'Image Sensor 1/2.8" Progressive CMOS'),
        (4, "ONVIF Profile G / M / S / T"),
    ]
    hit = answers.find_excerpt(pages, ['Image Sensor | 1/2.8" Progressive CMOS'])
    assert hit == (3, 'Image Sensor | 1/2.8" Progressive CMOS', "ignoring_punctuation")
    hit = answers.find_excerpt(pages, ["ONVIF\u00ae Profile | G / M / S / T"])
    assert hit is not None and hit[0] == 4 and hit[2] == "ignoring_punctuation"
    # A punctuation-only difference hits a tier weaker than whitespace-free.
    pages = [(7, "Dimensions W x H x D 146 x 84.5 mm")]
    hit = answers.find_excerpt(pages, ["Dimensions (W x H x D) 146 x 84.5 mm"])
    assert hit is not None and hit[2] == "ignoring_punctuation"
    # A truly absent token still fails every tier.
    assert answers.find_excerpt(pages, ["Dimensions (W x H x D) 210 x 84.5 mm"]) is None


def test_find_excerpt_token_window_tier() -> None:
    """Table interleaving: every excerpt token is on the page, never contiguous."""
    pages = [
        (
            5,
            "Lens Image Size Total Per Sensor 10240 H x 1920 V"
            " Lens Image Size Total Per Sensor 2560 H x 1920 V",
        )
    ]
    excerpt = "Total Per Sensor 10240 H x 1920 V 2560 H x 1920 V"
    hit = answers.find_excerpt(pages, [excerpt])
    assert hit == (5, excerpt, "token_window")
    # One missing token: no window can match.
    missing = "Total Per Sensor 10240 H x 1920 V 4096 H x 1920 V"
    assert answers.find_excerpt(pages, [missing]) is None


@pytest.fixture
def cam(conn: sqlite3.Connection) -> int:
    manufacturers.add(conn, "Acme")
    camera_id = cameras.add(conn, "Acme", "C100", {}).id
    research.request(conn, [camera_id], FIELDS)
    return camera_id


def run_answer(conn, tmp_path: Path, http: FakeHttp, product: str = "parallel-task", **kw):  # type: ignore[no-untyped-def]
    cfg = products.resolve(product, env={products.KEY_VARS[product]: "k"})
    runner = AnswerRunner(cfg, client(cfg, http))
    fetcher = fetching.FakeFetcher({PDF_URL: PDF, PAGE_URL: b"<html>not a pdf</html>"})
    return Orchestrator(
        conn,
        data_dir=tmp_path / "data",
        datasheets_dir=tmp_path / "data" / "datasheets",
        fetcher=fetcher,
        runner=runner,
        runner_name="answer",
        **kw,
    ).run()


def parallel_http(content: dict[str, Any], basis: list[dict[str, Any]] | None = None) -> FakeHttp:
    return FakeHttp(
        {
            ("POST", "/v1/tasks/runs"): [{"run_id": "trun_1", "status": "queued"}],
            ("GET", "/trun_1"): [{"status": "completed"}],
            ("GET", "/trun_1/result"): [parallel_result(content, basis or [])],
        }
    )


def test_full_run_stores_verifies_and_writes_only_verified_values(
    conn: sqlite3.Connection, tmp_path: Path, cam: int
) -> None:
    basis = [
        {
            "field": "onvif_profiles",
            "citations": [{"url": PAGE_URL, "excerpts": ["Profiles S, G, T and M"]}],
            "reasoning": "",
            "confidence": "low",
        }
    ]
    summary = run_answer(conn, tmp_path, parallel_http(GOOD_CONTENT, basis))
    assert summary.status == "completed"
    assert summary.external_cost_usd == 0.025 and summary.model_cost_usd == 0.0

    run = conn.execute("SELECT * FROM research_run WHERE id = ?", (summary.run_id,)).fetchone()
    assert run["runner"] == "answer" and run["answer_product"] == "parallel-task"
    assert run["model"] == "parallel-task:core" and run["auth_route"] == "api_key"
    assert run["search_provider"] == "parallel" and run["fetch_provider"] == "parallel"
    assert json.loads(run["provider_options"])["processor"] == "core"
    assert json.loads(run["tool_names"]) == ["parallel.task"]
    assert run["procedure_prompt_source"] == "answer-product"
    item = conn.execute("SELECT * FROM research_run_item").fetchone()
    assert item["external_cost_usd"] == 0.025
    assert json.loads(item["external_tool_counts"]) == {"parallel.task": 1}
    assert item["prompt_hash"] and item["state"] == "done"

    rows = {r.field: r for r in answers.rows(conn, summary.run_id)}
    assert rows["resolution_mp"].verification == "verified"
    assert rows["resolution_mp"].verified_page == 2
    assert rows["resolution_mp"].verified_url == PDF_URL
    assert rows["onvif_status"].verified_page == 3
    bad = rows["onvif_profiles"]
    assert bad.verification == "unverified" and bad.value == ["G", "M", "S", "T"]
    assert "not a PDF" in (bad.verification_note or "")  # the cited page was HTML
    assert "excerpt not found" in (bad.verification_note or "")  # then the datasheet
    raw = answers.responses(conn, summary.run_id)
    assert raw[0]["provider_run_id"] == "trun_1" and raw[0]["response"]["output"]

    # Only verified values reach the camera, with their evidence.
    values = cameras.read_values(conn, cam)
    assert values["resolution_mp"] == 4.1 and values["environment"] == "outdoor"
    assert values["onvif_profiles"] == []
    change = next(c for c in review.changes(conn, cam) if c.field == "resolution_mp")
    assert change.quote_verified is True and change.source_page == 2
    # The unverified field stays queued for research.
    assert [e.fields for e in research.queue(conn)] == [["onvif_profiles"]]


def test_unsearchable_sources_end_unverifiable(conn: sqlite3.Connection) -> None:
    """A fetch failure (or missing excerpt/citation) is not excerpt-not-found."""

    def fail(url: str) -> int | str:
        return "fetch failed: HTTP 403"

    got = answers._verify_one(
        "onvif_profiles", ["Profiles G and S"], ["https://x/d.pdf"], fail, conn
    )
    assert got.status == "unverifiable" and "HTTP 403" in (got.note or "")
    got = answers._verify_one("onvif_profiles", [], ["https://x/d.pdf"], fail, conn)
    assert got.status == "unverifiable" and got.note == "no provenance excerpt to search for"
    got = answers._verify_one("onvif_profiles", ["Profiles G and S"], [], fail, conn)
    assert got.status == "unverifiable" and got.note == "no cited source"


def test_fetch_failure_is_unverifiable_not_unverified(
    conn: sqlite3.Connection, tmp_path: Path, cam: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every source of every field is PAGE_URL, which fetches as HTML, not a
    # PDF: nothing is searchable, so nothing can be called unverified.
    sleeps: list[float] = []
    monkeypatch.setattr(answers.time, "sleep", sleeps.append)
    content = dict(GOOD_CONTENT)
    content["datasheet_url"] = PAGE_URL
    summary = run_answer(conn, tmp_path, parallel_http(content))
    rows = {r.field: r for r in answers.rows(conn, summary.run_id)}
    assert rows["onvif_status"].verification == "unverifiable"
    assert rows["resolution_mp"].verification == "unverifiable"
    assert all(r.verification != "unverified" for r in rows.values())
    assert "not a PDF" in (rows["resolution_mp"].verification_note or "")
    # The failing URL was retried once, after the delay.
    assert sleeps == [answers.RETRY_DELAY_S]
    # Nothing verified, so nothing reached the camera.
    assert [e.fields for e in research.queue(conn)] == [sorted(FIELDS)]


def test_eval_scoring_buckets_unverifiable(
    conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cams = [evalset.EvalCamera("Acme", "C100", {"resolution_mp": 4.0})]
    ids = evalset.seed_and_flag(conn, cams)
    content = {
        "datasheet_url": PAGE_URL,  # fetches as HTML: the run is unverifiable
        "resolution_mp": {"value": 4.1, "quote": "resolution 2688 x 1520 (4 MP)"},
    }
    summary = run_answer(conn, tmp_path, parallel_http(content), camera_ids=ids)
    scores, split, statuses = evalset.score_answers(conn, cams, summary.run_id)
    assert scores[0].correct == 1 and scores[0].total == 1
    assert split["unverifiable"] == {"correct": 1, "total": 1}
    assert statuses[("Acme", "C100")]["resolution_mp"] == "unverifiable"


def test_failed_provider_run_records_the_response_and_fails_the_camera(
    conn: sqlite3.Connection, tmp_path: Path, cam: int
) -> None:
    http = FakeHttp(
        {
            ("POST", "/v1/tasks/runs"): [{"run_id": "trun_1", "status": "queued"}],
            ("GET", "/trun_1"): [{"status": "failed", "error": {"message": "boom"}}],
        }
    )
    summary = run_answer(conn, tmp_path, http)
    assert summary.failed == 1 and summary.external_cost_usd == 0.0
    raw = answers.responses(conn, summary.run_id)
    assert raw[0]["status"] == "failed" and "boom" in raw[0]["error"]
    assert answers.rows(conn, summary.run_id) == []


def test_out_of_credit_stops_the_run(conn: sqlite3.Connection, tmp_path: Path, cam: int) -> None:
    other = cameras.add(conn, "Acme", "C200", {}).id
    research.request(conn, [other], FIELDS)
    http = FakeHttp({("POST", "/v1/tasks/runs"): [products.ProductHttpError(402, "credit")]})
    summary = run_answer(conn, tmp_path, http)
    assert summary.status == "failed" and summary.skipped == 1


def test_max_cost_is_all_in_for_answer_runs(
    conn: sqlite3.Connection, tmp_path: Path, cam: int
) -> None:
    other = cameras.add(conn, "Acme", "C200", {}).id
    research.request(conn, [other], FIELDS)
    summary = run_answer(conn, tmp_path, parallel_http(GOOD_CONTENT), max_cost=0.02)
    assert (summary.done, summary.skipped) == (1, 1)
    assert summary.cost_usd == 0.025


def test_eval_scoring_splits_verified_from_unverified(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    cams = [
        evalset.EvalCamera(
            "Acme",
            "C100",
            {
                "resolution_mp": 4.0,
                "environment": "outdoor",
                "onvif_status": "supported",
                "onvif_profiles": ["G", "S", "T"],
            },
        )
    ]
    ids = evalset.seed_and_flag(conn, cams)
    summary = run_answer(conn, tmp_path, parallel_http(GOOD_CONTENT), camera_ids=ids)
    scores, split, statuses = evalset.score_answers(conn, cams, summary.run_id)
    assert scores[0].correct == 3 and scores[0].total == 4
    assert split["verified"] == {"correct": 3, "total": 3}
    assert split["unverified"] == {"correct": 0, "total": 1}
    assert statuses[("Acme", "C100")]["onvif_profiles"] == "unverified"


def test_cli_answer_runner_refuses_search_flags_and_missing_key(cli, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("PARALLEL_API_KEY", raising=False)
    data = str(cli.root / "d")
    cli("--data-dir", data, "camera", "add", "Axis", "Q6135-LE")
    cli("--data-dir", data, "research", "request", "Axis", "Q6135-LE", "--spec", "resolution_mp")
    base = ["--data-dir", data, "research", "run", "--spec", "resolution_mp", "--yes", "--json"]
    r = cli(*base, "--runner", "answer")
    assert r.exit_code == 2 and "PARALLEL_API_KEY" in r.stderr
    r = cli(*base, "--runner", "answer", "--search", "exa")
    assert r.exit_code == 2 and "do not apply" in r.stderr
    r = cli(*base, "--runner", "answer", "--answer-product", "nope")
    assert r.exit_code == 2
