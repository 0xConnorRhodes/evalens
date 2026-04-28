import re

VERKADA_RESOLUTIONS_MP = [3.0, 5.0, 8.0]

FORM_FACTOR_ALIASES = {
    "bullet": "bullet",
    "dome": "dome",
    "mini dome": "dome",
    "mini-dome": "dome",
    "flush mount dome": "dome",
    "fisheye dome": "dome",
    "fisheye": "dome",
    "2 lens multisensor": "multisensor",
    "3 lens multisensor": "multisensor",
    "4 lens multisensor": "multisensor",
}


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


def round_resolution(mp, available_mp=None):
    if mp is None:
        return None
    tiers = sorted(available_mp) if available_mp else sorted(VERKADA_RESOLUTIONS_MP)
    for avail in tiers:
        if avail >= mp:
            return avail
    return tiers[-1]


def normalize_form_factor(ff):
    if not ff:
        return None
    return FORM_FACTOR_ALIASES.get(ff.strip().lower())


def extract_channel_count(ff):
    if not ff:
        return None
    match = re.search(r"(\d+)\s*lens", ff, re.IGNORECASE)
    if match:
        return int(match.group(1))
    return None


def find_verkada_equivalent(verkada_coll, form_factor, resolution, environment=None):
    verkada_ff = normalize_form_factor(form_factor)
    if verkada_ff is None:
        return None

    mp = _get_megapixels(resolution)

    base_query = {"form_factor": verkada_ff}
    channel_count = extract_channel_count(form_factor)
    if channel_count is not None:
        base_query["channel_count"] = channel_count

    ff_candidates = list(verkada_coll.find(base_query))
    if not ff_candidates and "channel_count" in base_query:
        del base_query["channel_count"]
        ff_candidates = list(verkada_coll.find(base_query))

    if not ff_candidates:
        return None

    available_mp = sorted(
        {_get_megapixels(c.get("resolution")) for c in ff_candidates} - {None}
    )
    if not available_mp:
        return None

    target_mp = round_resolution(mp, available_mp)
    if target_mp is None:
        return None

    candidates = [
        c for c in ff_candidates if _get_megapixels(c.get("resolution")) == target_mp
    ]

    if not candidates:
        return None

    has_env_variety = len({c.get("environment") for c in candidates}) > 1

    if has_env_variety and environment:
        env_matches = [c for c in candidates if c.get("environment") == environment]
        if env_matches:
            return env_matches[0]

    if not environment or not has_env_variety:
        return candidates[0]

    outdoor_matches = [c for c in candidates if c.get("environment") == "outdoor"]
    return outdoor_matches[0] if outdoor_matches else candidates[0]
