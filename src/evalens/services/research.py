"""Research queue bookkeeping: requests, clearing, the queue, run status, stop.

The agent that works the queue is milestone M4; everything here is plain
database state the agent and the front ends share.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from evalens import db
from evalens.services import cameras, status
from evalens.services import fields as registry
from evalens.services.errors import NotFoundError, UsageError


@dataclass(frozen=True, slots=True)
class QueueEntry:
    camera_id: int
    manufacturer: str
    model: str
    status: str
    fields: list[str]
    notes: list[str]
    requested_at: str


@dataclass(frozen=True, slots=True)
class RequestResult:
    cameras: int
    added: int  # (camera, field) requests newly queued


@dataclass(frozen=True, slots=True)
class ClearResult:
    cameras: int
    removed: int
    dry_run: bool


@dataclass(frozen=True, slots=True)
class RunItem:
    camera_id: int
    manufacturer: str
    model: str
    state: str
    message: str | None
    activity: str | None
    turns: int | None
    cost_usd: float | None
    duration_s: float | None


@dataclass(frozen=True, slots=True)
class Run:
    id: int
    status: str
    cancel_requested: bool
    started_at: str
    heartbeat_at: str | None
    finished_at: str | None
    error: str | None
    model: str | None
    auth_route: str | None
    max_cost_usd: float | None
    items: list[RunItem]


@dataclass(frozen=True, slots=True)
class StopResult:
    run_id: int | None
    already_requested: bool


def check_fields(names: Sequence[str]) -> list[str]:
    """Validate research field names against the registry (agent-writable fields only)."""
    out: list[str] = []
    for raw in names:
        for name in (p.strip() for p in raw.split(",")):
            if not name:
                continue
            f = registry.FIELDS.get(name)
            if f is None or not f.agent_writable:
                allowed = [n for n, fl in registry.FIELDS.items() if fl.agent_writable]
                raise UsageError(
                    f"{name!r} is not a researchable field", fix="fields: " + ", ".join(allowed)
                )
            if name not in out:
                out.append(name)
    if not out:
        raise UsageError("no research fields given", fix="pass --spec a,b or set research.spec")
    return out


def request_in_tx(
    conn: db.Connection,
    camera_id: int,
    fields: Sequence[str],
    note: str | None = None,
    *,
    only_missing: bool = False,
) -> int:
    """Queue ``fields`` for one camera. With ``only_missing`` skip fields already set.

    Returns the number of newly queued (camera, field) pairs.
    """
    current = cameras.read_values(conn, camera_id) if only_missing else {}
    before = _count(conn, camera_id)
    for name in fields:
        if only_missing and current.get(name) not in (None, []):
            continue
        # A repeated request keeps its original time; a new note replaces the old one.
        conn.execute(
            "INSERT INTO research_request (camera_id, field, note) VALUES (?, ?, ?)"
            " ON CONFLICT (camera_id, field) DO UPDATE SET note = excluded.note"
            " WHERE excluded.note IS NOT NULL AND excluded.note IS NOT research_request.note",
            (camera_id, name, note),
        )
    status.refresh(conn, camera_id)
    return _count(conn, camera_id) - before


def request(
    conn: db.Connection,
    camera_ids: Sequence[int],
    fields: Sequence[str],
    note: str | None = None,
) -> RequestResult:
    names = check_fields(fields)
    if not camera_ids:
        raise NotFoundError("no cameras match", fix="evalens camera list -w ...")
    added = 0
    with db.transaction(conn):
        for camera_id in camera_ids:
            added += request_in_tx(conn, camera_id, names, note)
    return RequestResult(len(camera_ids), added)


def _count(conn: db.Connection, camera_id: int | None = None) -> int:
    row = conn.execute(
        "SELECT count(*) FROM research_request WHERE ?1 IS NULL OR camera_id = ?1", (camera_id,)
    ).fetchone()
    return int(row[0])


def clear(
    conn: db.Connection, camera_ids: Sequence[int] | None, *, dry_run: bool = False
) -> ClearResult:
    """Drop research requests for ``camera_ids`` (None: every camera)."""
    with db.transaction(conn):
        flagged = [
            int(r[0]) for r in conn.execute("SELECT DISTINCT camera_id FROM research_request")
        ]
        wanted = None if camera_ids is None else set(camera_ids)
        ids = [c for c in flagged if wanted is None or c in wanted]
        removed = 0
        for camera_id in ids:
            removed += _count(conn, camera_id)
            if not dry_run:
                conn.execute("DELETE FROM research_request WHERE camera_id = ?", (camera_id,))
                status.refresh(conn, camera_id)
        return ClearResult(len(ids), removed, dry_run)


def queue(conn: db.Connection, camera_ids: Sequence[int] | None = None) -> list[QueueEntry]:
    """Flagged cameras in research order (manufacturer, then model)."""
    rows = conn.execute(
        "SELECT c.id, c.manufacturer_name, c.model, c.status,"
        " group_concat(r.field, ',') AS fields, min(r.requested_at) AS requested_at"
        " FROM research_request AS r JOIN camera_v AS c ON c.id = r.camera_id"
        " GROUP BY c.id ORDER BY c.manufacturer_name COLLATE NOCASE, c.model_key"
    ).fetchall()
    wanted = None if camera_ids is None else set(camera_ids)
    out = []
    for r in rows:
        if wanted is not None and r["id"] not in wanted:
            continue
        notes = [
            str(n[0])
            for n in conn.execute(
                "SELECT DISTINCT note FROM research_request"
                " WHERE camera_id = ? AND note IS NOT NULL",
                (r["id"],),
            )
        ]
        out.append(
            QueueEntry(
                int(r["id"]),
                str(r["manufacturer_name"]),
                str(r["model"]),
                str(r["status"]),
                sorted(str(r["fields"]).split(",")),
                notes,
                str(r["requested_at"]),
            )
        )
    return out


def get_run(conn: db.Connection, run_id: int | None = None) -> Run | None:
    """One run with its items; default the running run, else the latest. None if no runs."""
    if run_id is None:
        row = conn.execute(
            "SELECT * FROM research_run ORDER BY status = 'running' DESC, id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
    else:
        row = conn.execute("SELECT * FROM research_run WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"no research run {run_id}", fix="evalens research status")
    items = [
        RunItem(
            int(i["camera_id"]),
            str(i["manufacturer_name"]),
            str(i["model"]),
            str(i["state"]),
            i["message"],
            i["activity"],
            i["turns"],
            i["cost_usd"],
            i["duration_s"],
        )
        for i in conn.execute(
            "SELECT i.*, c.manufacturer_name, c.model FROM research_run_item AS i"
            " JOIN camera_v AS c ON c.id = i.camera_id WHERE i.run_id = ?"
            " ORDER BY c.manufacturer_name COLLATE NOCASE, c.model_key",
            (row["id"],),
        )
    ]
    return Run(
        int(row["id"]),
        str(row["status"]),
        bool(row["cancel_requested"]),
        str(row["started_at"]),
        row["heartbeat_at"],
        row["finished_at"],
        row["error"],
        row["model"],
        row["auth_route"],
        row["max_cost_usd"],
        items,
    )


def stop(conn: db.Connection) -> StopResult:
    """Ask the running run to stop after its current camera. No running run is not an error."""
    with db.transaction(conn):
        row = conn.execute(
            "SELECT id, cancel_requested FROM research_run WHERE status = 'running'"
        ).fetchone()
        if row is None:
            return StopResult(None, False)
        if row["cancel_requested"]:
            return StopResult(int(row["id"]), True)
        conn.execute("UPDATE research_run SET cancel_requested = 1 WHERE id = ?", (row["id"],))
        return StopResult(int(row["id"]), False)
