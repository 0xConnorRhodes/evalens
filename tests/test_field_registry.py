"""The field registry agrees with spec_field and the real schema; validators are table-driven."""

import sqlite3

import pytest

from camdb.services import fields
from camdb.services.fields import FIELDS, FieldType, FieldValueError

# SQLite declared type each registry type is stored as.
STORAGE = {
    FieldType.REAL: "REAL",
    FieldType.INTEGER: "INTEGER",
    FieldType.BOOL: "INTEGER",
    FieldType.REF: "INTEGER",
    FieldType.TEXT: "TEXT",
    FieldType.CHOICE: "TEXT",
    FieldType.LOOKUP: "TEXT",
    FieldType.DATE: "TEXT",
    FieldType.LIST: "TEXT",
}


def _columns(conn: sqlite3.Connection, table: str) -> dict[str, str]:
    return {r["name"]: r["type"] for r in conn.execute(f"PRAGMA table_info({table})")}


# ---------------------------------------------------------------- consistency (schema.md)


def test_registry_equals_spec_field(conn: sqlite3.Connection) -> None:
    rows = {r[0] for r in conn.execute("SELECT name FROM spec_field")}
    assert rows == set(FIELDS)


def test_column_fields_equal_camera_columns(conn: sqlite3.Connection) -> None:
    spec_columns = set(_columns(conn, "camera")) - fields.CAMERA_NON_FIELD_COLUMNS
    registry_columns = {f.column for f in FIELDS.values() if f.column is not None}
    assert registry_columns == spec_columns


def test_satellite_fields_equal_camera_satellite_tables(conn: sqlite3.Connection) -> None:
    tables = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_schema"
            " WHERE type = 'table' AND name LIKE 'camera\\_%' ESCAPE '\\'"
        )
    }
    registry_tables = {f.satellite.table for f in FIELDS.values() if f.satellite is not None}
    assert registry_tables == tables - fields.NON_FIELD_SATELLITES


@pytest.mark.parametrize("field", FIELDS.values(), ids=FIELDS.keys())
def test_field_storage_matches_schema(conn: sqlite3.Connection, field: fields.Field) -> None:
    assert (field.column is None) != (field.satellite is None)
    if field.column is not None:
        assert field.type is not FieldType.LIST
        assert _columns(conn, "camera")[field.column] == STORAGE[field.type]
    else:
        assert field.satellite is not None
        assert field.type is FieldType.LIST
        cols = _columns(conn, field.satellite.table)
        assert set(cols) == {"camera_id", field.satellite.value_column}
        assert cols[field.satellite.value_column] == STORAGE[field.type]


@pytest.mark.parametrize("field", FIELDS.values(), ids=FIELDS.keys())
def test_field_metadata_complete(field: fields.Field) -> None:
    assert field.label
    assert "?" in field.operators
    assert field.operators <= fields.ORDERED_OPS | fields.TEXT_OPS
    assert (field.research_hint is not None) == field.agent_writable
    assert bool(field.choices) == (field.type is FieldType.CHOICE)


CHOICE_FIELDS = [f for f in FIELDS.values() if f.type is FieldType.CHOICE]


@pytest.mark.parametrize("field", CHOICE_FIELDS, ids=[f.name for f in CHOICE_FIELDS])
def test_choice_values_match_the_check(conn: sqlite3.Connection, field: fields.Field) -> None:
    extra = {"channel_count": 1} if field.name == "channel_status" else {}
    for n, value in enumerate(field.choices):
        cols = {
            "manufacturer_id": 1,
            "model": f"M{n}",
            "model_key": f"m{n}",
            field.column: value,
            **extra,
        }
        names, marks = ", ".join(map(str, cols)), ", ".join("?" * len(cols))
        conn.execute(f"INSERT INTO camera ({names}) VALUES ({marks})", tuple(cols.values()))  # noqa: S608
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute(
            f"UPDATE camera SET {field.column} = 'not-a-choice'"  # noqa: S608
        )


# A valid sample per field, run through the validator and stored.
SAMPLES = {
    "datasheet": "1",
    "resolution_mp": "4.1",
    "form_factor": " Dome ",
    "channel_count": "4",
    "channel_status": "Inferred",
    "environment": "OUTDOOR",
    "onvif_status": "supported",
    "onvif_profiles": "s, t,G",
    "mounts": ["Wall", "pole"],
    "varifocal": "yes",
    "rtsp": False,
    "release_date": "2023-05",
    "discontinued_date": "2025-01-15",
    "end_of_support_date": "2030-12",
    "msrp_usd": 899,
    "latest": "yes",
    "no_equivalent": 0,
    "notes": " ok ",
}


def test_every_field_has_a_sample() -> None:
    assert set(SAMPLES) == set(FIELDS)


def test_validated_samples_are_storable(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO datasheet (id, url, fetched_via) VALUES (1, 'https://x', 'direct')")
    conn.execute(
        "INSERT INTO camera (id, manufacturer_id, model, model_key) VALUES (1, 1, 'M', 'm')"
    )
    values = {name: FIELDS[name].validate(raw) for name, raw in SAMPLES.items()}
    columns = {FIELDS[n].column: v for n, v in values.items() if FIELDS[n].column is not None}
    assignments = ", ".join(f"{c} = ?" for c in columns)
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(f"UPDATE camera SET {assignments} WHERE id = 1", tuple(columns.values()))  # noqa: S608
    for name, value in values.items():
        field = FIELDS[name]
        if field.satellite is not None:
            assert isinstance(value, list)
            sat = field.satellite
            conn.executemany(
                f"INSERT INTO {sat.table} (camera_id, {sat.value_column}) VALUES (1, ?)",  # noqa: S608
                [(v,) for v in value],
            )
    conn.execute("COMMIT")
    row = conn.execute("SELECT * FROM camera WHERE id = 1").fetchone()
    assert row["form_factor"] == "dome"
    assert row["varifocal"] == 1
    assert row["msrp_usd"] == 899.0


# ---------------------------------------------------------------- validators


@pytest.mark.parametrize(
    ("validator", "raw", "expected"),
    [
        (fields.positive_real, "4.1", 4.1),
        (fields.positive_real, 8, 8.0),
        (fields.positive_real, " 0.3 ", 0.3),
        (fields.positive_int, "4", 4),
        (fields.positive_int, 2.0, 2),
        (fields.boolean, "Yes", 1),
        (fields.boolean, "off", 0),
        (fields.boolean, True, 1),
        (fields.boolean, 0, 0),
        (fields.iso_date, "2024-02-29", "2024-02-29"),
        (fields.iso_date, " 2024-02 ", "2024-02"),
        (fields.text, "  hi ", "hi"),
        (fields.text, "   ", None),
        (fields.lookup_name, " PTZ ", "ptz"),
        (fields.onvif_profile_code, "t", "T"),
        (fields.list_of(fields.onvif_profile_code), "T,s,,S", ["S", "T"]),
        (fields.list_of(fields.lookup_name), ("Wall", "wall", "Pole"), ["pole", "wall"]),
        (fields.choice(("a", "b")), " B ", "b"),
    ],
)
def test_validator_accepts(validator: fields.Validator, raw: object, expected: object) -> None:
    assert validator(raw) == expected


@pytest.mark.parametrize(
    ("validator", "raw"),
    [
        (fields.positive_real, 0),
        (fields.positive_real, -1.5),
        (fields.positive_real, "4MP"),
        (fields.positive_real, float("nan")),
        (fields.positive_real, float("inf")),
        (fields.positive_real, True),
        (fields.positive_int, 0),
        (fields.positive_int, 2.5),
        (fields.positive_int, "two"),
        (fields.positive_int, False),
        (fields.boolean, 2),
        (fields.boolean, "maybe"),
        (fields.boolean, 1.0),
        (fields.iso_date, "2024-13"),
        (fields.iso_date, "2024-02-30"),
        (fields.iso_date, "2024"),
        (fields.iso_date, "2024/01/01"),
        (fields.iso_date, 20240101),
        (fields.text, 5),
        (fields.lookup_name, "  "),
        (fields.onvif_profile_code, "ST"),
        (fields.onvif_profile_code, "1"),
        (fields.list_of(fields.onvif_profile_code), 7),
        (fields.choice(("a", "b")), "c"),
        (fields.choice(("a", "b")), 1),
    ],
)
def test_validator_rejects(validator: fields.Validator, raw: object) -> None:
    with pytest.raises(FieldValueError):
        validator(raw)


@pytest.mark.parametrize(
    ("name", "expected"), [("resolution_mp", None), ("notes", None), ("mounts", [])]
)
def test_none_clears(name: str, expected: object) -> None:
    assert FIELDS[name].validate(None) == expected


def test_unknown_field_names_the_known_ones() -> None:
    with pytest.raises(FieldValueError, match="resolution_mp"):
        fields.get("lens_mm")


def test_channel_status_hint_forbids_verified() -> None:
    hint = FIELDS["channel_status"].research_hint
    assert hint is not None and "inferred" in hint
