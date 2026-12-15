"""Normalized matching keys. The one place a name becomes a key.

``model`` and ``manufacturer.name`` are display text; the ``*_key`` columns
hold these normalized forms and carry the UNIQUE constraints.
"""

import re
import unicodedata

_NON_ALNUM = re.compile(r"[^0-9a-z]+")
_SPACE = re.compile(r"\s+")


def manufacturer_key(name: str) -> str:
    """Key for a manufacturer spelling: case-, accent-width-, and punctuation-insensitive.

    ``"Panasonic / i-PRO"`` and ``"panasonic i pro"`` share a key.
    """
    return _NON_ALNUM.sub("", unicodedata.normalize("NFKC", name).casefold())


def model_key(model: str) -> str:
    """Key for a model string: case-insensitive with whitespace collapsed.

    Punctuation is significant in model numbers (``P3245-LVE`` is not
    ``P3245LV-E``), so only case and spacing are normalized.
    """
    return _SPACE.sub(" ", unicodedata.normalize("NFKC", model).casefold()).strip()
