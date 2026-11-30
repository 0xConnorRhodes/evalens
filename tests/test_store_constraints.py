"""Every CHECK, foreign key, unique index, and trigger in the schema, tried and refused.

Runs against a file database built by the real migrations (conftest), so
what is tested is exactly what ships.
"""

import json
import sqlite3
from collections.abc import Callable

import pytest

SHA = "ab" * 32

Conn = sqlite3.Connection


def _manufacturer_id(conn: Conn, name: str) -> int:
    row = conn.execute("SELECT id FROM manufacturer WHERE name = ?", (name,)).fetchone()
    return int(row[0])


def _datasheet(conn: Conn, url: str = "https://example.com/a.pdf") -> int:
    cur = conn.execute(
        "INSERT INTO datasheet (url, sha256, fetched_via) VALUES (?, ?, 'direct')", (url, SHA)
    )
    return int(cur.lastrowid or 0)


def _camera(conn: Conn, model: str = "P1", maker: str = "Axis", **cols: object) -> int:
    cols = {
        "manufacturer_id": _manufacturer_id(conn, maker),
        "model": model,
        "model_key": model.lower(),
        **cols,
    }
    names = ", ".join(cols)
    marks = ", ".join("?" for _ in cols)
    cur = conn.execute(f"INSERT INTO camera ({names}) VALUES ({marks})", tuple(cols.values()))  # noqa: S608
    return int(cur.lastrowid or 0)


def _run(conn: Conn, status: str = "running") -> int:
    finished = None if status == "running" else "2026-01-01T00:00:00Z"
    cur = conn.execute(
        "INSERT INTO research_run (status, finished_at) VALUES (?, ?)", (status, finished)
    )
    return int(cur.lastrowid or 0)


def _change(
    conn: Conn, camera_id: int, field: str, new: object, actor: str = "agent", **cols: object
) -> None:
    base: dict[str, object] = {
        "camera_id": camera_id,
        "field": field,
        "old_value": "null",
        "new_value": json.dumps(new),
        "actor": actor,
        "reviewed_at": "2026-01-01T00:00:00Z" if actor == "human" else None,
    }
    base.update(cols)
    names = ", ".join(base)
    marks = ", ".join("?" for _ in base)
    conn.execute(f"INSERT INTO field_change ({names}) VALUES ({marks})", tuple(base.values()))  # noqa: S608


# ---------------------------------------------------------------- connection


@pytest.mark.parametrize(
    ("pragma", "expected"),
    [
        ("foreign_keys", 1),
        ("busy_timeout", 5000),
        ("synchronous", 1),  # NORMAL
        ("journal_mode", "wal"),
    ],
)
def test_connection_pragmas(conn: Conn, pragma: str, expected: object) -> None:
    assert conn.execute(f"PRAGMA {pragma}").fetchone()[0] == expected


def test_every_table_is_strict(conn: Conn) -> None:
    rows = conn.execute(
        "SELECT name, strict FROM pragma_table_list WHERE schema = 'main' AND type = 'table'"
        " AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    assert rows
    assert [r[0] for r in rows if not r[1]] == []


# ---------------------------------------------------------------- rejections

# Each case: a statement-producing function that must raise IntegrityError
# with a message containing the given fragment.
Case = Callable[[Conn], object]

REJECTED: dict[str, tuple[Case, str]] = {
    # manufacturer / alias
    "manufacturer kind": (
        lambda c: c.execute("INSERT INTO manufacturer (name, kind) VALUES ('X', 'oem')"),
        "CHECK",
    ),
    "manufacturer blank name": (
        lambda c: c.execute("INSERT INTO manufacturer (name, kind) VALUES ('  ', 'third_party')"),
        "CHECK",
    ),
    "manufacturer duplicate name": (
        lambda c: c.execute("INSERT INTO manufacturer (name, kind) VALUES ('Axis', 'third_party')"),
        "UNIQUE",
    ),
    "alias to missing manufacturer": (
        lambda c: c.execute(
            "INSERT INTO manufacturer_alias (alias_key, manufacturer_id) VALUES ('zz', 9999)"
        ),
        "FOREIGN KEY",
    ),
    "alias duplicate key": (
        lambda c: c.execute(
            "INSERT INTO manufacturer_alias (alias_key, manufacturer_id) VALUES ('axis', ?)",
            (_manufacturer_id(c, "Sony"),),
        ),
        "UNIQUE",
    ),
    "manufacturer delete with cameras": (
        lambda c: (_camera(c), c.execute("DELETE FROM manufacturer WHERE name = 'Axis'")),
        "FOREIGN KEY",
    ),
    # datasheet
    "datasheet without url or sha256": (
        lambda c: c.execute("INSERT INTO datasheet (fetched_via) VALUES ('manual')"),
        "CHECK",
    ),
    "datasheet bad sha256": (
        lambda c: c.execute("INSERT INTO datasheet (sha256, fetched_via) VALUES ('ABC', 'manual')"),
        "CHECK",
    ),
    "datasheet uppercase sha256": (
        lambda c: c.execute(
            "INSERT INTO datasheet (sha256, fetched_via) VALUES (?, 'manual')", ("AB" * 32,)
        ),
        "CHECK",
    ),
    "datasheet fetched without url": (
        lambda c: c.execute(
            "INSERT INTO datasheet (sha256, fetched_via) VALUES (?, 'direct')", (SHA,)
        ),
        "CHECK",
    ),
    "datasheet fetched_via": (
        lambda c: c.execute(
            "INSERT INTO datasheet (url, fetched_via) VALUES ('https://x', 'browser')"
        ),
        "CHECK",
    ),
    "datasheet duplicate url": (
        lambda c: (_datasheet(c), _datasheet(c)),
        "UNIQUE",
    ),
    "datasheet negative bytes": (
        lambda c: c.execute(
            "INSERT INTO datasheet (url, fetched_via, bytes) VALUES ('https://x', 'direct', -1)"
        ),
        "CHECK",
    ),
    "datasheet negative page_count": (
        lambda c: c.execute(
            "INSERT INTO datasheet (url, fetched_via, page_count)"
            " VALUES ('https://x', 'direct', -1)"
        ),
        "CHECK",
    ),
    "datasheet_page zero": (
        lambda c: c.execute(
            "INSERT INTO datasheet_page (datasheet_id, page, text) VALUES (?, 0, 't')",
            (_datasheet(c),),
        ),
        "CHECK",
    ),
    "datasheet_page missing datasheet": (
        lambda c: c.execute(
            "INSERT INTO datasheet_page (datasheet_id, page, text) VALUES (99, 1, 't')"
        ),
        "FOREIGN KEY",
    ),
    "datasheet delete while referenced": (
        lambda c: (
            _camera(c, datasheet_id=_datasheet(c)),
            c.execute("DELETE FROM datasheet"),
        ),
        "FOREIGN KEY",
    ),
    # camera identity
    "camera missing manufacturer": (
        lambda c: c.execute(
            "INSERT INTO camera (manufacturer_id, model, model_key) VALUES (9999, 'M', 'm')"
        ),
        "FOREIGN KEY",
    ),
    "camera duplicate model_key": (lambda c: (_camera(c, "P1"), _camera(c, "p1")), "UNIQUE"),
    "camera blank model": (lambda c: _camera(c, model=" ", model_key="x"), "CHECK"),
    "camera blank model_key": (lambda c: _camera(c, model_key=""), "CHECK"),
    "camera status": (lambda c: _camera(c, status="done"), "CHECK"),
    "camera missing datasheet": (lambda c: _camera(c, datasheet_id=9999), "FOREIGN KEY"),
    # camera spec columns
    "resolution zero": (lambda c: _camera(c, resolution_mp=0), "CHECK"),
    "resolution negative": (lambda c: _camera(c, resolution_mp=-2.0), "CHECK"),
    "resolution text (STRICT)": (lambda c: _camera(c, resolution_mp="4MP"), "REAL"),
    "form_factor unknown": (lambda c: _camera(c, form_factor="cube"), "FOREIGN KEY"),
    "channel_count zero": (
        lambda c: _camera(c, channel_count=0, channel_status="inferred"),
        "CHECK",
    ),
    "channel_count without status": (lambda c: _camera(c, channel_count=2), "CHECK"),
    "channel_status without count": (lambda c: _camera(c, channel_status="inferred"), "CHECK"),
    "channel_status value": (
        lambda c: _camera(c, channel_count=1, channel_status="guessed"),
        "CHECK",
    ),
    "environment": (lambda c: _camera(c, environment="underwater"), "CHECK"),
    "onvif_status": (lambda c: _camera(c, onvif_status="yes"), "CHECK"),
    "varifocal not 0/1": (lambda c: _camera(c, varifocal=2), "CHECK"),
    "rtsp not 0/1": (lambda c: _camera(c, rtsp=-1), "CHECK"),
    "msrp zero": (lambda c: _camera(c, msrp_usd=0), "CHECK"),
    "msrp negative": (lambda c: _camera(c, msrp_usd=-5.0), "CHECK"),
    "camera update to bad value": (
        lambda c: c.execute("UPDATE camera SET environment = 'space' WHERE id = ?", (_camera(c),)),
        "CHECK",
    ),
    # satellites
    "alias disagrees about manufacturer": (
        lambda c: c.execute(
            "INSERT INTO camera_alias (camera_id, manufacturer_id, alias, alias_key)"
            " VALUES (?, ?, 'X', 'x')",
            (_camera(c), _manufacturer_id(c, "Sony")),
        ),
        "FOREIGN KEY",
    ),
    "camera alias duplicate within manufacturer": (
        lambda c: c.executemany(
            "INSERT INTO camera_alias (camera_id, manufacturer_id, alias, alias_key)"
            " VALUES (?, ?, 'X', 'x')",
            [
                (_camera(c, "A"), _manufacturer_id(c, "Axis")),
                (_camera(c, "B"), _manufacturer_id(c, "Axis")),
            ],
        ),
        "UNIQUE",
    ),
    "camera alias blank": (
        lambda c: c.execute(
            "INSERT INTO camera_alias (camera_id, manufacturer_id, alias, alias_key)"
            " VALUES (?, ?, ' ', 'x')",
            (_camera(c), _manufacturer_id(c, "Axis")),
        ),
        "CHECK",
    ),
    "onvif profile unknown": (
        lambda c: c.execute(
            "INSERT INTO camera_onvif_profile (camera_id, profile) VALUES (?, 'Z')", (_camera(c),)
        ),
        "FOREIGN KEY",
    ),
    "onvif profile missing camera": (
        lambda c: c.execute(
            "INSERT INTO camera_onvif_profile (camera_id, profile) VALUES (99, 'S')"
        ),
        "FOREIGN KEY",
    ),
    "onvif profile duplicate": (
        lambda c: c.executemany(
            "INSERT INTO camera_onvif_profile (camera_id, profile) VALUES (?, 'S')",
            [(cid,), (cid,)] if (cid := _camera(c)) else [],
        ),
        "UNIQUE",
    ),
    "mount blank": (
        lambda c: c.execute(
            "INSERT INTO camera_mount (camera_id, mount) VALUES (?, '')", (_camera(c),)
        ),
        "CHECK",
    ),
    "mount missing camera": (
        lambda c: c.execute("INSERT INTO camera_mount (camera_id, mount) VALUES (99, 'wall')"),
        "FOREIGN KEY",
    ),
    # lookups
    "form_factor not lowercase": (
        lambda c: c.execute("INSERT INTO form_factor (name) VALUES ('Cube')"),
        "CHECK",
    ),
    "onvif_profile not uppercase": (
        lambda c: c.execute("INSERT INTO onvif_profile (code, description) VALUES ('z', 'x')"),
        "CHECK",
    ),
    # HCL
    "hcl entry missing manufacturer": (
        lambda c: c.execute(
            "INSERT INTO hcl_entry (manufacturer_id, model, model_key) VALUES (9999, 'M', 'm')"
        ),
        "FOREIGN KEY",
    ),
    "hcl entry duplicate": (
        lambda c: c.executemany(
            "INSERT INTO hcl_entry (manufacturer_id, model, model_key) VALUES (?, 'M', 'm')",
            [(_manufacturer_id(c, "Axis"),)] * 2,
        ),
        "UNIQUE",
    ),
    "hcl sync negative count": (
        lambda c: c.execute(
            "INSERT INTO hcl_sync (source_url, entry_count) VALUES ('https://x', -1)"
        ),
        "CHECK",
    ),
    # research
    "research request unknown field": (
        lambda c: c.execute(
            "INSERT INTO research_request (camera_id, field) VALUES (?, 'lens_mm')", (_camera(c),)
        ),
        "FOREIGN KEY",
    ),
    "research request missing camera": (
        lambda c: c.execute(
            "INSERT INTO research_request (camera_id, field) VALUES (99, 'resolution_mp')"
        ),
        "FOREIGN KEY",
    ),
    "research request duplicate": (
        lambda c: c.executemany(
            "INSERT INTO research_request (camera_id, field) VALUES (?, 'rtsp')",
            [(cid,), (cid,)] if (cid := _camera(c)) else [],
        ),
        "UNIQUE",
    ),
    "run status": (lambda c: _run(c, "paused"), "CHECK"),
    "second running run": (lambda c: (_run(c), _run(c)), "UNIQUE"),
    "running run with finished_at": (
        lambda c: c.execute(
            "INSERT INTO research_run (status, finished_at) VALUES ('running', '2026-01-01')"
        ),
        "CHECK",
    ),
    "finished run without finished_at": (
        lambda c: c.execute("INSERT INTO research_run (status) VALUES ('completed')"),
        "CHECK",
    ),
    "run cancel flag": (
        lambda c: c.execute("INSERT INTO research_run (cancel_requested) VALUES (2)"),
        "CHECK",
    ),
    "run auth_route": (
        lambda c: c.execute("INSERT INTO research_run (auth_route) VALUES ('magic')"),
        "CHECK",
    ),
    "run max cost": (
        lambda c: c.execute("INSERT INTO research_run (max_cost_usd) VALUES (0)"),
        "CHECK",
    ),
    "run item state": (
        lambda c: c.execute(
            "INSERT INTO research_run_item (run_id, camera_id, state) VALUES (?, ?, 'paused')",
            (_run(c), _camera(c)),
        ),
        "CHECK",
    ),
    "run item negative cost": (
        lambda c: c.execute(
            "INSERT INTO research_run_item (run_id, camera_id, cost_usd) VALUES (?, ?, -0.01)",
            (_run(c), _camera(c)),
        ),
        "CHECK",
    ),
    "run item negative turns": (
        lambda c: c.execute(
            "INSERT INTO research_run_item (run_id, camera_id, turns) VALUES (?, ?, -1)",
            (_run(c), _camera(c)),
        ),
        "CHECK",
    ),
    "run item missing run": (
        lambda c: c.execute(
            "INSERT INTO research_run_item (run_id, camera_id) VALUES (99, ?)", (_camera(c),)
        ),
        "FOREIGN KEY",
    ),
    # field_change
    "change invalid json": (
        lambda c: _change(c, _camera(c), "notes", None, actor="import", new_value="{oops"),
        "CHECK",
    ),
    "change actor": (lambda c: _change(c, _camera(c), "notes", "x", actor="robot"), "CHECK"),
    "change unknown field": (
        lambda c: _change(c, _camera(c), "lens_mm", 4, actor="import"),
        "FOREIGN KEY",
    ),
    "change missing camera": (
        lambda c: _change(c, 9999, "notes", "x", actor="import"),
        "FOREIGN KEY",
    ),
    "change missing run": (
        lambda c: _change(c, _camera(c), "notes", "x", actor="import", run_id=99),
        "FOREIGN KEY",
    ),
    "human change unreviewed": (
        lambda c: _change(c, _camera(c), "notes", "x", actor="human", reviewed_at=None),
        "CHECK",
    ),
    "change source_page zero": (
        lambda c: _change(c, _camera(c), "notes", "x", actor="import", source_page=0),
        "CHECK",
    ),
    "change quote_verified": (
        lambda c: _change(c, _camera(c), "notes", "x", actor="import", quote_verified=2),
        "CHECK",
    ),
    # Hard rule 1: an agent may never set channel_status to verified.
    "HARD RULE 1: agent verifies channel_status": (
        lambda c: _change(c, _camera(c, datasheet_id=_datasheet(c)), "channel_status", "verified"),
        "CHECK",
    ),
    # Hard rule 2: no agent field write for a camera with no datasheet.
    "HARD RULE 2: agent writes field without datasheet": (
        lambda c: _change(c, _camera(c), "resolution_mp", 4.0),
        "no datasheet recorded",
    ),
    "HARD RULE 2: agent writes channel_status without datasheet": (
        lambda c: _change(c, _camera(c), "channel_status", "inferred"),
        "no datasheet recorded",
    ),
}


@pytest.mark.parametrize(("case", "fragment"), REJECTED.values(), ids=REJECTED.keys())
def test_rejected(conn: Conn, case: Case, fragment: str) -> None:
    with pytest.raises(sqlite3.IntegrityError, match=fragment):
        case(conn)


@pytest.mark.parametrize(
    "value",
    [
        "2024-13",
        "2024-00",
        "2024-02-30",
        "2024-1",
        "24-01",
        "2024/01/01",
        "2024-01-01T00:00",
        "",
        "soon",
        "2024-1-01",
    ],
)
@pytest.mark.parametrize("column", ["release_date", "discontinued_date", "end_of_support_date"])
def test_bad_dates_rejected(conn: Conn, column: str, value: str) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _camera(conn, **{column: value})


@pytest.mark.parametrize("value", ["2024-02", "2024-02-29", "1999-12-31", "2031-01"])
@pytest.mark.parametrize("column", ["release_date", "discontinued_date", "end_of_support_date"])
def test_good_dates_accepted(conn: Conn, column: str, value: str) -> None:
    cid = _camera(conn, **{column: value})
    row = conn.execute(f"SELECT {column} FROM camera WHERE id = ?", (cid,)).fetchone()  # noqa: S608
    assert row[0] == value


# ---------------------------------------------------------------- hard rules, allowed side


def test_agent_may_record_the_datasheet_itself(conn: Conn) -> None:
    cid = _camera(conn)
    _change(conn, cid, "datasheet", 1)


@pytest.mark.parametrize("actor", ["human", "import"])
def test_non_agents_may_write_without_datasheet(conn: Conn, actor: str) -> None:
    _change(conn, _camera(conn), "resolution_mp", 4.0, actor=actor)


def test_agent_may_write_once_datasheet_recorded(conn: Conn) -> None:
    cid = _camera(conn, datasheet_id=_datasheet(conn))
    _change(conn, cid, "resolution_mp", 4.0, run_id=_run(conn))
    _change(conn, cid, "channel_status", "inferred")


def test_datasheet_set_in_same_transaction_satisfies_rule_2(conn: Conn) -> None:
    cid = _camera(conn)
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("UPDATE camera SET datasheet_id = ? WHERE id = ?", (_datasheet(conn), cid))
    _change(conn, cid, "datasheet", 1)
    _change(conn, cid, "resolution_mp", 4.0)
    conn.execute("COMMIT")


def test_human_may_verify_channel_status(conn: Conn) -> None:
    _change(conn, _camera(conn), "channel_status", "verified", actor="human")


def test_rule_2_abort_leaves_no_row(conn: Conn) -> None:
    cid = _camera(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _change(conn, cid, "rtsp", True)
    assert conn.execute("SELECT count(*) FROM field_change").fetchone()[0] == 0


# ---------------------------------------------------------------- allowed shapes and cascades


def test_manual_datasheet_needs_no_url(conn: Conn) -> None:
    conn.execute("INSERT INTO datasheet (sha256, fetched_via) VALUES (?, 'manual')", (SHA,))
    conn.execute("INSERT INTO datasheet (sha256, fetched_via) VALUES (?, 'manual')", (SHA,))


def test_finished_runs_coexist_with_one_running(conn: Conn) -> None:
    _run(conn, "completed")
    _run(conn, "failed")
    _run(conn, "cancelled")
    _run(conn)


def test_full_camera_row_accepted(conn: Conn) -> None:
    _camera(
        conn,
        datasheet_id=_datasheet(conn),
        resolution_mp=4.1,
        form_factor="dome",
        channel_count=4,
        channel_status="verified",
        environment="both",
        onvif_status="supported",
        varifocal=1,
        rtsp=0,
        release_date="2023-05",
        discontinued_date="2025-01-15",
        end_of_support_date="2030-12",
        msrp_usd=899.0,
        notes="n",
    )


def test_camera_delete_cascades_to_dependents(conn: Conn) -> None:
    cid = _camera(conn)
    mid = _manufacturer_id(conn, "Axis")
    conn.execute(
        "INSERT INTO camera_alias (camera_id, manufacturer_id, alias, alias_key)"
        " VALUES (?, ?, 'P-1', 'p-1')",
        (cid, mid),
    )
    conn.execute("INSERT INTO camera_onvif_profile VALUES (?, 'S')", (cid,))
    conn.execute("INSERT INTO camera_mount VALUES (?, 'wall')", (cid,))
    conn.execute("INSERT INTO research_request (camera_id, field) VALUES (?, 'rtsp')", (cid,))
    conn.execute(
        "INSERT INTO research_run_item (run_id, camera_id) VALUES (?, ?)", (_run(conn), cid)
    )
    _change(conn, cid, "notes", "x", actor="import")
    conn.execute("DELETE FROM camera WHERE id = ?", (cid,))
    for table in (
        "camera_alias",
        "camera_onvif_profile",
        "camera_mount",
        "research_request",
        "research_run_item",
        "field_change",
    ):
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table  # noqa: S608


def test_camera_alias_follows_manufacturer_move(conn: Conn) -> None:
    cid = _camera(conn)
    axis, sony = _manufacturer_id(conn, "Axis"), _manufacturer_id(conn, "Sony")
    conn.execute(
        "INSERT INTO camera_alias (camera_id, manufacturer_id, alias, alias_key)"
        " VALUES (?, ?, 'P-1', 'p-1')",
        (cid, axis),
    )
    conn.execute("UPDATE camera SET manufacturer_id = ? WHERE id = ?", (sony, cid))
    assert conn.execute("SELECT manufacturer_id FROM camera_alias").fetchone()[0] == sony


# ---------------------------------------------------------------- views


def test_camera_v_exposes_manufacturer_and_kind(conn: Conn) -> None:
    _camera(conn, "CD52", maker="Verkada")
    _camera(conn, "P3245")
    rows = conn.execute(
        "SELECT model, manufacturer_name, kind FROM camera_v ORDER BY model"
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        ("CD52", "Verkada", "verkada"),
        ("P3245", "Axis", "third_party"),
    ]


def test_camera_hcl_lists_third_party_cameras_live(conn: Conn) -> None:
    listed = _camera(conn, "P1")
    unlisted = _camera(conn, "P2")
    _camera(conn, "CD52", maker="Verkada")
    conn.execute(
        "INSERT INTO hcl_entry (manufacturer_id, model, model_key, min_firmware, notes)"
        " VALUES (?, 'P1', 'p1', '10.2', 'ok')",
        (_manufacturer_id(conn, "Axis"),),
    )
    rows = {r["camera_id"]: tuple(r)[4:7] for r in conn.execute("SELECT * FROM camera_hcl")}
    assert rows == {listed: (1, "10.2", "ok"), unlisted: (0, None, None)}


def test_camera_hcl_sees_camera_added_after_sync(conn: Conn) -> None:
    conn.execute(
        "INSERT INTO hcl_entry (manufacturer_id, model, model_key) VALUES (?, 'P9', 'p9')",
        (_manufacturer_id(conn, "Axis"),),
    )
    cid = _camera(conn, "P9")
    assert conn.execute("SELECT listed FROM camera_hcl WHERE camera_id = ?", (cid,)).fetchone()[0]


def test_camera_hcl_matches_a_camera_alias(conn: Conn) -> None:
    axis = _manufacturer_id(conn, "Axis")
    conn.execute(
        "INSERT INTO hcl_entry (manufacturer_id, model, model_key, min_firmware)"
        " VALUES (?, 'P3346V', 'p3346v', '9.1')",
        (axis,),
    )
    cid = _camera(conn, "P3346")
    conn.execute(
        "INSERT INTO camera_alias (camera_id, manufacturer_id, alias, alias_key)"
        " VALUES (?, ?, 'P3346V', 'p3346v')",
        (cid, axis),
    )
    row = conn.execute(
        "SELECT listed, min_firmware, hcl_model FROM camera_hcl WHERE camera_id = ?", (cid,)
    ).fetchone()
    assert tuple(row) == (1, "9.1", "P3346V")
