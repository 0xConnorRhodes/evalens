"""HCL sync: mirror Verkada's hardware compatibility list (docs/spec/datasheets.md).

Verkada's public HCL page embeds the whole compatibility list as JSON in
its server-sent HTML (a ``"compatibilityList": [...]`` value inside the
page's Next.js data). Sync is one plain HTTP GET plus extraction of that
list: no browser. The parser is strict: when the list is missing or does
not parse, sync raises with the raw error and changes nothing. Sync
replaces the ``hcl_entry`` mirror wholesale in one transaction and records
an ``hcl_sync`` row.

HCL manufacturers resolve through the manufacturer aliases; one the
database does not know yet is created (third-party), so a camera imported
later has its HCL status immediately.
"""

import json
import re
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from camdb import __version__, db
from camdb.services import manufacturers
from camdb.services.errors import ServiceError

DEFAULT_URL = "https://www.verkada.com/security-cameras/command-connector/hcl/"
LIST_KEY = '"compatibilityList":'
FETCH_TIMEOUT_S = 60
MAX_PAGE_BYTES = 20 * 1024 * 1024

# Next.js streams page data as JS string chunks: self.__next_f.push([1,"..."]).
_FLIGHT_CHUNK = re.compile(r"self\.__next_f\.push\((\[.*?\])\)\s*</script>", re.S)
_UNDEFINED = "$undefined"


class HclError(ServiceError):
    """The HCL could not be fetched or its list could not be extracted."""


@dataclass(frozen=True, slots=True)
class Entry:
    manufacturer: str
    model: str
    min_firmware: str | None
    notes: str | None


@dataclass
class SyncResult:
    source_url: str
    synced_at: str
    listed: int  # entries in the page's list
    entries: int  # rows in the mirror (duplicates collapse)
    manufacturers: int
    duplicates: int
    manufacturers_created: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Status:
    synced: bool
    synced_at: str | None
    source_url: str | None
    entry_count: int
    mirror_rows: int
    manufacturers: int
    age_days: float | None
    max_age_days: int
    stale: bool


# ------------------------------------------------------------------ fetch


def fetch_page(url: str) -> str:
    """One plain HTTP GET of the HCL page (redirects followed). Raises :class:`HclError`."""
    request = urllib.request.Request(  # noqa: S310 - the configured HCL page URL
        url,
        headers={"User-Agent": f"camdb/{__version__}", "Accept": "text/html"},
    )
    try:
        import truststore  # the OS trust store, so corporate and system CAs verify

        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with urllib.request.urlopen(  # noqa: S310
            request, timeout=FETCH_TIMEOUT_S, context=context
        ) as resp:
            body: bytes = resp.read(MAX_PAGE_BYTES + 1)
            charset = resp.headers.get_content_charset() or "utf-8"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise HclError(
            f"HCL fetch failed: {url}: {type(exc).__name__}: {exc}",
            fix="check the network, or the hcl.url setting",
        ) from exc
    if len(body) > MAX_PAGE_BYTES:
        raise HclError(f"HCL fetch failed: {url}: page larger than {MAX_PAGE_BYTES} bytes")
    return body.decode(charset, errors="replace")


# ------------------------------------------------------------------ parse


def _flight_text(html: str) -> str:
    parts: list[str] = []
    for m in _FLIGHT_CHUNK.finditer(html):
        try:
            chunk = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(chunk, list) and len(chunk) > 1 and isinstance(chunk[1], str):
            parts.append(chunk[1])
    return "".join(parts)


def _text(value: object) -> str | None:
    if value is None or value == _UNDEFINED:
        return None
    if not isinstance(value, str):
        raise TypeError(f"expected text, got {type(value).__name__} {value!r}")
    text = " ".join(value.split())
    return text or None


def extract(html: str) -> list[Entry]:
    """The compatibility list embedded in the HCL page. Strict: raises :class:`HclError`."""
    raw: object = None
    error = "the page has no compatibilityList data"
    for source in (_flight_text(html), html):
        at = source.find(LIST_KEY)
        if at < 0:
            continue
        start = at + len(LIST_KEY)
        try:
            raw, _ = json.JSONDecoder().raw_decode(source, start)
        except json.JSONDecodeError as exc:
            error = f"compatibilityList does not parse: JSONDecodeError: {exc}"
            raw = None
            continue
        break
    if raw is None:
        raise HclError(f"HCL page not understood: {error}; nothing changed")
    if not isinstance(raw, list) or not raw:
        raise HclError(
            f"HCL page not understood: compatibilityList is {type(raw).__name__}"
            f" with {len(raw) if isinstance(raw, list) else 0} entries; nothing changed"
        )
    entries: list[Entry] = []
    for i, item in enumerate(raw):
        try:
            if not isinstance(item, dict):
                raise TypeError(f"expected an object, got {type(item).__name__}")
            model = _text(item.get("modelName"))
            mfr = _text(item.get("manufacturer"))
            if not model or not mfr:
                raise ValueError(f"missing modelName or manufacturer: {item!r}")
            entries.append(Entry(mfr, model, _text(item.get("firmware")), _text(item.get("notes"))))
        except (TypeError, ValueError) as exc:
            raise HclError(
                f"HCL page not understood: compatibilityList[{i}]: {type(exc).__name__}: {exc};"
                " nothing changed"
            ) from exc
    return entries


# ------------------------------------------------------------------ sync


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _stamp(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def replace_mirror(
    conn: db.Connection, entries: list[Entry], source_url: str, now: datetime | None = None
) -> SyncResult:
    """Replace the mirror with ``entries`` and record the sync, in one transaction."""
    if not entries:
        raise HclError("refusing to replace the HCL mirror with an empty list; nothing changed")
    synced_at = _stamp(now or _now())
    result = SyncResult(source_url, synced_at, len(entries), 0, 0, 0)
    with db.transaction(conn):
        conn.execute("DELETE FROM hcl_entry")
        by_name: dict[str, int] = {}
        mfr_ids: set[int] = set()
        for e in entries:
            key = db.manufacturer_key(e.manufacturer)
            mid = by_name.get(key)
            if mid is None:
                found = manufacturers.resolve(conn, e.manufacturer)
                if found is None:
                    found = manufacturers.create_in_tx(conn, e.manufacturer, "third_party")
                    result.manufacturers_created.append(found.name)
                mid = by_name[key] = found.id
            mfr_ids.add(mid)
            cur = conn.execute(
                "INSERT INTO hcl_entry (manufacturer_id, model, model_key, min_firmware, notes)"
                " VALUES (?, ?, ?, ?, ?) ON CONFLICT (manufacturer_id, model_key) DO NOTHING",
                (mid, e.model, db.model_key(e.model), e.min_firmware, e.notes),
            )
            if cur.rowcount:
                result.entries += 1
            else:
                result.duplicates += 1
        result.manufacturers = len(mfr_ids)
        conn.execute(
            "INSERT INTO hcl_sync (synced_at, source_url, entry_count) VALUES (?, ?, ?)",
            (synced_at, source_url, result.entries),
        )
    return result


def sync(
    conn: db.Connection,
    url: str = DEFAULT_URL,
    fetch: Callable[[str], str] = fetch_page,
    now: datetime | None = None,
) -> SyncResult:
    """Fetch, parse strictly, then replace the mirror. The fetch holds no transaction."""
    html = fetch(url)
    entries = extract(html)
    return replace_mirror(conn, entries, url, now)


def status(conn: db.Connection, max_age_days: int, now: datetime | None = None) -> Status:
    last = conn.execute(
        "SELECT synced_at, source_url, entry_count FROM hcl_sync ORDER BY synced_at DESC, id DESC"
        " LIMIT 1"
    ).fetchone()
    rows = int(conn.execute("SELECT count(*) FROM hcl_entry").fetchone()[0])
    mfrs = int(conn.execute("SELECT count(DISTINCT manufacturer_id) FROM hcl_entry").fetchone()[0])
    if last is None:
        return Status(False, None, None, 0, rows, mfrs, None, max_age_days, True)
    synced_at = str(last["synced_at"])
    when = datetime.strptime(synced_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    age = (now or _now()) - when
    return Status(
        True,
        synced_at,
        str(last["source_url"]),
        int(last["entry_count"]),
        rows,
        mfrs,
        round(age / timedelta(days=1), 2),
        max_age_days,
        age > timedelta(days=max_age_days),
    )


@dataclass(frozen=True, slots=True)
class Freshness:
    """Outcome of a report's HCL preflight."""

    status: Status
    synced: SyncResult | None
    warning: str | None

    def describe(self) -> str:
        s = self.status
        if not s.synced:
            return "never synced (compatibility uses no HCL data)"
        return f"{s.entry_count} entries, synced {s.synced_at} from {s.source_url}"


def ensure_fresh(
    conn: db.Connection,
    url: str,
    max_age_days: int,
    fetch: Callable[[str], str] = fetch_page,
    now: datetime | None = None,
) -> Freshness:
    """Sync when the mirror has never synced or is stale; on failure warn and keep the old data."""
    current = status(conn, max_age_days, now)
    if not current.stale:
        return Freshness(current, None, None)
    try:
        done = sync(conn, url, fetch, now)
    except HclError as exc:
        state = "no HCL data" if not current.synced else f"HCL data from {current.synced_at}"
        return Freshness(current, None, f"HCL sync failed, proceeding with {state}: {exc.message}")
    return Freshness(status(conn, max_age_days, now), done, None)
