"""Verkada equivalents: the closest current Verkada camera for a third-party camera.

Candidates are Verkada cameras marked ``latest`` and not marked
``no_equivalent``. Matching narrows them step by step:

1. Form factor, exact, with two special cases: Verkada makes no box
   cameras, so a box camera matches bullets; and Verkada makes no 3-lens
   multisensor, so a 3-lens multisensor matches 4-lens ones.
2. Lens count, for multisensors with a known channel count: keep the
   candidates with the same count; when none has it, retry without.
3. Environment: keep the same environment when any candidate has it.
4. Lens type: a varifocal camera keeps varifocal candidates when there are
   any, otherwise the fixed-lens ones. (A fixed or unknown lens does not
   narrow: a varifocal Verkada camera covers a fixed-lens need.)
5. Resolution: the smallest Verkada resolution tier at or above the
   camera's; above every tier, the largest. An unknown resolution matches
   nothing.

Ties resolve by model name, so the result is deterministic.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from evalens import db

BOX = "box"
BULLET = "bullet"
MULTISENSOR = "multisensor"


@dataclass(frozen=True, slots=True)
class Spec:
    """What matching looks at on either side. ``None`` means unknown."""

    form_factor: str | None
    resolution_mp: float | None
    environment: str | None = None
    channel_count: int | None = None
    varifocal: bool | None = None


@dataclass(frozen=True, slots=True)
class Candidate:
    camera_id: int
    model: str
    spec: Spec
    msrp_usd: float | None = None
    datasheet_url: str | None = None


def target_form_factor(spec: Spec) -> tuple[str | None, int | None]:
    """The Verkada form factor and lens count to look for."""
    ff = (spec.form_factor or "").strip().casefold() or None
    if ff == BOX:
        return BULLET, None
    lenses = spec.channel_count if ff == MULTISENSOR else None
    if lenses == 3:
        lenses = 4
    return ff, lenses


def resolution_tier(mp: float | None, tiers: Sequence[float]) -> float | None:
    """The smallest tier at or above ``mp``; the largest when ``mp`` exceeds all."""
    if mp is None or not tiers:
        return None
    ordered = sorted(set(tiers))
    for tier in ordered:
        if tier >= mp:
            return tier
    return ordered[-1]


def match(spec: Spec, candidates: Sequence[Candidate]) -> Candidate | None:
    """The Verkada equivalent for ``spec`` among ``candidates`` (already latest, not excluded)."""
    ff, lenses = target_form_factor(spec)
    if ff is None:
        return None
    pool = [c for c in candidates if (c.spec.form_factor or "").casefold() == ff]
    if lenses is not None:
        same = [c for c in pool if c.spec.channel_count == lenses]
        pool = same or pool
    if not pool:
        return None
    if spec.environment:
        same_env = [c for c in pool if c.spec.environment == spec.environment]
        pool = same_env or pool
    if spec.varifocal:
        vari = [c for c in pool if c.spec.varifocal]
        pool = vari or [c for c in pool if not c.spec.varifocal] or pool
    tier = resolution_tier(
        spec.resolution_mp, [c.spec.resolution_mp for c in pool if c.spec.resolution_mp]
    )
    if tier is None:
        return None
    hits = sorted((c for c in pool if c.spec.resolution_mp == tier), key=lambda c: c.model)
    return hits[0] if hits else None


def load_candidates(conn: db.Connection) -> list[Candidate]:
    """Verkada cameras eligible as equivalents: latest and not excluded."""
    rows = conn.execute(
        "SELECT c.id, c.model, c.model_key, c.form_factor, c.resolution_mp, c.environment,"
        " c.channel_count, c.varifocal, c.msrp_usd, d.url"
        " FROM camera_v AS c LEFT JOIN datasheet AS d ON d.id = c.datasheet_id"
        " WHERE c.kind = 'verkada' AND c.latest = 1 AND coalesce(c.no_equivalent, 0) = 0"
        " ORDER BY c.model_key"
    ).fetchall()
    return [
        Candidate(
            int(r["id"]),
            str(r["model"]),
            Spec(
                r["form_factor"],
                r["resolution_mp"],
                r["environment"],
                r["channel_count"],
                None if r["varifocal"] is None else bool(r["varifocal"]),
            ),
            r["msrp_usd"],
            r["url"],
        )
        for r in rows
    ]
