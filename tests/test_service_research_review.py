"""Research queue bookkeeping and review primitives (no agent: that is M4)."""

import sqlite3

import pytest

from evalens.services import cameras, research, review
from evalens.services.errors import NotFoundError, UsageError


@pytest.fixture
def two(conn: sqlite3.Connection) -> tuple[int, int]:
    a = cameras.add(conn, "Axis", "P1", {"resolution_mp": 2}).id
    b = cameras.add(conn, "Hanwha", "X1", {}).id
    return a, b


def test_request_queue_clear(conn: sqlite3.Connection, two: tuple[int, int]) -> None:
    a, b = two
    r = research.request(conn, [a, b], ["form_factor,resolution_mp"], note="use the 2024 sheet")
    assert (r.cameras, r.added) == (2, 4)
    again = research.request(conn, [a], ["form_factor"])
    assert again.added == 0
    q = research.queue(conn)
    assert [(e.manufacturer, e.fields) for e in q] == [
        ("Axis", ["form_factor", "resolution_mp"]),
        ("Hanwha", ["form_factor", "resolution_mp"]),
    ]
    assert q[0].notes == ["use the 2024 sheet"]
    assert [e.model for e in research.queue(conn, [b])] == ["X1"]
    dry = research.clear(conn, [a], dry_run=True)
    assert (dry.cameras, dry.removed) == (1, 2)
    assert len(research.queue(conn)) == 2
    research.clear(conn, [a])
    assert [e.model for e in research.queue(conn)] == ["X1"]
    assert cameras.get_ref(conn, a).status == "new"
    research.clear(conn, None)
    assert research.queue(conn) == []


def test_clear_with_nothing_flagged(conn: sqlite3.Connection, two: tuple[int, int]) -> None:
    result = research.clear(conn, None)
    assert (result.cameras, result.removed) == (0, 0)


@pytest.mark.parametrize("bad", [["bogus"], ["notes"], [""], []])
def test_check_fields_rejects(bad: list[str]) -> None:
    with pytest.raises(UsageError):
        research.check_fields(bad)


def test_request_no_cameras(conn: sqlite3.Connection) -> None:
    with pytest.raises(NotFoundError, match="no cameras match"):
        research.request(conn, [], ["form_factor"])


def _run(conn: sqlite3.Connection, cam: int, status: str = "running") -> int:
    cur = conn.execute(
        "INSERT INTO research_run (status, pid, finished_at, model, auth_route)"
        " VALUES (?, 123, CASE WHEN ? = 'running' THEN NULL ELSE '2026-01-01T00:00:00Z' END,"
        " 'sonnet', 'login')",
        (status, status),
    )
    run_id = int(cur.lastrowid or 0)
    conn.execute(
        "INSERT INTO research_run_item (run_id, camera_id, state, activity, turns, cost_usd)"
        " VALUES (?, ?, 'running', 'reading p.3 of 12', 4, 0.12)",
        (run_id, cam),
    )
    return run_id


def test_status_and_stop(conn: sqlite3.Connection, two: tuple[int, int]) -> None:
    assert research.get_run(conn) is None
    assert research.stop(conn).run_id is None
    old = _run(conn, two[0], "completed")
    live = _run(conn, two[1])
    run = research.get_run(conn)
    assert run is not None and run.id == live and run.status == "running"
    assert run.items[0].activity == "reading p.3 of 12"
    past = research.get_run(conn, old)
    assert past is not None and past.status == "completed"
    with pytest.raises(NotFoundError):
        research.get_run(conn, 999)
    first = research.stop(conn)
    assert (first.run_id, first.already_requested) == (live, False)
    assert research.stop(conn).already_requested is True
    stopped = research.get_run(conn, live)
    assert stopped is not None and stopped.cancel_requested


def _agent_changes(conn: sqlite3.Connection, cam: int) -> None:
    ds = conn.execute(
        "INSERT INTO datasheet (url, fetched_via) VALUES ('https://e.com/x.pdf', 'direct')"
    ).lastrowid
    cameras.set_fields(
        conn, cam, {"datasheet": ds, "resolution_mp": 4, "environment": "outdoor"}, "agent"
    )


def test_review_list_show_approve(conn: sqlite3.Connection, two: tuple[int, int]) -> None:
    _, b = two
    research.request(conn, [b], ["resolution_mp"])
    _agent_changes(conn, b)
    pending = review.pending(conn)
    assert [(p.model, p.pending) for p in pending] == [("X1", 3)]
    changes = review.changes(conn, b)
    assert [c.field for c in changes] == ["datasheet", "resolution_mp", "environment"]
    result = review.approve(conn, b, {"environment": "both"})
    assert result.approved == 3 + 0  # the human edit is reviewed on write
    assert [e.field for e in result.edits] == ["environment"]
    assert result.research_cleared == 1
    assert result.status == "audited"
    assert review.pending(conn) == []
    assert cameras.read_values(conn, b)["environment"] == "both"
    hist = cameras.history(conn, b)
    assert [h.actor for h in hist] == ["agent", "agent", "agent", "human"]
    assert all(h.reviewed_at for h in hist)


def test_approve_bad_edit_changes_nothing(conn: sqlite3.Connection, two: tuple[int, int]) -> None:
    _, b = two
    _agent_changes(conn, b)
    with pytest.raises(UsageError):
        review.approve(conn, b, {"environment": "space"})
    assert len(review.changes(conn, b)) == 3


def test_approve_without_pending_marks_audited(
    conn: sqlite3.Connection, two: tuple[int, int]
) -> None:
    a, _ = two
    assert review.approve(conn, a).status == "audited"
