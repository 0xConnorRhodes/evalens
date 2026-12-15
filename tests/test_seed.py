"""Packaged manufacturer seeds: loaded on open, resolvable by every alias, upserted by hash."""

import sqlite3
from pathlib import Path

import pytest

from evalens import db
from evalens.db import seed

THIRD_PARTY = [
    "Axis",
    "Avigilon",
    "Hanwha",
    "Hikvision",
    "Panasonic",
    "Arecont",
    "Vivotek",
    "Sony",
    "Bosch",
    # HCL spellings (hcl sync resolves through these)
    "3xLOGIC",
    "Lorex",
    "Vicon",
    "Spot AI",
    "Synology",
    "FLIR",
    "Ubiquiti",
    "Mitsubishi Electric",
    "Tyco",
    "Inaxsys",
    "Sonitrol",
    "Costar",
    "ENS",
    "Reolink",
    "Meraki",
    "Digital Watchdog",
    "Uniview",
    "GeoVision",
    "Interlogix",
    "Advidia",
]


def _resolve(conn: sqlite3.Connection, spelling: str) -> str | None:
    row = conn.execute(
        "SELECT m.name FROM manufacturer_alias a JOIN manufacturer m ON m.id = a.manufacturer_id"
        " WHERE a.alias_key = ?",
        (db.manufacturer_key(spelling),),
    ).fetchone()
    return None if row is None else str(row[0])


def test_seeded_manufacturers_and_kinds(conn: sqlite3.Connection) -> None:
    rows = dict(conn.execute("SELECT name, kind FROM manufacturer").fetchall())
    assert rows == {"Verkada": "verkada"} | dict.fromkeys(THIRD_PARTY, "third_party")


@pytest.mark.parametrize(
    ("spelling", "canonical"),
    [
        *[(name, name) for name in [*THIRD_PARTY, "Verkada"]],
        *[(name.upper(), name) for name in THIRD_PARTY],
        ("Axis Communications", "Axis"),
        ("Aixs", "Axis"),
        ("Hanwha Techwin", "Hanwha"),
        ("Wisenet", "Hanwha"),
        ("Samsung Techwin", "Hanwha"),
        ("Hanwha (Samsung)", "Hanwha"),
        ("Hangzhou Hikvision Digital Technology Co., Ltd", "Hikvision"),
        ("Panasonic (ONVIF)", "Panasonic"),
        ("Panasonic / i-PRO", "Panasonic"),
        ("Panasonic i-PRO", "Panasonic"),
        ("i-PRO", "Panasonic"),
        ("i-pro/panasonic", "Panasonic"),
        ("Arecont Vision", "Arecont"),
        ("Avigilon (ONVIF)", "Avigilon"),
    ],
)
def test_alias_resolves(conn: sqlite3.Connection, spelling: str, canonical: str) -> None:
    assert _resolve(conn, spelling) == canonical


def test_unknown_spelling_does_not_resolve(conn: sqlite3.Connection) -> None:
    assert _resolve(conn, "Acme Optics") is None


def test_seed_hash_recorded(conn: sqlite3.Connection) -> None:
    import hashlib

    digest = hashlib.sha256(seed.MANUFACTURERS_SEED.read_bytes()).hexdigest()
    row = conn.execute("SELECT sha256 FROM seed_state WHERE name = 'manufacturers.toml'").fetchone()
    assert row[0] == digest


def test_unchanged_seed_is_a_noop(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM manufacturer_alias WHERE alias_key = 'wisenet'")
    assert seed.load_manufacturers(conn) is False
    assert _resolve(conn, "Wisenet") is None


def test_changed_seed_adds_without_deleting_or_repointing(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    conn.execute("INSERT INTO manufacturer (name, kind) VALUES ('Acme', 'third_party')")
    acme = conn.execute("SELECT id FROM manufacturer WHERE name = 'Acme'").fetchone()[0]
    conn.execute(
        "UPDATE manufacturer_alias SET manufacturer_id = ? WHERE alias_key = 'wisenet'", (acme,)
    )
    conn.execute("DELETE FROM manufacturer_alias WHERE alias_key = 'aixs'")

    changed = tmp_path / "manufacturers.toml"
    changed.write_text(
        seed.MANUFACTURERS_SEED.read_text()
        + '\n[[manufacturer]]\nname = "Mobotix"\nkind = "third_party"\naliases = ["MOBOTIX AG"]\n'
    )
    assert seed.load_manufacturers(conn, changed) is True
    assert _resolve(conn, "Mobotix AG") == "Mobotix"
    assert _resolve(conn, "Aixs") == "Axis"  # missing alias restored
    assert _resolve(conn, "Wisenet") == "Acme"  # user's mapping kept
    assert _resolve(conn, "Acme") is None  # user manufacturer untouched
    assert conn.execute("SELECT 1 FROM manufacturer WHERE name = 'Acme'").fetchone()
    assert seed.load_manufacturers(conn, changed) is False


def test_seed_rejects_unknown_kind() -> None:
    with pytest.raises(ValueError, match="kind"):
        seed.parse_manufacturers(b'[[manufacturer]]\nname = "X"\nkind = "oem"\n')


def test_every_seed_alias_is_unique_across_manufacturers() -> None:
    keys = [
        db.manufacturer_key(alias)
        for m in seed.parse_manufacturers(seed.MANUFACTURERS_SEED.read_bytes())
        for alias in m.aliases
    ]
    assert len(keys) == len(set(keys))
