"""Export and import bundles: NDJSON, one record per line.

Line 1 is a header; then manufacturers, datasheets, cameras, research
requests, and change history. Records refer to manufacturers and cameras by
name (``manufacturer`` + ``model``), and to datasheets by the ``ref`` the
exporting database used, so a bundle loads into any database.

Import merges, never overwrites: a camera the database lacks arrives with its
values, history, aliases, and research requests; for a camera it already has,
only fields that are unset locally are filled (as ``import`` changes), and a
field set differently on both sides is reported and left as it is. Loading
the same bundle twice changes nothing the second time.
"""

import json
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field

from evalens import __version__, db
from evalens.services import cameras, manufacturers, status
from evalens.services import fields as registry
from evalens.services.errors import ServiceError, UsageError

FORMAT = "evalens-bundle"
#: Bundles written before the Evalens rename carry this format id;
#: the record layout is unchanged, so they still import.
LEGACY_FORMAT = "camdb-bundle"
VERSION = 1

_DATASHEET_COLUMNS = (
    "url",
    "sha256",
    "original_filename",
    "fetched_via",
    "downloaded_at",
    "fetched_at",
    "page_count",
    "bytes",
)


def _line(record: dict[str, object]) -> str:
    return json.dumps(record, sort_keys=False, ensure_ascii=False)


def export(conn: db.Connection, camera_ids: Sequence[int] | None = None) -> Iterator[str]:
    """Bundle lines (no trailing newlines). ``camera_ids`` None exports everything."""
    if camera_ids is None:
        ids = [int(r[0]) for r in conn.execute("SELECT id FROM camera ORDER BY id")]
        mfr_rows = conn.execute("SELECT * FROM manufacturer ORDER BY name").fetchall()
        ds_rows = conn.execute("SELECT * FROM datasheet ORDER BY id").fetchall()
    else:
        ids = sorted(camera_ids)
        marks = ", ".join("?" for _ in ids) or "NULL"
        mfr_rows = conn.execute(
            f"SELECT * FROM manufacturer WHERE id IN (SELECT manufacturer_id FROM camera"  # noqa: S608
            f" WHERE id IN ({marks})) ORDER BY name",
            ids,
        ).fetchall()
        ds_rows = conn.execute(
            f"SELECT * FROM datasheet WHERE id IN (SELECT datasheet_id FROM camera"  # noqa: S608
            f" WHERE id IN ({marks})) ORDER BY id",
            ids,
        ).fetchall()
    yield _line(
        {
            "type": "header",
            "format": FORMAT,
            "version": VERSION,
            "schema_version": db.schema_version(conn),
            "evalens": __version__,
            "cameras": len(ids),
        }
    )
    for m in mfr_rows:
        aliases = [
            str(a[0])
            for a in conn.execute(
                "SELECT alias_key FROM manufacturer_alias WHERE manufacturer_id = ? ORDER BY 1",
                (m["id"],),
            )
        ]
        yield _line(
            {"type": "manufacturer", "name": m["name"], "kind": m["kind"], "aliases": aliases}
        )
    for d in ds_rows:
        rec: dict[str, object] = {"type": "datasheet", "ref": d["id"]}
        rec.update({c: d[c] for c in _DATASHEET_COLUMNS})
        yield _line(rec)
    for camera_id in ids:
        cam = cameras.show(conn, camera_id)
        values = {k: v for k, v in cam.fields.items() if k != "datasheet" and v not in (None, [])}
        yield _line(
            {
                "type": "camera",
                "manufacturer": cam.manufacturer,
                "model": cam.model,
                "status": cam.status,
                "datasheet": cam.fields.get("datasheet"),
                "fields": values,
                "aliases": cam.aliases,
                "created_at": cam.created_at,
                "updated_at": cam.updated_at,
            }
        )
    for camera_id in ids:
        ref = cameras.get_ref(conn, camera_id)
        for r in conn.execute(
            "SELECT field, note, requested_at FROM research_request WHERE camera_id = ?"
            " ORDER BY field",
            (camera_id,),
        ):
            yield _line(
                {
                    "type": "research_request",
                    "manufacturer": ref.manufacturer,
                    "model": ref.model,
                    "field": r["field"],
                    "note": r["note"],
                    "requested_at": r["requested_at"],
                }
            )
        for ch in cameras.history(conn, camera_id):
            yield _line(
                {
                    "type": "change",
                    "manufacturer": ref.manufacturer,
                    "model": ref.model,
                    "field": ch.field,
                    "old": ch.old,
                    "new": ch.new,
                    "actor": ch.actor,
                    "changed_at": ch.changed_at,
                    "reviewed_at": ch.reviewed_at,
                    "source_page": ch.source_page,
                    "source_quote": ch.source_quote,
                    "quote_verified": ch.quote_verified,
                }
            )


# ------------------------------------------------------------------ import


@dataclass(frozen=True, slots=True)
class Conflict:
    manufacturer: str
    model: str
    field: str
    local: object
    bundle: object


@dataclass
class BundleResult:
    dry_run: bool
    manufacturers_created: list[str] = field(default_factory=list)
    aliases_added: int = 0
    datasheets_added: int = 0
    cameras_added: list[str] = field(default_factory=list)
    fields_filled: int = 0
    changes_imported: int = 0
    requests_added: int = 0
    conflicts: list[Conflict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(
            self.manufacturers_created
            or self.aliases_added
            or self.datasheets_added
            or self.cameras_added
            or self.fields_filled
            or self.changes_imported
            or self.requests_added
        )


class BundleError(UsageError):
    pass


@dataclass(frozen=True, slots=True)
class _Rec:
    line: int
    data: dict[str, object]


def parse(lines: Iterable[str], name: str = "bundle") -> list[_Rec]:
    records: list[_Rec] = []
    for n, raw in enumerate(lines, start=1):
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise BundleError(f"{name}:{n}: not JSON: {exc}") from None
        if not isinstance(data, dict) or not isinstance(data.get("type"), str):
            raise BundleError(f'{name}:{n}: record has no "type"')
        records.append(_Rec(n, data))
    if not records or records[0].data.get("type") != "header":
        raise BundleError(f"{name}: not an evalens bundle (first line is not a header)")
    head = records[0].data
    if head.get("format") not in (FORMAT, LEGACY_FORMAT):
        raise BundleError(f"{name}: not an evalens bundle (format {head.get('format')!r})")
    version = head.get("version")
    if not isinstance(version, int) or version > VERSION:
        raise BundleError(
            f"{name}: bundle version {version!r} is newer than this evalens reads (v{VERSION})",
            fix="uv tool upgrade evalens",
        )
    return records[1:]


def _str(rec: _Rec, key: str, name: str) -> str:
    value = rec.data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise BundleError(f"{name}:{rec.line}: {rec.data['type']} record needs {key!r}")
    return value


class _Rollback(Exception):
    pass


def _validated(rec: _Rec, fname: str, value: object, name: str) -> object:
    f = registry.FIELDS.get(fname)
    if f is None:
        raise BundleError(f"{name}:{rec.line}: unknown field {fname!r}")
    try:
        return f.validate(value)
    except registry.FieldValueError as exc:
        raise BundleError(f"{name}:{rec.line}: {fname}: {exc}") from None


def load(
    conn: db.Connection, lines: Iterable[str], *, name: str = "bundle", dry_run: bool = False
) -> BundleResult:
    """Merge a bundle into the database in one transaction (rolled back under ``dry_run``)."""
    records = parse(lines, name)
    result = BundleResult(dry_run=dry_run)
    try:
        with db.transaction(conn):
            _load(conn, records, name, result)
            if dry_run:
                raise _Rollback
    except _Rollback:
        pass
    except db.IntegrityError as exc:  # pragma: no cover - guarded per record below
        raise ServiceError(f"{name}: rejected by the database: {exc}") from exc
    return result


def _load(conn: db.Connection, records: list[_Rec], name: str, result: BundleResult) -> None:
    by_type: dict[str, list[_Rec]] = {}
    for rec in records:
        by_type.setdefault(str(rec.data["type"]), []).append(rec)
    unknown = set(by_type) - {"manufacturer", "datasheet", "camera", "research_request", "change"}
    if unknown:
        first = by_type[sorted(unknown)[0]][0]
        raise BundleError(f"{name}:{first.line}: unknown record type {first.data['type']!r}")

    for rec in by_type.get("manufacturer", []):
        mname = _str(rec, "name", name)
        kind = str(rec.data.get("kind") or "third_party")
        manufacturers.check_kind(kind)
        found = manufacturers.resolve(conn, mname)
        if found is None:
            found = manufacturers.create_in_tx(conn, mname, kind)
            result.manufacturers_created.append(found.name)
        elif found.kind != kind:
            result.warnings.append(
                f"{name}:{rec.line}: {found.name} is {found.kind} here and {kind} in the bundle;"
                " kept local"
            )
        aliases = rec.data.get("aliases") or []
        if not isinstance(aliases, list):
            raise BundleError(f"{name}:{rec.line}: aliases must be a list")
        for alias in aliases:
            key = db.manufacturer_key(str(alias))
            if not key:
                continue
            owner = manufacturers.resolve(conn, str(alias))
            if owner is None:
                conn.execute(
                    "INSERT INTO manufacturer_alias (alias_key, manufacturer_id) VALUES (?, ?)",
                    (key, found.id),
                )
                result.aliases_added += 1
            elif owner.id != found.id:
                result.warnings.append(
                    f"{name}:{rec.line}: alias {alias!r} belongs to {owner.name} here; kept local"
                )

    ds_map: dict[int, int] = {}
    for rec in by_type.get("datasheet", []):
        ref = rec.data.get("ref")
        if not isinstance(ref, int):
            raise BundleError(f"{name}:{rec.line}: datasheet record needs an integer 'ref'")
        url, sha = rec.data.get("url"), rec.data.get("sha256")
        row = conn.execute(
            "SELECT id FROM datasheet WHERE (?1 IS NOT NULL AND url = ?1)"
            " OR (?1 IS NULL AND ?2 IS NOT NULL AND sha256 = ?2 AND url IS NULL)",
            (url, sha),
        ).fetchone()
        if row is None:
            try:
                cur = conn.execute(
                    f"INSERT INTO datasheet ({', '.join(_DATASHEET_COLUMNS)})"  # noqa: S608
                    f" VALUES ({', '.join('?' for _ in _DATASHEET_COLUMNS)})",
                    [rec.data.get(c) for c in _DATASHEET_COLUMNS],
                )
            except db.IntegrityError as exc:
                raise BundleError(f"{name}:{rec.line}: datasheet rejected: {exc}") from None
            ds_map[ref] = int(cur.lastrowid or 0)
            result.datasheets_added += 1
        else:
            ds_map[ref] = int(row[0])

    def camera_of(rec: _Rec) -> tuple[manufacturers.Manufacturer, str]:
        mfr = manufacturers.resolve(conn, _str(rec, "manufacturer", name))
        if mfr is None:
            raise BundleError(
                f"{name}:{rec.line}: manufacturer {rec.data['manufacturer']!r} has no record"
            )
        return mfr, _str(rec, "model", name)

    def ds_value(rec: _Rec, value: object) -> object:
        if value is None:
            return None
        if not isinstance(value, int) or value not in ds_map:
            raise BundleError(f"{name}:{rec.line}: datasheet ref {value!r} has no record")
        return ds_map[value]

    new_cameras: dict[int, str] = {}  # camera id -> bundle status
    for rec in by_type.get("camera", []):
        mfr, model = camera_of(rec)
        raw_fields = rec.data.get("fields") or {}
        if not isinstance(raw_fields, dict):
            raise BundleError(f"{name}:{rec.line}: fields must be an object")
        values = {k: _validated(rec, k, v, name) for k, v in raw_fields.items()}
        values["datasheet"] = ds_value(rec, rec.data.get("datasheet"))
        values = {k: v for k, v in values.items() if v not in (None, [])}
        ref = cameras.find(conn, mfr.id, model)
        if ref is None:
            camera_id = cameras.insert_in_tx(conn, mfr.id, model)
            try:
                if values:
                    cameras.write_values_unlogged(conn, camera_id, values)  # history follows
            except UsageError as exc:
                raise BundleError(f"{name}:{rec.line}: {exc.message}") from None
            for stamp in ("created_at", "updated_at"):
                if isinstance(rec.data.get(stamp), str):
                    conn.execute(
                        f"UPDATE camera SET {stamp} = ? WHERE id = ?",  # noqa: S608 - fixed names
                        (rec.data[stamp], camera_id),
                    )
            new_cameras[camera_id] = str(rec.data.get("status") or "new")
            result.cameras_added.append(f"{mfr.name} {model}")
        else:
            camera_id = ref.id
            current = cameras.read_values(conn, camera_id)
            fill = {}
            for k, v in values.items():
                if current[k] in (None, []):
                    fill[k] = v
                elif current[k] != v:
                    result.conflicts.append(Conflict(ref.manufacturer, ref.model, k, current[k], v))
            if fill:
                try:
                    result.fields_filled += len(
                        cameras.set_fields_in_tx(conn, camera_id, fill, "import")
                    )
                except UsageError as exc:
                    raise BundleError(f"{name}:{rec.line}: {exc.message}") from None
        cam_aliases = rec.data.get("aliases") or []
        if not isinstance(cam_aliases, list):
            raise BundleError(f"{name}:{rec.line}: aliases must be a list")
        for alias in cam_aliases:
            akey = db.model_key(str(alias))
            if akey and cameras.find(conn, mfr.id, str(alias)) is None:
                conn.execute(
                    "INSERT INTO camera_alias (camera_id, manufacturer_id, alias, alias_key)"
                    " VALUES (?, ?, ?, ?)",
                    (camera_id, mfr.id, str(alias), akey),
                )

    explained: dict[tuple[int, str], object] = {}
    for rec in by_type.get("change", []):
        mfr, model = camera_of(rec)
        ref = cameras.find(conn, mfr.id, model)
        if ref is None:
            raise BundleError(f"{name}:{rec.line}: change for a camera with no record")
        if ref.id not in new_cameras:
            continue  # local history wins for cameras the database already had
        fname = _str(rec, "field", name)
        old, new = rec.data.get("old"), rec.data.get("new")
        if fname == "datasheet":
            old, new = ds_value(rec, old), ds_value(rec, new)
        else:
            old = None if old is None else _validated(rec, fname, old, name)
            new = None if new is None else _validated(rec, fname, new, name)
        actor = str(rec.data.get("actor"))
        if actor not in cameras.ACTORS:
            raise BundleError(f"{name}:{rec.line}: unknown actor {actor!r}")
        reviewed = rec.data.get("reviewed_at")
        if actor == "human" and not reviewed:
            reviewed = rec.data.get("changed_at")
        qv = rec.data.get("quote_verified")
        try:
            conn.execute(
                "INSERT INTO field_change (camera_id, field, old_value, new_value, actor,"
                " changed_at, reviewed_at, source_page, source_quote, quote_verified)"
                " VALUES (?, ?, ?, ?, ?, coalesce(?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),"
                " ?, ?, ?, ?)",
                (
                    ref.id,
                    fname,
                    json.dumps(_empty(fname) if old is None else old),
                    json.dumps(_empty(fname) if new is None else new),
                    actor,
                    rec.data.get("changed_at"),
                    reviewed,
                    rec.data.get("source_page"),
                    rec.data.get("source_quote"),
                    None if qv is None else int(bool(qv)),
                ),
            )
        except db.IntegrityError as exc:
            raise BundleError(
                f"{name}:{rec.line}: change rejected by the database: {exc}"
            ) from None
        explained[(ref.id, fname)] = new
        result.changes_imported += 1

    # A value a new camera arrived with that its history does not explain gets an import row.
    for camera_id in new_cameras:
        for fname, value in cameras.read_values(conn, camera_id).items():
            if value in (None, []):
                continue
            ck = (camera_id, fname)
            if ck in explained and explained[ck] == value:
                continue
            conn.execute(
                "INSERT INTO field_change (camera_id, field, old_value, new_value, actor,"
                " reviewed_at)"
                " VALUES (?, ?, ?, ?, 'import', strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))",
                (
                    camera_id,
                    fname,
                    json.dumps(explained.get(ck, _empty(fname))),
                    json.dumps(value),
                ),
            )

    for rec in by_type.get("research_request", []):
        mfr, model = camera_of(rec)
        ref = cameras.find(conn, mfr.id, model)
        if ref is None or ref.id not in new_cameras:
            continue
        fname = _str(rec, "field", name)
        if fname not in registry.FIELDS:
            raise BundleError(f"{name}:{rec.line}: unknown field {fname!r}")
        cur = conn.execute(
            "INSERT INTO research_request (camera_id, field, note, requested_at)"
            " VALUES (?, ?, ?, coalesce(?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now')))"
            " ON CONFLICT DO NOTHING",
            (ref.id, fname, rec.data.get("note"), rec.data.get("requested_at")),
        )
        result.requests_added += cur.rowcount

    for camera_id, bundle_status in new_cameras.items():
        status.refresh(conn, camera_id, approved=bundle_status == "audited")


_LIST_FIELDS = frozenset(n for n, f in registry.FIELDS.items() if f.type is registry.FieldType.LIST)


def _empty(fname: str) -> object:
    return [] if fname in _LIST_FIELDS else None
