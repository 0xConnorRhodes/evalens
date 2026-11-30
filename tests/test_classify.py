"""The compatibility classification: the ladder and its CCQ view, from one module."""

import ast
from pathlib import Path

import pytest

from camdb.services import classify
from camdb.services.classify import CcqValue, Compatibility, Facts

L = Compatibility


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        pytest.param(Facts(hcl_listed=True, onvif_status="unsupported"), L.HCL, id="hcl wins"),
        pytest.param(Facts(onvif_status="supported", onvif_profiles=("S",)), L.ONVIF_S, id="s"),
        pytest.param(
            Facts(onvif_status="supported", onvif_profiles=("G", "S", "T")), L.ONVIF_S, id="s+"
        ),
        pytest.param(
            Facts(onvif_status="supported", onvif_profiles=("G",)),
            L.NOT_COMPATIBLE,
            id="supported without S falls through",
        ),
        pytest.param(
            Facts(onvif_status="supported", onvif_profiles=("G",), rtsp=True),
            L.RTSP,
            id="supported without S then rtsp",
        ),
        pytest.param(Facts(onvif_status="unspecified"), L.ONVIF_UNSPECIFIED, id="unspecified"),
        pytest.param(Facts(rtsp=True), L.RTSP, id="rtsp without onvif"),
        pytest.param(Facts(onvif_status="unsupported", rtsp=True), L.RTSP, id="rtsp, no onvif"),
        pytest.param(Facts(onvif_status="unsupported"), L.NOT_COMPATIBLE, id="unsupported"),
        pytest.param(Facts(), L.NOT_COMPATIBLE, id="nothing known"),
        pytest.param(None, L.NOT_COMPATIBLE, id="no record"),
    ],
)
def test_ladder(facts: Facts | None, expected: Compatibility) -> None:
    assert classify.classify(facts) is expected


@pytest.mark.parametrize(
    ("rung", "ccq"),
    [
        (L.HCL, CcqValue.HCL),
        (L.ONVIF_S, CcqValue.ONVIF_S),
        (L.ONVIF_UNSPECIFIED, CcqValue.ONVIF_UNSPECIFIED),
        (L.RTSP, CcqValue.UNKNOWN),
        (L.NOT_COMPATIBLE, CcqValue.UNKNOWN),
    ],
)
def test_ccq_view_of_the_ladder(rung: Compatibility, ccq: CcqValue) -> None:
    assert classify.ccq_value(rung) is ccq


def test_every_rung_has_a_group_and_a_ccq_value() -> None:
    assert set(classify.GROUP_OF) == set(Compatibility)
    assert set(classify.CCQ_OF) == set(Compatibility)


def test_ccq_values_are_the_form_options_in_order() -> None:
    assert classify.CCQ_OPTIONS == (
        "Part of the HCL",
        "Validated RTSP Camera in HCL",
        "ONVIF Profile S Conformant",
        "ONVIF support listed. Profile not specified",
        "Unknown",
    )
    assert set(classify.CCQ_OF.values()) <= set(CcqValue)


SRC = Path(__file__).resolve().parents[1] / "src" / "camdb"
LADDER_TEXT = {v.value for v in Compatibility} | {v.value for v in CcqValue}


@pytest.mark.parametrize("path", sorted(SRC.rglob("*.py")), ids=lambda p: str(p.relative_to(SRC)))
def test_classification_lives_in_one_module(path: Path) -> None:
    """quality.md: the ladder exists exactly once; no other module spells its values."""
    if path.name == "classify.py":
        return
    strings = {
        n.value
        for n in ast.walk(ast.parse(path.read_text()))
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    }
    assert not strings & LADDER_TEXT
