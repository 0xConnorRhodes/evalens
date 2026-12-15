"""The Verkada catalog function (M5): offline, against a saved pricing page fixture."""

from pathlib import Path

import pytest

from evalens.services import cameras, fetching, verkada

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "verkada_pricing.html"
URL = "https://www.verkada.com/pricing/"


def _fetcher() -> fetching.FakeFetcher:
    return fetching.FakeFetcher({URL: FIXTURE.read_bytes()})


def test_parse_pricing_reads_camera_cards_only() -> None:
    entries = verkada.parse_pricing(FIXTURE.read_text(encoding="utf-8"))
    by_model = {e.model: e for e in entries}
    assert sorted(by_model) == ["CD22", "CD32-E", "CD43-F", "CM42-S"]
    assert by_model["CD22"].price_usd == 799.0
    assert by_model["CD22"].series == "Indoor dome series"
    assert by_model["CD32-E"].price_usd == 1199.0
    assert by_model["CD43-F"].price_usd == 1499.0
    assert by_model["CM42-S"].price_usd is None
    assert "$799 USD MSRP" in by_model["CD22"].quote
    assert by_model["CD22"].quote.startswith("CD22")


def test_parse_pricing_rejects_a_page_without_cards() -> None:
    with pytest.raises(verkada.VerkadaError):
        verkada.parse_pricing("<html><body><h2>Video Security</h2></body></html>")


def test_sync_creates_rows_flags_research_and_records_prices(conn) -> None:  # type: ignore[no-untyped-def]
    result = verkada.run_catalog(conn, _fetcher(), URL)
    assert result.lineup == 4
    assert sorted(result.created) == ["CD22", "CD32-E", "CD43-F", "CM42-S"]
    assert result.prices == {"CD22": 799.0, "CD32-E": 1199.0, "CD43-F": 1499.0}
    assert result.unpriced == ["CM42-S"]
    assert result.requests_added > 0
    cd22 = cameras.resolve(conn, "Verkada", "CD22")
    values = cameras.read_values(conn, cd22.id)
    assert values["msrp_usd"] == 799.0
    assert values["latest"] == 1
    shown = cameras.show(conn, cd22.id)
    assert "resolution_mp" in shown.research_fields
    assert "form_factor" in shown.research_fields
    cm42 = cameras.resolve(conn, "Verkada", "CM42-S")
    assert cameras.read_values(conn, cm42.id)["msrp_usd"] is None
    changes = [c for c in cameras.history(conn, cd22.id) if c.field == "msrp_usd"]
    assert len(changes) == 1
    assert changes[0].source_quote is not None and "$799 USD MSRP" in changes[0].source_quote
    assert changes[0].quote_verified is True
    syncs = conn.execute("SELECT source_url, lineup FROM verkada_sync").fetchall()
    assert [(r[0], r[1]) for r in syncs] == [(URL, 4)]


def test_sync_is_idempotent_and_clears_latest_for_delisted(conn) -> None:  # type: ignore[no-untyped-def]
    verkada.run_catalog(conn, _fetcher(), URL)
    again = verkada.run_catalog(conn, _fetcher(), URL)
    assert again.created == []
    assert again.prices == {}
    assert again.requests_added == 0
    smaller = [
        e for e in verkada.parse_pricing(FIXTURE.read_text(encoding="utf-8")) if e.model != "CD22"
    ]
    result = verkada.sync_catalog(conn, smaller, URL, FIXTURE.read_text(encoding="utf-8"))
    assert result.no_longer_listed == ["CD22"]
    cd22 = cameras.resolve(conn, "Verkada", "CD22")
    assert cameras.read_values(conn, cd22.id)["latest"] == 0


def test_sync_flags_missing_fields_on_existing_camera(conn) -> None:  # type: ignore[no-untyped-def]
    existing = cameras.add(conn, "Verkada", "CD22", {"resolution_mp": 3.0})
    result = verkada.run_catalog(conn, _fetcher(), URL)
    assert sorted(result.created) == ["CD32-E", "CD43-F", "CM42-S"]
    assert result.existing == 1
    shown = cameras.show(conn, existing.id)
    assert "resolution_mp" not in shown.research_fields
    assert "form_factor" in shown.research_fields
    assert cameras.read_values(conn, existing.id)["msrp_usd"] == 799.0
