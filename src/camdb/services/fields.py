"""The field registry: the single definition of every camera spec field.

The CLI ``set`` command, web forms, the filter compiler, agent tool schemas,
the bundle format, and the research prompt's field guidance all derive from
:data:`FIELDS`. Adding a field is one migration plus one entry here; the
consistency test (registry = ``spec_field`` rows = camera columns and field
satellites) fails if either half is missing (docs/spec/schema.md).

Validators take a raw value (a Python value or the string a user typed) and
return the canonical stored value, or raise :class:`FieldValueError`.
``None`` always means "clear the field" and passes through unchanged (an
empty list for multi-valued fields).
"""

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from types import MappingProxyType


class FieldType(StrEnum):
    REAL = "real"
    INTEGER = "integer"
    TEXT = "text"
    CHOICE = "choice"  # closed enum, CHECK-enforced
    LOOKUP = "lookup"  # growable enum, FK to a lookup table
    BOOL = "bool"  # INTEGER 0/1, NULL = unknown
    DATE = "date"  # YYYY-MM-DD or YYYY-MM
    LIST = "list"  # many values per camera, a satellite table
    REF = "ref"  # id of a row in another table


class FieldValueError(ValueError):
    """A value a field's validator rejected; the message names the field and the value."""


# Filter operators (docs/spec/cli.md). "?" is is-set; "!FIELD?" negates it.
# On LIST fields "=" means contains.
ORDERED_OPS = frozenset({"=", "!=", ">", ">=", "<", "<=", "?"})
TEXT_OPS = frozenset({"=", "!=", "~", "?"})
EQUALITY_OPS = frozenset({"=", "!=", "?"})
PRESENCE_OPS = frozenset({"?"})

Validator = Callable[[object], object]


@dataclass(frozen=True, slots=True)
class Satellite:
    """Where a multi-valued field lives: ``table(camera_id, value_column)``."""

    table: str
    value_column: str


@dataclass(frozen=True, slots=True)
class Field:
    name: str
    type: FieldType
    label: str
    validator: Validator
    operators: frozenset[str]
    agent_writable: bool
    research_hint: str | None
    column: str | None = None  # camera column holding the value
    satellite: Satellite | None = None  # or the satellite table holding the values
    choices: tuple[str, ...] = ()  # CHOICE fields: the allowed values

    def validate(self, value: object) -> object:
        if value is None:
            return [] if self.type is FieldType.LIST else None
        return self.validator(value)


# Camera columns that are identity or bookkeeping, not spec fields.
CAMERA_NON_FIELD_COLUMNS = frozenset(
    {"id", "manufacturer_id", "model", "model_key", "status", "created_at", "updated_at"}
)
# camera_* satellite tables that are not spec fields.
NON_FIELD_SATELLITES = frozenset({"camera_alias"})


# ------------------------------------------------------------------ validators


def _fail(value: object, expected: str) -> FieldValueError:
    return FieldValueError(f"{value!r} is not {expected}")


def _number(value: object, expected: str) -> float:
    if isinstance(value, bool):
        raise _fail(value, expected)
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            raise _fail(value, expected) from None
    else:
        raise _fail(value, expected)
    if not math.isfinite(number):
        raise _fail(value, expected)
    return number


def positive_real(value: object) -> float:
    number = _number(value, "a positive number")
    if number <= 0:
        raise _fail(value, "a positive number")
    return number


def positive_int(value: object) -> int:
    number = _number(value, "a whole number of at least 1")
    if number < 1 or not number.is_integer():
        raise _fail(value, "a whole number of at least 1")
    return int(number)


_TRUE = frozenset({"1", "true", "yes", "y", "on"})
_FALSE = frozenset({"0", "false", "no", "n", "off"})


def boolean(value: object) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int) and value in (0, 1):
        return value
    if isinstance(value, str):
        text = value.strip().casefold()
        if text in _TRUE:
            return 1
        if text in _FALSE:
            return 0
    raise _fail(value, "yes or no")


_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH = re.compile(r"^\d{4}-\d{2}$")


def iso_date(value: object) -> str:
    """``YYYY-MM-DD`` or ``YYYY-MM``. A ``YYYY-MM`` value means "sometime in this month"."""
    expected = "a date (YYYY-MM-DD or YYYY-MM)"
    if not isinstance(value, str):
        raise _fail(value, expected)
    text = value.strip()
    try:
        if _DAY.match(text):
            date.fromisoformat(text)
        elif _MONTH.match(text):
            date.fromisoformat(text + "-01")
        else:
            raise _fail(value, expected)
    except ValueError:
        raise _fail(value, expected) from None
    return text


def text(value: object) -> str | None:
    if not isinstance(value, str):
        raise _fail(value, "text")
    stripped = value.strip()
    return stripped or None


def choice(choices: tuple[str, ...]) -> Validator:
    expected = "one of " + ", ".join(choices)

    def validate(value: object) -> str:
        if isinstance(value, str) and value.strip().casefold() in choices:
            return value.strip().casefold()
        raise _fail(value, expected)

    return validate


def lookup_name(value: object) -> str:
    """Shape only; membership is enforced by the lookup table's foreign key."""
    if isinstance(value, str) and value.strip():
        return value.strip().casefold()
    raise _fail(value, "a name")


def onvif_profile_code(value: object) -> str:
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z]", value.strip()):
        return value.strip().upper()
    raise _fail(value, "an ONVIF profile letter")


def list_of(item: Validator) -> Validator:
    """Accepts a list or a comma-separated string; returns sorted unique values."""

    def validate(value: object) -> list[object]:
        if isinstance(value, str):
            items: list[object] = [part for part in value.split(",") if part.strip()]
        elif isinstance(value, list | tuple | set | frozenset):
            items = list(value)
        else:
            raise _fail(value, "a list")
        return sorted({item(v) for v in items}, key=str)

    return validate


def record_id(value: object) -> int:
    return positive_int(value)


# ------------------------------------------------------------------ registry

_ENVIRONMENTS = ("indoor", "outdoor", "both")
_CHANNEL_STATUSES = ("inferred", "verified")
_ONVIF_STATUSES = ("supported", "unsupported", "unspecified")


def _choice_field(name: str, label: str, choices: tuple[str, ...], hint: str) -> Field:
    return Field(
        name,
        FieldType.CHOICE,
        label,
        choice(choices),
        EQUALITY_OPS,
        agent_writable=True,
        research_hint=hint,
        column=name,
        choices=choices,
    )


def _date_field(name: str, label: str, hint: str) -> Field:
    return Field(
        name,
        FieldType.DATE,
        label,
        iso_date,
        ORDERED_OPS,
        agent_writable=True,
        research_hint=hint,
        column=name,
    )


def _bool_field(name: str, label: str, hint: str) -> Field:
    return Field(
        name,
        FieldType.BOOL,
        label,
        boolean,
        EQUALITY_OPS,
        agent_writable=True,
        research_hint=hint,
        column=name,
    )


_ALL: tuple[Field, ...] = (
    Field(
        "datasheet",
        FieldType.REF,
        "Datasheet",
        record_id,
        PRESENCE_OPS,
        agent_writable=True,
        research_hint=(
            "Record the manufacturer datasheet before any other field; every other "
            "value must be quoted from it."
        ),
        column="datasheet_id",
    ),
    Field(
        "resolution_mp",
        FieldType.REAL,
        "Resolution (MP)",
        positive_real,
        ORDERED_OPS,
        agent_writable=True,
        research_hint=(
            "Effective resolution in megapixels per sensor, from the stated pixel count "
            "(e.g. 2688x1520 is 4.1)."
        ),
        column="resolution_mp",
    ),
    Field(
        "form_factor",
        FieldType.LOOKUP,
        "Form factor",
        lookup_name,
        EQUALITY_OPS,
        agent_writable=True,
        research_hint="Housing type as the datasheet names it (dome, bullet, turret, ...).",
        column="form_factor",
    ),
    Field(
        "channel_count",
        FieldType.INTEGER,
        "Channels",
        positive_int,
        ORDERED_OPS,
        agent_writable=True,
        research_hint=(
            "Number of independent video streams/sensors the device presents; set "
            "channel_status with it."
        ),
        column="channel_count",
    ),
    _choice_field(
        "channel_status",
        "Channel status",
        _CHANNEL_STATUSES,
        "Always 'inferred' when written by research; only a human marks it verified.",
    ),
    _choice_field(
        "environment",
        "Environment",
        _ENVIRONMENTS,
        "'outdoor' when rated for outdoor use (IP66/IP67 or stated), 'indoor' when "
        "stated indoor-only, 'both' when explicitly rated for either.",
    ),
    _choice_field(
        "onvif_status",
        "ONVIF",
        _ONVIF_STATUSES,
        "'supported' only with named profiles; 'unspecified' when the datasheet is silent.",
    ),
    Field(
        "onvif_profiles",
        FieldType.LIST,
        "ONVIF profiles",
        list_of(onvif_profile_code),
        EQUALITY_OPS,
        agent_writable=True,
        research_hint="Profile letters listed on the datasheet (S, G, T, M, ...).",
        satellite=Satellite("camera_onvif_profile", "profile"),
    ),
    Field(
        "mounts",
        FieldType.LIST,
        "Mounts",
        list_of(lookup_name),
        TEXT_OPS,
        agent_writable=True,
        research_hint="Mounting options the datasheet lists (wall, ceiling, pole, ...).",
        satellite=Satellite("camera_mount", "mount"),
    ),
    _bool_field(
        "varifocal",
        "Varifocal",
        "Yes for a varifocal or motorized zoom lens; no for a fixed lens.",
    ),
    _bool_field("rtsp", "RTSP", "Yes when the datasheet lists RTSP among supported protocols."),
    _date_field(
        "release_date",
        "Released",
        "Product release or announcement date; YYYY-MM when only the month is known.",
    ),
    _date_field(
        "discontinued_date",
        "Discontinued",
        "End-of-sale date from the manufacturer's discontinuation notice.",
    ),
    _date_field(
        "end_of_support_date",
        "End of support",
        "End of firmware/technical support date from the manufacturer.",
    ),
    Field(
        "msrp_usd",
        FieldType.REAL,
        "MSRP (USD)",
        positive_real,
        ORDERED_OPS,
        agent_writable=True,
        research_hint=(
            "The manufacturer's published list price in USD, quoted from its pricing "
            "page; leave unset when no price is published. Never estimate."
        ),
        column="msrp_usd",
    ),
    Field(
        "latest",
        FieldType.BOOL,
        "Latest model",
        boolean,
        EQUALITY_OPS,
        agent_writable=True,
        research_hint=(
            "Verkada cameras only: yes when the model is in Verkada's current lineup, "
            "no when a newer generation replaced it."
        ),
        column="latest",
    ),
    Field(
        "no_equivalent",
        FieldType.BOOL,
        "Never an equivalent",
        boolean,
        EQUALITY_OPS,
        agent_writable=False,
        research_hint=None,
        column="no_equivalent",
    ),
    Field(
        "notes",
        FieldType.TEXT,
        "Notes",
        text,
        TEXT_OPS,
        agent_writable=False,
        research_hint=None,
        column="notes",
    ),
)

FIELDS: Mapping[str, Field] = MappingProxyType({f.name: f for f in _ALL})


def get(name: str) -> Field:
    try:
        return FIELDS[name]
    except KeyError:
        raise FieldValueError(
            f"unknown field {name!r}; known fields: {', '.join(FIELDS)}"
        ) from None
