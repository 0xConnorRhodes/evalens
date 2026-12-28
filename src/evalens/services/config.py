"""Settings: the key catalog and precedence resolution.

Precedence, highest first: flags; environment (``EVALENS_*``); ``./evalens.toml``
in the working directory (read-only, never written); the user config file;
built-in defaults. This module is pure: the front end reads the environment
and the files and passes their contents in, so services never read config
themselves. Credentials are never settings.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from evalens.services.errors import UsageError

Kind = Literal["path", "str", "choice", "list", "bool", "int", "float"]


@dataclass(frozen=True, slots=True)
class Setting:
    key: str
    kind: Kind
    default: object
    help: str
    choices: tuple[str, ...] = ()
    optional: bool = False  # a None default means "unset" rather than "missing"

    @property
    def env(self) -> str:
        return "EVALENS_" + self.key.upper().replace(".", "_")


DEFAULT_RESEARCH_SPEC = ["form_factor", "resolution_mp", "environment", "onvif_status"]

SETTINGS: dict[str, Setting] = {
    s.key: s
    for s in (
        Setting("data_dir", "path", None, "Directory holding evalens.db, backups/, and logs/."),
        Setting(
            "datasheets_dir",
            "path",
            None,
            "Datasheet cache directory (default <data_dir>/datasheets); may be a shared drive.",
        ),
        Setting(
            "research.spec",
            "list",
            DEFAULT_RESEARCH_SPEC,
            "Suggested fields marked in the interactive --spec menu; never used silently.",
        ),
        Setting(
            "research.auth",
            "choice",
            "auto",
            "Research auth route (used from M4).",
            ("auto", "login", "api_key", "inherit"),
        ),
        Setting("research.model", "str", "sonnet", "Model the research agent uses (from M4)."),
        Setting(
            "research.runner",
            "choice",
            "claude",
            "Agent runner: claude, pi, or answer (an answer product answers directly).",
            ("claude", "pi", "answer"),
        ),
        Setting(
            "research.answer_product",
            "choice",
            "parallel-task",
            "Answer product for the answer runner.",
            ("parallel-task", "exa-agent"),
        ),
        Setting(
            "research.parallel_processor",
            "choice",
            "core",
            "Parallel Task processor for the answer runner.",
            ("lite", "base", "core", "pro"),
        ),
        Setting(
            "research.exa_agent_effort",
            "choice",
            "medium",
            "Exa Agent effort for the answer runner.",
            ("minimal", "low", "medium", "high", "xhigh"),
        ),
        Setting(
            "research.pi_model",
            "str",
            "",
            "Pi model id for the Pi runner, as <provider>/<model> in the local Pi"
            " catalog (for example provider/model); required when research.runner is pi.",
        ),
        Setting(
            "research.search",
            "str",
            "",
            "Search provider; empty uses the runner default.",
        ),
        Setting(
            "research.fetch",
            "str",
            "",
            "Fetch provider; empty uses the runner default.",
        ),
        Setting(
            "research.exa_search_type",
            "choice",
            "auto",
            "Exa search type.",
            ("lite", "auto", "deep-lite", "deep"),
        ),
        Setting(
            "research.parallel_search_mode",
            "choice",
            "basic",
            "Parallel search mode.",
            ("turbo", "fast", "basic", "advanced"),
        ),
        Setting(
            "research.parallel_extract_mode",
            "choice",
            "fast",
            "Parallel extract mode.",
            ("fast", "advanced"),
        ),
        Setting(
            "research.open_websearch_engines",
            "str",
            "bing",
            "Comma separated open-websearch engines, pinned for the run.",
        ),
        Setting(
            "import.manufacturer_column",
            "str",
            "",
            "Spreadsheet column (header or 1-based number) holding the manufacturer;"
            " empty means auto-detect.",
        ),
        Setting(
            "import.model_column",
            "str",
            "",
            "Spreadsheet column holding the model (or manufacturer and model combined);"
            " empty means auto-detect.",
        ),
        Setting("report.open", "bool", False, "Open reports after writing them."),
        Setting(
            "report.count_column",
            "str",
            "",
            "Quantity column (header or 1-based number); empty means one camera per row.",
        ),
        Setting(
            "report.encoder_mp",
            "float",
            None,
            "Megapixels assumed for every encoder channel in bom (--encoder-mp).",
            optional=True,
        ),
        Setting(
            "report.missing_mp",
            "float",
            None,
            "Megapixels assumed for rows with no model in bom; unset leaves them out"
            " (--missing-mp).",
            optional=True,
        ),
        Setting(
            "report.replace",
            "list",
            [],
            "Manufacturers bom replaces with Verkada equivalents, or all (--replace).",
        ),
        Setting(
            "report.msrp",
            "bool",
            True,
            "Show the Verkada MSRP column on equivalents sheets (--msrp / --no-msrp).",
        ),
        Setting(
            "report.encoder_equivalent",
            "str",
            "",
            "Verkada model bom --replace uses for each encoder; empty matches encoders"
            " like any camera.",
        ),
        Setting(
            "report.exclude_form_factors",
            "list",
            ["speaker"],
            "Form factors bom leaves off the Command Connector sheet.",
        ),
        Setting("hcl.max_age_days", "int", 7, "Reports re-sync the HCL when older than this."),
        Setting(
            "hcl.url",
            "str",
            "https://www.verkada.com/security-cameras/command-connector/hcl/",
            "Verkada's public HCL page that `hcl sync` reads.",
        ),
        Setting(
            "verkada.pricing_url",
            "str",
            "https://www.verkada.com/pricing/",
            "Verkada's public pricing page that `research verkada` reads for the lineup and MSRP.",
        ),
        Setting(
            "fetch.impersonate",
            "bool",
            True,
            "Allow the browser-impersonating datasheet fetch fallback (from M4).",
        ),
    )
}

LOCAL_CONFIG_NAME = "evalens.toml"
#: Pre-rename name of the local config file; still read when no
#: evalens.toml is present (the front ends' local config lookup).
LEGACY_LOCAL_CONFIG_NAME = "camdb.toml"
USER_CONFIG_NAME = "config.toml"


@dataclass(frozen=True, slots=True)
class Value:
    key: str
    value: object
    source: str  # "flag", "env EVALENS_X", "<path>" of a file, or "default"


@dataclass(frozen=True, slots=True)
class ConfigFile:
    path: Path
    data: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class Settings:
    values: dict[str, Value]
    unknown: list[str]  # "<file>: <key>" entries the catalog does not define

    def __getitem__(self, key: str) -> object:
        return self.values[key].value

    def path(self, key: str) -> Path:
        value = self.values[key].value
        if not isinstance(value, Path):
            raise TypeError(f"setting {key} is not a path")
        return value

    def optional_float(self, key: str) -> float | None:
        value = self.values[key].value
        if value is None or isinstance(value, float):
            return value
        raise TypeError(f"setting {key} is not a number")

    def str_list(self, key: str) -> list[str]:
        value = self.values[key].value
        if not isinstance(value, list):
            raise TypeError(f"setting {key} is not a list")
        return [str(v) for v in value]


def get_setting(key: str) -> Setting:
    try:
        return SETTINGS[key]
    except KeyError:
        raise UsageError(
            f"unknown setting {key!r}", fix="settings: " + ", ".join(SETTINGS)
        ) from None


def _error(origin: str, key: str, expected: str, raw: object) -> UsageError:
    # Diagnostics never print environment variable values.
    got = "" if origin.startswith("env ") else f", got {raw!r}"
    return UsageError(f"{origin}: {key} must be {expected}{got}")


def coerce(setting: Setting, raw: object, origin: str, base: Path | None = None) -> object:
    """Turn a raw value (env text or a TOML value) into the setting's type."""
    k = setting.kind
    if k == "path":
        if isinstance(raw, Path):
            raw = str(raw)
        if not isinstance(raw, str) or not raw.strip():
            raise _error(origin, setting.key, "a path", raw)
        p = Path(raw.strip()).expanduser()
        if not p.is_absolute() and base is not None:
            p = base / p
        return p
    if k == "str":
        if isinstance(raw, int) and not isinstance(raw, bool):
            return str(raw)
        if not isinstance(raw, str):
            raise _error(origin, setting.key, "text", raw)
        return raw.strip()
    if k == "choice":
        if not isinstance(raw, str) or raw.strip() not in setting.choices:
            raise _error(origin, setting.key, "one of " + ", ".join(setting.choices), raw)
        return raw.strip()
    if k == "list":
        if isinstance(raw, str):
            return [p.strip() for p in raw.split(",") if p.strip()]
        if isinstance(raw, list) and all(isinstance(v, str) for v in raw):
            return [v.strip() for v in raw if v.strip()]
        raise _error(origin, setting.key, "a list of names", raw)
    if k == "bool":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str) and raw.strip().lower() in ("1", "true", "yes", "on"):
            return True
        if isinstance(raw, str) and raw.strip().lower() in ("0", "false", "no", "off"):
            return False
        raise _error(origin, setting.key, "true or false", raw)
    if k == "float":
        if isinstance(raw, bool):
            raise _error(origin, setting.key, "a number", raw)
        if isinstance(raw, int | float) and math.isfinite(raw):
            return float(raw)
        if isinstance(raw, str):
            try:
                value = float(raw.strip())
            except ValueError:
                pass
            else:
                if math.isfinite(value):
                    return value
        raise _error(origin, setting.key, "a number", raw)
    # int
    if isinstance(raw, bool):
        raise _error(origin, setting.key, "a whole number", raw)
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float) and math.isfinite(raw) and raw.is_integer():
        return int(raw)
    if isinstance(raw, str):
        try:
            return int(raw.strip())
        except ValueError:
            pass
    raise _error(origin, setting.key, "a whole number", raw)


def flatten(data: Mapping[str, object], prefix: str = "") -> dict[str, object]:
    """TOML tables to dotted keys: ``{"research": {"auth": "x"}}`` -> ``research.auth``."""
    out: dict[str, object] = {}
    for k, v in data.items():
        key = f"{prefix}{k}"
        if isinstance(v, Mapping):
            out.update(flatten(v, key + "."))
        else:
            out[key] = v
    return out


def resolve(
    *,
    flags: Mapping[str, object] | None = None,
    env: Mapping[str, str] | None = None,
    local: ConfigFile | None = None,
    user: ConfigFile | None = None,
    defaults: Mapping[str, object] | None = None,
) -> Settings:
    """Effective value and source of every setting.

    ``defaults`` supplies platform-dependent defaults (the data dir) that the
    edge computes. ``flags`` holds only flags the user actually passed.
    """
    flags = flags or {}
    env = env or {}
    layers: list[tuple[str, dict[str, object], Path | None]] = []
    unknown: list[str] = []
    for f in (local, user):
        if f is None:
            continue
        flat = flatten(f.data)
        unknown.extend(f"{f.path}: {k}" for k in flat if k not in SETTINGS)
        layers.append((str(f.path), flat, f.path.parent))

    values: dict[str, Value] = {}
    for key, setting in SETTINGS.items():
        if key in flags and flags[key] is not None:
            values[key] = Value(key, coerce(setting, flags[key], "flag"), "flag")
            continue
        if setting.env in env:
            source = f"env {setting.env}"
            values[key] = Value(key, coerce(setting, env[setting.env], source), source)
            continue
        for origin, flat, base in layers:
            if key in flat:
                values[key] = Value(key, coerce(setting, flat[key], origin, base), origin)
                break
        else:
            default = (defaults or {}).get(key, setting.default)
            if key == "datasheets_dir" and default is None and "data_dir" in values:
                default = Path(str(values["data_dir"].value)) / "datasheets"
            if default is None and setting.optional:
                values[key] = Value(key, None, "default")
                continue
            if default is None:
                raise UsageError(f"no default for setting {key!r}")
            if setting.kind == "path" and not isinstance(default, Path):
                default = Path(str(default))
            values[key] = Value(key, default, "default")
    return Settings(values, unknown)


# ------------------------------------------------------------------ writing the user file


def set_in(data: Mapping[str, object], key: str, raw: str | None) -> dict[str, object]:
    """A copy of the user config document with ``key`` set (validated) or removed."""
    setting = get_setting(key)
    flat = flatten(data)
    if raw is None:
        flat.pop(key, None)
    else:
        coerce(setting, raw, "value")  # validate; store in TOML-native form below
        if setting.kind == "list":
            flat[key] = [p.strip() for p in raw.split(",") if p.strip()]
        elif setting.kind == "bool":
            flat[key] = bool(coerce(setting, raw, "value"))
        elif setting.kind in ("int", "float"):
            flat[key] = coerce(setting, raw, "value")
        else:
            flat[key] = raw.strip()
    nested: dict[str, object] = {}
    for k, v in flat.items():
        node = nested
        *parents, leaf = k.split(".")
        for p in parents:
            child = node.setdefault(p, {})
            if not isinstance(child, dict):
                raise UsageError(f"setting {k!r} collides with a value at {p!r}")
            node = child
        node[leaf] = v
    return nested


def _toml_value(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int | float):
        return repr(v)
    if isinstance(v, str):
        escaped = v.replace("\\", "\\\\").replace('"', '\\"')
        escaped = "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in escaped)
        return f'"{escaped}"'
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    raise TypeError(f"cannot write {type(v).__name__} to TOML")


def _bare(k: str) -> str:
    return k if k and all(c.isalnum() or c in "-_" for c in k) else _toml_value(k)


def dumps(data: Mapping[str, object]) -> str:
    """Serialize a (two-level) config document as TOML."""
    lines = ["# evalens user configuration. Written by `evalens config set`."]
    scalars = {k: v for k, v in data.items() if not isinstance(v, Mapping)}
    tables = {k: v for k, v in data.items() if isinstance(v, Mapping)}
    lines += [f"{_bare(k)} = {_toml_value(v)}" for k, v in sorted(scalars.items())]

    def emit(prefix: str, table: Mapping[str, object]) -> None:
        inner_scalars = {k: v for k, v in table.items() if not isinstance(v, Mapping)}
        inner_tables = {k: v for k, v in table.items() if isinstance(v, Mapping)}
        if inner_scalars:
            lines.append("")
            lines.append(f"[{prefix}]")
            lines.extend(f"{_bare(k)} = {_toml_value(v)}" for k, v in sorted(inner_scalars.items()))
        for k, v in sorted(inner_tables.items()):
            emit(f"{prefix}.{_bare(k)}", v)

    for k, v in sorted(tables.items()):
        emit(_bare(k), v)
    return "\n".join(lines) + "\n"
