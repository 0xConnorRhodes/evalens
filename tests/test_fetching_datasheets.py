"""M4: the Fetcher fallback chain and the datasheet cache (spec datasheets.md)."""

from pathlib import Path

import pytest

from camdb import db
from camdb.services import cameras, datasheets, fetching, manufacturers
from camdb.services.errors import ServiceError
from tests.pdf_fixtures import make_pdf

PUBLIC = lambda host: ["93.184.216.34"]  # noqa: E731 - example.com's public address

PDF = make_pdf(["Acme C100 datasheet", "Resolution 8 MP, form factor dome"])
URL = "https://example.com/c100.pdf"


def transport_from(routes):  # type: ignore[no-untyped-def]
    def transport(url: str, headers: dict[str, str], timeout: float) -> fetching.TransportResponse:
        found = routes.get(url)
        if found is None:
            raise fetching.FetchError(f"fetch failed: {url}: boom (fake transport)")
        status, body = found
        return fetching.TransportResponse(status, body, url, "application/pdf")

    return transport


def fetcher(routes, **kw):  # type: ignore[no-untyped-def]
    return fetching.HttpFetcher(
        transport=transport_from(routes), resolver=PUBLIC, min_interval_s=0, **kw
    )


def test_honest_fetch_succeeds() -> None:
    result = fetcher({URL: (200, PDF)}).fetch(URL)
    assert result.body == PDF
    assert result.fetched_via == "direct"


def test_html_instead_of_pdf_is_not_a_datasheet(conn, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    f = fetcher({URL: (200, b"<html>not a pdf</html>")})
    with pytest.raises(datasheets.DatasheetError, match="not a PDF"):
        datasheets.fetch_and_cache(conn, URL, "Acme", f, tmp_path)


def test_403_falls_back_to_impersonation_then_wayback(conn, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    seen_uas: list[str] = []

    def transport(url: str, headers: dict[str, str], timeout: float) -> fetching.TransportResponse:
        seen_uas.append(headers["User-Agent"])
        if url.startswith(fetching.WAYBACK_PREFIX):
            return fetching.TransportResponse(200, PDF, url, "application/pdf")
        return fetching.TransportResponse(403, b"denied", url, None)

    f = fetching.HttpFetcher(transport=transport, resolver=PUBLIC, min_interval_s=0)
    result = f.fetch(URL)
    assert result.fetched_via == "wayback"
    assert result.final_url.startswith(fetching.WAYBACK_PREFIX)
    assert any("Chrome" in ua for ua in seen_uas)  # impersonation was tried


def test_403_with_impersonation_disabled_uses_wayback_directly() -> None:
    calls: list[str] = []

    def transport(url: str, headers: dict[str, str], timeout: float) -> fetching.TransportResponse:
        calls.append(url)
        if url.startswith(fetching.WAYBACK_PREFIX):
            return fetching.TransportResponse(200, PDF, url, "application/pdf")
        return fetching.TransportResponse(403, b"denied", url, None)

    f = fetching.HttpFetcher(
        transport=transport, resolver=PUBLIC, min_interval_s=0, impersonate=False
    )
    assert f.fetch(URL).fetched_via == "wayback"
    assert calls == [URL, fetching.WAYBACK_PREFIX + URL]  # no second honest attempt


def test_timeout_and_total_failure_raise_fetch_error() -> None:
    def transport(url: str, headers: dict[str, str], timeout: float) -> fetching.TransportResponse:
        raise fetching.FetchError(f"fetch failed: {url}: timed out")

    f = fetching.HttpFetcher(transport=transport, resolver=PUBLIC, min_interval_s=0)
    with pytest.raises(fetching.FetchError, match="timed out"):
        f.fetch(URL)


def test_non_http_and_private_addresses_are_refused() -> None:
    f = fetcher({})
    with pytest.raises(fetching.FetchError, match="only http and https"):
        f.fetch("file:///etc/passwd")
    private = fetching.HttpFetcher(
        transport=transport_from({}), resolver=lambda host: ["192.168.1.5"], min_interval_s=0
    )
    with pytest.raises(fetching.FetchError, match="not a public address"):
        private.fetch("https://evil.example.com/x.pdf")
    loopback = fetching.HttpFetcher(
        transport=transport_from({}), resolver=lambda host: ["127.0.0.1"], min_interval_s=0
    )
    with pytest.raises(fetching.FetchError, match="not a public address"):
        loopback.fetch("https://localhost.example.com/x.pdf")


def test_oversize_body_is_refused() -> None:
    big = b"%PDF" + b"x" * (fetching.MAX_BYTES + 1)
    with pytest.raises(fetching.FetchError, match="100 MB cap"):
        fetcher({URL: (200, big)}).fetch(URL)


def test_per_domain_rate_limit_sleeps() -> None:
    slept: list[float] = []
    times = iter([0.0, 0.25, 1.0])
    f = fetching.HttpFetcher(
        transport=transport_from({URL: (200, PDF)}),
        resolver=PUBLIC,
        min_interval_s=1.0,
        clock=lambda: next(times),
        sleep=slept.append,
    )
    f.fetch(URL)
    f.fetch(URL)
    assert slept == [0.75]


# ------------------------------------------------------------------ the cache


def _camera(conn) -> int:  # type: ignore[no-untyped-def]
    manufacturers.add(conn, "Acme")
    ref = cameras.add(conn, "Acme", "C100", {})
    return ref.id


def test_fetch_caches_extracts_and_records(conn, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    f = fetching.FakeFetcher({URL: PDF})
    outcome = datasheets.fetch_and_cache(conn, URL, "Acme", f, tmp_path)
    record = outcome.datasheet
    assert outcome.created and not outcome.scanned
    assert record.page_count == 2
    assert record.fetched_via == "direct"
    cached_file = tmp_path / str(record.local_path)
    assert cached_file.is_file() and cached_file.read_bytes() == PDF
    assert record.local_path is not None and record.local_path.startswith("acme/")
    assert record.sha256 is not None and f"-{record.sha256[:8]}.pdf" in record.local_path
    assert datasheets.page_texts(conn, record.id)[1].startswith("Resolution 8 MP")
    # The cache always wins: a second fetch of the URL does not refetch.
    again = datasheets.fetch_and_cache(conn, URL, "Acme", f, tmp_path)
    assert not again.created and again.datasheet.id == record.id
    assert f.calls == [URL]


def test_identical_bytes_share_one_file(conn, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    other = "https://example.com/c100-copy.pdf"
    f = fetching.FakeFetcher({URL: PDF, other: PDF})
    first = datasheets.fetch_and_cache(conn, URL, "Acme", f, tmp_path).datasheet
    second = datasheets.fetch_and_cache(conn, other, "Acme", f, tmp_path).datasheet
    assert second.id != first.id
    assert second.local_path == first.local_path
    files = list((tmp_path / "acme").glob("*.pdf"))
    assert len(files) == 1


def test_scanned_pdf_is_recorded_as_scanned(conn, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    scanned = make_pdf(["", ""])
    f = fetching.FakeFetcher({URL: scanned})
    outcome = datasheets.fetch_and_cache(conn, URL, "Acme", f, tmp_path)
    assert outcome.scanned
    assert outcome.datasheet.page_count == 2


def test_wayback_fetch_records_snapshot_url(conn, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    snapshot = fetching.FetchResult(PDF, "wayback", "https://web.archive.org/web/2/" + URL)
    f = fetching.FakeFetcher({URL: snapshot})
    outcome = datasheets.fetch_and_cache(conn, URL, "Acme", f, tmp_path)
    assert outcome.datasheet.fetched_via == "wayback"


def test_prune_removes_only_unreferenced(conn, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    camera_id = _camera(conn)
    f = fetching.FakeFetcher({URL: PDF, "https://example.com/other.pdf": make_pdf(["Other O1"])})
    kept = datasheets.fetch_and_cache(conn, URL, "Acme", f, tmp_path).datasheet
    dropped = datasheets.fetch_and_cache(
        conn, "https://example.com/other.pdf", "Acme", f, tmp_path
    ).datasheet
    with db.transaction(conn):
        cameras.set_fields_in_tx(conn, camera_id, {"datasheet": kept.id}, "human")
    dry = datasheets.prune(conn, tmp_path, dry_run=True)
    assert (dry.rows, dry.files) == (1, 1)
    assert datasheets.get(conn, dropped.id)  # still there after a dry run
    result = datasheets.prune(conn, tmp_path)
    assert (result.rows, result.files) == (1, 1)
    with pytest.raises(ServiceError):
        datasheets.get(conn, dropped.id)
    assert datasheets.get(conn, kept.id)
    assert (tmp_path / str(kept.local_path)).is_file()
