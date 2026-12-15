"""Spreadsheet import: models in, cameras and research flags out.

No prompts, ever: the manufacturer and model columns come from flags or
config, or are auto-detected from the header row; when they cannot be found
the import stops before any work with a usage error naming the flag and the
config key. Unknown manufacturers are created (and listed); a spelling that
is a near match of a known manufacturer skips its rows with the suggestion
instead, since that is almost always a typo. Importing the same sheet twice
changes nothing the second time.
"""

import csv
import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from evalens import db
from evalens.services import cameras, manufacturers, research
from evalens.services.errors import ServiceError, UsageError

RULES_FILE = Path(__file__).resolve().parent.parent / "seeds" / "import_rules.toml"
SPREADSHEET_SUFFIXES = (".xlsx", ".xlsm", ".csv")

_MFR_HEADERS = {
    "manufacturer",
    "manufacturername",
    "cameramanufacturer",
    "devicemanufacturer",
    "mfr",
    "mfg",
    "make",
    "vendor",
    "brand",
}
_MODEL_HEADERS = {
    "model",
    "modelname",
    "modelnumber",
    "modelno",
    "cameramodel",
    "devicemodel",
    "productmodel",
    "hardwaremodel",
}


@dataclass(frozen=True, slots=True)
class Rules:
    suffixes: tuple[str, ...]
    generic_names: frozenset[str]


def load_rules(path: Path = RULES_FILE) -> Rules:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    suffixes = tuple(sorted({str(s) for s in data.get("suffixes", [])}, key=len, reverse=True))
    generic = frozenset(" ".join(str(g).split()).casefold() for g in data.get("generic_names", []))
    return Rules(suffixes, generic)


@dataclass(frozen=True, slots=True)
class ImportRequest:
    files: Sequence[Path]
    spec: Sequence[str]
    research: bool = True
    dry_run: bool = False
    manufacturer_column: str | None = None
    model_column: str | None = None


@dataclass(frozen=True, slots=True)
class RowNote:
    file: str
    row: int
    value: str
    suggestion: str | None = None


@dataclass(frozen=True, slots=True)
class CameraOutcome:
    manufacturer: str
    model: str
    added: bool
    flagged: list[str]


@dataclass
class ImportResult:
    dry_run: bool
    files: list[str] = field(default_factory=list)
    rows: int = 0
    cameras: list[CameraOutcome] = field(default_factory=list)
    manufacturers_created: list[str] = field(default_factory=list)
    near_matches: list[RowNote] = field(default_factory=list)
    generic_skipped: list[RowNote] = field(default_factory=list)
    unmatched: list[RowNote] = field(default_factory=list)  # no model could be separated
    blank_rows: int = 0
    requests_added: int = 0

    @property
    def added(self) -> list[CameraOutcome]:
        return [c for c in self.cameras if c.added]

    @property
    def flagged(self) -> list[CameraOutcome]:
        return [c for c in self.cameras if c.flagged]

    @property
    def changed(self) -> bool:
        return bool(self.added or self.requests_added or self.manufacturers_created)


@dataclass(frozen=True, slots=True)
class RowTrace:
    """What one spreadsheet row became (reports count cameras through these).

    ``outcome`` is ``camera`` (``key`` is the natural key), ``blank`` (no
    manufacturer or model), ``near`` (manufacturer looks like a typo),
    ``unmatched`` (no model could be separated), or ``generic``.
    """

    sheet: int
    row: int
    outcome: str
    key: tuple[int, str] | None = None
    manufacturer_text: str = ""
    model_text: str = ""


@dataclass(frozen=True, slots=True)
class Sheet:
    path: Path
    headers: list[str]
    rows: list[tuple[int, list[str]]]  # (1-based spreadsheet row number, cells)


# ------------------------------------------------------------------ reading


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return " ".join(str(value).split())


def read_sheet(path: Path) -> Sheet:
    """The first sheet of an .xlsx or a .csv: header row plus data rows."""
    if not path.is_file():
        raise UsageError(f"no such file: {path}")
    suffix = path.suffix.lower()
    raw: list[list[str]]
    if suffix in (".xlsx", ".xlsm"):
        import openpyxl  # heavy: imported only when a spreadsheet is read

        try:
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        except Exception as exc:
            raise ServiceError(f"cannot read {path}: {type(exc).__name__}: {exc}") from exc
        try:
            ws = wb.worksheets[0]
            raw = [[_cell(v) for v in row] for row in ws.iter_rows(values_only=True)]
        finally:
            wb.close()
    elif suffix == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as fh:
            raw = [[_cell(v) for v in row] for row in csv.reader(fh)]
    else:
        raise UsageError(
            f"{path.name}: unsupported file type {suffix or '(none)'}; use .xlsx or .csv",
            fix="for an export bundle use: evalens import --bundle FILE",
        )
    numbered = [(i + 1, r) for i, r in enumerate(raw)]
    while numbered and not any(numbered[0][1]):
        numbered.pop(0)
    if not numbered:
        return Sheet(path, [], [])
    (_, headers), *rows = numbered
    return Sheet(path, headers, rows)


def _norm_header(text: str) -> str:
    return re.sub(r"[^0-9a-z]", "", text.casefold())


def _pick_column(sheet: Sheet, spec: str, flag: str, key: str) -> int:
    spec = spec.strip()
    if spec.isdigit():
        index = int(spec) - 1
        if 0 <= index < len(sheet.headers):
            return index
        raise UsageError(
            f"{sheet.path.name}: column {spec} is out of range (1-{len(sheet.headers)})",
            fix=f"pass {flag} NAME|N or set {key}",
        )
    for i, h in enumerate(sheet.headers):
        if _norm_header(h) == _norm_header(spec):
            return i
    raise UsageError(
        f"{sheet.path.name}: no column named {spec!r} (headers: {', '.join(sheet.headers)})",
        fix=f"pass {flag} NAME|N or set {key}",
    )


def _detect(sheet: Sheet, wanted: set[str]) -> int | None:
    for i, h in enumerate(sheet.headers):
        if _norm_header(h) in wanted:
            return i
    return None


def columns(sheet: Sheet, mfr_spec: str | None, model_spec: str | None) -> tuple[int | None, int]:
    """(manufacturer column or None for a combined column, model column)."""
    model = (
        _pick_column(sheet, model_spec, "--model-column", "import.model_column")
        if model_spec
        else _detect(sheet, _MODEL_HEADERS)
    )
    mfr = (
        _pick_column(sheet, mfr_spec, "--manufacturer-column", "import.manufacturer_column")
        if mfr_spec
        else _detect(sheet, _MFR_HEADERS)
    )
    if model is None:
        raise UsageError(
            f"{sheet.path.name}: cannot find the model column"
            f" (headers: {', '.join(h or '(blank)' for h in sheet.headers) or 'none'})",
            fix="pass --model-column NAME|N (or set import.model_column);"
            " add --manufacturer-column when the manufacturer is in its own column",
        )
    if mfr == model:
        mfr = None
    return mfr, model


# ------------------------------------------------------------------ cleaning


def strip_suffixes(model: str, rules: Rules) -> str:
    """Remove trailing description phrases at a word boundary, longest first, repeatedly."""
    text = model.strip()
    changed = True
    while changed and text:
        changed = False
        low = text.casefold()
        for s in rules.suffixes:
            if low.endswith(s.casefold()):
                cut = len(text) - len(s)
                if cut > 0 and (text[cut - 1].isspace() or not s[0].isalnum()):
                    text = text[:cut].rstrip(" -,")
                    changed = True
                    break
    return text


def split_manufacturer(
    conn: db.Connection, text: str
) -> tuple[manufacturers.Manufacturer | None, str]:
    """Longest leading run of words that resolves to a manufacturer, and the rest."""
    words = text.split()
    for n in range(len(words), 0, -1):
        found = manufacturers.resolve(conn, " ".join(words[:n]))
        if found is not None:
            return found, " ".join(words[n:])
    return None, text


# ------------------------------------------------------------------ import


class _Rollback(Exception):
    pass


@dataclass
class _Pending:
    created: dict[str, manufacturers.Manufacturer] = field(default_factory=dict)


def _manufacturer_for(
    conn: db.Connection,
    name: str,
    pending: _Pending,
    result: ImportResult,
    note: RowNote,
) -> manufacturers.Manufacturer | None:
    found = manufacturers.resolve(conn, name)
    if found is not None:
        return found
    key = db.manufacturer_key(name)
    if key in pending.created:
        return pending.created[key]
    near = manufacturers.near_match(conn, name)
    if near is not None:
        result.near_matches.append(RowNote(note.file, note.row, name, near.name))
        return None
    created = manufacturers.create_in_tx(conn, name, "third_party")
    pending.created[key] = created
    result.manufacturers_created.append(created.name)
    return created


def plan_rows(
    conn: db.Connection,
    sheet: Sheet,
    mfr_col: int | None,
    model_col: int,
    rules: Rules,
    result: ImportResult,
    pending: _Pending,
    trace: list[RowTrace] | None = None,
    sheet_index: int = 0,
) -> dict[tuple[int, str], tuple[manufacturers.Manufacturer, str]]:
    """Resolve each row to (manufacturer, model); returns unique cameras by natural key.

    With ``trace``, one :class:`RowTrace` per non-empty row is appended.
    """
    out: dict[tuple[int, str], tuple[manufacturers.Manufacturer, str]] = {}
    name = sheet.path.name
    for rownum, cells in sheet.rows:

        def cell(i: int | None, cells: list[str] = cells) -> str:
            return cells[i] if i is not None and i < len(cells) else ""

        model_text = cell(model_col)
        mfr_text = cell(mfr_col)

        def mark(
            outcome: str,
            key: tuple[int, str] | None = None,
            r: int = rownum,
            m: str = mfr_text,
            x: str = model_text,
        ) -> None:
            if trace is not None:
                trace.append(RowTrace(sheet_index, r, outcome, key, m, x))

        if not model_text or (mfr_col is not None and not mfr_text):
            if any(cells):
                result.blank_rows += 1
                mark("blank")
            continue
        result.rows += 1
        note = RowNote(name, rownum, model_text)
        mfr: manufacturers.Manufacturer | None
        if mfr_col is None:
            mfr, model = split_manufacturer(conn, model_text)
            if mfr is None:
                first, _, rest = model_text.partition(" ")
                if not rest.strip():
                    result.unmatched.append(note)
                    mark("unmatched")
                    continue
                mfr = _manufacturer_for(conn, first, pending, result, note)
                model = rest
        else:
            mfr = _manufacturer_for(conn, mfr_text, pending, result, note)
            if mfr is not None:
                prefix_mfr, rest = split_manufacturer(conn, model_text)
                model = (
                    rest
                    if prefix_mfr is not None and prefix_mfr.id == mfr.id and rest
                    else model_text
                )
            else:
                model = model_text
        if mfr is None:
            mark("near")
            continue
        if not model.strip():
            result.unmatched.append(note)
            mark("unmatched")
            continue
        model = strip_suffixes(model, rules)
        if not model:
            result.generic_skipped.append(note)
            mark("generic")
            continue
        if " ".join(model.split()).casefold() in rules.generic_names:
            result.generic_skipped.append(RowNote(name, rownum, model))
            mark("generic")
            continue
        key = (mfr.id, db.model_key(model))
        out.setdefault(key, (mfr, model))
        mark("camera", key)
    return out


@dataclass(frozen=True, slots=True)
class Prepared:
    """A validated import: sheets read, columns found, research fields checked."""

    request: ImportRequest
    spec: list[str]
    sheets: list[tuple[Sheet, int | None, int]]  # (sheet, manufacturer column, model column)
    files: list[str]


def prepare(req: ImportRequest) -> Prepared:
    """Every check that needs no database, so usage errors come before any work."""
    if not req.files:
        raise UsageError("no input files", fix="evalens import FILE...")
    spec = research.check_fields(req.spec) if req.research else []
    sheets = [read_sheet(Path(p)) for p in req.files]
    laid_out = [
        (s, *columns(s, req.manufacturer_column, req.model_column)) for s in sheets if s.headers
    ]
    return Prepared(req, spec, laid_out, [str(s.path) for s in sheets])


def run(
    conn: db.Connection,
    req: ImportRequest | Prepared,
    rules: Rules | None = None,
    trace: list[RowTrace] | None = None,
) -> ImportResult:
    """Import spreadsheets in one transaction (rolled back under ``dry_run``).

    With ``trace``, records what every row became (see :class:`RowTrace`).
    """
    prepared = req if isinstance(req, Prepared) else prepare(req)
    rules = rules or load_rules()
    spec = prepared.spec
    result = ImportResult(dry_run=prepared.request.dry_run, files=prepared.files)
    try:
        with db.transaction(conn):
            pending = _Pending()
            wanted: dict[tuple[int, str], tuple[manufacturers.Manufacturer, str]] = {}
            for i, (sheet, mcol, xcol) in enumerate(prepared.sheets):
                planned = plan_rows(conn, sheet, mcol, xcol, rules, result, pending, trace, i)
                for k, v in planned.items():
                    wanted.setdefault(k, v)
            ordered = sorted(
                wanted.values(), key=lambda v: (v[0].name.casefold(), db.model_key(v[1]))
            )
            for mfr, model in ordered:
                ref = cameras.find(conn, mfr.id, model)
                added = ref is None
                camera_id = cameras.insert_in_tx(conn, mfr.id, model) if ref is None else ref.id
                flagged: list[str] = []
                if spec:
                    before = _requested(conn, camera_id)
                    result.requests_added += research.request_in_tx(
                        conn, camera_id, spec, only_missing=True
                    )
                    flagged = sorted(_requested(conn, camera_id) - before)
                display = ref.model if ref is not None else " ".join(model.split())
                result.cameras.append(CameraOutcome(mfr.name, display, added, flagged))
            if prepared.request.dry_run:
                raise _Rollback
    except _Rollback:
        pass
    return result


def _requested(conn: db.Connection, camera_id: int) -> set[str]:
    return {
        str(r[0])
        for r in conn.execute(
            "SELECT field FROM research_request WHERE camera_id = ?", (camera_id,)
        )
    }


def models_in(
    conn: db.Connection, files: Sequence[Path], mfr_spec: str | None, model_spec: str | None
) -> list[int]:
    """Ids of existing cameras named in the spreadsheets (``camera list --input``). Read-only."""
    rules = load_rules()
    result = ImportResult(dry_run=True)
    ids: list[int] = []
    try:
        with db.transaction(conn):
            pending = _Pending()
            for p in files:
                sheet = read_sheet(Path(p))
                if not sheet.headers:
                    continue
                mcol, xcol = columns(sheet, mfr_spec, model_spec)
                for mfr, model in plan_rows(
                    conn, sheet, mcol, xcol, rules, result, pending
                ).values():
                    ref = cameras.find(conn, mfr.id, model)
                    if ref is not None and ref.id not in ids:
                        ids.append(ref.id)
            raise _Rollback
    except _Rollback:
        pass
    return ids
