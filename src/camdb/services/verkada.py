"""The Verkada catalog function (docs/spec/research.md, M5).

Verkada publishes its current camera lineup, with list prices, on its
pricing page: one product card per model under the page's Video Security
(and Transportation Cameras) headings, each card carrying the model, a
spec blurb, a datasheet link, and a "$N USD MSRP" price. This module
parses that page strictly, then reconciles the database with it:

- a lineup model the database lacks gets a camera row, ``latest`` set,
  and a full research request;
- a lineup model already present gets research requests for the
  datasheet-driven fields it is still missing;
- a published price is written to ``msrp_usd`` as an import change whose
  evidence is the verbatim card text (model through price) from the
  pricing page, verified against the fetched page before writing;
- a model with no published price keeps a NULL ``msrp_usd``; prices are
  never estimated;
- a Verkada camera absent from the lineup gets ``latest`` cleared.

Every sync is recorded in ``verkada_sync`` with its source page, so a
price in the change history can be traced to the page it was quoted from.
"""

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from camdb import db
from camdb.services import cameras, manufacturers, research
from camdb.services import fields as registry
from camdb.services.cameras import Evidence
from camdb.services.errors import ServiceError

if TYPE_CHECKING:
    from camdb.services.fetching import FakeFetcher, HttpFetcher

PRICING_URL = "https://www.verkada.com/pricing/"
CARD_MARKER = 'data-testid="pricing-product-card"'
CAMERA_HEADINGS = ("Video Security", "Government-grade", "Transportation")
_PRICE = re.compile(r"\$([\d,]+(?:\.\d{2})?)\s*USD\s*MSRP")
_HEADING = re.compile(r"<h([23])[^>]*>(.*?)</h\1>", re.S)
_LINK = re.compile(r'href="(https://www\.verkada\.com/(?:security-cameras|transportation)/[^"]+)"')
_TAG = re.compile(r"<[^>]+>")


class VerkadaError(ServiceError):
    """The pricing page could not be fetched or its lineup could not be extracted."""


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    model: str
    series: str | None
    product_url: str
    price_usd: float | None
    quote: str  # verbatim page text, model through price (or the card's lead text)


@dataclass
class CatalogResult:
    source_url: str
    lineup: int
    created: list[str] = field(default_factory=list)
    existing: int = 0
    requests_added: int = 0
    prices: dict[str, float] = field(default_factory=dict)
    price_quotes: dict[str, str] = field(default_factory=dict)
    unpriced: list[str] = field(default_factory=list)
    no_longer_listed: list[str] = field(default_factory=list)


def _text(html_fragment: str) -> str:
    return " ".join(_TAG.sub(" ", html_fragment).split())


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def parse_pricing(html: str) -> list[CatalogEntry]:
    """The camera lineup on Verkada's pricing page. Strict: raises :class:`VerkadaError`."""
    events: list[tuple[int, str, str]] = []
    for m in _HEADING.finditer(html):
        events.append((m.start(), "h" + m.group(1), _text(m.group(2))))
    start = 0
    while True:
        at = html.find(CARD_MARKER, start)
        if at < 0:
            break
        events.append((at, "card", ""))
        start = at + len(CARD_MARKER)
    events.sort(key=lambda e: e[0])
    entries: list[CatalogEntry] = []
    seen: set[str] = set()
    heading = ""
    series: str | None = None
    for i, (pos, kind, label) in enumerate(events):
        if kind == "h2":
            heading, series = label, None
            continue
        if kind == "h3":
            series = label
            continue
        if not any(h in heading for h in CAMERA_HEADINGS):
            continue
        end = events[i + 1][0] if i + 1 < len(events) else min(len(html), pos + 20000)
        chunk = html[pos:end]
        link = _LINK.search(chunk)
        if link is None:
            continue
        product_url = link.group(1)
        model = product_url.rstrip("/").rsplit("/", 1)[-1].upper()
        if not re.match(r"^[A-Z]+\d", model) or model in seen:
            continue
        seen.add(model)
        text = _text(chunk)
        price_match = _PRICE.search(text)
        at_model = text.find(model)
        if price_match is not None and at_model >= 0:
            price = float(price_match.group(1).replace(",", ""))
            quote = text[at_model : price_match.end()]
        elif price_match is not None:
            price = float(price_match.group(1).replace(",", ""))
            quote = text[max(0, price_match.start() - 200) : price_match.end()]
        else:
            price = None
            quote = text[at_model : at_model + 200] if at_model >= 0 else text[:200]
        entries.append(CatalogEntry(model, series, product_url, price, quote))
    if not entries:
        raise VerkadaError(
            "pricing page not understood: no camera product cards found; nothing changed"
        )
    return entries


def fetch_pricing(fetcher: "HttpFetcher | FakeFetcher", url: str = PRICING_URL) -> str:
    result = fetcher.fetch(url)
    return result.body.decode("utf-8", errors="replace")


def full_research_fields() -> list[str]:
    """Every agent-writable field except msrp_usd (the catalog writes prices itself)."""
    return [name for name, f in registry.FIELDS.items() if f.agent_writable and name != "msrp_usd"]


def sync_catalog(
    conn: db.Connection, entries: list[CatalogEntry], source_url: str, page_text: str
) -> CatalogResult:
    """Reconcile the database with a parsed lineup. Idempotent: a second run changes nothing."""
    mfr = manufacturers.require(conn, "Verkada")
    result = CatalogResult(source_url=source_url, lineup=len(entries))
    page_norm = _norm(_text(page_text))
    listed_keys: set[str] = set()
    for entry in entries:
        listed_keys.add(db.model_key(entry.model))
        found = cameras.find(conn, mfr.id, entry.model)
        if found is None:
            cam = cameras.add(conn, "Verkada", entry.model, {})
            camera_id = cam.id
            result.created.append(entry.model)
            cameras.set_fields(conn, camera_id, {"latest": True}, "import")
            added = research.request(
                conn,
                [camera_id],
                full_research_fields(),
                note="new model from Verkada catalog sync",
            )
            result.requests_added += added.added
        else:
            camera_id = found.id
            result.existing += 1
            current = cameras.read_values(conn, camera_id)
            if not current.get("latest"):
                cameras.set_fields(conn, camera_id, {"latest": True}, "import")
            missing = [n for n in full_research_fields() if current.get(n) in (None, [])]
            if missing:
                added = research.request(
                    conn,
                    [camera_id],
                    missing,
                    note="missing fields flagged by Verkada catalog sync",
                )
                result.requests_added += added.added
        if entry.price_usd is None:
            result.unpriced.append(entry.model)
            continue
        verified = _norm(entry.quote) in page_norm
        changes = cameras.set_fields(
            conn,
            camera_id,
            {"msrp_usd": entry.price_usd},
            "import",
            evidence={"msrp_usd": Evidence(None, entry.quote, verified)},
        )
        if changes:
            result.prices[entry.model] = entry.price_usd
            result.price_quotes[entry.model] = entry.quote
    for row in conn.execute(
        "SELECT id, model FROM camera WHERE manufacturer_id = ?", (mfr.id,)
    ).fetchall():
        if db.model_key(str(row["model"])) in listed_keys:
            continue
        current = cameras.read_values(conn, int(row["id"]))
        if current.get("latest"):
            cameras.set_fields(conn, int(row["id"]), {"latest": False}, "import")
            result.no_longer_listed.append(str(row["model"]))
    with db.transaction(conn):
        conn.execute(
            "INSERT INTO verkada_sync (source_url, lineup, created_count, priced_count)"
            " VALUES (?, ?, ?, ?)",
            (source_url, result.lineup, len(result.created), len(result.prices)),
        )
    return result


def run_catalog(
    conn: db.Connection,
    fetcher: "HttpFetcher | FakeFetcher",
    url: str = PRICING_URL,
) -> CatalogResult:
    """Fetch the pricing page, parse it strictly, then reconcile. Fetch holds no transaction."""
    html = fetch_pricing(fetcher, url)
    entries = parse_pricing(html)
    return sync_catalog(conn, entries, url, html)
