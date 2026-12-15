"""Packaged seed data (manufacturers and aliases), upserted when its hash changes."""

import hashlib
import sqlite3
import tomllib
from dataclasses import dataclass
from pathlib import Path

from evalens.db.keys import manufacturer_key

SEED_DIR = Path(__file__).resolve().parent.parent / "seeds"
MANUFACTURERS_SEED = SEED_DIR / "manufacturers.toml"

_KINDS = ("third_party", "verkada")


@dataclass(frozen=True, slots=True)
class SeedManufacturer:
    name: str
    kind: str
    aliases: tuple[str, ...]


def parse_manufacturers(data: bytes) -> tuple[SeedManufacturer, ...]:
    doc = tomllib.loads(data.decode("utf-8"))
    out = []
    for entry in doc.get("manufacturer", []):
        name, kind = entry["name"], entry["kind"]
        if kind not in _KINDS:
            raise ValueError(f"seed manufacturer {name!r} has unknown kind {kind!r}")
        out.append(SeedManufacturer(name, kind, (name, *entry.get("aliases", []))))
    return tuple(out)


def load_manufacturers(conn: sqlite3.Connection, seed_file: Path = MANUFACTURERS_SEED) -> bool:
    """Upsert the manufacturer seed if its hash changed. Returns whether it ran."""
    data = seed_file.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    seed_name = seed_file.name

    def current() -> str | None:
        row = conn.execute("SELECT sha256 FROM seed_state WHERE name = ?", (seed_name,)).fetchone()
        return None if row is None else str(row[0])

    if current() == digest:
        return False
    manufacturers = parse_manufacturers(data)
    conn.execute("BEGIN IMMEDIATE")
    try:
        if current() == digest:  # another process seeded while we waited
            conn.execute("ROLLBACK")
            return False
        for m in manufacturers:
            conn.execute(
                "INSERT INTO manufacturer (name, kind) VALUES (?, ?)"
                " ON CONFLICT (name) DO UPDATE SET kind = excluded.kind",
                (m.name, m.kind),
            )
            (mid,) = conn.execute(
                "SELECT id FROM manufacturer WHERE name = ?", (m.name,)
            ).fetchone()
            conn.executemany(
                "INSERT INTO manufacturer_alias (alias_key, manufacturer_id) VALUES (?, ?)"
                " ON CONFLICT (alias_key) DO NOTHING",
                [(manufacturer_key(alias), mid) for alias in m.aliases],
            )
        conn.execute(
            "INSERT INTO seed_state (name, sha256) VALUES (?, ?)"
            " ON CONFLICT (name) DO UPDATE SET sha256 = excluded.sha256,"
            " applied_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
            (seed_name, digest),
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return True
