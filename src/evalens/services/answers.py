"""Answer-product records: what an outside research product returned, and
whether its evidence checks out.

An answer-product run (``--runner answer``) asks Parallel Task or Exa
Agent for a camera's fields in one structured request. This module stores
the raw response and every returned value with its provenance
(:func:`store_response`, :func:`store_fields`), then runs the verification
pass as a separate step (:func:`verify`): for each value, fetch the cited
datasheet through the normal datasheet cache, extract its text page by
page, and search the pages for the provenance excerpt. Each value ends
``verified`` (with the page the excerpt was found on), ``unverified``
(a document was fetched and searched and the excerpt is not in it), or
``unverifiable`` (its sources could not be searched at all: every fetch
failed, or there is no excerpt or no cited source). Values are kept
either way; grading splits the three.

Only verified values reach the camera record (:func:`apply_verified`), as
pending agent changes with the page and excerpt as evidence, so the
review queue keeps its evidence rule. The full answer record, verified or
not, stays in ``answer_field`` for grading and export.
"""

import json
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dc_field
from pathlib import Path
from typing import Any

from evalens import db
from evalens.services import cameras, datasheets, fetching
from evalens.services import fields as registry
from evalens.services.cameras import Evidence
from evalens.services.errors import ServiceError

PRODUCTS = ("parallel-task", "exa-agent")
#: Wait between the first fetch attempt and the one retry the verification
#: pass makes for a cited URL that failed.
RETRY_DELAY_S = 2.0
#: Excerpts shorter than this (after normalization) are too weak to verify.
MIN_EXCERPT_CHARS = 4
_ELLIPSIS = re.compile(r"\.{3,}|\u2026")
_NONALNUM = re.compile(r"[^a-z0-9]+")
#: Token-window matching: a segment verifies when its tokens all appear
#: within this many consecutive page tokens (order and spacing ignored).
TOKEN_WINDOW = 60
#: Tiers find_excerpt reports, strongest first. The note names the tier
#: for every tier weaker than exact spacing.
TIER_NOTES = {
    "ignoring_whitespace": "matched ignoring whitespace",
    "ignoring_punctuation": "matched ignoring punctuation",
    "token_window": "matched by token window",
}
_TRANSLATE = str.maketrans(
    {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u00d7": "x",
        "\u00a0": " ",
    }
)


@dataclass(frozen=True, slots=True)
class AnswerValue:
    """One field as an answer product returned it."""

    field: str
    value: object
    valid: bool
    provenance: dict[str, Any] = dc_field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FieldVerification:
    field: str
    status: str  # 'verified', 'unverified', or 'unverifiable'
    url: str | None = None
    datasheet_id: int | None = None
    page: int | None = None
    excerpt: str | None = None
    note: str | None = None


@dataclass
class VerifyReport:
    fields: list[FieldVerification] = dc_field(default_factory=list)
    fetched: dict[str, str] = dc_field(default_factory=dict)  # url -> 'ok' or the error

    @property
    def verified(self) -> int:
        return sum(1 for f in self.fields if f.status == "verified")


@dataclass(frozen=True, slots=True)
class AnswerRow:
    run_id: int
    camera_id: int
    manufacturer: str
    model: str
    field: str
    value: object
    valid: bool
    provenance: dict[str, Any]
    verification: str
    verified_url: str | None
    verified_page: int | None
    verified_excerpt: str | None
    verification_note: str | None


# ------------------------------------------------------------------ vocabulary


def lookup_values(conn: db.Connection, table: str) -> list[str]:
    """The current values of a lookup table (form factors grow by migration)."""
    if table not in ("form_factor",):
        raise ValueError(f"not a lookup table: {table}")
    return [str(r[0]) for r in conn.execute(f"SELECT name FROM {table} ORDER BY name")]  # noqa: S608


def onvif_profile_codes(conn: db.Connection) -> list[str]:
    return [str(r[0]) for r in conn.execute("SELECT code FROM onvif_profile ORDER BY code")]


def normalize_value(name: str, raw: object) -> tuple[object, bool]:
    """``(value, valid)``: the registry-canonical value, or the raw one if it fails."""
    if raw is None:
        return None, True
    try:
        value = registry.get(name).validate(raw)
    except (registry.FieldValueError, TypeError, ValueError):
        return raw, False
    if isinstance(value, list) and not value:
        return None, True
    return value, True


# ------------------------------------------------------------------ storage


def store_response(
    conn: db.Connection,
    run_id: int,
    camera_id: int,
    *,
    product: str,
    provider_run_id: str | None,
    status: str,
    request: Mapping[str, Any],
    response: Mapping[str, Any] | None,
    cost_usd: float | None,
    cost_source: str | None,
    latency_s: float | None,
    error: str | None = None,
) -> None:
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO answer_response (run_id, camera_id, product, provider_run_id, status,"
            " request, response, cost_usd, cost_source, latency_s, error)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (run_id, camera_id) DO UPDATE SET product = excluded.product,"
            " provider_run_id = excluded.provider_run_id, status = excluded.status,"
            " request = excluded.request, response = excluded.response,"
            " cost_usd = excluded.cost_usd, cost_source = excluded.cost_source,"
            " latency_s = excluded.latency_s, error = excluded.error",
            (
                run_id,
                camera_id,
                product,
                provider_run_id,
                status,
                json.dumps(request),
                None if response is None else json.dumps(response),
                None if cost_usd is None else round(cost_usd, 6),
                cost_source,
                None if latency_s is None else round(latency_s, 3),
                error,
            ),
        )


def store_fields(
    conn: db.Connection, run_id: int, camera_id: int, values: Sequence[AnswerValue]
) -> None:
    with db.transaction(conn):
        for v in values:
            conn.execute(
                "INSERT INTO answer_field (run_id, camera_id, field, value, valid, provenance)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (run_id, camera_id, field) DO UPDATE SET value = excluded.value,"
                " valid = excluded.valid, provenance = excluded.provenance,"
                " verification = 'pending', verified_datasheet_id = NULL, verified_url = NULL,"
                " verified_page = NULL, verified_excerpt = NULL, verification_note = NULL,"
                " verified_at = NULL",
                (
                    run_id,
                    camera_id,
                    v.field,
                    json.dumps(v.value),
                    int(v.valid),
                    json.dumps(v.provenance),
                ),
            )


def record_external_cost(
    conn: db.Connection, run_id: int, camera_id: int, counts: Mapping[str, int], cost_usd: float
) -> None:
    """Add provider calls and fees to the run item, the way search/fetch tools do."""
    with db.transaction(conn):
        row = conn.execute(
            "SELECT external_tool_counts, external_cost_usd FROM research_run_item"
            " WHERE run_id = ? AND camera_id = ?",
            (run_id, camera_id),
        ).fetchone()
        stored: dict[str, int] = json.loads(row[0]) if row and row[0] else {}
        for key, n in counts.items():
            stored[key] = stored.get(key, 0) + n
        total = round((row[1] or 0.0) + cost_usd, 6) if row else round(cost_usd, 6)
        conn.execute(
            "UPDATE research_run_item SET external_tool_counts = ?, external_cost_usd = ?"
            " WHERE run_id = ? AND camera_id = ?",
            (json.dumps(stored), total, run_id, camera_id),
        )


def mark_run(conn: db.Connection, run_id: int, product: str) -> None:
    """Flag a research run as an answer-product run."""
    if product not in PRODUCTS:
        raise ValueError(f"unknown answer product {product!r}")
    with db.transaction(conn):
        conn.execute("UPDATE research_run SET answer_product = ? WHERE id = ?", (product, run_id))


def latest_run(conn: db.Connection) -> int | None:
    """The newest answer-product run, or None."""
    row = conn.execute(
        "SELECT id FROM research_run WHERE answer_product IS NOT NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return None if row is None else int(row[0])


def run_product(conn: db.Connection, run_id: int) -> str | None:
    row = conn.execute("SELECT answer_product FROM research_run WHERE id = ?", (run_id,)).fetchone()
    return None if row is None or row[0] is None else str(row[0])


# ------------------------------------------------------------------ verification


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_TRANSLATE)
    return re.sub(r"\s+", " ", text).strip().casefold()


def _loose(text: str) -> str:
    """Punctuation-insensitive form: non-alphanumeric runs become single spaces."""
    text = unicodedata.normalize("NFKC", text).translate(_TRANSLATE).casefold()
    return _NONALNUM.sub(" ", text).strip()


def _tokens(text: str) -> list[str]:
    return _loose(text).split()


def _window_hit(page_tokens: Sequence[str], needed: Mapping[str, int]) -> bool:
    """Whether every needed token (with its multiplicity) fits in one window."""
    missing = len(needed)
    have: dict[str, int] = {}
    for i, tok in enumerate(page_tokens):
        if tok in needed:
            count = have.get(tok, 0) + 1
            have[tok] = count
            if count == needed[tok]:
                missing -= 1
                if missing == 0:
                    return True
        if i >= TOKEN_WINDOW:
            old = page_tokens[i - TOKEN_WINDOW]
            if old in needed:
                have[old] -= 1
                if have[old] == needed[old] - 1:
                    missing += 1
    return False


_MARKDOWN = re.compile(r"\*\*|__|(?m:^\s*#+\s+)|(?<!\w)_(?=\S)|(?<=\S)_(?!\w)")


def _segments(excerpt: str) -> list[str]:
    # Providers often return excerpts as Markdown; PDF text has no markup.
    excerpt = _MARKDOWN.sub("", excerpt)
    parts = [_norm(p) for p in _ELLIPSIS.split(excerpt)]
    return [p.strip(" .,;:") for p in parts if len(p.strip(" .,;:")) >= MIN_EXCERPT_CHARS]


def find_excerpt(
    pages: Sequence[tuple[int, str]], excerpts: Sequence[str]
) -> tuple[int, str, str] | None:
    """The first page holding an excerpt: ``(page, excerpt, tier)``.

    Text is NFKC- and whitespace-normalized and case-folded on both sides.
    An excerpt with ellipses verifies when every segment of at least
    :data:`MIN_EXCERPT_CHARS` characters is on the same page. When the
    stronger tiers miss, weaker ones run in order and the hit reports its
    tier: ``exact_spacing``, then whitespace-free (PDF text extraction
    often drops or adds spaces), then punctuation-insensitive (grounding
    excerpts often carry markdown-style pipes, symbols, or trademark
    signs the extracted PDF text lacks), and finally a token window: on
    a single page, a window of :data:`TOKEN_WINDOW` consecutive tokens
    holding every token of every segment (table extraction can interleave
    the cells an excerpt splices together, so the tokens are all there but
    never contiguous).
    """
    normed = [(p, _norm(t)) for p, t in pages]
    squashed = [(p, t.replace(" ", "")) for p, t in normed]
    loose = [(p, _loose(t)) for p, t in pages]
    windowed = [(p, _tokens(t)) for p, t in pages]
    candidates = [(e, _segments(e)) for e in excerpts if e and e.strip()]
    candidates = [(e, segs) for e, segs in candidates if segs]
    for excerpt, segs in candidates:
        for page, text in normed:
            if all(s in text for s in segs):
                return page, excerpt, "exact_spacing"
    for excerpt, segs in candidates:
        tight = [s.replace(" ", "") for s in segs]
        for page, text in squashed:
            if all(s in text for s in tight):
                return page, excerpt, "ignoring_whitespace"
    for excerpt, segs in candidates:
        soft = [_loose(s) for s in segs]
        for page, text in loose:
            if all(s in text for s in soft):
                return page, excerpt, "ignoring_punctuation"
    for excerpt, segs in candidates:
        wanted = [Counter(_tokens(s)) for s in segs]
        for page, tokens in windowed:
            if all(_window_hit(tokens, need) for need in wanted):
                return page, excerpt, "token_window"
    return None


def _excerpts(provenance: Mapping[str, Any]) -> list[str]:
    out: list[str] = []
    quote = provenance.get("quote")
    if isinstance(quote, str) and quote.strip():
        out.append(quote)
    for citation in provenance.get("citations") or []:
        for excerpt in citation.get("excerpts") or []:
            if isinstance(excerpt, str) and excerpt.strip():
                out.append(excerpt)
    return out


def _urls(provenance: Mapping[str, Any], datasheet_url: str | None) -> list[str]:
    urls: list[str] = []
    for citation in provenance.get("citations") or []:
        url = citation.get("url")
        if isinstance(url, str) and url.startswith(("http://", "https://")) and url not in urls:
            urls.append(url)
    if datasheet_url and datasheet_url not in urls:
        urls.append(datasheet_url)
    return urls


def verify(
    conn: db.Connection,
    run_id: int,
    camera_id: int,
    *,
    manufacturer: str,
    fetcher: fetching.HttpFetcher | fetching.FakeFetcher,
    datasheets_dir: Path,
    datasheet_url: str | None = None,
    record: Callable[[str, dict[str, Any], dict[str, Any]], None] | None = None,
) -> VerifyReport:
    """The verification pass over one camera's stored answer values.

    For each pending value: try its cited URLs (then the product's
    ``datasheet_url``) in order, fetch each through the datasheet cache
    (a failed URL is retried once after a short delay), and search every
    page for the value's excerpts (the product's quote plus any citation
    excerpts). The first hit verifies the value with that page and a note
    naming the matching tier when it is weaker than exact spacing. A value
    with no value, no excerpt, no fetchable PDF among its sources, or no
    excerpt on any page ends ``unverified`` or ``unverifiable`` with a
    note: ``unverifiable`` when no source could be searched at all (no
    excerpt, no cited source, or every fetch failed), ``unverified`` when
    a document was fetched and searched and the excerpt is not in it.
    """
    log = record or (lambda name, args, result: None)
    report = VerifyReport()
    cache: dict[str, int | str] = {}  # url -> datasheet id, or the error text

    def attempt(url: str) -> tuple[int, int] | str:
        """(datasheet id, page count), or the failure text."""
        try:
            outcome = datasheets.fetch_and_cache(conn, url, manufacturer, fetcher, datasheets_dir)
        except (ServiceError, fetching.FetchError) as exc:
            return getattr(exc, "message", None) or str(exc)
        if outcome.scanned:
            return "scanned PDF with no text layer"
        return outcome.datasheet.id, outcome.datasheet.page_count or 0

    def fetch(url: str) -> int | str:
        if url in cache:
            return cache[url]
        got = attempt(url)
        if isinstance(got, str):  # one retry: some failures (timeouts, 403s) are transient
            time.sleep(RETRY_DELAY_S)
            got = attempt(url)
        if isinstance(got, tuple):
            cache[url] = got[0]
            report.fetched[url] = "ok"
            log("verify_fetch", {"url": url}, {"datasheet_id": got[0], "pages": got[1]})
        else:
            cache[url] = got
            report.fetched[url] = got
            log("verify_fetch", {"url": url}, {"error": got})
        return cache[url]

    rows = conn.execute(
        "SELECT field, value, provenance FROM answer_field"
        " WHERE run_id = ? AND camera_id = ? AND verification = 'pending' ORDER BY field",
        (run_id, camera_id),
    ).fetchall()
    for row in rows:
        name = str(row["field"])
        value = json.loads(row["value"])
        provenance = json.loads(row["provenance"])
        if value is None:
            result = FieldVerification(name, "unverified", note="no value returned")
        else:
            excerpts = _excerpts(provenance)
            urls = _urls(provenance, datasheet_url)
            result = _verify_one(name, excerpts, urls, fetch, conn)
        report.fields.append(result)
        with db.transaction(conn):
            conn.execute(
                "UPDATE answer_field SET verification = ?, verified_datasheet_id = ?,"
                " verified_url = ?, verified_page = ?, verified_excerpt = ?,"
                " verification_note = ?, verified_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
                " WHERE run_id = ? AND camera_id = ? AND field = ?",
                (
                    result.status,
                    result.datasheet_id,
                    result.url,
                    result.page,
                    result.excerpt,
                    result.note,
                    run_id,
                    camera_id,
                    name,
                ),
            )
        log(
            "verify_field",
            {"field": name},
            {"status": result.status, "page": result.page, "url": result.url, "note": result.note},
        )
    return report


def _verify_one(
    name: str,
    excerpts: list[str],
    urls: list[str],
    fetch: Callable[[str], int | str],
    conn: db.Connection,
) -> FieldVerification:
    if not excerpts:
        return FieldVerification(name, "unverifiable", note="no provenance excerpt to search for")
    if not urls:
        return FieldVerification(name, "unverifiable", note="no cited source")
    problems: list[str] = []
    searched = False  # some cited document was fetched and searched
    for url in urls:
        got = fetch(url)
        if isinstance(got, str):
            problems.append(f"{url}: {got}")
            continue
        searched = True
        hit = find_excerpt(datasheets.read_pages(conn, got), excerpts)
        if hit is None:
            problems.append(f"{url}: excerpt not found on any page")
            continue
        page, excerpt, tier = hit
        return FieldVerification(
            name,
            "verified",
            url=url,
            datasheet_id=got,
            page=page,
            excerpt=excerpt,
            note=TIER_NOTES.get(tier),
        )
    if not searched:
        return FieldVerification(name, "unverifiable", note="; ".join(problems)[:2000])
    return FieldVerification(name, "unverified", note="; ".join(problems)[:2000])


def apply_verified(conn: db.Connection, run_id: int, camera_id: int) -> list[str]:
    """Write the verified values to the camera as pending agent changes.

    The camera links one datasheet, and evidence pages refer to it, so
    only values verified on a single datasheet land: the one that
    verified the most fields. Values verified elsewhere, and every
    unverified value, stay in the answer record only. Returns the fields
    written.
    """
    rows = conn.execute(
        "SELECT field, value, verified_datasheet_id, verified_page, verified_excerpt"
        " FROM answer_field WHERE run_id = ? AND camera_id = ? AND verification = 'verified'"
        " AND valid = 1 ORDER BY field",
        (run_id, camera_id),
    ).fetchall()
    if not rows:
        return []
    tally: dict[int, int] = {}
    for r in rows:
        tally[int(r["verified_datasheet_id"])] = tally.get(int(r["verified_datasheet_id"]), 0) + 1
    primary = max(tally, key=lambda ds: (tally[ds], -ds))
    values: dict[str, object] = {"datasheet": primary}
    evidence: dict[str, Evidence] = {}
    for r in rows:
        if int(r["verified_datasheet_id"]) != primary:
            continue
        name = str(r["field"])
        values[name] = json.loads(r["value"])
        evidence[name] = Evidence(int(r["verified_page"]), str(r["verified_excerpt"]), True)
        if name == "channel_count":
            values["channel_status"] = "inferred"
    changes = cameras.set_fields(conn, camera_id, values, "agent", run_id, evidence)
    return sorted({c.field for c in changes} - {"datasheet", "channel_status"})


# ------------------------------------------------------------------ reading


def rows(conn: db.Connection, run_id: int, camera_id: int | None = None) -> list[AnswerRow]:
    sql = (
        "SELECT a.*, c.manufacturer_name, c.model FROM answer_field AS a"
        " JOIN camera_v AS c ON c.id = a.camera_id WHERE a.run_id = ?"
    )
    params: list[object] = [run_id]
    if camera_id is not None:
        sql += " AND a.camera_id = ?"
        params.append(camera_id)
    sql += " ORDER BY c.manufacturer_name COLLATE NOCASE, c.model_key, a.field"
    return [
        AnswerRow(
            int(r["run_id"]),
            int(r["camera_id"]),
            str(r["manufacturer_name"]),
            str(r["model"]),
            str(r["field"]),
            json.loads(r["value"]),
            bool(r["valid"]),
            json.loads(r["provenance"]),
            str(r["verification"]),
            r["verified_url"],
            r["verified_page"],
            r["verified_excerpt"],
            r["verification_note"],
        )
        for r in conn.execute(sql, params)
    ]


def values(conn: db.Connection, run_id: int, camera_id: int) -> dict[str, tuple[object, str]]:
    """``field -> (value, verification)`` for one camera in one answer run."""
    return {
        str(r["field"]): (json.loads(r["value"]), str(r["verification"]))
        for r in conn.execute(
            "SELECT field, value, verification FROM answer_field"
            " WHERE run_id = ? AND camera_id = ?",
            (run_id, camera_id),
        )
    }


def responses(conn: db.Connection, run_id: int) -> list[dict[str, Any]]:
    return [
        {
            "camera_id": int(r["camera_id"]),
            "manufacturer": str(r["manufacturer_name"]),
            "model": str(r["model"]),
            "product": str(r["product"]),
            "provider_run_id": r["provider_run_id"],
            "status": str(r["status"]),
            "request": json.loads(r["request"]),
            "response": None if r["response"] is None else json.loads(r["response"]),
            "cost_usd": r["cost_usd"],
            "cost_source": r["cost_source"],
            "latency_s": r["latency_s"],
            "error": r["error"],
        }
        for r in conn.execute(
            "SELECT a.*, c.manufacturer_name, c.model FROM answer_response AS a"
            " JOIN camera_v AS c ON c.id = a.camera_id WHERE a.run_id = ?"
            " ORDER BY c.manufacturer_name COLLATE NOCASE, c.model_key",
            (run_id,),
        )
    ]
