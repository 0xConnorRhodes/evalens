"""The compatibility classification: the one place it is decided (docs/spec/quality.md).

A third-party camera is classified once, on the Verkada compatibility
ladder; the compatibility report shows the ladder rung and the CCQ form
shows the same classification mapped onto the form's dropdown. Both views
live here so they cannot drift apart. A test asserts no other module
spells these values.

The ladder, first match wins:

1. listed on Verkada's HCL;
2. ONVIF supported with Profile S;
3. ONVIF support stated without a profile ("unspecified");
4. RTSP supported;
5. not compatible (including a camera the database knows nothing about).
"""

from dataclasses import dataclass
from enum import StrEnum


class Compatibility(StrEnum):
    """Ladder rungs. The values are the compatibility report's cell text."""

    HCL = "listed on Verkada hcl"
    ONVIF_S = "onvif profile s supported"
    ONVIF_UNSPECIFIED = "onvif profiles unspecified"
    RTSP = "rtsp supported"
    NOT_COMPATIBLE = "not compatible"


class Group(StrEnum):
    """The compatibility report's summary groups (and fill colors)."""

    KNOWN = "Known compatible"
    TESTING = "Requires onsite testing"
    NOT = "Not compatible"


GROUP_OF: dict[Compatibility, Group] = {
    Compatibility.HCL: Group.KNOWN,
    Compatibility.ONVIF_S: Group.KNOWN,
    Compatibility.ONVIF_UNSPECIFIED: Group.TESTING,
    Compatibility.RTSP: Group.TESTING,
    Compatibility.NOT_COMPATIBLE: Group.NOT,
}


class CcqValue(StrEnum):
    """The CCQ form's Compatibility dropdown, in the form's order."""

    HCL = "Part of the HCL"
    RTSP_HCL = "Validated RTSP Camera in HCL"
    ONVIF_S = "ONVIF Profile S Conformant"
    ONVIF_UNSPECIFIED = "ONVIF support listed. Profile not specified"
    UNKNOWN = "Unknown"


CCQ_OPTIONS: tuple[str, ...] = tuple(v.value for v in CcqValue)

# The HCL mirror carries no RTSP-versus-ONVIF distinction, so a listed camera
# is always "Part of the HCL" and RTSP_HCL is offered by the dropdown but never
# chosen. RTSP-only and not-compatible cameras are "Unknown" on the form.
CCQ_OF: dict[Compatibility, CcqValue] = {
    Compatibility.HCL: CcqValue.HCL,
    Compatibility.ONVIF_S: CcqValue.ONVIF_S,
    Compatibility.ONVIF_UNSPECIFIED: CcqValue.ONVIF_UNSPECIFIED,
    Compatibility.RTSP: CcqValue.UNKNOWN,
    Compatibility.NOT_COMPATIBLE: CcqValue.UNKNOWN,
}


@dataclass(frozen=True, slots=True)
class Facts:
    """What the ladder looks at. ``None`` means unknown."""

    hcl_listed: bool = False
    onvif_status: str | None = None
    onvif_profiles: tuple[str, ...] = ()
    rtsp: bool | None = None


def classify(facts: Facts | None) -> Compatibility:
    """The ladder rung for a camera (``None``: no camera record at all)."""
    if facts is None:
        return Compatibility.NOT_COMPATIBLE
    if facts.hcl_listed:
        return Compatibility.HCL
    if facts.onvif_status == "supported" and "S" in facts.onvif_profiles:
        return Compatibility.ONVIF_S
    if facts.onvif_status == "unspecified":
        return Compatibility.ONVIF_UNSPECIFIED
    if facts.rtsp:
        return Compatibility.RTSP
    return Compatibility.NOT_COMPATIBLE


def group(value: Compatibility) -> Group:
    return GROUP_OF[value]


def ccq_value(value: Compatibility) -> CcqValue:
    """The CCQ dropdown value for a ladder rung."""
    return CCQ_OF[value]
