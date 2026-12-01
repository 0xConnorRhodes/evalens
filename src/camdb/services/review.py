"""Review primitives: the pending queue, one camera's pending changes, approve.

There is no bulk approval (overview.md): approve takes exactly one camera.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from camdb import db
from camdb.services import cameras, status
from camdb.services.cameras import Change


@dataclass(frozen=True, slots=True)
class PendingCamera:
    camera_id: int
    manufacturer: str
    model: str
    status: str
    pending: int
    oldest_change: str
    failure_note: str | None = None


@dataclass(frozen=True, slots=True)
class ApproveResult:
    camera_id: int
    manufacturer: str
    model: str
    edits: list[Change]
    approved: int
    research_cleared: int
    status: str


def pending(conn: db.Connection) -> list[PendingCamera]:
    rows = conn.execute(
        "SELECT c.id, c.manufacturer_name, c.model, c.status, count(*) AS n,"
        " min(f.changed_at) AS oldest"
        " FROM field_change AS f JOIN camera_v AS c ON c.id = f.camera_id"
        " WHERE f.reviewed_at IS NULL"
        " GROUP BY c.id ORDER BY c.manufacturer_name COLLATE NOCASE, c.model_key"
    ).fetchall()
    out = [
        PendingCamera(
            int(r["id"]),
            str(r["manufacturer_name"]),
            str(r["model"]),
            str(r["status"]),
            int(r["n"]),
            str(r["oldest"]),
        )
        for r in rows
    ]
    seen = {p.camera_id for p in out}
    for r in conn.execute(
        "SELECT c.id, c.manufacturer_name, c.model, c.status, f.note, f.failed_at"
        " FROM research_failure AS f JOIN camera_v AS c ON c.id = f.camera_id"
        " ORDER BY c.manufacturer_name COLLATE NOCASE, c.model_key"
    ):
        if int(r["id"]) in seen:
            continue
        out.append(
            PendingCamera(
                int(r["id"]),
                str(r["manufacturer_name"]),
                str(r["model"]),
                str(r["status"]),
                0,
                str(r["failed_at"]),
                str(r["note"]),
            )
        )
    out.sort(key=lambda p: (p.manufacturer.casefold(), p.model.casefold()))
    return out


def changes(conn: db.Connection, camera_id: int) -> list[Change]:
    """The camera's pending changes, oldest to newest."""
    return [c for c in cameras.history(conn, camera_id) if c.reviewed_at is None]


def undo_approval(conn: db.Connection, camera_id: int) -> int:
    """Return a camera's last approval batch to pending (the web ``u`` key).

    Only agent changes reviewed at the latest reviewed_at are un-reviewed;
    research requests cleared by approval are not restored. Returns the
    number of changes returned to pending.
    """
    with db.transaction(conn):
        cameras.get_ref(conn, camera_id)
        row = conn.execute(
            "SELECT max(reviewed_at) FROM field_change WHERE camera_id = ? AND actor = 'agent'",
            (camera_id,),
        ).fetchone()
        if row is None or row[0] is None:
            return 0
        count = conn.execute(
            "UPDATE field_change SET reviewed_at = NULL"
            " WHERE camera_id = ? AND actor = 'agent' AND reviewed_at = ?",
            (camera_id, row[0]),
        ).rowcount
        status.refresh(conn, camera_id)
        return int(count)


def approve(
    conn: db.Connection, camera_id: int, edits: Mapping[str, object] | None = None
) -> ApproveResult:
    """Apply ``edits`` as human changes, then mark every pending change reviewed.

    Approval also clears the camera's research requests and marks it audited.
    """
    with db.transaction(conn):
        ref = cameras.get_ref(conn, camera_id)
        applied = cameras.set_fields_in_tx(conn, camera_id, edits or {}, "human")
        approved = conn.execute(
            "UPDATE field_change SET reviewed_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
            " WHERE camera_id = ? AND reviewed_at IS NULL",
            (camera_id,),
        ).rowcount
        cleared = conn.execute(
            "DELETE FROM research_request WHERE camera_id = ?", (camera_id,)
        ).rowcount
        conn.execute("DELETE FROM research_failure WHERE camera_id = ?", (camera_id,))
        new_status = status.refresh(conn, camera_id, approved=True)
    return ApproveResult(
        ref.id, ref.manufacturer, ref.model, applied, approved, cleared, new_status
    )
