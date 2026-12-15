"""Camera service: addressing, set_fields, history, undo, status transitions, rm."""

import json
import sqlite3

import pytest

from evalens.services import cameras, manufacturers, research, review, status
from evalens.services.errors import ConflictError, NotFoundError, UsageError


@pytest.fixture
def cam(conn: sqlite3.Connection) -> int:
    return cameras.add(conn, "Axis", "P3245-LVE", {}).id


def _datasheet(conn: sqlite3.Connection) -> int:
    cur = conn.execute(
        "INSERT INTO datasheet (url, fetched_via) VALUES ('https://example.com/a.pdf', 'direct')"
    )
    return int(cur.lastrowid or 0)


# ---------------------------------------------------------------- addressing


@pytest.mark.parametrize(
    ("mfr", "model"),
    [("Axis", "P3245-LVE"), ("axis communications", "p3245-lve"), ("AXIS", "P3245-LVE  ")],
)
def test_resolve_by_alias_and_model_key(
    conn: sqlite3.Connection, cam: int, mfr: str, model: str
) -> None:
    assert cameras.resolve(conn, mfr, model).id == cam


def test_resolve_by_camera_alias(conn: sqlite3.Connection, cam: int) -> None:
    mid = manufacturers.require(conn, "Axis").id
    conn.execute(
        "INSERT INTO camera_alias (camera_id, manufacturer_id, alias, alias_key)"
        " VALUES (?, ?, 'P3245LVE', 'p3245lve')",
        (cam, mid),
    )
    assert cameras.resolve(conn, "Axis", "p3245lve").id == cam


def test_resolve_errors(conn: sqlite3.Connection, cam: int) -> None:
    with pytest.raises(NotFoundError, match="no camera Axis"):
        cameras.resolve(conn, "Axis", "nope")
    with pytest.raises(NotFoundError, match="did you mean 'Axis'"):
        cameras.resolve(conn, "Axsi", "P3245-LVE")
    with pytest.raises(UsageError, match="not both"):
        cameras.resolve(conn, "Axis", "P3245-LVE", cam)
    with pytest.raises(UsageError, match="missing camera"):
        cameras.resolve(conn, "Axis", None)
    assert cameras.resolve(conn, camera_id=cam).model == "P3245-LVE"


def test_add_duplicate_and_unknown_manufacturer(conn: sqlite3.Connection, cam: int) -> None:
    with pytest.raises(ConflictError, match="already exists"):
        cameras.add(conn, "Axis Communications", "p3245-lve", {})
    with pytest.raises(NotFoundError, match="unknown manufacturer") as exc:
        cameras.add(conn, "Totally New Brand", "X1", {})
    assert exc.value.fix == 'evalens manufacturer add "Totally New Brand" --kind third_party'


def test_kind_comes_from_manufacturer(conn: sqlite3.Connection) -> None:
    c = cameras.add(conn, "Verkada", "CD52", {"resolution_mp": "5"})
    assert c.kind == "verkada"
    assert c.fields["resolution_mp"] == 5.0


# ---------------------------------------------------------------- set_fields


def test_set_fields_logs_one_change_per_changed_field(conn: sqlite3.Connection, cam: int) -> None:
    changes = cameras.set_fields(
        conn, cam, {"resolution_mp": "4", "form_factor": "Dome", "mounts": "wall, pole"}, "human"
    )
    assert [(c.field, c.old, c.new) for c in changes] == [
        ("resolution_mp", None, 4.0),
        ("form_factor", None, "dome"),
        ("mounts", [], ["pole", "wall"]),
    ]
    assert all(c.actor == "human" and c.reviewed_at for c in changes)
    rows = conn.execute("SELECT old_value, new_value FROM field_change ORDER BY id").fetchall()
    assert [json.loads(r[1]) for r in rows] == [4.0, "dome", ["pole", "wall"]]
    # Unchanged values write nothing.
    assert (
        cameras.set_fields(conn, cam, {"resolution_mp": 4, "mounts": ["wall", "pole"]}, "human")
        == []
    )
    assert conn.execute("SELECT count(*) FROM field_change").fetchone()[0] == 3


def test_set_fields_clear_and_validate(conn: sqlite3.Connection, cam: int) -> None:
    cameras.set_fields(conn, cam, {"resolution_mp": 4}, "human")
    [change] = cameras.set_fields(conn, cam, {"resolution_mp": None}, "human")
    assert (change.old, change.new) == (4.0, None)
    with pytest.raises(UsageError, match="resolution_mp"):
        cameras.set_fields(conn, cam, {"resolution_mp": "-1"}, "human")
    with pytest.raises(UsageError, match="not a known form factor"):
        cameras.set_fields(conn, cam, {"form_factor": "blimp"}, "human")
    with pytest.raises(UsageError, match=r"set \(or cleared\) together"):
        cameras.set_fields(conn, cam, {"channel_count": 2}, "human")
    with pytest.raises(UsageError, match="unknown field"):
        cameras.set_fields(conn, cam, {"bogus": 1}, "human")
    # A failed write leaves nothing behind.
    assert conn.execute("SELECT count(*) FROM field_change").fetchone()[0] == 2


def test_channel_count_and_status_together(conn: sqlite3.Connection, cam: int) -> None:
    changes = cameras.set_fields(
        conn, cam, {"channel_count": 4, "channel_status": "verified"}, "human"
    )
    assert len(changes) == 2


def test_agent_changes_are_pending_and_follow_hard_rules(
    conn: sqlite3.Connection, cam: int
) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="no datasheet"):
        cameras.set_fields(conn, cam, {"resolution_mp": 4}, "agent")
    ds = _datasheet(conn)
    changes = cameras.set_fields(
        conn,
        cam,
        {"datasheet": ds, "resolution_mp": 4},
        "agent",
        evidence={"resolution_mp": cameras.Evidence(2, "4 MP sensor", True)},
    )
    assert [c.field for c in changes] == ["datasheet", "resolution_mp"]
    assert all(c.reviewed_at is None for c in changes)
    assert changes[1].source_quote == "4 MP sensor" and changes[1].quote_verified is True
    assert cameras.get_ref(conn, cam).status == "review"
    with pytest.raises(UsageError, match="may not write: notes"):
        cameras.set_fields(conn, cam, {"notes": "x"}, "agent")


def test_import_changes_are_reviewed(conn: sqlite3.Connection, cam: int) -> None:
    [c] = cameras.set_fields(conn, cam, {"resolution_mp": 4}, "import")
    assert c.actor == "import" and c.reviewed_at is not None


def test_parse_assignments() -> None:
    assert cameras.parse_assignments(["resolution_mp=4", "notes="]) == {
        "resolution_mp": "4",
        "notes": None,
    }
    with pytest.raises(UsageError, match="expected field=value"):
        cameras.parse_assignments(["resolution_mp"])
    with pytest.raises(UsageError, match="set twice"):
        cameras.parse_assignments(["notes=a", "notes=b"])
    with pytest.raises(UsageError, match="unknown field"):
        cameras.parse_assignments(["nope=1"])


# ---------------------------------------------------------------- history / undo


def test_history_oldest_first_and_per_field(conn: sqlite3.Connection, cam: int) -> None:
    cameras.set_fields(conn, cam, {"resolution_mp": 4}, "human")
    cameras.set_fields(conn, cam, {"form_factor": "dome"}, "human")
    cameras.set_fields(conn, cam, {"resolution_mp": 5}, "human")
    hist = cameras.history(conn, cam)
    assert [(h.field, h.new) for h in hist] == [
        ("resolution_mp", 4.0),
        ("form_factor", "dome"),
        ("resolution_mp", 5.0),
    ]
    assert [h.new for h in cameras.history(conn, cam, "resolution_mp")] == [4.0, 5.0]
    with pytest.raises(UsageError):
        cameras.history(conn, cam, "nope")


def test_undo_latest_applies_old_value_and_logs_a_new_change(
    conn: sqlite3.Connection, cam: int
) -> None:
    cameras.set_fields(conn, cam, {"resolution_mp": 4}, "human")
    cameras.set_fields(conn, cam, {"resolution_mp": 5}, "human")
    result = cameras.undo(conn, cam)
    assert (result.undone.old, result.undone.new) == (4.0, 5.0)
    assert (result.applied.old, result.applied.new, result.applied.actor) == (5.0, 4.0, "human")
    assert cameras.read_values(conn, cam)["resolution_mp"] == 4.0
    assert len(cameras.history(conn, cam)) == 3
    # Undoing the undo restores the value: undo is itself a change.
    cameras.undo(conn, cam)
    assert cameras.read_values(conn, cam)["resolution_mp"] == 5.0


def test_undo_specific_change_and_list_field(conn: sqlite3.Connection, cam: int) -> None:
    [mounts] = cameras.set_fields(conn, cam, {"mounts": "wall"}, "human")
    cameras.set_fields(conn, cam, {"resolution_mp": 4}, "human")
    cameras.undo(conn, cam, mounts.id)
    values = cameras.read_values(conn, cam)
    assert values["mounts"] == [] and values["resolution_mp"] == 4.0


def test_undo_refuses_when_field_changed_since(conn: sqlite3.Connection, cam: int) -> None:
    [first] = cameras.set_fields(conn, cam, {"resolution_mp": 4}, "human")
    [second] = cameras.set_fields(conn, cam, {"resolution_mp": 5}, "human")
    with pytest.raises(ConflictError, match=f"change {second.id}") as exc:
        cameras.undo(conn, cam, first.id)
    assert exc.value.fix is not None and f"--change {second.id}" in exc.value.fix
    assert cameras.read_values(conn, cam)["resolution_mp"] == 5.0


def test_undo_errors(conn: sqlite3.Connection, cam: int) -> None:
    with pytest.raises(NotFoundError, match="no changes"):
        cameras.undo(conn, cam)
    with pytest.raises(NotFoundError, match="no change 999"):
        cameras.undo(conn, cam, 999)


def test_undo_of_pending_agent_change_resolves_it(conn: sqlite3.Connection, cam: int) -> None:
    ds = _datasheet(conn)
    cameras.set_fields(conn, cam, {"datasheet": ds}, "human")
    [agent] = cameras.set_fields(conn, cam, {"resolution_mp": 4}, "agent")
    assert cameras.get_ref(conn, cam).status == "review"
    cameras.undo(conn, cam, agent.id)
    assert review.changes(conn, cam) == []
    assert cameras.read_values(conn, cam)["resolution_mp"] is None
    # A rejected agent change still counts as reviewed agent work.
    assert cameras.get_ref(conn, cam).status == "audited"


# ---------------------------------------------------------------- status


def test_status_transitions(conn: sqlite3.Connection, cam: int) -> None:
    assert cameras.get_ref(conn, cam).status == "new"
    research.request(conn, [cam], ["resolution_mp"])
    assert cameras.get_ref(conn, cam).status == "research"
    ds = _datasheet(conn)
    cameras.set_fields(conn, cam, {"datasheet": ds, "resolution_mp": 4}, "agent")
    assert cameras.get_ref(conn, cam).status == "research"  # requests outrank pending review
    research.clear(conn, [cam])
    assert cameras.get_ref(conn, cam).status == "review"
    review.approve(conn, cam)
    assert cameras.get_ref(conn, cam).status == "audited"
    cameras.set_fields(conn, cam, {"notes": "checked"}, "human")
    assert cameras.get_ref(conn, cam).status == "audited"


@pytest.mark.parametrize(
    ("requested", "pending", "approved", "expected"),
    [
        (False, False, False, "new"),
        (True, False, False, "research"),
        (True, True, False, "research"),
        (False, True, False, "review"),
        (False, True, True, "review"),
        (False, False, True, "audited"),
    ],
)
def test_status_derivation_table(
    conn: sqlite3.Connection,
    cam: int,
    requested: bool,
    pending: bool,
    approved: bool,
    expected: str,
) -> None:
    with conn:
        if requested:
            conn.execute(
                "INSERT INTO research_request (camera_id, field) VALUES (?, 'resolution_mp')",
                (cam,),
            )
        if pending:
            conn.execute(
                "INSERT INTO field_change (camera_id, field, old_value, new_value, actor)"
                " VALUES (?, 'notes', 'null', '\"x\"', 'import')",
                (cam,),
            )
    assert status.derive(conn, cam, approved=approved) == expected


# ---------------------------------------------------------------- list / rm


def test_list_statuses_and_ids(conn: sqlite3.Connection, cam: int) -> None:
    other = cameras.add(conn, "Hanwha", "XNV-1", {}).id
    research.request(conn, [other], ["resolution_mp"])
    assert cameras.query_ids(conn, cameras.ListQuery(statuses=["research"])) == [other]
    assert cameras.query_ids(conn, cameras.ListQuery(camera_ids=[])) == []
    with pytest.raises(UsageError, match="unknown status"):
        cameras.query_ids(conn, cameras.ListQuery(statuses=["done"]))


def test_rm_cascades(conn: sqlite3.Connection, cam: int) -> None:
    cameras.set_fields(conn, cam, {"mounts": "wall"}, "human")
    research.request(conn, [cam], ["resolution_mp"])
    cameras.remove(conn, cam)
    for table in ("camera", "field_change", "camera_mount", "research_request"):
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0  # noqa: S608
    with pytest.raises(NotFoundError):
        cameras.remove(conn, cam)
