"""Cameras: add, show, set, list, history, undo, rm.

Every field write goes through :func:`set_fields` (or its in-transaction
form), which writes the camera row, the satellites, and one ``field_change``
row per changed field in a single transaction, with an explicit actor.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from camdb import db
from camdb.services import fields as registry
from camdb.services import filters, manufacturers, status
from camdb.services.errors import ConflictError, NotFoundError, UsageError
from camdb.services.fields import FieldType, FieldValueError

Actor = Literal["human", "agent", "import"]
ACTORS: tuple[Actor, ...] = ("human", "agent", "import")


@dataclass(frozen=True, slots=True)
class CameraRef:
    id: int
    manufacturer: str
    model: str
    kind: str
    status: str


@dataclass(frozen=True, slots=True)
class Camera:
    id: int
    manufacturer: str
    model: str
    kind: str
    status: str
    fields: dict[str, object]
    aliases: list[str]
    research_fields: list[str]
    pending_changes: int
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class Evidence:
    """Where an agent-written value came from (research.md)."""

    source_page: int | None = None
    source_quote: str | None = None
    quote_verified: bool | None = None


@dataclass(frozen=True, slots=True)
class Change:
    id: int
    camera_id: int
    field: str
    old: object
    new: object
    actor: str
    run_id: int | None
    changed_at: str
    reviewed_at: str | None
    source_page: int | None = None
    source_quote: str | None = None
    quote_verified: bool | None = None


@dataclass(frozen=True, slots=True)
class ListQuery:
    where: Sequence[str] = ()
    manufacturers: Sequence[str] = ()
    kind: str | None = None
    statuses: Sequence[str] = ()
    camera_ids: Sequence[int] | None = None


@dataclass(frozen=True, slots=True)
class CameraRow:
    id: int
    manufacturer: str
    model: str
    kind: str
    status: str
    fields: dict[str, object] = field(default_factory=dict)


# ------------------------------------------------------------------ addressing


def _ref(row: db.Row) -> CameraRef:
    return CameraRef(
        int(row["id"]),
        str(row["manufacturer_name"]),
        str(row["model"]),
        str(row["kind"]),
        str(row["status"]),
    )


def find(conn: db.Connection, manufacturer_id: int, model: str) -> CameraRef | None:
    """Look a model up by model key, then by camera alias, under one manufacturer."""
    key = db.model_key(model)
    row = conn.execute(
        "SELECT * FROM camera_v WHERE manufacturer_id = ? AND model_key = ?",
        (manufacturer_id, key),
    ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT c.* FROM camera_v AS c JOIN camera_alias AS a ON a.camera_id = c.id"
            " WHERE a.manufacturer_id = ? AND a.alias_key = ?",
            (manufacturer_id, key),
        ).fetchone()
    return None if row is None else _ref(row)


def get_ref(conn: db.Connection, camera_id: int) -> CameraRef:
    row = conn.execute("SELECT * FROM camera_v WHERE id = ?", (camera_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"no camera with id {camera_id}", fix="camdb camera list")
    return _ref(row)


def resolve(
    conn: db.Connection,
    manufacturer: str | None = None,
    model: str | None = None,
    camera_id: int | None = None,
) -> CameraRef:
    """Address a camera by ``MFR MODEL`` (alias-resolved) or by ``--id``."""
    if camera_id is not None:
        if manufacturer or model:
            raise UsageError("give either MFR MODEL or --id, not both")
        return get_ref(conn, camera_id)
    if not manufacturer or not model:
        raise UsageError("missing camera: give MFR MODEL or --id N")
    mfr = manufacturers.require(conn, manufacturer)
    found = find(conn, mfr.id, model)
    if found is None:
        raise NotFoundError(
            f"no camera {mfr.name} {model!r}",
            fix=f'camdb camera add "{mfr.name}" "{model}"',
        )
    return found


# ------------------------------------------------------------------ values


def _load(value: str) -> object:
    return json.loads(value)


def _dump(value: object) -> str:
    return json.dumps(value, sort_keys=True)


def read_values(conn: db.Connection, camera_id: int) -> dict[str, object]:
    """Every registry field's current value (LIST fields as sorted lists)."""
    row = conn.execute("SELECT * FROM camera WHERE id = ?", (camera_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"no camera with id {camera_id}")
    out: dict[str, object] = {}
    for f in registry.FIELDS.values():
        if f.column is not None:
            out[f.name] = row[f.column]
        elif f.satellite is not None:
            sat = f.satellite
            out[f.name] = sorted(
                str(r[0])
                for r in conn.execute(
                    f"SELECT {sat.value_column} FROM {sat.table} WHERE camera_id = ?",  # noqa: S608 - registry names
                    (camera_id,),
                )
            )
    return out


def public_values(values: Mapping[str, object]) -> dict[str, object]:
    """Stored values as front ends present them: BOOL fields as booleans."""
    out: dict[str, object] = {}
    for name, value in values.items():
        f = registry.FIELDS.get(name)
        if f is not None and f.type is FieldType.BOOL and value is not None:
            value = bool(value)
        out[name] = value
    return out


def _parse_assignment(text: str) -> tuple[str, str | None]:
    if "=" not in text:
        raise UsageError(
            f"expected field=value, got {text!r}", fix="example: --set resolution_mp=4"
        )
    name, _, value = text.partition("=")
    name = name.strip()
    value = value.strip()
    return name, (value if value else None)


def parse_assignments(texts: Sequence[str]) -> dict[str, object]:
    """``field=value`` strings to a mapping; an empty value clears the field."""
    out: dict[str, object] = {}
    for text in texts:
        name, value = _parse_assignment(text)
        if name not in registry.FIELDS:
            raise UsageError(f"unknown field {name!r}", fix="fields: " + ", ".join(registry.FIELDS))
        if name in out:
            raise UsageError(f"field {name!r} is set twice")
        out[name] = value
    return out


def _validate(name: str, value: object) -> object:
    try:
        f = registry.get(name)
    except FieldValueError as exc:
        raise UsageError(str(exc)) from None
    try:
        return f.validate(value)
    except FieldValueError as exc:
        raise UsageError(f"{name}: {exc}") from None


def write_values_unlogged(
    conn: db.Connection, camera_id: int, changed: Mapping[str, object]
) -> None:
    """Write validated values: one UPDATE for every column field (so multi-column CHECKs
    see the final row), then satellites. Writes no ``field_change`` rows: only
    :func:`set_fields_in_tx` and bundle import (which carries its own history) call it.
    """
    columns = [
        (registry.FIELDS[n].column, v) for n, v in changed.items() if registry.FIELDS[n].column
    ]
    try:
        if columns:
            assignments = ", ".join(f"{col} = ?" for col, _ in columns)
            conn.execute(
                f"UPDATE camera SET {assignments} WHERE id = ?",  # noqa: S608 - registry names
                [v for _, v in columns] + [camera_id],
            )
        for name, value in changed.items():
            sat = registry.FIELDS[name].satellite
            if sat is None:
                continue
            if not isinstance(value, list):
                raise TypeError(f"{name}: expected a list")
            conn.execute(f"DELETE FROM {sat.table} WHERE camera_id = ?", (camera_id,))  # noqa: S608
            conn.executemany(
                f"INSERT INTO {sat.table} (camera_id, {sat.value_column}) VALUES (?, ?)",  # noqa: S608
                [(camera_id, v) for v in value],
            )
    except db.IntegrityError as exc:
        raise UsageError(_integrity_message(changed, exc)) from None


def _integrity_message(changed: Mapping[str, object], exc: Exception) -> str:
    detail = str(exc)
    if "FOREIGN KEY" in detail:
        if "form_factor" in changed:
            return f"form_factor: {changed['form_factor']!r} is not a known form factor"
        if "onvif_profiles" in changed:
            return f"onvif_profiles: {changed['onvif_profiles']!r} includes an unknown profile"
        if "datasheet" in changed:
            return f"datasheet: no datasheet with id {changed['datasheet']!r}"
    if "CHECK" in detail and {"channel_count", "channel_status"} & set(changed):
        return "channel_count and channel_status must be set (or cleared) together"
    return f"rejected by the database ({', '.join(changed)}): {detail}"


def set_fields_in_tx(
    conn: db.Connection,
    camera_id: int,
    values: Mapping[str, object],
    actor: Actor,
    run_id: int | None = None,
    evidence: Mapping[str, Evidence] | None = None,
    *,
    reviewed: bool | None = None,
) -> list[Change]:
    """The one field-write path. Call inside a write transaction.

    Values are validated through the registry; unchanged values write
    nothing. Human changes are reviewed on write; agent changes are pending.
    Import changes are recorded as reviewed unless ``reviewed`` says otherwise.
    """
    if actor not in ACTORS:
        raise UsageError(f"unknown actor {actor!r}")
    validated = {name: _validate(name, v) for name, v in values.items()}
    if actor == "agent":
        blocked = [n for n in validated if not registry.FIELDS[n].agent_writable]
        if blocked:
            raise UsageError(f"the agent may not write: {', '.join(blocked)}")
    current = read_values(conn, camera_id)
    changed = {n: v for n, v in validated.items() if current[n] != v}
    if not changed:
        return []
    # The camera row first: the datasheet trigger reads it when the change rows land.
    order = sorted(changed, key=lambda n: n != "datasheet")
    write_values_unlogged(conn, camera_id, changed)
    conn.execute(
        "UPDATE camera SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
        (camera_id,),
    )
    # Human edits are reviewed by definition; imports default to reviewed; agents to pending.
    is_reviewed = actor == "human" or (actor == "import" if reviewed is None else reviewed)
    out: list[Change] = []
    for name in order:
        ev = (evidence or {}).get(name, Evidence())
        cur = conn.execute(
            "INSERT INTO field_change (camera_id, field, old_value, new_value, actor, run_id,"
            " reviewed_at, source_page, source_quote, quote_verified)"
            " VALUES (?, ?, ?, ?, ?, ?,"
            " CASE WHEN ? THEN strftime('%Y-%m-%dT%H:%M:%SZ', 'now') END, ?, ?, ?)"
            " RETURNING *",
            (
                camera_id,
                name,
                _dump(current[name]),
                _dump(changed[name]),
                actor,
                run_id,
                is_reviewed,
                ev.source_page,
                ev.source_quote,
                None if ev.quote_verified is None else int(ev.quote_verified),
            ),
        )
        out.append(_change(cur.fetchone()))
    status.refresh(conn, camera_id)
    return out


def set_fields(
    conn: db.Connection,
    camera_id: int,
    values: Mapping[str, object],
    actor: Actor,
    run_id: int | None = None,
    evidence: Mapping[str, Evidence] | None = None,
) -> list[Change]:
    """``set_fields(camera, values, actor, run_id)`` from schema.md, in its own transaction."""
    with db.transaction(conn):
        get_ref(conn, camera_id)
        return set_fields_in_tx(conn, camera_id, values, actor, run_id, evidence)


# ------------------------------------------------------------------ add / show / rm


def insert_in_tx(conn: db.Connection, manufacturer_id: int, model: str) -> int:
    model = " ".join(model.split())
    key = db.model_key(model)
    if not key:
        raise UsageError("model is empty")
    cur = conn.execute(
        "INSERT INTO camera (manufacturer_id, model, model_key) VALUES (?, ?, ?)",
        (manufacturer_id, model, key),
    )
    return int(cur.lastrowid or 0)


def add(
    conn: db.Connection,
    manufacturer: str,
    model: str,
    values: Mapping[str, object],
    actor: Actor = "human",
) -> Camera:
    with db.transaction(conn):
        mfr = manufacturers.require(conn, manufacturer)
        existing = find(conn, mfr.id, model)
        if existing is not None:
            raise ConflictError(
                f"camera {existing.manufacturer} {existing.model} already exists"
                f" (id {existing.id})",
                fix=f"camdb camera set --id {existing.id} --set FIELD=VALUE",
            )
        camera_id = insert_in_tx(conn, mfr.id, model)
        set_fields_in_tx(conn, camera_id, values, actor)
    return show(conn, camera_id)


def show(conn: db.Connection, camera_id: int) -> Camera:
    ref = get_ref(conn, camera_id)
    row = conn.execute(
        "SELECT created_at, updated_at FROM camera WHERE id = ?", (camera_id,)
    ).fetchone()
    aliases = [
        str(r[0])
        for r in conn.execute(
            "SELECT alias FROM camera_alias WHERE camera_id = ? ORDER BY alias", (camera_id,)
        )
    ]
    research = [
        str(r[0])
        for r in conn.execute(
            "SELECT field FROM research_request WHERE camera_id = ? ORDER BY field", (camera_id,)
        )
    ]
    pending = conn.execute(
        "SELECT count(*) FROM field_change WHERE camera_id = ? AND reviewed_at IS NULL",
        (camera_id,),
    ).fetchone()[0]
    return Camera(
        ref.id,
        ref.manufacturer,
        ref.model,
        ref.kind,
        ref.status,
        public_values(read_values(conn, camera_id)),
        aliases,
        research,
        int(pending),
        str(row["created_at"]),
        str(row["updated_at"]),
    )


def remove(conn: db.Connection, camera_id: int) -> CameraRef:
    """Delete a camera with its satellites, requests, and change history."""
    with db.transaction(conn):
        ref = get_ref(conn, camera_id)
        conn.execute("DELETE FROM research_run_item WHERE camera_id = ?", (camera_id,))
        conn.execute("DELETE FROM camera WHERE id = ?", (camera_id,))
        return ref


# ------------------------------------------------------------------ list


def query_ids(conn: db.Connection, query: ListQuery) -> list[int]:
    """Camera ids matching the query, ordered by manufacturer then model."""
    compiled = filters.compile_where(list(query.where))
    clauses = [compiled.sql]
    params: list[object] = list(compiled.params)
    if query.manufacturers:
        mfrs = manufacturers.resolve_many(conn, list(query.manufacturers))
        clauses.append(f"c.manufacturer_id IN ({', '.join('?' for _ in mfrs)})")
        params.extend(m.id for m in mfrs)
    if query.kind is not None:
        manufacturers.check_kind(query.kind)
        clauses.append("c.kind = ?")
        params.append(query.kind)
    if query.statuses:
        bad = [s for s in query.statuses if s not in status.STATUSES]
        if bad:
            raise UsageError(f"unknown status {bad[0]!r}; use one of: {', '.join(status.STATUSES)}")
        clauses.append(f"c.status IN ({', '.join('?' for _ in query.statuses)})")
        params.extend(query.statuses)
    if query.camera_ids is not None:
        ids = list(query.camera_ids)
        if not ids:
            return []
        clauses.append(f"c.id IN ({', '.join('?' for _ in ids)})")
        params.extend(ids)
    sql = (
        "SELECT c.id FROM camera_v AS c WHERE "  # noqa: S608 - compiled from the whitelist
        + " AND ".join(clauses)
        + " ORDER BY c.manufacturer_name COLLATE NOCASE, c.model_key"
    )
    return [int(r[0]) for r in conn.execute(sql, params)]


def list_cameras(conn: db.Connection, query: ListQuery) -> list[CameraRow]:
    out = []
    for camera_id in query_ids(conn, query):
        ref = get_ref(conn, camera_id)
        out.append(
            CameraRow(
                ref.id,
                ref.manufacturer,
                ref.model,
                ref.kind,
                ref.status,
                public_values(read_values(conn, camera_id)),
            )
        )
    return out


# ------------------------------------------------------------------ history / undo


def _change(row: db.Row) -> Change:
    qv = row["quote_verified"]
    return Change(
        int(row["id"]),
        int(row["camera_id"]),
        str(row["field"]),
        _load(row["old_value"]),
        _load(row["new_value"]),
        str(row["actor"]),
        row["run_id"],
        str(row["changed_at"]),
        row["reviewed_at"],
        row["source_page"],
        row["source_quote"],
        None if qv is None else bool(qv),
    )


def history(conn: db.Connection, camera_id: int, field_name: str | None = None) -> list[Change]:
    """The camera's changes, oldest first."""
    get_ref(conn, camera_id)
    if field_name is not None and field_name not in registry.FIELDS:
        raise UsageError(
            f"unknown field {field_name!r}", fix="fields: " + ", ".join(registry.FIELDS)
        )
    rows = conn.execute(
        "SELECT * FROM field_change WHERE camera_id = ?1 AND (?2 IS NULL OR field = ?2)"
        " ORDER BY id",
        (camera_id, field_name),
    ).fetchall()
    return [_change(r) for r in rows]


@dataclass(frozen=True, slots=True)
class UndoResult:
    undone: Change
    applied: Change


def undo(conn: db.Connection, camera_id: int, change_id: int | None = None) -> UndoResult:
    """Revert one change (default: the camera's latest) by applying its old value as a human edit.

    Refuses when the field has changed again since, naming the later change.
    An undone pending change counts as reviewed (it was rejected).
    """
    with db.transaction(conn):
        get_ref(conn, camera_id)
        if change_id is None:
            row = conn.execute(
                "SELECT * FROM field_change WHERE camera_id = ? ORDER BY id DESC LIMIT 1",
                (camera_id,),
            ).fetchone()
            if row is None:
                raise NotFoundError("this camera has no changes to undo")
        else:
            row = conn.execute(
                "SELECT * FROM field_change WHERE id = ? AND camera_id = ?",
                (change_id, camera_id),
            ).fetchone()
            if row is None:
                raise NotFoundError(
                    f"no change {change_id} on this camera", fix="camdb camera history MFR MODEL"
                )
        target = _change(row)
        later = conn.execute(
            "SELECT id FROM field_change WHERE camera_id = ? AND field = ? AND id > ?"
            " ORDER BY id DESC LIMIT 1",
            (camera_id, target.field, target.id),
        ).fetchone()
        if later is not None:
            raise ConflictError(
                f"{target.field} changed again after change {target.id} (change {later[0]})",
                fix=f"camdb camera undo --id {camera_id} --change {later[0]} -y",
            )
        current = read_values(conn, camera_id)[target.field]
        if current != target.new:
            raise ConflictError(
                f"{target.field} is {current!r}, not the {target.new!r} change {target.id} wrote"
            )
        conn.execute(
            "UPDATE field_change SET reviewed_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
            " WHERE id = ? AND reviewed_at IS NULL",
            (target.id,),
        )
        applied = set_fields_in_tx(conn, camera_id, {target.field: target.old}, "human")
        if not applied:  # pragma: no cover - guarded by the equality check above
            raise ConflictError("nothing to undo")
        return UndoResult(target, applied[0])


def value_for_display(name: str, value: object) -> str:
    """A field value as plain text (tables and CSV)."""
    if value is None:
        return ""
    f = registry.FIELDS.get(name)
    if f is not None and f.type is FieldType.BOOL:
        return "yes" if value else "no"
    if isinstance(value, list):
        return ",".join(str(v) for v in value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)
