"""HCL sync: embedded-JSON extraction, strict parsing, wholesale replacement, staleness."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from evalens.services import cameras, hcl
from tests.conftest import HCL_FIXTURE, HCL_URL, CliRun, dump_tables

PAGE = HCL_FIXTURE.read_text()
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def _fetch(page: str):  # type: ignore[no-untyped-def]
    return lambda url: page


def _offline(url: str) -> str:
    raise hcl.HclError(f"HCL fetch failed: {url}: URLError: <urlopen error offline>")


def test_extract_reads_the_embedded_list() -> None:
    entries = hcl.extract(PAGE)
    assert [(e.manufacturer, e.model) for e in entries][:2] == [
        ("Axis Communications", "P3245-LVE"),
        ("Axis Communications", "P3346V"),
    ]
    assert len(entries) == 5
    first, second, third = entries[:3]
    assert first.min_firmware == "10.12.91" and first.notes is None  # "$undefined"
    assert second.notes is None  # ""
    assert third.notes == "Use H.264 on both streams"
    assert entries[4].min_firmware is None


def test_extract_reads_a_plain_json_island() -> None:
    page = (
        '<script id="data" type="application/json">{"compatibilityList":'
        + json.dumps(
            [{"modelName": "X1", "manufacturer": "Acme", "firmware": "1.0", "notes": None}]
        )
        + "}</script>"
    )
    assert hcl.extract(page) == [hcl.Entry("Acme", "X1", "1.0", None)]


BROKEN = {
    "no list": "<html><body><table></table></body></html>",
    "truncated JSON": '<script>{"compatibilityList":[{"modelName":"X1",</script>',
    "empty list": '<script>{"compatibilityList":[]}</script>',
    "not a list": '<script>{"compatibilityList":{"a":1}}</script>',
    "entry without a model": '<script>{"compatibilityList":[{"manufacturer":"Acme"}]}</script>',
    "entry not an object": '<script>{"compatibilityList":["X1"]}</script>',
}


@pytest.mark.parametrize("page", BROKEN.values(), ids=BROKEN.keys())
def test_strict_parser_fails_and_changes_nothing(conn: sqlite3.Connection, page: str) -> None:
    hcl.sync(conn, HCL_URL, _fetch(PAGE), NOW)
    before = dump_tables(conn)
    with pytest.raises(hcl.HclError) as info:
        hcl.sync(conn, HCL_URL, _fetch(page), NOW + timedelta(days=1))
    assert "nothing changed" in info.value.message
    assert dump_tables(conn) == before


def test_parse_error_message_is_raw() -> None:
    with pytest.raises(hcl.HclError, match="JSONDecodeError"):
        hcl.extract(BROKEN["truncated JSON"])


def test_sync_replaces_the_mirror_and_records_it(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO hcl_entry (manufacturer_id, model, model_key)"
        " SELECT id, 'GONE-1', 'gone-1' FROM manufacturer WHERE name = 'Axis'"
    )
    result = hcl.sync(conn, HCL_URL, _fetch(PAGE), NOW)
    assert (result.listed, result.entries, result.duplicates) == (5, 4, 1)
    assert result.manufacturers_created == ["Examplecam Systems"]
    rows = conn.execute(
        "SELECT m.name, h.model, h.min_firmware FROM hcl_entry h"
        " JOIN manufacturer m ON m.id = h.manufacturer_id ORDER BY h.id"
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        ("Axis", "P3245-LVE", "10.12.91"),  # resolved through the "Axis Communications" alias
        ("Axis", "P3346V", "9.80.1"),
        ("Hanwha", "QNV-8080R", "2.21.04"),  # the first of two same-key entries wins
        ("Examplecam Systems", "EX-100", None),
    ]
    sync_row = conn.execute("SELECT synced_at, source_url, entry_count FROM hcl_sync").fetchone()
    assert tuple(sync_row) == ("2026-11-30T12:00:00Z", HCL_URL, 4)


def test_sync_is_idempotent_apart_from_the_sync_record(conn: sqlite3.Connection) -> None:
    hcl.sync(conn, HCL_URL, _fetch(PAGE), NOW)
    first = dump_tables(conn)
    hcl.sync(conn, HCL_URL, _fetch(PAGE), NOW)
    second = dump_tables(conn)
    assert len(second.pop("hcl_sync")) == 2
    first.pop("hcl_sync")
    assert [r[2:] for r in first["hcl_entry"]] == [r[2:] for r in second.pop("hcl_entry")]
    first.pop("hcl_entry")
    assert first == second


def test_cameras_see_hcl_status_live(conn: sqlite3.Connection) -> None:
    before = cameras.add(conn, "Axis", "P3245-LVE", {})
    hcl.sync(conn, HCL_URL, _fetch(PAGE), NOW)
    after = cameras.add(conn, "Hanwha", "qnv-8080r", {})
    listed = dict(conn.execute("SELECT camera_id, listed FROM camera_hcl").fetchall())
    assert listed == {before.id: 1, after.id: 1}


def test_status_and_staleness(conn: sqlite3.Connection) -> None:
    never = hcl.status(conn, 7, NOW)
    assert (never.synced, never.stale) == (False, True)
    hcl.sync(conn, HCL_URL, _fetch(PAGE), NOW)
    fresh = hcl.status(conn, 7, NOW + timedelta(days=6))
    assert (fresh.synced, fresh.stale, fresh.entry_count, fresh.manufacturers) == (
        True,
        False,
        4,
        3,
    )
    assert hcl.status(conn, 7, NOW + timedelta(days=8)).stale


def test_ensure_fresh_syncs_when_never_synced(conn: sqlite3.Connection) -> None:
    fresh = hcl.ensure_fresh(conn, HCL_URL, 7, _fetch(PAGE), NOW)
    assert fresh.synced is not None and fresh.warning is None and fresh.status.synced


def test_ensure_fresh_skips_a_fresh_mirror(conn: sqlite3.Connection) -> None:
    hcl.sync(conn, HCL_URL, _fetch(PAGE), NOW)
    fresh = hcl.ensure_fresh(conn, HCL_URL, 7, _offline, NOW + timedelta(days=1))
    assert fresh.synced is None and fresh.warning is None


def test_ensure_fresh_offline_warns_and_keeps_stale_data(conn: sqlite3.Connection) -> None:
    hcl.sync(conn, HCL_URL, _fetch(PAGE), NOW)
    before = dump_tables(conn)
    fresh = hcl.ensure_fresh(conn, HCL_URL, 7, _offline, NOW + timedelta(days=30))
    assert fresh.warning is not None
    assert "proceeding with HCL data from 2026-11-30T12:00:00Z" in fresh.warning
    assert "urlopen error offline" in fresh.warning
    assert dump_tables(conn) == before


def test_fetch_failure_is_an_hcl_error(tmp_path) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(hcl.HclError, match="HCL fetch failed"):
        hcl.fetch_page((tmp_path / "missing.html").as_uri())


def test_cli_sync_and_status(cli: CliRun) -> None:
    assert "never synced" in cli("hcl", "status").stdout
    result = cli("hcl", "sync")
    assert result.exit_code == 0, result.stderr
    assert result.stdout.startswith("synced 4 HCL entries from 3 manufacturer(s)")
    status = cli.json("hcl", "status", "--json")
    assert status["entry_count"] == 4 and status["stale"] is False


def test_cli_sync_strict_failure_exits_1_and_changes_nothing(cli: CliRun, tmp_path) -> None:  # type: ignore[no-untyped-def]
    assert cli("hcl", "sync").exit_code == 0
    bad = tmp_path / "bad.html"
    bad.write_text(BROKEN["no list"])
    result = cli("hcl", "sync", env={"EVALENS_HCL_URL": bad.as_uri()})
    assert result.exit_code == 1
    assert "the page has no compatibilityList data; nothing changed" in result.stderr
    assert cli.json("hcl", "status", "--json")["entry_count"] == 4
