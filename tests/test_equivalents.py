"""Verkada equivalents: the old matcher's behavior checklist, rewritten against evalens."""

import sqlite3

import pytest

from evalens.services import cameras, equivalents
from evalens.services.equivalents import Candidate, Spec


def C(model: str, ff: str, mp: float | None, env: str = "outdoor", **kw: object) -> Candidate:
    return Candidate(
        hash(model) & 0xFFFF,
        model,
        Spec(ff, mp, env, kw.get("lenses"), kw.get("vari")),  # type: ignore[arg-type]
        kw.get("msrp"),  # type: ignore[arg-type]
    )


LINEUP = [
    C("BUL-5", "bullet", 5.0),
    C("BUL-8", "bullet", 8.0),
    C("DOME-5I", "dome", 5.0, "indoor"),
    C("DOME-5VI", "dome", 5.0, "indoor", vari=True),
    C("DOME-8VI", "dome", 8.0, "indoor", vari=True),
    C("DOME-5VO", "dome", 5.0, "outdoor", vari=True),
    C("DOME-8VO", "dome", 8.0, "outdoor", vari=True),
    C("MULTI-4x5", "multisensor", 5.0, lenses=4),
    C("MULTI-4x8", "multisensor", 8.0, lenses=4),
    C("MULTI-2x5", "multisensor", 5.0, lenses=2),
    C("FISH-12", "fisheye", 12.5),
    C("MINI-5", "mini", 5.0, "indoor"),
]


def _match(spec: Spec, pool: list[Candidate] = LINEUP) -> str | None:
    found = equivalents.match(spec, pool)
    return None if found is None else found.model


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        pytest.param(Spec("bullet", 4.0), "BUL-5", id="rounds up to the next tier"),
        pytest.param(Spec("bullet", 5.0), "BUL-5", id="exact tier"),
        pytest.param(Spec("bullet", 6.0), "BUL-8", id="between tiers rounds up"),
        pytest.param(Spec("bullet", 12.0), "BUL-8", id="above every tier takes the largest"),
        pytest.param(Spec("bullet", None), None, id="unknown resolution matches nothing"),
        pytest.param(Spec("box", 2.0), "BUL-5", id="box maps to bullet"),
        pytest.param(Spec("turret", 4.0), None, id="no such form factor"),
        pytest.param(Spec(None, 4.0), None, id="no form factor"),
        pytest.param(Spec("Fisheye", 6.0), "FISH-12", id="form factor case-insensitive"),
        pytest.param(Spec("multisensor", 5.0, channel_count=4), "MULTI-4x5", id="4 lens"),
        pytest.param(Spec("multisensor", 5.0, channel_count=2), "MULTI-2x5", id="2 lens"),
        pytest.param(Spec("multisensor", 6.0, channel_count=3), "MULTI-4x8", id="3 lens is 4"),
        pytest.param(Spec("multisensor", 5.0, channel_count=6), "MULTI-2x5", id="lens count retry"),
        pytest.param(Spec("multisensor", 5.0), "MULTI-2x5", id="no lens count: no narrowing"),
        pytest.param(Spec("dome", 5.0, "indoor"), "DOME-5I", id="environment narrows"),
        pytest.param(Spec("mini", 5.0, "outdoor"), "MINI-5", id="environment falls back"),
        pytest.param(Spec("dome", 5.0, "indoor", varifocal=True), "DOME-5VI", id="varifocal"),
        pytest.param(Spec("dome", 5.0, "outdoor", varifocal=False), "DOME-5VO", id="fixed"),
        pytest.param(Spec("dome", 8.0, "indoor"), "DOME-8VI", id="tier over lens type"),
    ],
)
def test_match(spec: Spec, expected: str | None) -> None:
    assert _match(spec) == expected


def test_varifocal_prefers_fixed_when_no_varifocal_candidate() -> None:
    pool = [C("A-FIXED", "dome", 5.0), C("B-OTHER", "bullet", 5.0)]
    assert _match(Spec("dome", 5.0, varifocal=True), pool) == "A-FIXED"


def test_ties_resolve_by_model_name() -> None:
    pool = [C("ZZ-1", "bullet", 5.0), C("AA-1", "bullet", 5.0)]
    assert _match(Spec("bullet", 5.0), pool) == "AA-1"


@pytest.mark.parametrize(
    ("mp", "tiers", "tier"),
    [(None, [5.0], None), (3.0, [], None), (3.0, [8.0, 5.0], 5.0), (9.0, [5.0, 8.0], 8.0)],
)
def test_resolution_tier(mp: float | None, tiers: list[float], tier: float | None) -> None:
    assert equivalents.resolution_tier(mp, tiers) == tier


def _verkada(conn: sqlite3.Connection, model: str, **values: object) -> None:
    base: dict[str, object] = {
        "form_factor": "bullet",
        "resolution_mp": 5,
        "environment": "outdoor",
    }
    cameras.add(conn, "Verkada", model, base | values)


def test_candidates_are_latest_and_not_excluded(conn: sqlite3.Connection) -> None:
    _verkada(conn, "CB-NEW", latest=True, msrp_usd=999)
    _verkada(conn, "CB-OLD", latest=False)
    _verkada(conn, "CB-UNKNOWN")
    _verkada(conn, "CB-SKIP", latest=True, no_equivalent=True)
    cameras.add(conn, "Axis", "P1", {"form_factor": "bullet", "resolution_mp": 5, "latest": True})
    found = equivalents.load_candidates(conn)
    assert [(c.model, c.msrp_usd) for c in found] == [("CB-NEW", 999.0)]
