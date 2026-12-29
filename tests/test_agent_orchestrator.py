"""M4: the fake AgentRunner through the orchestrator and the real tools.

The scripts run against the same AgentTools implementations the Claude and
Pi runners use, with a FakeFetcher, so the whole pipeline (queue, pre-steps,
evidence verification, run recording, review) is exercised with no model
and no network.
"""

import sqlite3
from pathlib import Path

import pytest

from evalens.agent.fake import FakeRunner
from evalens.agent.orchestrator import Orchestrator
from evalens.services import cameras, fetching, research, review
from tests.pdf_fixtures import make_pdf

URL = "https://example.com/c100.pdf"
PDF = make_pdf(["Acme C100 datasheet", "Resolution 8 MP, form factor dome"])
SET_RES = (
    "set_fields",
    {"values": {"resolution_mp": {"value": 8, "page": 2, "quote": "Resolution 8 MP"}}},
)
FETCH = ("fetch_datasheet", {"url": URL})
FINISH_OK = ("finish", {"outcome": "success", "note": "done"})


@pytest.fixture
def cam(conn: sqlite3.Connection) -> int:
    from evalens.services import manufacturers

    manufacturers.add(conn, "Acme")
    camera_id = cameras.add(conn, "Acme", "C100", {}).id
    research.request(conn, [camera_id], ["resolution_mp"])
    return camera_id


def run_orchestrator(conn, tmp_path, runner, fetcher=None, **kw):  # type: ignore[no-untyped-def]
    orch = Orchestrator(
        conn,
        data_dir=tmp_path / "data",
        datasheets_dir=tmp_path / "data" / "datasheets",
        fetcher=fetcher if fetcher is not None else fetching.FakeFetcher({URL: PDF}),
        runner=runner,
        **kw,
    )
    return orch.run()


def test_fake_run_success_records_everything(conn, tmp_path: Path, cam: int) -> None:  # type: ignore[no-untyped-def]
    runner = FakeRunner({cam: [FETCH, SET_RES, FINISH_OK]})
    summary = run_orchestrator(conn, tmp_path, runner)
    assert (summary.status, summary.done, summary.failed) == ("completed", 1, 0)
    run = research.get_run(conn, summary.run_id)
    assert run is not None and run.model == "fake" and run.auth_route == "login"
    assert run.items[0].state == "done" and run.items[0].cost_usd == 0.0
    assert research.queue(conn) == []  # the worked field left the queue
    assert cameras.read_values(conn, cam)["resolution_mp"] == 8
    pending = review.pending(conn)
    assert [p.camera_id for p in pending] == [cam]  # unreviewed changes wait in review
    changes = review.changes(conn, cam)
    agent_changes = [c for c in changes if c.field == "resolution_mp"]
    assert agent_changes and agent_changes[0].quote_verified is True
    assert agent_changes[0].source_page == 2
    transcript = tmp_path / "data" / "logs" / "runs" / str(summary.run_id) / "Acme-C100.jsonl"
    assert "set_fields" in transcript.read_text()


def test_unverifiable_quote_is_recorded_not_hidden(conn, tmp_path: Path, cam: int) -> None:  # type: ignore[no-untyped-def]
    bad = (
        "set_fields",
        {"values": {"resolution_mp": {"value": 8, "page": 2, "quote": "Resolution 12 MP"}}},
    )
    runner = FakeRunner({cam: [FETCH, bad, FINISH_OK]})
    summary = run_orchestrator(conn, tmp_path, runner)
    assert summary.done == 1
    change = next(c for c in review.changes(conn, cam) if c.field == "resolution_mp")
    assert change.quote_verified is False


def test_quote_on_adjacent_page_verifies(conn, tmp_path: Path, cam: int) -> None:  # type: ignore[no-untyped-def]
    # The quote sits on page 2; the model cited page 1. The check searches
    # the cited page and its neighbours before calling the quote unverified.
    off = (
        "set_fields",
        {"values": {"resolution_mp": {"value": 8, "page": 1, "quote": "Resolution 8 MP"}}},
    )
    runner = FakeRunner({cam: [FETCH, off, FINISH_OK]})
    run_orchestrator(conn, tmp_path, runner)
    change = next(c for c in review.changes(conn, cam) if c.field == "resolution_mp")
    assert change.quote_verified is True


def test_quote_with_grounding_punctuation_verifies(conn, tmp_path: Path, cam: int) -> None:  # type: ignore[no-untyped-def]
    # The same matcher as the answer-product pass: punctuation the PDF
    # text lacks (a markdown-style pipe) no longer fails the quote.
    quoted = (
        "set_fields",
        {"values": {"resolution_mp": {"value": 8, "page": 2, "quote": "Resolution | 8 MP"}}},
    )
    runner = FakeRunner({cam: [FETCH, quoted, FINISH_OK]})
    run_orchestrator(conn, tmp_path, runner)
    change = next(c for c in review.changes(conn, cam) if c.field == "resolution_mp")
    assert change.quote_verified is True


def test_set_fields_without_datasheet_is_refused(conn, tmp_path: Path, cam: int) -> None:  # type: ignore[no-untyped-def]
    runner = FakeRunner({cam: [SET_RES, ("finish", {"outcome": "failed", "note": "no sheet"})]})
    summary = run_orchestrator(conn, tmp_path, runner)
    assert summary.failed == 1
    assert cameras.read_values(conn, cam)["resolution_mp"] is None
    assert len(research.queue(conn)) == 1  # still flagged after one failure


def _camera_status(conn, cam: int) -> str:  # type: ignore[no-untyped-def]
    row = conn.execute("SELECT status FROM camera WHERE id = ?", (cam,)).fetchone()
    return str(row[0])


def test_two_failures_land_in_review_with_note(conn, tmp_path: Path, cam: int) -> None:  # type: ignore[no-untyped-def]
    # The spec's two failures are counted across runs, not within one:
    # the orchestrator invokes the agent fresh once per camera per run,
    # so a single failed run is only the first attempt.
    script = [("finish", {"outcome": "failed", "note": "datasheet is behind a login"})]
    run_orchestrator(conn, tmp_path, FakeRunner({cam: script}))
    # First failure: item failed, camera stays in research, request
    # intact, and nothing lands in review yet.
    assert len(research.queue(conn)) == 1
    assert _camera_status(conn, cam) == "research"
    assert review.pending(conn) == []
    run_orchestrator(conn, tmp_path, FakeRunner({cam: script}))
    # Second failed run: requests cleared, camera in review with the
    # agent's failure note and no changes.
    assert research.queue(conn) == []
    assert _camera_status(conn, cam) == "review"
    pending = review.pending(conn)
    assert [p.camera_id for p in pending] == [cam]
    assert pending[0].failure_note == "datasheet is behind a login"
    assert pending[0].pending == 0


def test_limit_bounds_the_run(conn, tmp_path: Path, cam: int) -> None:  # type: ignore[no-untyped-def]
    from evalens.services import manufacturers  # noqa: F401

    other = cameras.add(conn, "Acme", "C200", {}).id
    research.request(conn, [other], ["resolution_mp"])
    summary = run_orchestrator(
        conn, tmp_path, FakeRunner({0: [FETCH, SET_RES, FINISH_OK]}), limit=1
    )
    assert summary.done == 1
    assert len(research.queue(conn)) == 1


def test_rate_limit_stops_the_run(conn, tmp_path: Path, cam: int) -> None:  # type: ignore[no-untyped-def]
    from evalens.agent import AgentResult

    class Limited:
        model = "fake"
        auth_route = "login"

        def run(self, task, tools):  # type: ignore[no-untyped-def]
            return AgentResult("failed", "seat allowance exhausted", error="rate_limit")

    summary = run_orchestrator(conn, tmp_path, Limited())
    assert summary.status == "failed"
    assert summary.error is not None and "rate limit" in summary.error
    assert len(research.queue(conn)) == 1  # a rate limit is not the camera's failure


def test_max_cost_counts_external_fees(conn, tmp_path: Path, cam: int) -> None:  # type: ignore[no-untyped-def]
    from evalens.agent import AgentResult

    other = cameras.add(conn, "Acme", "C200", {}).id
    research.request(conn, [other], ["resolution_mp"])

    class ExternalOnly:
        model = "fake"
        auth_route = "login"

        def run(self, task, tools):  # type: ignore[no-untyped-def]
            # Record the field first: a claimed success with no recorded
            # evidence is a failure under the outcome check.
            tools.call("fetch_datasheet", dict(FETCH[1]))
            tools.call("set_fields", dict(SET_RES[1]))
            return AgentResult("success", "done", cost_usd=0.0, external_cost_usd=2.0)

    summary = run_orchestrator(conn, tmp_path, ExternalOnly(), max_cost=1.0)
    assert summary.done == 1
    assert summary.skipped == 1
    assert summary.model_cost_usd == 0.0
    assert summary.external_cost_usd == 2.0
    event = next(e for e in summary.events if e["event"] == "max_cost")
    assert event["external_cost_usd"] == 2.0


def test_claimed_success_without_evidence_fails(conn, tmp_path: Path, cam: int) -> None:
    runner = FakeRunner({cam: [FETCH, FINISH_OK]})
    summary = run_orchestrator(conn, tmp_path, runner)
    assert (summary.status, summary.done, summary.failed) == ("completed", 0, 1)
    run = research.get_run(conn, summary.run_id)
    assert run is not None
    item = run.items[0]
    assert item.state == "failed"
    assert "[evidence check: 0/1 requested fields recorded]" in (item.message or "")
    assert len(research.queue(conn)) == 1  # the request stays queued


def test_claimed_failure_with_full_evidence_succeeds(conn, tmp_path: Path, cam: int) -> None:
    gave_up = ("finish", {"outcome": "failed", "note": "could not verify the quote"})
    runner = FakeRunner({cam: [FETCH, SET_RES, gave_up]})
    summary = run_orchestrator(conn, tmp_path, runner)
    assert (summary.status, summary.done, summary.failed) == ("completed", 1, 0)
    run = research.get_run(conn, summary.run_id)
    assert run is not None
    item = run.items[0]
    assert item.state == "done"
    assert "could not verify the quote" in (item.message or "")
    assert "[evidence check: 1/1 requested fields recorded]" in (item.message or "")
    assert len(research.queue(conn)) == 0  # the worked field left the queue


def test_claimed_success_with_half_evidence_is_partial(conn, tmp_path: Path, cam: int) -> None:
    research.request(conn, [cam], ["form_factor"])
    runner = FakeRunner({cam: [FETCH, SET_RES, FINISH_OK]})
    summary = run_orchestrator(conn, tmp_path, runner)
    assert (summary.status, summary.done, summary.failed) == ("completed", 1, 0)
    run = research.get_run(conn, summary.run_id)
    assert run is not None
    assert run.items[0].state == "done"
    queue = research.queue(conn)
    assert len(queue) == 1
    assert queue[0].fields == ["form_factor"]  # only the recorded field cleared
