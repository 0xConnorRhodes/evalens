"""Settings precedence and attribution: flags > env > ./evalens.toml > user config > defaults."""

import tomllib
from pathlib import Path

import pytest

from evalens.services import config
from evalens.services.config import ConfigFile
from evalens.services.errors import UsageError

LOCAL = Path("/work/evalens.toml")
USER = Path("/home/u/.config/evalens/config.toml")
DEFAULTS = {"data_dir": Path("/home/u/.local/share/evalens")}


def _resolve(**kw: object) -> config.Settings:
    return config.resolve(defaults=DEFAULTS, **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("layers", "value", "source"),
    [
        ({}, "auto", "default"),
        ({"user": {"research": {"auth": "login"}}}, "login", str(USER)),
        (
            {"user": {"research": {"auth": "login"}}, "local": {"research": {"auth": "api_key"}}},
            "api_key",
            str(LOCAL),
        ),
        (
            {
                "local": {"research": {"auth": "api_key"}},
                "env": {"EVALENS_RESEARCH_AUTH": "inherit"},
            },
            "inherit",
            "env EVALENS_RESEARCH_AUTH",
        ),
        (
            {"env": {"EVALENS_RESEARCH_AUTH": "inherit"}, "flags": {"research.auth": "login"}},
            "login",
            "flag",
        ),
    ],
)
def test_precedence(layers: dict[str, dict[str, object]], value: str, source: str) -> None:
    s = _resolve(
        flags=layers.get("flags"),
        env=layers.get("env"),
        local=ConfigFile(LOCAL, layers["local"]) if "local" in layers else None,
        user=ConfigFile(USER, layers["user"]) if "user" in layers else None,
    )
    assert s["research.auth"] == value
    assert s.values["research.auth"].source == source


def test_every_value_has_a_source() -> None:
    s = _resolve(
        env={"EVALENS_HCL_MAX_AGE_DAYS": "3"},
        user=ConfigFile(USER, {"report": {"open": True}}),
    )
    assert set(s.values) == set(config.SETTINGS)
    sources = {k: v.source for k, v in s.values.items()}
    assert sources["hcl.max_age_days"] == "env EVALENS_HCL_MAX_AGE_DAYS"
    assert sources["report.open"] == str(USER)
    assert sources["data_dir"] == "default"
    assert s["hcl.max_age_days"] == 3 and s["report.open"] is True


def test_datasheets_dir_follows_data_dir() -> None:
    s = _resolve(flags={"data_dir": "/srv/evalens"})
    assert s["datasheets_dir"] == Path("/srv/evalens/datasheets")
    shared = _resolve(local=ConfigFile(LOCAL, {"datasheets_dir": "shared/pdfs"}))
    assert shared["datasheets_dir"] == Path("/work/shared/pdfs")  # relative to the file


@pytest.mark.parametrize(
    ("env", "key", "value"),
    [
        ({"EVALENS_RESEARCH_SPEC": "form_factor, rtsp"}, "research.spec", ["form_factor", "rtsp"]),
        ({"EVALENS_REPORT_OPEN": "yes"}, "report.open", True),
        ({"EVALENS_REPORT_OPEN": "0"}, "report.open", False),
        ({"EVALENS_HCL_MAX_AGE_DAYS": "14"}, "hcl.max_age_days", 14),
        ({"EVALENS_DATA_DIR": "~/x"}, "data_dir", Path("~/x").expanduser()),
    ],
)
def test_env_coercion(env: dict[str, str], key: str, value: object) -> None:
    assert _resolve(env=env)[key] == value


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"env": {"EVALENS_RESEARCH_AUTH": "magic"}}, "env EVALENS_RESEARCH_AUTH: research.auth"),
        ({"env": {"EVALENS_REPORT_OPEN": "perhaps"}}, "true or false"),
        ({"user": ConfigFile(USER, {"hcl": {"max_age_days": "soon"}})}, "a whole number"),
        ({"local": ConfigFile(LOCAL, {"research": {"spec": [1, 2]}})}, "a list of names"),
    ],
)
def test_bad_values_name_their_source(kw: dict[str, object], message: str) -> None:
    with pytest.raises(UsageError, match=message):
        _resolve(**kw)


def test_env_values_are_not_echoed_in_errors() -> None:
    with pytest.raises(UsageError) as exc:
        _resolve(env={"EVALENS_HCL_MAX_AGE_DAYS": "s3cr3t-looking"})
    assert "s3cr3t" not in str(exc.value)
    assert "env EVALENS_HCL_MAX_AGE_DAYS" in str(exc.value)


def test_unknown_keys_reported() -> None:
    s = _resolve(user=ConfigFile(USER, {"reserch": {"auth": "login"}}))
    assert s.unknown == [f"{USER}: reserch.auth"]


def test_set_in_and_dumps_round_trip() -> None:
    doc = config.set_in({}, "research.spec", "form_factor, rtsp")
    doc = config.set_in(doc, "report.open", "true")
    doc = config.set_in(doc, "hcl.max_age_days", "3")
    doc = config.set_in(doc, "data_dir", '/srv/a "quoted" dir')
    parsed = tomllib.loads(config.dumps(doc))
    assert parsed == {
        "data_dir": '/srv/a "quoted" dir',
        "research": {"spec": ["form_factor", "rtsp"]},
        "report": {"open": True},
        "hcl": {"max_age_days": 3},
    }
    assert "research" not in config.set_in(parsed, "research.spec", None)
    with pytest.raises(UsageError, match="unknown setting"):
        config.set_in({}, "nope", "1")
    with pytest.raises(UsageError, match="one of auto"):
        config.set_in({}, "research.auth", "magic")
