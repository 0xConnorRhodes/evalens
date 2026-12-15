"""Manufacturer service: resolution, typo detection, add, alias, merge."""

import sqlite3

import pytest

from evalens.services import cameras, manufacturers
from evalens.services.errors import ConflictError, NotFoundError, UsageError


@pytest.mark.parametrize(
    ("spelling", "canonical"),
    [
        ("Axis", "Axis"),
        ("axis", "Axis"),
        ("AXIS COMMUNICATIONS", "Axis"),
        ("  Axis  ", "Axis"),
        ("Panasonic / i-PRO", "Panasonic"),
        ("i-pro", "Panasonic"),
        ("Hanwha (Samsung)", "Hanwha"),
        ("Wisenet", "Hanwha"),
        ("Arecont Vision", "Arecont"),
    ],
)
def test_resolve_aliases(conn: sqlite3.Connection, spelling: str, canonical: str) -> None:
    found = manufacturers.resolve(conn, spelling)
    assert found is not None and found.name == canonical


@pytest.mark.parametrize("spelling", ["", "   ", "Unknownco", "---"])
def test_resolve_unknown(conn: sqlite3.Connection, spelling: str) -> None:
    assert manufacturers.resolve(conn, spelling) is None


@pytest.mark.parametrize(
    ("spelling", "suggestion"),
    [
        ("Axsi", "Axis"),
        ("Hikvisoin", "Hikvision"),
        ("Hikvison", "Hikvision"),
        ("Avigilom", "Avigilon"),
        ("Panasonik", "Panasonic"),
        ("Hanwah Techwin", "Hanwha"),
    ],
)
def test_near_match_typos(conn: sqlite3.Connection, spelling: str, suggestion: str) -> None:
    near = manufacturers.near_match(conn, spelling)
    assert near is not None and near.name == suggestion


@pytest.mark.parametrize("spelling", ["Bosch", "Uniview", "Ax", "Avigilon Alta", "Hanwha"])
def test_near_match_leaves_distinct_names_alone(conn: sqlite3.Connection, spelling: str) -> None:
    assert manufacturers.near_match(conn, spelling) is None


@pytest.mark.parametrize(
    ("a", "b", "d"),
    [("", "", 0), ("abc", "abc", 0), ("abc", "acb", 1), ("abc", "ab", 1), ("kitten", "sitting", 3)],
)
def test_edit_distance(a: str, b: str, d: int) -> None:
    assert manufacturers.edit_distance(a, b) == d


def test_add_and_list(conn: sqlite3.Connection) -> None:
    m = manufacturers.add(conn, "Acme Optics", "third_party")
    assert manufacturers.resolve(conn, "acme optics") == m
    cameras.add(conn, "Acme Optics", "FLEXIDOME", {})
    listed = {s.name: s for s in manufacturers.list_all(conn)}
    assert listed["Acme Optics"].cameras == 1
    assert "axiscommunications" in listed["Axis"].aliases
    assert [s.name for s in manufacturers.list_all(conn, "verkada")] == ["Verkada"]
    with pytest.raises(ConflictError, match="already resolves"):
        manufacturers.add(conn, "ACME OPTICS")
    with pytest.raises(ConflictError, match="already resolves to manufacturer 'Axis'"):
        manufacturers.add(conn, "Axis Communications")
    with pytest.raises(UsageError, match="unknown kind"):
        manufacturers.add(conn, "Foo", "first_party")
    with pytest.raises(UsageError, match="no letters"):
        manufacturers.add(conn, "!!!")


def test_alias(conn: sqlite3.Connection) -> None:
    manufacturers.add_alias(conn, "Hikvision", "HIK")
    found = manufacturers.resolve(conn, "hik")
    assert found is not None and found.name == "Hikvision"
    manufacturers.add_alias(conn, "Hikvision", "Hik")  # repeat is a no-op
    with pytest.raises(ConflictError, match="already resolves to 'Hikvision'") as exc:
        manufacturers.add_alias(conn, "Axis", "hik")
    assert exc.value.fix == 'evalens manufacturer merge "Hikvision" "Axis" -y'
    with pytest.raises(NotFoundError):
        manufacturers.add_alias(conn, "Nobody", "x")


def test_merge_moves_cameras_and_aliases(conn: sqlite3.Connection) -> None:
    manufacturers.add(conn, "Hikvsion Typo Co")
    a = cameras.add(conn, "Hikvsion Typo Co", "DS-1", {"resolution_mp": 4}).id
    cameras.add(conn, "Hikvision", "DS-2", {})
    mid = manufacturers.require(conn, "Hikvsion Typo Co").id
    conn.execute(
        "INSERT INTO camera_alias (camera_id, manufacturer_id, alias, alias_key)"
        " VALUES (?, ?, 'DS 1', 'ds 1')",
        (a, mid),
    )
    result = manufacturers.merge(conn, "Hikvsion Typo Co", "Hikvision")
    assert (result.cameras_moved, result.aliases_moved) == (1, 1)
    merged = manufacturers.resolve(conn, "hikvsion typo co")
    assert merged is not None and merged.name == "Hikvision"
    assert cameras.resolve(conn, "Hikvision", "ds 1").id == a  # camera alias followed
    assert cameras.history(conn, a)[0].new == 4.0  # history kept
    assert (
        conn.execute("SELECT count(*) FROM manufacturer WHERE name LIKE 'Hikvsion%'").fetchone()[0]
        == 0
    )


def test_merge_refusals(conn: sqlite3.Connection) -> None:
    manufacturers.add(conn, "Dup Co")
    cameras.add(conn, "Dup Co", "X1", {})
    cameras.add(conn, "Axis", "x1", {})
    with pytest.raises(ConflictError, match="both 'Dup Co' and 'Axis' have model"):
        manufacturers.merge(conn, "Dup Co", "Axis")
    with pytest.raises(ConflictError, match=r"third_party.*verkada"):
        manufacturers.merge(conn, "Dup Co", "Verkada")
    with pytest.raises(UsageError, match="already the same"):
        manufacturers.merge(conn, "Axis", "axis communications")


def test_resolve_many(conn: sqlite3.Connection) -> None:
    names = [m.name for m in manufacturers.resolve_many(conn, ["axis,Hanwha", " wisenet", "axis"])]
    assert names == ["Axis", "Hanwha"]
    with pytest.raises(NotFoundError):
        manufacturers.resolve_many(conn, ["axis,nobody"])
