"""Filter language: parsing, validation, compilation, and results against a real store."""

import sqlite3

import pytest

from evalens.services import cameras, filters, manufacturers
from evalens.services.filters import FilterError, Term


@pytest.mark.parametrize(
    ("text", "term"),
    [
        ("resolution_mp>=4", Term("resolution_mp", ">=", ("4",))),
        ("resolution_mp >= 4", Term("resolution_mp", ">=", ("4",))),
        ("resolution_mp>4", Term("resolution_mp", ">", ("4",))),
        ("resolution_mp<=4", Term("resolution_mp", "<=", ("4",))),
        ("resolution_mp<4", Term("resolution_mp", "<", ("4",))),
        ("environment=outdoor", Term("environment", "=", ("outdoor",))),
        ("environment!=outdoor", Term("environment", "!=", ("outdoor",))),
        ("form_factor=dome,bullet", Term("form_factor", "=", ("dome", "bullet"))),
        ("form_factor = dome , bullet ,", Term("form_factor", "=", ("dome", "bullet"))),
        ("notes~night", Term("notes", "~", ("night",))),
        ("model~P32", Term("model", "~", ("P32",))),
        ("datasheet?", Term("datasheet", "?")),
        ("!datasheet?", Term("datasheet", "!?")),
        ("! mounts ?", Term("mounts", "!?")),
        ("notes~a=b", Term("notes", "~", ("a=b",))),
    ],
)
def test_parse(text: str, term: Term) -> None:
    assert filters.parse(text) == term


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("resolutoin>4", "did you mean resolution_mp"),
        ("bogus=1", "unknown filter field 'bogus'"),
        ("resolution_mp", "cannot parse filter"),
        ("resolution_mp>=", "has no value"),
        ("=4", "cannot parse filter"),
        ("resolution_mp=>4", "not a positive number"),
    ],
)
def test_parse_errors(text: str, message: str) -> None:
    with pytest.raises(FilterError, match=message):
        filters.compile_where([text])


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("environment>indoor", "operator '>' is not supported on 'environment'"),
        ("resolution_mp~4", "operator '~' is not supported"),
        ("datasheet=3", "operator '=' is not supported on 'datasheet'"),
        ("status~new", "operator '~' is not supported"),
        ("environment=space", "not one of indoor, outdoor, both"),
        ("release_date>2020", "not a date"),
        ("rtsp=maybe", "not yes or no"),
    ],
)
def test_operator_and_value_validation(text: str, message: str) -> None:
    with pytest.raises(FilterError, match=message):
        filters.compile_where([text])


def test_compiled_sql_is_parameterized() -> None:
    hostile = "notes~'); DROP TABLE camera; --"
    compiled = filters.compile_where([hostile, "form_factor=dome,bullet"])
    assert "DROP" not in compiled.sql
    assert "dome" not in compiled.sql
    assert compiled.sql.count("?") == len(compiled.params) == 3
    assert compiled.params[0] == "%'); drop table camera; --%"


def test_like_wildcards_are_escaped() -> None:
    compiled = filters.compile_where(["notes~50%_off"])
    assert compiled.params == ["%50\\%\\_off%"]


def test_no_terms_is_true() -> None:
    assert filters.compile_where([]).sql == "TRUE"


# ---------------------------------------------------------------- against the store


@pytest.fixture
def populated(conn: sqlite3.Connection) -> sqlite3.Connection:
    manufacturers.add(conn, "Acme", "third_party")
    rows = {
        ("Axis", "P3245-LVE"): {
            "resolution_mp": 2,
            "form_factor": "dome",
            "environment": "outdoor",
            "mounts": "wall,ceiling",
            "onvif_profiles": "S,T",
            "rtsp": "yes",
            "release_date": "2019-06",
            "notes": "Night vision 50% better",
        },
        ("Axis", "Q1615"): {"resolution_mp": 8, "form_factor": "box", "environment": "indoor"},
        ("Hanwha", "XNV-8080R"): {
            "resolution_mp": 5,
            "form_factor": "dome",
            "mounts": "pole",
            "rtsp": "no",
            "release_date": "2021-02-10",
        },
        ("Acme", "Thing"): {},
    }
    for (m, model), values in rows.items():
        cameras.add(conn, m, model, values)
    return conn


def _models(conn: sqlite3.Connection, *where: str) -> list[str]:
    return [r.model for r in cameras.list_cameras(conn, cameras.ListQuery(where=where))]


@pytest.mark.parametrize(
    ("where", "expected"),
    [
        ((), ["Thing", "P3245-LVE", "Q1615", "XNV-8080R"]),
        (("resolution_mp>=5",), ["Q1615", "XNV-8080R"]),
        (("resolution_mp>5",), ["Q1615"]),
        (("resolution_mp<5",), ["P3245-LVE"]),
        (("resolution_mp<=5", "form_factor=dome"), ["P3245-LVE", "XNV-8080R"]),
        (("form_factor=box,dome",), ["P3245-LVE", "Q1615", "XNV-8080R"]),
        (("form_factor=DOME",), ["P3245-LVE", "XNV-8080R"]),
        (("environment!=outdoor",), ["Thing", "Q1615", "XNV-8080R"]),
        (("environment?",), ["P3245-LVE", "Q1615"]),
        (("!environment?",), ["Thing", "XNV-8080R"]),
        (("mounts=wall",), ["P3245-LVE"]),
        (("mounts=pole,ceiling",), ["P3245-LVE", "XNV-8080R"]),
        (("mounts!=wall",), ["Thing", "Q1615", "XNV-8080R"]),
        (("mounts~eil",), ["P3245-LVE"]),
        (("mounts?",), ["P3245-LVE", "XNV-8080R"]),
        (("!mounts?",), ["Thing", "Q1615"]),
        (("onvif_profiles=t",), ["P3245-LVE"]),
        (("rtsp=yes",), ["P3245-LVE"]),
        (("rtsp=no",), ["XNV-8080R"]),
        (("release_date>=2020-01",), ["XNV-8080R"]),
        (("release_date<2020-01-01",), ["P3245-LVE"]),
        (("notes~NIGHT",), ["P3245-LVE"]),
        (("notes~50%",), ["P3245-LVE"]),
        (("notes~5_%",), []),
        (("model~xnv",), ["XNV-8080R"]),
        (("manufacturer=axis",), ["P3245-LVE", "Q1615"]),
        (("manufacturer!=axis", "kind=third_party"), ["Thing", "XNV-8080R"]),
        (("status=new",), ["Thing", "P3245-LVE", "Q1615", "XNV-8080R"]),
    ],
)
def test_filter_results(
    populated: sqlite3.Connection, where: tuple[str, ...], expected: list[str]
) -> None:
    assert _models(populated, *where) == expected


def test_injection_text_matches_nothing_and_harms_nothing(populated: sqlite3.Connection) -> None:
    assert _models(populated, "notes~'; DROP TABLE camera; --") == []
    assert _models(populated, "model=x' OR '1'='1") == []
    assert populated.execute("SELECT count(*) FROM camera").fetchone()[0] == 4


def test_manufacturer_and_kind_flags(populated: sqlite3.Connection) -> None:
    q = cameras.ListQuery(manufacturers=["axis communications,Acme"])
    assert [r.model for r in cameras.list_cameras(populated, q)] == ["Thing", "P3245-LVE", "Q1615"]
    q = cameras.ListQuery(kind="verkada")
    assert cameras.list_cameras(populated, q) == []
