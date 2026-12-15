"""NDJSON bundles: export shape, round trip, merge rules, idempotence, validation."""

import json
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from evalens import db
from evalens.services import bundle, cameras, manufacturers, research, review
from evalens.services.bundle import BundleError
from tests.conftest import dump_tables


@pytest.fixture
def other(head_db_template: Path, tmp_path: Path) -> Iterator[sqlite3.Connection]:
    path = tmp_path / "other" / "evalens.db"
    path.parent.mkdir()
    shutil.copy(head_db_template, path)
    c = db.open_database(path, notify=None)
    yield c
    c.close()


@pytest.fixture
def source(conn: sqlite3.Connection) -> sqlite3.Connection:
    manufacturers.add(conn, "Zenith Cam")
    manufacturers.add_alias(conn, "Zenith Cam", "ZC")
    ds = conn.execute(
        "INSERT INTO datasheet (url, fetched_via, sha256, page_count)"
        " VALUES ('https://e.com/z.pdf', 'direct', ?, 2)",
        ("a" * 64,),
    ).lastrowid
    z = cameras.add(conn, "Zenith Cam", "Z1", {"resolution_mp": 4, "mounts": "wall"}).id
    cameras.set_fields(
        conn,
        z,
        {"datasheet": ds, "form_factor": "dome"},
        "agent",
        evidence={"form_factor": cameras.Evidence(1, "dome housing", True)},
    )
    a = cameras.add(conn, "Axis", "P1", {"environment": "indoor"}).id
    review.approve(conn, a)
    research.request(conn, [a], ["resolution_mp"], note="new sheet")
    return conn


def _records(conn: sqlite3.Connection, ids: list[int] | None = None) -> list[dict[str, object]]:
    return [json.loads(line) for line in bundle.export(conn, ids)]


def test_export_shape(source: sqlite3.Connection) -> None:
    recs = _records(source)
    assert recs[0]["type"] == "header" and recs[0]["format"] == "evalens-bundle"
    types = [r["type"] for r in recs]
    assert types.index("manufacturer") < types.index("datasheet") < types.index("camera")
    cams = {r["model"]: r for r in recs if r["type"] == "camera"}
    assert cams["Z1"]["fields"] == {"resolution_mp": 4.0, "mounts": ["wall"], "form_factor": "dome"}
    assert cams["Z1"]["status"] == "review"
    assert isinstance(cams["Z1"]["datasheet"], int)
    zc = next(r for r in recs if r["type"] == "manufacturer" and r["name"] == "Zenith Cam")
    assert zc["aliases"] == ["zc", "zenithcam"]
    changes = [r for r in recs if r["type"] == "change" and r["model"] == "Z1"]
    assert [c["field"] for c in changes] == ["resolution_mp", "mounts", "datasheet", "form_factor"]
    assert changes[-1]["source_quote"] == "dome housing"
    assert [r["note"] for r in recs if r["type"] == "research_request"] == ["new sheet"]


def test_import_accepts_legacy_format_header(
    source: sqlite3.Connection, other: sqlite3.Connection
) -> None:
    """Bundles written before the rename (format camdb-bundle) still import."""
    lines = list(bundle.export(source))
    lines[0] = lines[0].replace('"evalens-bundle"', '"camdb-bundle"')
    result = bundle.load(other, lines)
    assert sorted(result.cameras_added) == ["Axis P1", "Zenith Cam Z1"]


def test_export_filtered(source: sqlite3.Connection) -> None:
    ids = cameras.query_ids(source, cameras.ListQuery(manufacturers=["Axis"]))
    recs = _records(source, ids)
    assert [r["name"] for r in recs if r["type"] == "manufacturer"] == ["Axis"]
    assert [r["model"] for r in recs if r["type"] == "camera"] == ["P1"]
    assert not [r for r in recs if r["type"] == "datasheet"]


def test_round_trip_into_empty_database(
    source: sqlite3.Connection, other: sqlite3.Connection
) -> None:
    lines = list(bundle.export(source))
    result = bundle.load(other, lines)
    assert sorted(result.cameras_added) == ["Axis P1", "Zenith Cam Z1"]
    assert result.manufacturers_created == ["Zenith Cam"]
    assert result.datasheets_added == 1
    z_src = cameras.show(source, cameras.resolve(source, "Zenith Cam", "Z1").id)
    z_dst = cameras.show(other, cameras.resolve(other, "zc", "z1").id)
    assert {k: v for k, v in z_dst.fields.items() if k != "datasheet"} == {
        k: v for k, v in z_src.fields.items() if k != "datasheet"
    }
    assert z_dst.fields["datasheet"] is not None
    assert z_dst.status == "review" and z_dst.pending_changes == 2
    hist = cameras.history(other, z_dst.id)
    assert [(h.field, h.actor) for h in hist] == [
        ("resolution_mp", "human"),
        ("mounts", "human"),
        ("datasheet", "agent"),
        ("form_factor", "agent"),
    ]
    assert hist[2].new == z_dst.fields["datasheet"]
    p1 = cameras.show(other, cameras.resolve(other, "Axis", "P1").id)
    assert p1.status == "research" and p1.research_fields == ["resolution_mp"]

    # The re-export of the copy matches the original export (ids and stamps aside).
    def strip(recs: list[dict[str, object]]) -> list[dict[str, object]]:
        drop = {"ref", "datasheet", "changed_at", "reviewed_at", "requested_at", "old", "new"}
        return [{k: v for k, v in r.items() if k not in drop} for r in recs[1:]]

    assert strip(_records(other)) == strip(_records(source))


def test_second_load_changes_nothing(source: sqlite3.Connection, other: sqlite3.Connection) -> None:
    lines = list(bundle.export(source))
    bundle.load(other, lines)
    before = dump_tables(other)
    again = bundle.load(other, lines)
    assert dump_tables(other) == before
    assert not again.changed


def test_dry_run_changes_nothing(source: sqlite3.Connection, other: sqlite3.Connection) -> None:
    before = dump_tables(other)
    result = bundle.load(other, list(bundle.export(source)), dry_run=True)
    assert dump_tables(other) == before
    assert len(result.cameras_added) == 2


def test_merge_fills_unset_fields_and_keeps_local_conflicts(
    source: sqlite3.Connection, other: sqlite3.Connection
) -> None:
    manufacturers.add(other, "Zenith Cam")
    z = cameras.add(other, "Zenith Cam", "Z1", {"resolution_mp": 8}).id
    result = bundle.load(other, list(bundle.export(source)))
    assert [(c.field, c.local, c.bundle) for c in result.conflicts] == [("resolution_mp", 8.0, 4.0)]
    values = cameras.read_values(other, z)
    assert values["resolution_mp"] == 8.0
    assert values["mounts"] == ["wall"] and values["form_factor"] == "dome"
    assert result.fields_filled == 3  # mounts, form_factor, datasheet
    actors = [h.actor for h in cameras.history(other, z)]
    assert actors == ["human", "import", "import", "import"]


def test_values_without_history_get_an_import_change(other: sqlite3.Connection) -> None:
    lines = [
        json.dumps({"type": "header", "format": "evalens-bundle", "version": 1}),
        json.dumps({"type": "manufacturer", "name": "Axis", "kind": "third_party"}),
        json.dumps(
            {
                "type": "camera",
                "manufacturer": "Axis",
                "model": "Q1",
                "fields": {"resolution_mp": "2", "rtsp": True},
                "status": "audited",
            }
        ),
    ]
    bundle.load(other, lines)
    cam = cameras.resolve(other, "Axis", "Q1")
    assert cam.status == "audited"
    hist = cameras.history(other, cam.id)
    assert {(h.field, h.old, h.new, h.actor) for h in hist} == {
        ("resolution_mp", None, 2.0, "import"),
        ("rtsp", None, 1, "import"),
    }


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        ([], "first line is not a header"),
        (["not json"], "not JSON"),
        (['{"type": "header", "format": "other"}'], "format 'other'"),
        (['{"type": "header", "format": "evalens-bundle", "version": 99}'], "newer than"),
        (['{"type": "header", "format": "evalens-bundle", "version": 1}', '{"x": 1}'], 'no "type"'),
        (
            [
                '{"type": "header", "format": "evalens-bundle", "version": 1}',
                '{"type": "spaceship"}',
            ],
            "unknown record type",
        ),
        (
            [
                '{"type": "header", "format": "evalens-bundle", "version": 1}',
                '{"type": "camera", "manufacturer": "Nobody", "model": "X"}',
            ],
            "has no record",
        ),
        (
            [
                '{"type": "header", "format": "evalens-bundle", "version": 1}',
                '{"type": "camera", "manufacturer": "Axis", "model": "X",'
                ' "fields": {"resolution_mp": -1}}',
            ],
            "bundle:2: resolution_mp",
        ),
        (
            [
                '{"type": "header", "format": "evalens-bundle", "version": 1}',
                '{"type": "camera", "manufacturer": "Axis", "model": "X", "fields": {"warp": 9}}',
            ],
            "unknown field 'warp'",
        ),
    ],
)
def test_invalid_bundles(other: sqlite3.Connection, lines: list[str], message: str) -> None:
    before = dump_tables(other)
    with pytest.raises(BundleError, match=message):
        bundle.load(other, lines)
    assert dump_tables(other) == before


def test_agent_rule_violations_are_rejected(other: sqlite3.Connection) -> None:
    lines = [
        json.dumps({"type": "header", "format": "evalens-bundle", "version": 1}),
        json.dumps(
            {
                "type": "camera",
                "manufacturer": "Axis",
                "model": "Q1",
                "fields": {"resolution_mp": 2},
            }
        ),
        json.dumps(
            {
                "type": "change",
                "manufacturer": "Axis",
                "model": "Q1",
                "field": "resolution_mp",
                "old": None,
                "new": 2,
                "actor": "agent",
            }
        ),
    ]
    with pytest.raises(BundleError, match=r"bundle:3: change rejected.*no datasheet"):
        bundle.load(other, lines)
