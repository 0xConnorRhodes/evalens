"""Normalized matching keys (evalens.db.keys)."""

import pytest

from evalens.db import manufacturer_key, model_key


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("Axis", "axis"),
        ("  AXIS  Communications ", "axiscommunications"),
        ("Panasonic / i-PRO", "panasonicipro"),
        ("i-pro/panasonic", "ipropanasonic"),
        ("Hanwha (Samsung)", "hanwhasamsung"),
        ("\uff12N", "2n"),  # full-width digit, NFKC
        (
            "Hangzhou Hikvision Digital Technology Co., Ltd",
            "hangzhouhikvisiondigitaltechnologycoltd",
        ),
    ],
)
def test_manufacturer_key(name: str, key: str) -> None:
    assert manufacturer_key(name) == key


@pytest.mark.parametrize(
    ("model", "key"),
    [
        ("P3245-LVE", "p3245-lve"),
        ("  P3245-LVE ", "p3245-lve"),
        ("XNV-8080R", "xnv-8080r"),
        ("WV  S2136\tL", "wv s2136 l"),
        ("CD52", "cd52"),
    ],
)
def test_model_key(model: str, key: str) -> None:
    assert model_key(model) == key


def test_model_key_keeps_punctuation_significant() -> None:
    assert model_key("P3245-LVE") != model_key("P3245LV-E")


SPELLINGS = ["Axis", " i-PRO / Panasonic ", "ÅXIS", "\uff12N", "wv  S2136\tL", "", "ß-Straße", "ǅ"]


@pytest.mark.parametrize("text", SPELLINGS)
def test_keys_are_idempotent(text: str) -> None:
    assert manufacturer_key(manufacturer_key(text)) == manufacturer_key(text)
    assert model_key(model_key(text)) == model_key(text)
