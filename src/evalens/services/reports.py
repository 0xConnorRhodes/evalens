"""The four reports over one shared pipeline.

Pipeline: read the input spreadsheet and validate every flag before any
work (:func:`prepare`); import it implicitly, so unknown models are added
and flagged for research (:func:`collect`); count cameras per row; load
what the database knows about each camera; then build the report's sheets
plus the Assumptions sheet and write the workbook (:func:`run`).

Rows are ordered by count, largest first; equal counts keep the order in
which the spreadsheet first names the camera. A camera still waiting for
research is reported with what is known and marked ``unresearched``.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from evalens import __version__, db
from evalens.services import classify, equivalents, importer, manufacturers, sizing, workbook
from evalens.services.classify import Compatibility
from evalens.services.errors import UsageError

Kind = Literal["bom", "compatibility", "ccq", "equivalents"]
KINDS: tuple[Kind, ...] = ("bom", "compatibility", "ccq", "equivalents")

NOT_FOUND = "NOT FOUND"
UNRESEARCHED = "unresearched"
BLANK = "BLANK"
MISSING_MANUFACTURER = "unknown"
MISSING_MODEL = "(missing model info)"
ALL = "all"
FOLLOW_UP = "evalens research run"
BODY_FONT = 16.0  # report tables are read on screen during calls; the old sheets used 16pt


@dataclass(frozen=True, slots=True)
class Assumption:
    setting: str
    value: str
    source: str


@dataclass(frozen=True, slots=True)
class ReportRequest:
    kind: Kind
    input: Path
    output: Path
    spec: Sequence[str]
    manufacturer_column: str | None = None
    model_column: str | None = None
    count_column: str | None = None
    encoder_mp: float | None = None
    missing_mp: float | None = None
    replace: Sequence[str] = ()
    msrp: bool = True
    encoder_equivalent: str | None = None
    exclude_form_factors: Sequence[str] = ("speaker",)
    assumptions: Sequence[Assumption] = ()


# ------------------------------------------------------------------ results


@dataclass(frozen=True, slots=True)
class Camera:
    """What the reports know about one camera."""

    camera_id: int
    manufacturer: str
    manufacturer_id: int
    model: str
    kind: str
    status: str
    resolution_mp: float | None
    form_factor: str | None
    environment: str | None
    channel_count: int | None
    varifocal: bool | None
    onvif_status: str | None
    onvif_profiles: tuple[str, ...]
    rtsp: bool | None
    hcl_listed: bool
    min_firmware: str | None
    datasheet_url: str | None
    msrp_usd: float | None

    @property
    def unresearched(self) -> bool:
        """Waiting for research: fields are queued for it (status ``research``)."""
        return self.status == "research"

    @property
    def facts(self) -> classify.Facts:
        return classify.Facts(self.hcl_listed, self.onvif_status, self.onvif_profiles, self.rtsp)

    @property
    def spec(self) -> equivalents.Spec:
        return equivalents.Spec(
            self.form_factor,
            self.resolution_mp,
            self.environment,
            self.channel_count,
            self.varifocal,
        )


@dataclass(frozen=True, slots=True)
class Unmatched:
    manufacturer: str
    model: str
    count: int


@dataclass
class Inventory:
    items: list[tuple[Camera, int]]  # count order
    blank: int  # cameras on rows with no manufacturer or model
    unmatched: list[Unmatched]
    import_result: importer.ImportResult


@dataclass(frozen=True, slots=True)
class BomRow:
    manufacturer: str
    model: str
    count: int
    resolution: object
    environment: str
    form_factor: str
    stream_count: int
    stream_units: int
    total_streams: int
    datasheet: str
    research: str


@dataclass(frozen=True, slots=True)
class CompatibilityRow:
    manufacturer: str
    model: str
    count: int
    resolution: object
    environment: str
    form_factor: str
    compatibility: Compatibility
    research: str


@dataclass(frozen=True, slots=True)
class CcqRow:
    manufacturer: str
    model: str
    compatibility: classify.CcqValue
    firmware: str
    count: int
    notes: str


@dataclass(frozen=True, slots=True)
class EquivalentRow:
    manufacturer: str
    model: str
    count: int
    resolution: object
    environment: str
    form_factor: str
    lens_type: str
    verkada_model: str
    verkada_resolution: object
    verkada_msrp: float | None
    research: str


@dataclass
class ReportResult:
    kind: Kind
    output: Path
    sheets: list[workbook.Sheet]
    rows: list[object] = field(default_factory=list)  # the main table's rows
    replaced: list[EquivalentRow] = field(default_factory=list)  # bom --replace
    connectors: sizing.Sizing | None = None
    verkada_counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    unresearched: int = 0
    unmatched_rows: int = 0
    import_result: importer.ImportResult | None = None

    @property
    def follow_up(self) -> str | None:
        return FOLLOW_UP if self.unresearched else None


# ------------------------------------------------------------------ prepare


@dataclass(frozen=True, slots=True)
class Prepared:
    request: ReportRequest
    imported: importer.Prepared
    counts: dict[tuple[int, int], int] | None  # (sheet, row) -> quantity; None counts rows
    count_label: str


def _parse_count(text: str) -> int | None:
    try:
        num = float(text.strip())
    except ValueError:
        return None
    if num < 0 or not num.is_integer():
        return None
    return int(num)


def prepare(req: ReportRequest) -> Prepared:
    """Every check that needs no database: usage errors come before any work."""
    if req.kind not in KINDS:
        raise UsageError(f"unknown report {req.kind!r}; use one of: {', '.join(KINDS)}")
    for name, mp in (("--encoder-mp", req.encoder_mp), ("--missing-mp", req.missing_mp)):
        if mp is not None and not mp > 0:
            raise UsageError(f"{name} must be a positive number of megapixels, got {mp}")
    imported = importer.prepare(
        importer.ImportRequest(
            files=[req.input],
            spec=req.spec,
            research=True,
            manufacturer_column=req.manufacturer_column,
            model_column=req.model_column,
        )
    )
    if not any(sheet.rows for sheet, _, _ in imported.sheets):
        raise UsageError(f"{req.input.name}: no data rows", fix="check the input spreadsheet")
    counts: dict[tuple[int, int], int] | None = None
    label = "rows (one camera per row)"
    if req.count_column:
        counts = {}
        bad: list[str] = []
        for i, (sheet, _, _) in enumerate(imported.sheets):
            col = importer._pick_column(
                sheet, req.count_column, "--count-column", "report.count_column"
            )
            label = f"column {col + 1} ({sheet.headers[col] or 'untitled'})"
            for rownum, cells in sheet.rows:
                if not any(cells):
                    continue
                raw = cells[col] if col < len(cells) else ""
                value = _parse_count(raw)
                if value is None:
                    bad.append(f"row {rownum}: {raw or '(empty)'}")
                else:
                    counts[(i, rownum)] = value
        if bad:
            shown = "; ".join(bad[:10]) + ("; ..." if len(bad) > 10 else "")
            raise UsageError(
                f"{req.input.name}: {len(bad)} invalid quantity value(s) in the count column"
                f" (need whole numbers >= 0): {shown}",
                fix="fix the cells, or pick another column with --count-column",
            )
    return Prepared(req, imported, counts, label)


# ------------------------------------------------------------------ collect


def load_cameras(conn: db.Connection, camera_ids: Sequence[int]) -> dict[int, Camera]:
    out: dict[int, Camera] = {}
    for cid in camera_ids:
        r = conn.execute(
            "SELECT c.*, d.url AS datasheet_url, h.listed AS hcl_listed,"
            " h.min_firmware AS hcl_min_firmware"
            " FROM camera_v AS c"
            " LEFT JOIN datasheet AS d ON d.id = c.datasheet_id"
            " LEFT JOIN camera_hcl AS h ON h.camera_id = c.id"
            " WHERE c.id = ?",
            (cid,),
        ).fetchone()
        profiles = tuple(
            sorted(
                str(p[0])
                for p in conn.execute(
                    "SELECT profile FROM camera_onvif_profile WHERE camera_id = ?", (cid,)
                )
            )
        )
        out[cid] = Camera(
            camera_id=cid,
            manufacturer=str(r["manufacturer_name"]),
            manufacturer_id=int(r["manufacturer_id"]),
            model=str(r["model"]),
            kind=str(r["kind"]),
            status=str(r["status"]),
            resolution_mp=r["resolution_mp"],
            form_factor=r["form_factor"],
            environment=r["environment"],
            channel_count=r["channel_count"],
            varifocal=None if r["varifocal"] is None else bool(r["varifocal"]),
            onvif_status=r["onvif_status"],
            onvif_profiles=profiles,
            rtsp=None if r["rtsp"] is None else bool(r["rtsp"]),
            hcl_listed=bool(r["hcl_listed"]),
            min_firmware=r["hcl_min_firmware"],
            datasheet_url=r["datasheet_url"],
            msrp_usd=r["msrp_usd"],
        )
    return out


def collect(conn: db.Connection, prepared: Prepared) -> Inventory:
    """Import the input implicitly, then count cameras, blank rows, and unmatched rows."""
    trace: list[importer.RowTrace] = []
    result = importer.run(conn, prepared.imported, trace=trace)

    def qty(t: importer.RowTrace) -> int:
        if prepared.counts is None:
            return 1
        return prepared.counts.get((t.sheet, t.row), 0)

    camera_counts: dict[int, int] = {}  # insertion order = first appearance
    ids: dict[tuple[int, str], int] = {}
    blank = 0
    unmatched: dict[tuple[str, str], int] = {}
    for t in trace:
        if t.outcome == "camera" and t.key is not None:
            cid = ids.get(t.key)
            if cid is None:
                mfr_id, model = t.key
                ref = _find_by_key(conn, mfr_id, model)
                cid = ids[t.key] = ref
            camera_counts[cid] = camera_counts.get(cid, 0) + qty(t)
        elif t.outcome == "blank":
            blank += qty(t)
        elif t.outcome in ("near", "unmatched"):
            k = (t.manufacturer_text, t.model_text)
            unmatched[k] = unmatched.get(k, 0) + qty(t)
    cams = load_cameras(conn, list(camera_counts))
    items = [(cams[cid], n) for cid, n in camera_counts.items()]
    items.sort(key=lambda item: -item[1])
    ordered_unmatched = sorted(
        (Unmatched(m, x, n) for (m, x), n in unmatched.items()), key=lambda u: -u.count
    )
    return Inventory(items, blank, ordered_unmatched, result)


def _find_by_key(conn: db.Connection, manufacturer_id: int, key: str) -> int:
    row = conn.execute(
        "SELECT id FROM camera WHERE manufacturer_id = ? AND model_key = ?",
        (manufacturer_id, key),
    ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT camera_id FROM camera_alias WHERE manufacturer_id = ? AND alias_key = ?",
            (manufacturer_id, key),
        ).fetchone()
    if row is None:  # pragma: no cover - the import just created it
        raise UsageError(f"camera {key!r} vanished during the report")
    return int(row[0])


# ------------------------------------------------------------------ display helpers


def resolution_display(mp: float | None) -> object:
    if mp is None:
        return NOT_FOUND
    return int(mp) if float(mp).is_integer() else mp


def lens_type(varifocal: bool | None) -> str:
    if varifocal is None:
        return ""
    return "varifocal" if varifocal else "fixed"


def _research(cam: Camera | None) -> str:
    return UNRESEARCHED if cam is not None and cam.unresearched else ""


def _header(sheet: workbook.Sheet, headers: Sequence[str], start: int = 1) -> None:
    sheet.put_row(1, headers, start=start, bold=True)


def _side_labels(sheet: workbook.Sheet, col: int) -> None:
    for r in range(1, sheet.max_row + 1):
        if sheet.get(r, col) is not None:
            sheet.bold.add((r, col))


# ------------------------------------------------------------------ compatibility


COMPAT_HEADERS = (
    "Manufacturer",
    "Model",
    "Count",
    "Resolution",
    "Environment",
    "Form Factor",
    "Compatibility",
    "Research",
)
GROUP_FILL = {
    classify.Group.KNOWN: "green",
    classify.Group.TESTING: "yellow",
    classify.Group.NOT: "red",
}


def build_compatibility(inv: Inventory) -> tuple[list[CompatibilityRow], workbook.Sheet]:
    rows: list[CompatibilityRow] = []
    for cam, n in inv.items:
        rows.append(
            CompatibilityRow(
                cam.manufacturer,
                cam.model,
                n,
                resolution_display(cam.resolution_mp),
                cam.environment or "",
                cam.form_factor or "",
                classify.classify(cam.facts),
                _research(cam),
            )
        )
    if inv.blank:
        rows.append(
            CompatibilityRow("", BLANK, inv.blank, "", "", "", Compatibility.NOT_COMPATIBLE, "")
        )
    for u in inv.unmatched:
        rows.append(
            CompatibilityRow(
                u.manufacturer, u.model, u.count, "", "", "", Compatibility.NOT_COMPATIBLE, ""
            )
        )
    sheet = workbook.Sheet("Compatibility Report", font_size=BODY_FONT)
    _header(sheet, COMPAT_HEADERS)
    compat_col = COMPAT_HEADERS.index("Compatibility") + 1
    for r, row in enumerate(rows, start=2):
        sheet.put_row(
            r,
            [
                row.manufacturer,
                row.model,
                row.count,
                row.resolution,
                row.environment,
                row.form_factor,
                row.compatibility.value,
                row.research,
            ],
        )
        sheet.fills[(r, compat_col)] = GROUP_FILL[classify.group(row.compatibility)]
    # Summary, one blank column right of the table.
    label_col = len(COMPAT_HEADERS) + 2
    summary: list[tuple[str, int, str | None]] = [
        ("Total models", len(rows), None),
        ("Total cameras", sum(r.count for r in rows), None),
    ]
    for g in classify.Group:
        members = [r for r in rows if classify.group(r.compatibility) is g]
        summary.append((f"{g.value} models", len(members), GROUP_FILL[g]))
        summary.append((f"{g.value} cameras", sum(r.count for r in members), GROUP_FILL[g]))
    for r, (label, value, color) in enumerate(summary, start=1):
        sheet.put(r, label_col, label, bold=True)
        sheet.put(r, label_col + 1, value)
        if color:
            sheet.fills[(r, label_col)] = color
            sheet.fills[(r, label_col + 1)] = color
    return rows, sheet


# ------------------------------------------------------------------ ccq

CCQ_MFR, CCQ_MODEL, CCQ_COMPAT, CCQ_FIRMWARE, CCQ_COUNT, CCQ_NOTES = 1, 2, 4, 5, 7, 8
CCQ_MERGED = ((CCQ_MODEL, CCQ_MODEL + 1), (CCQ_FIRMWARE, CCQ_FIRMWARE + 1))
CCQ_HEADERS = {
    CCQ_MFR: "Manufacturer",
    CCQ_MODEL: "Model",
    CCQ_COMPAT: "Compatibility",
    CCQ_FIRMWARE: "Firmware",
    CCQ_COUNT: "Count",
    CCQ_NOTES: "Additional Notes",
}
CCQ_MERGED_WIDTH = 4.0


def build_ccq(inv: Inventory) -> tuple[list[CcqRow], workbook.Sheet]:
    """Section IV of the CCQ form: rows copy straight into the form.

    Model and Firmware each span two merged columns (B:C, E:F); the
    Compatibility column carries the form's five-value dropdown. Firmware is
    left for the customer's deployed version.
    """
    rows: list[CcqRow] = []
    for cam, n in inv.items:
        notes = cam.datasheet_url or (UNRESEARCHED if cam.unresearched else "")
        rows.append(
            CcqRow(
                cam.manufacturer,
                cam.model,
                classify.ccq_value(classify.classify(cam.facts)),
                "",
                n,
                notes,
            )
        )
    for u in inv.unmatched:
        rows.append(
            CcqRow(
                u.manufacturer,
                u.model,
                classify.ccq_value(classify.classify(None)),
                "",
                u.count,
                "",
            )
        )
    if inv.blank:
        rows.append(
            CcqRow("", BLANK, classify.ccq_value(classify.classify(None)), "", inv.blank, "")
        )
    sheet = workbook.Sheet("CCQ Inventory")

    def place(r: int, values: dict[int, object], bold: bool = False) -> None:
        for col, value in values.items():
            sheet.put(r, col, value, bold=bold)
        for start, end in CCQ_MERGED:
            sheet.merges.append((r, start, r, end))

    place(1, dict(CCQ_HEADERS), bold=True)
    for r, row in enumerate(rows, start=2):
        place(
            r,
            {
                CCQ_MFR: row.manufacturer,
                CCQ_MODEL: row.model,
                CCQ_COMPAT: row.compatibility.value,
                CCQ_FIRMWARE: row.firmware,
                CCQ_COUNT: row.count,
                CCQ_NOTES: row.notes,
            },
        )
        if row.notes.startswith(("http://", "https://")):
            sheet.links[(r, CCQ_NOTES)] = row.notes
    if rows:
        letter = "D"
        sheet.dropdowns.append((classify.CCQ_OPTIONS, f"{letter}2:{letter}{len(rows) + 1}"))
    for _, end in CCQ_MERGED:
        sheet.widths[end] = CCQ_MERGED_WIDTH
    return rows, sheet


# ------------------------------------------------------------------ equivalents

EQUIV_HEADERS = (
    "Manufacturer",
    "Model",
    "Count",
    "Resolution",
    "Environment",
    "Form Factor",
    "Lens Type",
    "Verkada Equivalent",
    "Verkada Resolution",
)
MSRP_HEADER = "Verkada MSRP (USD)"


def build_equivalents(
    inv: Inventory, candidates: list[equivalents.Candidate], msrp: bool
) -> tuple[list[EquivalentRow], workbook.Sheet, list[str]]:
    rows: list[EquivalentRow] = []
    unmapped: list[str] = []
    for cam, n in inv.items:
        match = equivalents.match(cam.spec, candidates)
        if match is None and not cam.unresearched:
            unmapped.append(
                f"{cam.manufacturer} {cam.model}"
                f" ({resolution_display(cam.resolution_mp)}, {cam.form_factor or ''})"
            )
        rows.append(
            EquivalentRow(
                cam.manufacturer,
                cam.model,
                n,
                resolution_display(cam.resolution_mp),
                cam.environment or "",
                cam.form_factor or "",
                lens_type(cam.varifocal),
                match.model if match else "",
                resolution_display(match.spec.resolution_mp) if match else "",
                match.msrp_usd if match else None,
                _research(cam),
            )
        )
    headers = [*EQUIV_HEADERS, *([MSRP_HEADER] if msrp else []), "Research"]
    sheet = workbook.Sheet("Equivalents Report", font_size=BODY_FONT)
    _header(sheet, headers)
    for r, row in enumerate(rows, start=2):
        values: list[object] = [
            row.manufacturer,
            row.model,
            row.count,
            row.resolution,
            row.environment,
            row.form_factor,
            row.lens_type,
            row.verkada_model,
            row.verkada_resolution,
        ]
        if msrp:
            values.append(row.verkada_msrp)
        values.append(row.research)
        sheet.put_row(r, values)
    return rows, sheet, unmapped


# ------------------------------------------------------------------ bom

BOM_HEADERS = (
    "Manufacturer",
    "Model",
    "Count",
    "Resolution",
    "Environment",
    "Form Factor",
    "Stream Count",
    "Stream Units",
    "Total Streams",
    "Datasheet",
    "Research",
)
REPLACE_HEADERS = (
    "Manufacturer",
    "Model",
    "Count",
    "Resolution",
    "Environment",
    "Form Factor",
    "Verkada Equivalent",
)


@dataclass(frozen=True, slots=True)
class _BomItem:
    cam: Camera | None  # None: the --missing-mp stand-in for rows with no model
    count: int


def _resolve_replace(conn: db.Connection, names: Sequence[str]) -> tuple[bool, set[int]]:
    wanted = [p.strip() for raw in names for p in raw.split(",") if p.strip()]
    if any(w.casefold() == ALL for w in wanted):
        if len(wanted) > 1:
            raise UsageError("--replace all cannot be combined with manufacturer names")
        return True, set()
    ids: set[int] = set()
    for name in wanted:
        found = manufacturers.resolve(conn, name)
        if found is None:
            near = manufacturers.near_match(conn, name)
            raise UsageError(
                f"--replace: unknown manufacturer {name!r}"
                + (f"; did you mean {near.name!r}?" if near else ""),
                fix="evalens manufacturer list",
            )
        ids.add(found.id)
    return False, ids


def build_bom(
    conn: db.Connection,
    req: ReportRequest,
    inv: Inventory,
    candidates: list[equivalents.Candidate],
    replace_all: bool,
    replace_ids: set[int],
) -> tuple[ReportResult, list[workbook.Sheet]]:
    result = ReportResult("bom", req.output, [])
    excluded = {f.casefold() for f in req.exclude_form_factors}
    items = [_BomItem(cam, n) for cam, n in inv.items]
    if inv.blank and req.missing_mp is not None:
        items.append(_BomItem(None, inv.blank))
        items.sort(key=lambda i: -i.count)

    encoder_model = (req.encoder_equivalent or "").strip()
    encoder_candidate = None
    if encoder_model:
        row = conn.execute(
            "SELECT c.msrp_usd, c.resolution_mp FROM camera_v AS c"
            " WHERE c.kind = 'verkada' AND c.model_key = ?",
            (db.model_key(encoder_model),),
        ).fetchone()
        encoder_candidate = (row["msrp_usd"], row["resolution_mp"]) if row else (None, None)

    cc_rows: list[BomRow] = []
    repl_rows: list[EquivalentRow] = []
    verkada_counts: dict[str, int] = {}
    verkada_msrp: dict[str, float | None] = {}
    unmapped: list[str] = []
    no_specs: list[str] = []
    no_channels: list[str] = []
    omitted: list[str] = []
    has_encoders = False

    for item in items:
        cam = item.cam
        if cam is None:
            mfr, model = MISSING_MANUFACTURER, MISSING_MODEL
            mp: float | None = req.missing_mp
            ff, env, channels, datasheet, research = "unknown", "", 1, "", ""
            spec = equivalents.Spec("unknown", mp)
            mfr_id: int | None = None
        else:
            mfr, model, mfr_id = cam.manufacturer, cam.model, cam.manufacturer_id
            mp, ff, env = cam.resolution_mp, cam.form_factor or "", cam.environment or ""
            datasheet, research = cam.datasheet_url or "", _research(cam)
            pairs = (("resolution", mp), ("form_factor", cam.form_factor))
            missing = [n for n, v in pairs if v is None]
            if missing and not cam.unresearched:
                no_specs.append(f"{mfr} {model}: missing {', '.join(missing)}")
            if cam.channel_count is None:
                channels = 1
                no_channels.append(f"{mfr} {model}")
            else:
                channels = cam.channel_count
            spec = cam.spec
        is_encoder = "encoder" in ff.casefold()
        if is_encoder:
            has_encoders = True
            if req.encoder_mp is not None:
                mp = req.encoder_mp
                spec = equivalents.Spec(
                    spec.form_factor, mp, spec.environment, spec.channel_count, spec.varifocal
                )
        resolution = resolution_display(mp)
        units = sizing.stream_units(mp)

        if replace_all or (mfr_id is not None and mfr_id in replace_ids):
            if is_encoder and encoder_model:
                vk_model: str = encoder_model
                vk_msrp, vk_mp = encoder_candidate or (None, None)
            else:
                match = equivalents.match(spec, candidates)
                vk_model = match.model if match else ""
                vk_msrp = match.msrp_usd if match else None
                vk_mp = match.spec.resolution_mp if match else None
            if vk_model:
                verkada_counts[vk_model] = verkada_counts.get(vk_model, 0) + item.count
                verkada_msrp[vk_model] = vk_msrp
            elif not research:
                unmapped.append(f"{mfr} {model} ({resolution}, {ff})")
            repl_rows.append(
                EquivalentRow(
                    mfr,
                    model,
                    item.count,
                    resolution,
                    env,
                    ff,
                    lens_type(spec.varifocal),
                    vk_model,
                    resolution_display(vk_mp) if vk_model and vk_mp else "",
                    vk_msrp,
                    research,
                )
            )
            continue
        if ff.casefold() in excluded:
            omitted.append(f"{mfr} {model}")
            continue
        cc_rows.append(
            BomRow(
                mfr,
                model,
                item.count,
                resolution,
                env,
                ff,
                channels,
                units,
                item.count * channels,
                datasheet,
                research,
            )
        )

    sheets: list[workbook.Sheet] = []
    if not replace_all:
        cc = workbook.Sheet("CC Cameras", font_size=BODY_FONT)
        _header(cc, BOM_HEADERS)
        for r, row in enumerate(cc_rows, start=2):
            cc.put_row(
                r,
                [
                    row.manufacturer,
                    row.model,
                    row.count,
                    row.resolution,
                    row.environment,
                    row.form_factor,
                    row.stream_count,
                    row.stream_units,
                    row.total_streams,
                    row.datasheet,
                    row.research,
                ],
            )
            if row.datasheet:
                cc.links[(r, BOM_HEADERS.index("Datasheet") + 1)] = row.datasheet
        if cc_rows:
            sized = sizing.size([(r.total_streams, r.stream_units) for r in cc_rows])
            result.connectors = sized
            col = len(BOM_HEADERS) + 2
            lines: list[tuple[str, object]] = [
                ("CC Bom", None),
                ("Camera Licenses", sized.camera_licenses),
            ]
            lines += [(u.sku, sized.counts[u.sku]) for u in sizing.UNITS if sized.counts[u.sku]]
            lines.append(("Leftover Stream Units", sized.leftover_stream_units))
            for r, (label, value) in enumerate(lines, start=1):
                cc.put(r, col, label)
                cc.put(r, col + 1, value)
            _side_labels(cc, col)
        sheets.append(cc)
    if replace_all or replace_ids:
        headers = [*REPLACE_HEADERS, *([MSRP_HEADER] if req.msrp else []), "Research"]
        vk = workbook.Sheet("Verkada Equivalents", font_size=BODY_FONT)
        _header(vk, headers)
        for r, row in enumerate(repl_rows, start=2):
            values: list[object] = [
                row.manufacturer,
                row.model,
                row.count,
                row.resolution,
                row.environment,
                row.form_factor,
                row.verkada_model,
            ]
            if req.msrp:
                values.append(row.verkada_msrp)
            values.append(row.research)
            vk.put_row(r, values)
        col = len(headers) + 2
        side = ["Verkada Model", "Count", *(["MSRP (USD)"] if req.msrp else [])]
        vk.put_row(1, side, start=col, bold=True)
        ordered = sorted(verkada_counts.items(), key=lambda kv: -kv[1])
        for r, (m, n) in enumerate(ordered, start=2):
            vk.put_row(r, [m, n, *([verkada_msrp.get(m)] if req.msrp else [])], start=col)
        sheets.append(vk)

    result.rows = list(cc_rows)
    result.replaced = repl_rows
    result.verkada_counts = dict(sorted(verkada_counts.items(), key=lambda kv: -kv[1]))
    if unmapped:
        result.warnings.append("no Verkada equivalent for: " + "; ".join(unmapped))
    if no_specs:
        result.warnings.append(
            "specs missing (camera known but incomplete): " + "; ".join(no_specs)
        )
    if no_channels:
        result.warnings.append(
            f"channel count unknown for {len(no_channels)} model(s), counted as 1 stream each: "
            + "; ".join(no_channels)
        )
    if omitted:
        result.warnings.append(
            "left off the CC sheet (excluded form factor, report.exclude_form_factors): "
            + "; ".join(sorted(set(omitted)))
        )
    if has_encoders and req.encoder_mp is None:
        result.warnings.append(
            "encoders present but --encoder-mp not set: encoder resolutions use database values"
        )
    if inv.blank and req.missing_mp is None:
        result.warnings.append(
            f"{inv.blank} camera(s) on rows with no model were left out;"
            " --missing-mp MP includes them at an assumed resolution"
        )
    return result, sheets


# ------------------------------------------------------------------ assumptions


def assumptions_sheet(
    req: ReportRequest, prepared: Prepared, inv: Inventory, hcl_line: str
) -> workbook.Sheet:
    sheet = workbook.Sheet("Assumptions")
    _header(sheet, ("Setting", "Value", "Source"))
    rows: list[tuple[str, str, str]] = [
        ("report", req.kind, "command"),
        ("input", str(req.input), "command"),
        ("counting", prepared.count_label, "report.count_column"),
    ]
    rows += [(a.setting, a.value, a.source) for a in req.assumptions]
    rows += [
        ("hcl", hcl_line, "hcl_sync"),
        ("rows read", str(inv.import_result.rows), "input"),
        ("cameras on rows with no model", str(inv.blank), "input"),
        ("unmatched rows", str(sum(u.count for u in inv.unmatched)), "input"),
        (
            "unresearched models",
            str(sum(1 for c, _ in inv.items if c.unresearched)),
            "database",
        ),
        ("generated", datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"), f"evalens {__version__}"),
    ]
    for r, row in enumerate(rows, start=2):
        sheet.put_row(r, row)
    return sheet


# ------------------------------------------------------------------ run


def resolve_replace(conn: db.Connection, req: ReportRequest) -> tuple[bool, set[int]]:
    """Validate ``--replace`` names (a usage error before any import work)."""
    if req.kind != "bom" or not req.replace:
        return False, set()
    return _resolve_replace(conn, req.replace)


def run(conn: db.Connection, prepared: Prepared, hcl_line: str = "never synced") -> ReportResult:
    req = prepared.request
    replace_all, replace_ids = resolve_replace(conn, req)
    inv = collect(conn, prepared)
    candidates = equivalents.load_candidates(conn) if req.kind in ("bom", "equivalents") else []
    if req.kind == "compatibility":
        rows, sheet = build_compatibility(inv)
        result = ReportResult(req.kind, req.output, [sheet], list(rows))
    elif req.kind == "ccq":
        ccq_rows, sheet = build_ccq(inv)
        result = ReportResult(req.kind, req.output, [sheet], list(ccq_rows))
    elif req.kind == "equivalents":
        eq_rows, sheet, unmapped = build_equivalents(inv, candidates, req.msrp)
        result = ReportResult(req.kind, req.output, [sheet], list(eq_rows))
        if unmapped:
            result.warnings.append("no Verkada equivalent for: " + "; ".join(unmapped))
        if not candidates:
            result.warnings.append(
                "no Verkada cameras are marked latest; equivalents are blank"
                " (fix: evalens research verkada, or evalens camera set Verkada MODEL"
                " --set latest=yes)"
            )
    else:
        result, sheets = build_bom(conn, req, inv, candidates, replace_all, replace_ids)
        result.sheets = sheets
        if (replace_all or replace_ids) and not candidates:
            result.warnings.append("no Verkada cameras are marked latest; equivalents are blank")
    result.sheets.append(assumptions_sheet(req, prepared, inv, hcl_line))
    result.import_result = inv.import_result
    result.unresearched = sum(1 for c, _ in inv.items if c.unresearched)
    result.unmatched_rows = len(inv.import_result.near_matches) + len(inv.import_result.unmatched)
    workbook.write(result.sheets, req.output)
    return result


def default_output(input_path: Path, kind: Kind) -> Path:
    """``<input-stem>.<report>.xlsx`` beside the input."""
    return input_path.with_name(f"{input_path.stem}.{kind}.xlsx")
