"""Manufacturers and the spellings that resolve to them."""

from dataclasses import dataclass

from evalens import db
from evalens.services.errors import ConflictError, NotFoundError, UsageError

KINDS = ("third_party", "verkada")
#: Shortest manufacturer key considered for typo matching (shorter keys collide).
NEAR_MATCH_MIN_LEN = 4


@dataclass(frozen=True, slots=True)
class Manufacturer:
    id: int
    name: str
    kind: str


@dataclass(frozen=True, slots=True)
class ManufacturerSummary:
    id: int
    name: str
    kind: str
    aliases: list[str]
    cameras: int


@dataclass(frozen=True, slots=True)
class MergeResult:
    source: str
    target: str
    cameras_moved: int
    aliases_moved: int


def _row(row: db.Row) -> Manufacturer:
    return Manufacturer(int(row["id"]), str(row["name"]), str(row["kind"]))


def check_kind(kind: str) -> str:
    if kind not in KINDS:
        raise UsageError(f"unknown kind {kind!r}; use one of: {', '.join(KINDS)}")
    return kind


def resolve(conn: db.Connection, name: str) -> Manufacturer | None:
    """The manufacturer a spelling resolves to (one alias probe), or None."""
    key = db.manufacturer_key(name)
    if not key:
        return None
    row = conn.execute(
        "SELECT m.id, m.name, m.kind FROM manufacturer_alias AS a"
        " JOIN manufacturer AS m ON m.id = a.manufacturer_id WHERE a.alias_key = ?",
        (key,),
    ).fetchone()
    return None if row is None else _row(row)


def edit_distance(a: str, b: str) -> int:
    """Optimal string alignment distance: insertions, deletions, substitutions, transpositions."""
    prev2: list[int] = []
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[len(b)]


def _typo_budget(key: str) -> int:
    return 1 if len(key) < 8 else 2


def near_match(conn: db.Connection, name: str) -> Manufacturer | None:
    """A known manufacturer this unknown spelling is probably a typo of, if any.

    A typo is one edit (insert, delete, substitute, or swap two adjacent
    characters) from a known spelling's key, two edits for keys of eight or
    more characters.
    """
    key = db.manufacturer_key(name)
    if len(key) < NEAR_MATCH_MIN_LEN:
        return None
    best: tuple[int, int] | None = None
    budget = _typo_budget(key)
    for alias_key, mid in conn.execute("SELECT alias_key, manufacturer_id FROM manufacturer_alias"):
        if abs(len(alias_key) - len(key)) > budget or len(alias_key) < NEAR_MATCH_MIN_LEN:
            continue
        d = edit_distance(key, str(alias_key))
        if 0 < d <= budget and (best is None or d < best[0]):
            best = (d, int(mid))
    if best is None:
        return None
    return get_by_id(conn, best[1])


def get_by_id(conn: db.Connection, manufacturer_id: int) -> Manufacturer:
    row = conn.execute(
        "SELECT id, name, kind FROM manufacturer WHERE id = ?", (manufacturer_id,)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"no manufacturer with id {manufacturer_id}")
    return _row(row)


def require(conn: db.Connection, name: str) -> Manufacturer:
    """Resolve ``name`` or raise, suggesting the near match or the add command."""
    found = resolve(conn, name)
    if found is not None:
        return found
    near = near_match(conn, name)
    if near is not None:
        raise NotFoundError(
            f"unknown manufacturer {name!r}; did you mean {near.name!r}?",
            fix=f'evalens manufacturer alias "{near.name}" "{name}"',
        )
    raise NotFoundError(
        f"unknown manufacturer {name!r}",
        fix=f'evalens manufacturer add "{name}" --kind third_party',
    )


def resolve_many(conn: db.Connection, names: list[str]) -> list[Manufacturer]:
    """Resolve repeatable / comma-separated ``-m`` values; every name must resolve."""
    out: list[Manufacturer] = []
    for raw in names:
        for part in raw.split(","):
            if part.strip():
                m = require(conn, part.strip())
                if m not in out:
                    out.append(m)
    return out


def list_all(conn: db.Connection, kind: str | None = None) -> list[ManufacturerSummary]:
    if kind is not None:
        check_kind(kind)
    rows = conn.execute(
        "SELECT m.id, m.name, m.kind,"
        " (SELECT count(*) FROM camera WHERE manufacturer_id = m.id) AS cameras"
        " FROM manufacturer AS m WHERE ?1 IS NULL OR m.kind = ?1 ORDER BY m.name COLLATE NOCASE",
        (kind,),
    ).fetchall()
    out = []
    for r in rows:
        own = db.manufacturer_key(str(r["name"]))
        aliases = [
            str(a[0])
            for a in conn.execute(
                "SELECT alias_key FROM manufacturer_alias WHERE manufacturer_id = ?"
                " ORDER BY alias_key",
                (r["id"],),
            )
            if a[0] != own
        ]
        out.append(
            ManufacturerSummary(int(r["id"]), str(r["name"]), str(r["kind"]), aliases, r["cameras"])
        )
    return out


def _insert(conn: db.Connection, name: str, kind: str) -> Manufacturer:
    cur = conn.execute("INSERT INTO manufacturer (name, kind) VALUES (?, ?)", (name, kind))
    mid = int(cur.lastrowid or 0)
    conn.execute(
        "INSERT INTO manufacturer_alias (alias_key, manufacturer_id) VALUES (?, ?)",
        (db.manufacturer_key(name), mid),
    )
    return Manufacturer(mid, name, kind)


def create_in_tx(conn: db.Connection, name: str, kind: str = "third_party") -> Manufacturer:
    """Create a manufacturer inside the caller's transaction (import auto-create)."""
    name = name.strip()
    check_kind(kind)
    if not db.manufacturer_key(name):
        raise UsageError(f"manufacturer name {name!r} has no letters or digits")
    existing = resolve(conn, name)
    if existing is not None:
        raise ConflictError(
            f"{name!r} already resolves to manufacturer {existing.name!r}",
            fix="evalens manufacturer list",
        )
    return _insert(conn, name, kind)


def add(conn: db.Connection, name: str, kind: str = "third_party") -> Manufacturer:
    with db.transaction(conn):
        return create_in_tx(conn, name, kind)


def add_alias(conn: db.Connection, name: str, alias: str) -> Manufacturer:
    """Make ``alias`` resolve to manufacturer ``name``. Re-adding the same alias is a no-op."""
    with db.transaction(conn):
        target = require(conn, name)
        key = db.manufacturer_key(alias)
        if not key:
            raise UsageError(f"alias {alias!r} has no letters or digits")
        current = resolve(conn, alias)
        if current is not None and current.id != target.id:
            raise ConflictError(
                f"alias {alias!r} already resolves to {current.name!r}",
                fix=f'evalens manufacturer merge "{current.name}" "{target.name}" -y',
            )
        if current is None:
            conn.execute(
                "INSERT INTO manufacturer_alias (alias_key, manufacturer_id) VALUES (?, ?)",
                (key, target.id),
            )
        return target


def merge(conn: db.Connection, source: str, target: str) -> MergeResult:
    """Fold ``source`` into ``target``: cameras, aliases, and HCL rows move; source is deleted.

    Refuses when both manufacturers hold the same model (remove or rename one first).
    """
    with db.transaction(conn):
        src = require(conn, source)
        dst = require(conn, target)
        if src.id == dst.id:
            raise UsageError(f"{source!r} and {target!r} are already the same manufacturer")
        if src.kind != dst.kind:
            raise ConflictError(
                f"cannot merge {src.name!r} ({src.kind}) into {dst.name!r} ({dst.kind})"
            )
        clashes = [
            str(r[0])
            for r in conn.execute(
                "SELECT a.model FROM camera AS a JOIN camera AS b"
                " ON b.model_key = a.model_key AND b.manufacturer_id = ?"
                " WHERE a.manufacturer_id = ? ORDER BY a.model",
                (dst.id, src.id),
            )
        ]
        if clashes:
            raise ConflictError(
                f"both {src.name!r} and {dst.name!r} have model(s): {', '.join(clashes)}",
                fix=f'evalens camera rm "{src.name}" "{clashes[0]}" -y',
            )
        moved = conn.execute(
            "UPDATE camera SET manufacturer_id = ? WHERE manufacturer_id = ?", (dst.id, src.id)
        ).rowcount
        # HCL rows are a mirror; the next sync rebuilds them. Drop source duplicates.
        conn.execute(
            "DELETE FROM hcl_entry WHERE manufacturer_id = ?1 AND model_key IN"
            " (SELECT model_key FROM hcl_entry WHERE manufacturer_id = ?2)",
            (src.id, dst.id),
        )
        conn.execute(
            "UPDATE hcl_entry SET manufacturer_id = ? WHERE manufacturer_id = ?", (dst.id, src.id)
        )
        aliases = conn.execute(
            "UPDATE manufacturer_alias SET manufacturer_id = ? WHERE manufacturer_id = ?",
            (dst.id, src.id),
        ).rowcount
        conn.execute("DELETE FROM manufacturer WHERE id = ?", (src.id,))
        return MergeResult(src.name, dst.name, moved, aliases)
