"""The camera status transition function: the one owner of ``camera.status``.

``status`` is a stored, deliberately denormalized column (schema.md). It is
derived from the rows that explain it, in priority order:

1. ``research``: the camera has research requests queued.
2. ``review``: the camera has field changes pending review.
3. ``audited``: a reviewer approved the camera (``approved=True``), or it
   was already audited, or an agent change on it has been reviewed.
4. ``new``: none of the above.

Every service that touches requests, changes, or approval calls
:func:`refresh` inside its transaction; nothing else writes ``status``.
"""

from camdb import db

STATUSES = ("new", "research", "review", "audited")


def derive(conn: db.Connection, camera_id: int, *, approved: bool = False) -> str:
    row = conn.execute(
        """
        SELECT
            c.status,
            EXISTS (SELECT 1 FROM research_request WHERE camera_id = c.id),
            EXISTS (SELECT 1 FROM research_failure WHERE camera_id = c.id),
            EXISTS (SELECT 1 FROM field_change WHERE camera_id = c.id AND reviewed_at IS NULL),
            EXISTS (SELECT 1 FROM field_change
                    WHERE camera_id = c.id AND actor = 'agent' AND reviewed_at IS NOT NULL)
        FROM camera AS c WHERE c.id = ?
        """,
        (camera_id,),
    ).fetchone()
    current, requested, failed, pending, reviewed_agent = row[0], row[1], row[2], row[3], row[4]
    if requested:
        return "research"
    if failed or pending:
        return "review"
    if approved or current == "audited" or reviewed_agent:
        return "audited"
    return "new"


def refresh(conn: db.Connection, camera_id: int, *, approved: bool = False) -> str:
    """Recompute and store the camera's status. Call inside a write transaction."""
    status = derive(conn, camera_id, approved=approved)
    conn.execute(
        "UPDATE camera SET status = ? WHERE id = ? AND status <> ?", (status, camera_id, status)
    )
    return status
