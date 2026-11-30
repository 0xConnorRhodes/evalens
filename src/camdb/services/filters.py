"""The filter language (docs/spec/cli.md), parsed and compiled to parameterized SQL.

One term per ``-w``; terms are ANDed. Grammar::

    FIELD OP VALUE     OP in = != > >= < <= ~   (~ is case-insensitive contains)
    FIELD?             the field is set
    !FIELD?            the field is not set

A comma in VALUE means any-of. On multi-valued fields ``=`` means contains.
``!=`` is the negation of ``=`` (so an unset field matches ``!=``). Field
names come from the field registry plus the identity fields below; each
value goes through the field's validator. Table and column names in the
SQL come only from the registry (the whitelist); user text only ever
reaches SQLite as a bound parameter.

The compiled clause is written against ``camera_v`` aliased as ``c``.
"""

import difflib
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from camdb.services import fields as registry
from camdb.services.errors import UsageError
from camdb.services.fields import FieldType, FieldValueError

OPERATORS = ("=", "!=", ">", ">=", "<", "<=", "~")


@dataclass(frozen=True, slots=True)
class _Identity:
    column: str
    operators: frozenset[str]


#: Camera identity columns that are filterable alongside the registry fields.
IDENTITY_FIELDS: dict[str, _Identity] = {
    "manufacturer": _Identity("manufacturer_name", frozenset({"=", "!=", "~", "?"})),
    "model": _Identity("model", frozenset({"=", "!=", "~", "?"})),
    "status": _Identity("status", frozenset({"=", "!="})),
    "kind": _Identity("kind", frozenset({"=", "!="})),
}


@dataclass(frozen=True, slots=True)
class Term:
    """One parsed filter term. ``op`` is one of OPERATORS, ``?`` (set) or ``!?`` (unset)."""

    field: str
    op: str
    values: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Compiled:
    sql: str
    params: list[object] = field(default_factory=list)


class FilterError(UsageError):
    pass


_PRESENCE = re.compile(r"^\s*(!?)\s*([A-Za-z_][A-Za-z0-9_]*)\s*\?\s*$")
_BINARY = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(!=|>=|<=|=|>|<|~)\s*(.*?)\s*$", re.S)


def known_fields() -> list[str]:
    return [*registry.FIELDS, *IDENTITY_FIELDS]


def _check_field(name: str) -> None:
    if name in registry.FIELDS or name in IDENTITY_FIELDS:
        return
    close = difflib.get_close_matches(name, known_fields(), n=3, cutoff=0.5)
    hint = f"; did you mean {' or '.join(close)}?" if close else ""
    raise FilterError(
        f"unknown filter field {name!r}{hint}",
        fix="fields: " + ", ".join(known_fields()),
    )


def parse(text: str) -> Term:
    """Parse one ``-w`` term."""
    m = _PRESENCE.match(text)
    if m:
        name = m[2]
        _check_field(name)
        return Term(name, "!?" if m[1] else "?")
    m = _BINARY.match(text)
    if not m:
        raise FilterError(
            f"cannot parse filter {text!r}; expected FIELD OP VALUE, FIELD?, or !FIELD?"
            f" with OP one of {' '.join(OPERATORS)}",
            fix="example: -w 'resolution_mp>=4'",
        )
    name, op, raw = m[1], m[2], m[3]
    _check_field(name)
    values = tuple(v.strip() for v in raw.split(",") if v.strip())
    if not values:
        raise FilterError(f"filter {text!r} has no value", fix=f"use '{name}?' to test is-set")
    return Term(name, op, values)


def _allowed(term: Term) -> frozenset[str]:
    if term.field in IDENTITY_FIELDS:
        return IDENTITY_FIELDS[term.field].operators
    return registry.FIELDS[term.field].operators


def _check_op(term: Term) -> None:
    base = "?" if term.op in ("?", "!?") else term.op
    allowed = _allowed(term)
    if base not in allowed:
        ops = " ".join(sorted(allowed - {"?"}))
        extra = ", FIELD?, !FIELD?" if "?" in allowed else ""
        raise FilterError(
            f"operator {base!r} is not supported on {term.field!r}; supported: {ops}{extra}"
        )


def _coerce(term: Term) -> list[object]:
    """Validate each value through the field's validator (contains-text passes raw)."""
    if term.op == "~" or term.field in IDENTITY_FIELDS:
        return list(term.values)
    f = registry.FIELDS[term.field]
    out: list[object] = []
    for raw in term.values:
        try:
            value = f.validate(raw)
        except FieldValueError as exc:
            raise FilterError(f"filter on {term.field!r}: {exc}") from None
        if isinstance(value, list):  # LIST fields validate to a list; one item per value
            out.extend(value)
        else:
            out.append(value)
    return out


def _like(value: object) -> str:
    text = str(value).casefold()
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _scalar(column: str, op: str, values: list[object], params: list[object]) -> str:
    col = f"c.{column}"
    if op == "~":
        parts = []
        for v in values:
            parts.append(f"lower({col}) LIKE ? ESCAPE '\\'")
            params.append(_like(v))
        return "(" + " OR ".join(parts) + ")"
    if op in ("=", "!="):
        marks = ", ".join("?" for _ in values)
        params.extend(values)
        eq = f"{col} IN ({marks})"
        return f"({eq})" if op == "=" else f"(NOT coalesce({eq}, 0))"
    parts = []
    for v in values:
        parts.append(f"{col} {op} ?")
        params.append(v)
    return "(" + " OR ".join(parts) + ")"


def _identity(term: Term, params: list[object]) -> str:
    column = IDENTITY_FIELDS[term.field].column
    if term.op in ("?", "!?"):
        return "TRUE" if term.op == "?" else "FALSE"
    values: list[object] = list(term.values)
    if term.field in ("manufacturer", "model") and term.op in ("=", "!="):
        # Case-insensitive equality on display names.
        marks = ", ".join("?" for _ in values)
        params.extend(str(v).casefold() for v in values)
        eq = f"lower(c.{column}) IN ({marks})"
        return f"({eq})" if term.op == "=" else f"(NOT {eq})"
    return _scalar(column, term.op, values, params)


def compile_term(term: Term, params: list[object]) -> str:
    _check_op(term)
    if term.field in IDENTITY_FIELDS:
        return _identity(term, params)
    f = registry.FIELDS[term.field]
    if f.satellite is not None:
        sat = f.satellite
        base = f"SELECT 1 FROM {sat.table} AS s WHERE s.camera_id = c.id"  # noqa: S608 - registry
        if term.op in ("?", "!?"):
            return f"({'' if term.op == '?' else 'NOT '}EXISTS ({base}))"
        values = _coerce(term)
        if term.op == "~":
            likes = []
            for v in values:
                likes.append(f"lower(s.{sat.value_column}) LIKE ? ESCAPE '\\'")
                params.append(_like(v))
            return f"(EXISTS ({base} AND ({' OR '.join(likes)})))"
        marks = ", ".join("?" for _ in values)
        params.extend(values)
        exists = f"EXISTS ({base} AND s.{sat.value_column} IN ({marks}))"
        return f"({exists})" if term.op == "=" else f"(NOT {exists})"
    if f.column is None:  # pragma: no cover - every non-satellite field has a column
        raise FilterError(f"{term.field!r} is not filterable")
    if term.op in ("?", "!?"):
        return f"(c.{f.column} IS {'NOT ' if term.op == '?' else ''}NULL)"
    if f.type is FieldType.TEXT and term.op in ("=", "!="):
        marks = ", ".join("?" for _ in term.values)
        params.extend(v.casefold() for v in term.values)
        eq = f"lower(c.{f.column}) IN ({marks})"
        return f"({eq})" if term.op == "=" else f"(NOT coalesce({eq}, 0))"
    return _scalar(f.column, term.op, _coerce(term), params)


def compile_terms(terms: Sequence[Term]) -> Compiled:
    """AND the terms into one WHERE clause over ``camera_v AS c``."""
    params: list[object] = []
    parts = [compile_term(t, params) for t in terms]
    return Compiled(" AND ".join(parts) if parts else "TRUE", params)


def compile_where(texts: Sequence[str]) -> Compiled:
    """Parse and compile raw ``-w`` strings."""
    return compile_terms([parse(t) for t in texts])
