import re
import warnings


def _get_megapixels(resolution):
    if isinstance(resolution, dict):
        mp = resolution.get("megapixels")
        return float(mp) if mp is not None else None
    if not resolution:
        return None
    s = str(resolution).strip().upper()
    if s == "4K" or s == "8MP":
        return 8.0
    match = re.match(r"([\d.]+)\s*MP", s)
    if match:
        return float(match.group(1))
    return None


def _resolve_resolution(mp, available_mp):
    if mp is None or not available_mp:
        return None
    tiers = sorted(available_mp)
    for avail in tiers:
        if avail >= mp:
            return avail
    return tiers[-1]


def extract_channel_count(ff):
    if not ff:
        return None
    match = re.search(r"(\d+)\s*lens", ff, re.IGNORECASE)
    if match:
        return int(match.group(1))
    return None


def find_verkada_equivalent(
    verkada_db, form_factor, resolution, environment=None, lens_type=None
):
    if not form_factor:
        return None

    ff = form_factor.strip().lower()

    if "3 lens" in ff:
        ff = ff.replace("3 lens", "4 lens")

    # Verkada does not make box cameras; map them to the closest equivalent
    # form factor, which is a bullet camera.
    if ff == "box":
        ff = "bullet"

    fields = {"latest": True, "form_factor": ff}
    channel_count = extract_channel_count(ff)
    if channel_count is not None:
        fields["lens_count"] = channel_count

    ff_candidates = [
        c for c in verkada_db.find(**fields) if c.get("skip") is not True
    ]
    if not ff_candidates and "lens_count" in fields:
        del fields["lens_count"]
        ff_candidates = [
            c for c in verkada_db.find(**fields) if c.get("skip") is not True
        ]

    if not ff_candidates:
        warnings.warn(f"No Verkada equivalent for form factor: '{form_factor}'")
        return None

    mp = _get_megapixels(resolution)

    if environment:
        env_matches = [c for c in ff_candidates if c.get("environment") == environment]
        if env_matches:
            ff_candidates = env_matches

    if lens_type:
        lt = lens_type.strip().lower()
        lt_matches = [c for c in ff_candidates if c.get("lens_type") == lt]
        if lt_matches:
            ff_candidates = lt_matches
        else:
            no_lt = [c for c in ff_candidates if not c.get("lens_type")]
            if no_lt:
                ff_candidates = no_lt

    available_mp = sorted(
        {_get_megapixels(c.get("resolution")) for c in ff_candidates} - {None}
    )
    if not available_mp:
        return None

    target_mp = _resolve_resolution(mp, available_mp)
    if target_mp is None:
        return None

    candidates = [
        c for c in ff_candidates if _get_megapixels(c.get("resolution")) == target_mp
    ]

    if not candidates:
        return None

    return candidates[0]
