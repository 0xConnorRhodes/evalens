"""The datasheet cache (docs/spec/datasheets.md).

PDFs are downloaded once through the Fetcher, stored under
``<datasheets dir>/<manufacturer-slug>/`` with a content-hash file name,
and never downloaded again: a row for a URL is the cache, and the cache
always wins. Page text is extracted once, at download time, into
``datasheet_page``.

Extraction uses pypdfium2. Why: it is a single self-contained wheel (no
system ``pdftotext`` binary, which would break the one-command install),
its PDFium engine is BSD/Apache licensed (PyMuPDF is AGPL and is banned
by docs/spec/datasheets.md), and page text comes from one call per page.
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from camdb import db
from camdb.services import fetching
from camdb.services.errors import NotFoundError, ServiceError


class DatasheetError(ServiceError):
    """A download was not a usable datasheet (not a PDF, no parseable page)."""


@dataclass(frozen=True, slots=True)
class Datasheet:
    id: int
    url: str | None
    local_path: str | None
    sha256: str | None
    fetched_via: str
    fetched_at: str | None
    page_count: int | None
    size_bytes: int | None
    original_filename: str | None
    scanned: bool = False


@dataclass(frozen=True, slots=True)
class FetchOutcome:
    datasheet: Datasheet
    created: bool  # a new row (and possibly a new file) was recorded
    scanned: bool  # the PDF parsed but has no text layer


@dataclass(frozen=True, slots=True)
class PruneResult:
    rows: int
    files: int
    dry_run: bool


def slug(text: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")
    return out or "datasheet"


def extract_pages(body: bytes) -> list[str]:
    """The text of every page. Raises :class:`DatasheetError` when the bytes
    are not a PDF with at least one parseable page."""
    if not body.startswith(b"%PDF"):
        raise DatasheetError("download is not a PDF (missing %PDF magic bytes)")
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(body)
    except Exception as exc:
        raise DatasheetError(f"PDF does not parse: {type(exc).__name__}: {exc}") from exc
    try:
        if len(pdf) < 1:
            raise DatasheetError("PDF has no pages")
        pages: list[str] = []
        for index in range(len(pdf)):
            page = pdf[index]
            text_page = page.get_textpage()
            try:
                pages.append(text_page.get_text_range())
            finally:
                text_page.close()
                page.close()
        return pages
    except DatasheetError:
        raise
    except Exception as exc:
        raise DatasheetError(
            f"PDF page text does not extract: {type(exc).__name__}: {exc}"
        ) from exc
    finally:
        pdf.close()


def _row(row: db.Row) -> Datasheet:
    return Datasheet(
        int(row["id"]),
        row["url"],
        row["local_path"],
        row["sha256"],
        str(row["fetched_via"]),
        row["fetched_at"],
        row["page_count"],
        row["bytes"],
        row["original_filename"],
    )


def get(conn: db.Connection, datasheet_id: int) -> Datasheet:
    row = conn.execute("SELECT * FROM datasheet WHERE id = ?", (datasheet_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"no datasheet with id {datasheet_id}", fix="camdb datasheet prune")
    return _row(row)


def by_url(conn: db.Connection, url: str) -> Datasheet | None:
    row = conn.execute("SELECT * FROM datasheet WHERE url = ?", (url,)).fetchone()
    return None if row is None else _row(row)


def _filename_for(url: str, sha256: str) -> str:
    base = unquote(Path(urlparse(url).path).name) or "datasheet.pdf"
    stem = slug(Path(base).stem)
    return f"{stem}-{sha256[:8]}.pdf"


def fetch_and_cache(
    conn: db.Connection,
    url: str,
    manufacturer: str,
    fetcher: fetching.HttpFetcher | fetching.FakeFetcher,
    datasheets_dir: Path,
) -> FetchOutcome:
    """Download ``url`` into the cache, or return the cached row for it.

    The cache always wins: a row for the URL is returned without any fetch.
    A PDF with no text layer is recorded and reported as scanned, not as a
    success. Bytes identical to an existing file share that file on disk.
    """
    existing = by_url(conn, url)
    if existing is not None:
        pages = page_texts(conn, existing.id)
        return FetchOutcome(existing, False, scanned=not any(t.strip() for t in pages))
    result = fetcher.fetch(url)  # no transaction is held across the network
    body = result.body
    if len(body) > fetching.MAX_BYTES:
        raise DatasheetError(f"{url}: larger than {fetching.MAX_BYTES} bytes (100 MB cap)")
    pages = extract_pages(body)
    scanned = not any(t.strip() for t in pages)
    sha256 = hashlib.sha256(body).hexdigest()
    filename = _filename_for(url, sha256)
    relative = Path(slug(manufacturer)) / filename
    with db.transaction(conn):
        twin = conn.execute(
            "SELECT * FROM datasheet WHERE sha256 = ? AND local_path IS NOT NULL ORDER BY id",
            (sha256,),
        ).fetchone()
        if twin is not None:
            relative = Path(str(twin["local_path"]))
        else:
            target = datasheets_dir / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                temp = target.with_suffix(".pdf.part")
                temp.write_bytes(body)
                temp.replace(target)  # atomic: temp file, verify, rename into place
        cur = conn.execute(
            "INSERT INTO datasheet (url, local_path, sha256, downloaded_at, fetched_at,"
            " fetched_via, page_count, bytes, original_filename)"
            " VALUES (?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),"
            " strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), ?, ?, ?, ?)",
            (
                url,
                str(relative),
                sha256,
                result.fetched_via,
                len(pages),
                len(body),
                filename,
            ),
        )
        datasheet_id = int(cur.lastrowid or 0)
        conn.executemany(
            "INSERT INTO datasheet_page (datasheet_id, page, text) VALUES (?, ?, ?)",
            [(datasheet_id, i + 1, text) for i, text in enumerate(pages)],
        )
    record = get(conn, datasheet_id)
    return FetchOutcome(record, True, scanned)


def record_manual(
    conn: db.Connection, body: bytes, datasheets_dir: Path, manufacturer: str
) -> Datasheet:
    """Record a PDF a human supplied (no URL): the review upload path's storage half."""
    pages = extract_pages(body)
    sha256 = hashlib.sha256(body).hexdigest()
    filename = f"manual-{sha256[:8]}.pdf"
    relative = Path(slug(manufacturer)) / filename
    target = datasheets_dir / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        temp = target.with_suffix(".pdf.part")
        temp.write_bytes(body)
        temp.replace(target)
    with db.transaction(conn):
        cur = conn.execute(
            "INSERT INTO datasheet (url, local_path, sha256, downloaded_at, fetched_via,"
            " page_count, bytes, original_filename) VALUES (NULL, ?, ?,"
            " strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), 'manual', ?, ?, ?)",
            (str(relative), sha256, len(pages), len(body), filename),
        )
        datasheet_id = int(cur.lastrowid or 0)
        conn.executemany(
            "INSERT INTO datasheet_page (datasheet_id, page, text) VALUES (?, ?, ?)",
            [(datasheet_id, i + 1, text) for i, text in enumerate(pages)],
        )
    return get(conn, datasheet_id)


def page_texts(conn: db.Connection, datasheet_id: int) -> list[str]:
    get(conn, datasheet_id)
    return [
        str(r[0])
        for r in conn.execute(
            "SELECT text FROM datasheet_page WHERE datasheet_id = ? ORDER BY page",
            (datasheet_id,),
        )
    ]


def read_pages(
    conn: db.Connection, datasheet_id: int, pages: list[int] | None = None
) -> list[tuple[int, str]]:
    """(page, text) pairs, all pages when ``pages`` is None."""
    texts = page_texts(conn, datasheet_id)
    if pages is None:
        return list(enumerate(texts, start=1))
    out = []
    for page in pages:
        if page < 1 or page > len(texts):
            raise NotFoundError(
                f"datasheet {datasheet_id} has no page {page} (it has {len(texts)})"
            )
        out.append((page, texts[page - 1]))
    return out


def search_pages(conn: db.Connection, datasheet_id: int, query: str) -> list[tuple[int, str]]:
    """Pages of one datasheet whose text contains ``query`` (case-insensitive)."""
    needle = query.casefold()
    return [(p, t) for p, t in read_pages(conn, datasheet_id) if needle in t.casefold()]


def find_model_candidates(conn: db.Connection, model: str) -> list[Datasheet]:
    """Cached datasheets whose page text mentions ``model`` (the pre-step search)."""
    rows = conn.execute(
        "SELECT DISTINCT d.* FROM datasheet AS d JOIN datasheet_page AS p"
        " ON p.datasheet_id = d.id WHERE instr(lower(p.text), lower(?)) > 0 ORDER BY d.id",
        (model,),
    ).fetchall()
    return [_row(r) for r in rows]


def prune(conn: db.Connection, datasheets_dir: Path, *, dry_run: bool = False) -> PruneResult:
    """Remove datasheet rows no camera references, and files no row keeps."""
    rows = conn.execute(
        "SELECT id, local_path FROM datasheet"
        " WHERE id NOT IN (SELECT datasheet_id FROM camera WHERE datasheet_id IS NOT NULL)"
    ).fetchall()
    files = 0
    with db.transaction(conn):
        doomed_paths = [str(r["local_path"]) for r in rows if r["local_path"]]
        if not dry_run:
            for r in rows:
                conn.execute("DELETE FROM datasheet WHERE id = ?", (r["id"],))
            kept = {
                str(r[0])
                for r in conn.execute(
                    "SELECT local_path FROM datasheet WHERE local_path IS NOT NULL"
                )
            }
            for rel in doomed_paths:
                if rel in kept:
                    continue
                target = datasheets_dir / rel
                if target.is_file():
                    target.unlink()
                    files += 1
        else:
            kept_after = {
                str(r[0])
                for r in conn.execute(
                    "SELECT local_path FROM datasheet WHERE local_path IS NOT NULL"
                    " AND id IN (SELECT datasheet_id FROM camera WHERE datasheet_id IS NOT NULL)"
                )
            }
            files = sum(
                1
                for rel in doomed_paths
                if rel not in kept_after and (datasheets_dir / rel).is_file()
            )
    return PruneResult(len(rows), files, dry_run)
