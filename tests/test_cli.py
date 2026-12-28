"""CLI commands in-process: output shape, exit codes, and the error format."""

import json
from pathlib import Path

import pytest

from evalens.services import cameras as cameras_service
from tests.conftest import CliRun, write_csv

CAMERA_KEYS = {
    "id",
    "manufacturer",
    "model",
    "kind",
    "status",
    "fields",
    "aliases",
    "research_fields",
    "pending_changes",
    "created_at",
    "updated_at",
}
CHANGE_KEYS = {
    "id",
    "camera_id",
    "field",
    "old",
    "new",
    "actor",
    "run_id",
    "changed_at",
    "reviewed_at",
    "source_page",
    "source_quote",
    "quote_verified",
}


@pytest.fixture
def sheet(cli: CliRun) -> Path:
    return write_csv(
        cli.cwd / "site.csv",
        [
            ["Manufacturer", "Model"],
            ["Axis", "P3245-LVE"],
            ["Hanwha", "XNV-8080R"],
            ["Hikvisoin", "DS-1"],
            ["Zenith Cam", "Z1"],
        ],
    )


def _err_lines(result) -> list[str]:  # type: ignore[no-untyped-def]
    return [
        line
        for line in result.stderr.splitlines()
        if line.startswith("evalens:") and not line.startswith("evalens: created database")
    ]


# ---------------------------------------------------------------- import / export


def test_import_summary_and_idempotence(cli: CliRun, sheet: Path) -> None:
    first = cli("import", str(sheet), "--spec", "rtsp")
    assert first.exit_code == 0, first.stderr
    assert "added 3 camera(s)" in first.stdout
    assert "new manufacturer(s): Zenith Cam" in first.stdout
    assert "'Hikvisoin' looks like a typo of 'Hikvision'" in first.stdout
    assert "evalens: next: evalens research run --spec all" in first.stderr
    second = cli.json("import", str(sheet), "--json", "--spec", "rtsp")
    assert second["changed"] is False and second["added"] == 0 and second["flagged"] == 0
    assert {
        "dry_run",
        "files",
        "rows",
        "cameras",
        "manufacturers_created",
        "near_matches",
        "generic_skipped",
        "unmatched",
        "blank_rows",
        "requests_added",
    } <= set(second)


def test_import_dry_run_and_spec(cli: CliRun, sheet: Path) -> None:
    dry = cli.json("import", str(sheet), "-n", "--json", "--spec", "rtsp")
    assert dry["dry_run"] is True and dry["added"] == 3
    assert cli.json("list", "--json") == []
    cli("import", str(sheet), "--spec", "rtsp,environment")
    queue = cli.json("research", "queue", "--json")
    assert {tuple(q["fields"]) for q in queue} == {("environment", "rtsp")}


def test_import_spec_from_config_and_no_research(cli: CliRun, sheet: Path) -> None:
    (cli.cwd / "evalens.toml").write_text('[research]\nspec = ["varifocal"]\n')
    missing = cli("import", str(sheet))
    assert missing.exit_code == 2 and "needs --spec" in missing.stderr
    cli("import", str(sheet), "--spec", "varifocal")
    assert {tuple(q["fields"]) for q in cli.json("research", "queue", "--json")} == {("varifocal",)}
    other = write_csv(cli.cwd / "b.csv", [["Manufacturer", "Model"], ["Sony", "S1"]])
    cli("import", str(other), "--no-research")
    assert cli.json("camera", "show", "Sony", "S1", "--json")["status"] == "new"


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["import"], "no input files"),
        (["import", "missing.csv"], "no such file"),
        (["import", "site.csv", "--bundle", "site.csv"], "not both"),
        (["import", "--bundle", "site.csv", "--spec", "rtsp"], "apply to spreadsheets"),
        (["import", "site.csv", "--spec", "colour"], "not a researchable field"),
        (
            ["import", "site.csv", "--spec", "rtsp", "--model-column", "Nope"],
            "no column named 'Nope'",
        ),
    ],
)
def test_import_usage_errors(cli: CliRun, sheet: Path, argv: list[str], message: str) -> None:
    result = cli(*argv)
    assert result.exit_code == 2
    assert message in result.stderr


def test_import_missing_column_names_flag_and_config_key(cli: CliRun) -> None:
    f = write_csv(cli.cwd / "odd.csv", [["Thing", "Other"], ["a", "b"]])
    result = cli("import", str(f), "--spec", "rtsp")
    assert result.exit_code == 2
    error, fix = _err_lines(result)
    assert error.startswith("evalens: error: odd.csv: cannot find the model column")
    assert "--model-column" in fix and "import.model_column" in fix
    assert cli.json("list", "--json") == []  # nothing happened


def test_import_columns_from_config(cli: CliRun) -> None:
    f = write_csv(cli.cwd / "odd.csv", [["Thing", "Who"], ["P1", "Axis"]])
    cli("config", "set", "import.model_column", "Thing")
    result = cli("import", str(f), "--spec", "rtsp", "--manufacturer-column", "2")
    assert result.exit_code == 0, result.stderr
    assert cli.json("list", "--json")[0]["model"] == "P1"


def test_export_and_bundle_import(cli: CliRun, sheet: Path, tmp_path: Path) -> None:
    cli("import", str(sheet), "--spec", "rtsp")
    out = cli("export")
    assert out.exit_code == 0
    recs = [json.loads(line) for line in out.stdout.splitlines()]
    assert recs[0]["type"] == "header"
    assert sum(r["type"] == "camera" for r in recs) == 3
    target = cli.cwd / "b.ndjson"
    filtered = cli("export", str(target), "-m", "axis")
    assert filtered.exit_code == 0 and filtered.stdout == ""
    assert sum('"camera"' in line for line in target.read_text().splitlines()) == 1
    other = tmp_path / "other-data"
    loaded = cli("--data-dir", str(other), "import", "--bundle", str(target), "--json")
    assert json.loads(loaded.stdout)["cameras_added"] == ["Axis P3245-LVE"]
    again = cli("--data-dir", str(other), "import", "--bundle", str(target), "--json")
    assert json.loads(again.stdout)["changed"] is False
    bad = cli.cwd / "bad.ndjson"
    bad.write_text("{}\n")
    result = cli("import", "--bundle", str(bad))
    assert result.exit_code == 2 and 'record has no "type"' in result.stderr


# ---------------------------------------------------------------- camera


def test_camera_lifecycle(cli: CliRun) -> None:
    added = cli.json("camera", "add", "Axis", "P1", "--set", "resolution_mp=4", "--json")
    assert set(added) == CAMERA_KEYS and added["kind"] == "third_party"
    assert added["fields"]["resolution_mp"] == 4.0
    shown = cli.json("camera", "show", "axis communications", "p1", "--json")
    assert shown["id"] == added["id"]
    assert cli.json("camera", "show", "--id", str(added["id"]), "--format", "json")["model"] == "P1"
    table = cli("camera", "show", "Axis", "P1")
    assert "resolution_mp" in table.stdout and "4" in table.stdout
    changes = cli.json(
        "camera",
        "set",
        "Axis",
        "P1",
        "--set",
        "form_factor=dome",
        "--set",
        "mounts=wall,pole",
        "--json",
    )
    assert [set(c) for c in changes] == [CHANGE_KEYS, CHANGE_KEYS]
    hist = cli.json("camera", "history", "Axis", "P1", "--json")
    assert [h["field"] for h in hist] == ["resolution_mp", "form_factor", "mounts"]
    assert cli.json("camera", "history", "Axis", "P1", "--field", "mounts", "--json")[0]["new"] == [
        "pole",
        "wall",
    ]
    undone = cli.json("camera", "undo", "Axis", "P1", "-y", "--json")
    assert undone["undone"]["field"] == "mounts" and undone["applied"]["new"] == []
    noop = cli("camera", "set", "Axis", "P1", "--set", "form_factor=dome")
    assert noop.exit_code == 0 and "no changes" in noop.stderr
    removed = cli("camera", "rm", "Axis", "P1", "-y")
    assert removed.exit_code == 0 and "removed Axis P1" in removed.stdout
    gone = cli("camera", "show", "Axis", "P1")
    assert gone.exit_code == 1


@pytest.mark.parametrize(
    "argv",
    [
        ["camera", "show"],
        ["camera", "show", "Axis"],
        ["camera", "show", "Axis", "P1", "--id", "1"],
        ["camera", "set", "Axis", "P1"],
        ["camera", "set", "Axis", "P1", "--set", "nope=1"],
        ["camera", "set", "Axis", "P1", "--set", "resolution_mp=big"],
        ["camera", "rm", "Axis", "P1"],
        ["camera", "undo", "Axis", "P1"],
        ["camera", "add", "Axis", "P2", "--set", "environment=space"],
        ["camera", "list", "-w", "nope=1"],
        ["camera", "list", "--columns", "id,bogus"],
        ["camera", "list", "--status", "done"],
        ["camera", "list", "--format", "xml"],
    ],
)
def test_camera_usage_errors_exit_2(cli: CliRun, argv: list[str]) -> None:
    cli("camera", "add", "Axis", "P1")
    result = cli(*argv)
    assert result.exit_code == 2, result.stdout + result.stderr
    assert cli.json("camera", "show", "Axis", "P1", "--json")["model"] == "P1"


def test_destructive_commands_need_yes_before_any_work(cli: CliRun) -> None:
    result = cli("camera", "rm", "Nobody", "Nothing")
    assert result.exit_code == 2
    assert _err_lines(result) == [
        "evalens: error: camera rm is destructive and needs confirmation",
        "evalens: fix: add -y to confirm",
    ]


def test_not_found_is_exit_1_with_fix(cli: CliRun) -> None:
    result = cli("camera", "show", "Axis", "Nope")
    assert result.exit_code == 1
    assert _err_lines(result) == [
        "evalens: error: no camera Axis 'Nope'",
        'evalens: fix: evalens camera add "Axis" "Nope"',
    ]
    typo = cli("camera", "add", "Axsi", "P1")
    assert typo.exit_code == 1 and "did you mean 'Axis'" in typo.stderr


def test_list_formats_and_columns(cli: CliRun) -> None:
    cli("camera", "add", "Axis", "P1", "--set", "resolution_mp=4", "--set", "rtsp=yes")
    cli("camera", "add", "Hanwha", "X1")
    rows = cli.json("list", "--json")
    assert [r["model"] for r in rows] == ["P1", "X1"]
    assert {"id", "manufacturer", "model", "kind", "status", "resolution_mp", "mounts"} <= set(
        rows[0]
    )
    assert cli.json("camera", "list", "--json", "-w", "resolution_mp>3") == [rows[0]]
    csv_out = cli("list", "--format", "csv", "--columns", "manufacturer,model,rtsp")
    assert csv_out.stdout.splitlines() == ["manufacturer,model,rtsp", "Axis,P1,yes", "Hanwha,X1,"]
    table = cli("list", "-m", "hanwha")
    assert "X1" in table.stdout and "P1" not in table.stdout
    target = cli.cwd / "out.json"
    written = cli("list", "--json", "-o", str(target))
    assert written.stdout == "" and json.loads(target.read_text()) == rows
    empty = cli("list", "-w", "resolution_mp>100")
    assert empty.exit_code == 0 and empty.stdout == "" and "no cameras match" in empty.stderr
    assert cli.json("list", "--json", "-k", "verkada") == []


def test_list_input_spreadsheet(cli: CliRun) -> None:
    """The old row filter: which of a sheet's cameras match a spec filter."""
    cli("camera", "add", "Axis", "P1", "--set", "resolution_mp=4")
    cli("camera", "add", "Axis", "P2", "--set", "resolution_mp=8")
    cli("camera", "add", "Axis", "P3", "--set", "resolution_mp=8")
    f = write_csv(
        cli.cwd / "s.csv",
        [["Manufacturer", "Model"], ["Axis", "P1"], ["Axis", "P2"], ["Axis", "Unknown9"]],
    )
    rows = cli.json("list", "--input", str(f), "-w", "resolution_mp>=8", "--json")
    assert [r["model"] for r in rows] == ["P2"]
    assert len(cli.json("list", "--json")) == 3  # read-only: nothing added


# ---------------------------------------------------------------- manufacturer


def test_manufacturer_commands(cli: CliRun) -> None:
    listed = cli.json("manufacturer", "list", "--json")
    assert {"id", "name", "kind", "cameras", "aliases"} == set(listed[0])
    assert "Verkada" in [m["name"] for m in listed]
    added = cli.json("manufacturer", "add", "Zenith Cam", "--json")
    assert added["kind"] == "third_party"
    assert cli("manufacturer", "add", "Zenith Cam").exit_code == 1
    assert cli("manufacturer", "add", "Foo", "--kind", "alien").exit_code == 2
    assert cli("manufacturer", "alias", "Zenith Cam", "ZC").stdout.strip() == "ZC -> Zenith Cam"
    cli("camera", "add", "zc", "Z1")
    cli("manufacturer", "add", "Zenith Typo")
    cli("camera", "add", "Zenith Typo", "Z2")
    assert cli("manufacturer", "merge", "Zenith Typo", "Zenith Cam").exit_code == 2
    merged = cli.json("manufacturer", "merge", "Zenith Typo", "Zenith Cam", "-y", "--json")
    assert merged["cameras_moved"] == 1
    assert [r["model"] for r in cli.json("list", "-m", "zenith cam", "--json")] == ["Z1", "Z2"]
    assert cli.json("manufacturer", "list", "-k", "verkada", "--json")[0]["name"] == "Verkada"


# ---------------------------------------------------------------- research / review


def test_research_commands(cli: CliRun) -> None:
    cli("camera", "add", "Axis", "P1", "--set", "resolution_mp=4")
    cli("camera", "add", "Hanwha", "X1")
    assert cli("research", "queue").stderr.strip() == "evalens: research queue is empty"
    one = cli.json(
        "research", "request", "Axis", "P1", "--spec", "rtsp", "--note", "hint", "--json"
    )
    assert one == {"cameras": 1, "added": 1}
    many = cli.json(
        "research",
        "request",
        "-w",
        "!resolution_mp?",
        "--spec",
        "form_factor,resolution_mp,environment,onvif_status",
        "--json",
    )
    assert many["cameras"] == 1 and many["added"] == 4
    queue = cli.json("research", "queue", "--json")
    assert [(q["model"], q["notes"]) for q in queue] == [("P1", ["hint"]), ("X1", [])]
    assert set(queue[0]) == {
        "id",
        "manufacturer",
        "model",
        "status",
        "fields",
        "notes",
        "requested_at",
    }
    assert cli("research", "request").exit_code == 2
    assert cli("research", "request", "Axis", "P1", "-w", "rtsp?").exit_code == 2
    assert cli("research", "clear").exit_code == 2  # needs -y
    dry = cli.json("research", "clear", "-n", "-m", "axis", "--json")
    assert dry == {"cameras": 1, "removed": 1, "dry_run": True}
    cli("research", "clear", "-y", "-m", "axis")
    assert [q["model"] for q in cli.json("research", "queue", "--json")] == ["X1"]
    status = cli("research", "status")
    assert status.exit_code == 0 and "no research runs yet" in status.stderr
    assert cli.json("research", "status", "--json") is None
    assert cli("research", "status", "7").exit_code == 1
    stop = cli("research", "stop")
    assert stop.exit_code == 0 and "no research run is running" in stop.stderr


def test_review_commands(cli: CliRun) -> None:
    cam = cli.json("camera", "add", "Axis", "P1", "--json")
    from evalens.services import store

    conn = store.open_store(store.db_path(cli.data_dir))
    try:
        ds = conn.execute(
            "INSERT INTO datasheet (url, fetched_via) VALUES ('https://e.com/a.pdf', 'direct')"
        ).lastrowid
        cameras_service.set_fields(conn, cam["id"], {"datasheet": ds, "resolution_mp": 4}, "agent")
    finally:
        conn.close()
    pending = cli.json("review", "list", "--json")
    assert [(p["model"], p["pending"]) for p in pending] == [("P1", 2)]
    shown = cli.json("review", "show", "Axis", "P1", "--json")
    assert [c["field"] for c in shown["changes"]] == ["datasheet", "resolution_mp"]
    assert "resolution_mp" in cli("review", "show", "Axis", "P1").stdout
    approved = cli.json("review", "approve", "Axis", "P1", "--set", "environment=indoor", "--json")
    assert approved["approved"] == 2 and approved["status"] == "audited"
    assert cli("review", "list").stderr.strip() == "evalens: nothing pending review"
    assert cli("review", "approve").exit_code == 2


# ---------------------------------------------------------------- config / db / doctor


def test_config_show_attributes_every_value(cli: CliRun, tmp_path: Path) -> None:
    cli.user_config.parent.mkdir(parents=True)
    cli.user_config.write_text('[report]\nopen = true\n[research]\nauth = "login"\n')
    (cli.cwd / "evalens.toml").write_text('[research]\nauth = "api_key"\nmodel = "haiku"\n')
    data = tmp_path / "flagged-data"
    rows = cli.json(
        "--data-dir",
        str(data),
        "config",
        "show",
        "--json",
    )
    by_key = {r["key"]: r for r in rows}
    assert set(by_key) == {
        "data_dir",
        "datasheets_dir",
        "research.spec",
        "research.auth",
        "research.model",
        "research.runner",
        "research.answer_product",
        "research.parallel_processor",
        "research.exa_agent_effort",
        "research.pi_model",
        "research.search",
        "research.fetch",
        "research.exa_search_type",
        "research.parallel_search_mode",
        "research.parallel_extract_mode",
        "research.open_websearch_engines",
        "import.manufacturer_column",
        "import.model_column",
        "report.open",
        "report.count_column",
        "report.encoder_mp",
        "report.missing_mp",
        "report.replace",
        "report.msrp",
        "report.encoder_equivalent",
        "report.exclude_form_factors",
        "hcl.max_age_days",
        "hcl.url",
        "verkada.pricing_url",
        "fetch.impersonate",
    }
    assert all(r["source"] for r in rows)
    assert by_key["data_dir"] == {"key": "data_dir", "value": str(data), "source": "flag"}
    assert by_key["research.auth"]["source"] == str(cli.cwd / "evalens.toml")
    assert by_key["research.model"]["value"] == "haiku"
    assert by_key["report.open"] == {
        "key": "report.open",
        "value": True,
        "source": str(cli.user_config),
    }
    assert by_key["hcl.max_age_days"]["source"] == "default"
    with_env = cli("config", "show", "--json", env={"EVALENS_RESEARCH_AUTH": "inherit"})
    env_row = next(r for r in json.loads(with_env.stdout) if r["key"] == "research.auth")
    assert env_row == {
        "key": "research.auth",
        "value": "inherit",
        "source": "env EVALENS_RESEARCH_AUTH",
    }
    table = cli("config", "show")
    assert "source" in table.stdout.splitlines()[0]


def test_config_set_writes_only_the_user_file(cli: CliRun) -> None:
    local = cli.cwd / "evalens.toml"
    local.write_text('[research]\nauth = "api_key"\n')
    before = local.read_text()
    result = cli("config", "set", "research.auth", "login")
    assert result.exit_code == 0
    assert local.read_text() == before
    assert 'auth = "login"' in cli.user_config.read_text()
    assert "still taken from" in result.stderr  # ./evalens.toml outranks the user config
    cli("config", "set", "research.spec", "rtsp,varifocal")
    local.unlink()
    rows = {r["key"]: r for r in cli.json("config", "show", "--json")}
    assert rows["research.auth"]["value"] == "login"
    assert rows["research.spec"]["value"] == ["rtsp", "varifocal"]
    cli("config", "set", "research.auth", "--unset")
    rows = {r["key"]: r for r in cli.json("config", "show", "--json")}
    assert rows["research.auth"]["source"] == "default"
    assert cli("config", "set", "nope", "1").exit_code == 2
    assert cli("config", "set", "research.auth", "magic").exit_code == 2
    assert cli("config", "set", "research.auth").exit_code == 2
    assert not (cli.cwd / "evalens.toml").exists()


def test_config_path_and_bad_files(cli: CliRun) -> None:
    assert cli("config", "path").stdout.strip() == str(cli.user_config)
    assert cli.json("config", "path", "--json") == {"user": str(cli.user_config), "local": None}
    (cli.cwd / "evalens.toml").write_text("not = [valid")
    result = cli("config", "show")
    assert result.exit_code == 2 and "invalid TOML" in result.stderr
    (cli.cwd / "evalens.toml").write_text('[research]\nauth = "magic"\n')
    assert cli("list").exit_code == 2
    (cli.cwd / "evalens.toml").write_text("typo_key = 1\n")
    warned = cli("config", "show")
    assert warned.exit_code == 0 and "unknown setting ignored" in warned.stderr


def test_env_data_dir(cli: CliRun, tmp_path: Path) -> None:
    target = tmp_path / "env-data"
    path = cli("db", "path", env={"EVALENS_DATA_DIR": str(target)}).stdout.strip()
    assert path == str(target / "evalens.db")


def test_legacy_env_data_dir(cli: CliRun, tmp_path: Path) -> None:
    """A CAMDB_DATA_DIR export still counts when EVALENS_DATA_DIR is unset."""
    target = tmp_path / "legacy-env-data"
    path = cli("db", "path", env={"CAMDB_DATA_DIR": str(target)}).stdout.strip()
    assert path == str(target / "evalens.db")


def test_legacy_default_dirs_migrate_on_first_run(cli: CliRun) -> None:
    """The pre-rename data dir (with its camdb.db) moves to the evalens dir."""
    from evalens import db as evalens_db
    from evalens.services import manufacturers

    legacy_dir = cli.home / "data" / "camdb"
    legacy_dir.mkdir(parents=True)
    conn = evalens_db.open_database(legacy_dir / "camdb.db", notify=None)
    manufacturers.add(conn, "Zenith Cam")
    conn.close()
    listed = cli.json("manufacturer", "list", "--json")
    assert "Zenith Cam" in [m["name"] for m in listed]
    assert (cli.home / "data" / "evalens" / "evalens.db").is_file()
    assert not legacy_dir.exists()


def test_legacy_local_config_file_is_read(cli: CliRun) -> None:
    """A ./camdb.toml still counts when no ./evalens.toml is present."""
    (cli.cwd / "camdb.toml").write_text('[research]\nauth = "magic"\n')
    assert cli("list").exit_code == 2  # same invalid-value error as evalens.toml


def test_db_commands(cli: CliRun, tmp_path: Path) -> None:
    assert cli("db", "path").stdout.strip() == str(cli.data_dir / "evalens.db")
    cli("camera", "add", "Axis", "P1")
    backup = Path(cli("db", "backup").stdout.strip())
    assert backup.parent == cli.data_dir / "backups" and backup.is_file()
    explicit = tmp_path / "b.db"
    assert cli("db", "backup", str(explicit)).stdout.strip() == str(explicit)
    assert cli("db", "backup", str(explicit)).exit_code == 1  # never overwrites
    report = cli.json("db", "check", "--json")
    assert {r["check"] for r in report} == {"integrity", "foreign_keys", "datasheets"}
    assert all(r["level"] == "ok" for r in report)


def test_db_check_flags_bad_datasheet_file(cli: CliRun) -> None:
    cli("db", "path")
    from evalens.services import store

    pdf = cli.root / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4 x")
    conn = store.open_store(store.db_path(cli.data_dir))
    try:
        conn.execute(
            "INSERT INTO datasheet (url, fetched_via, local_path, sha256)"
            " VALUES ('https://e.com/a.pdf', 'direct', ?, ?)",
            (str(pdf), "0" * 64),
        )
    finally:
        conn.close()
    result = cli("db", "check")
    assert result.exit_code == 1 and "hash mismatch" in result.stdout


def test_doctor(cli: CliRun) -> None:
    rows = cli.json("doctor", "--json")
    checks = {r["check"]: r for r in rows}
    assert {
        "evalens",
        "sqlite",
        "data_dir",
        "database",
        "user_config",
        "local_config",
        "claude",
        "datasheets",
    } <= set(checks)
    assert checks["database"]["level"] == "ok"
    assert all(r["level"] in ("ok", "warn") for r in rows)


# ---------------------------------------------------------------- error format


def test_unexpected_error_format(cli: CliRun, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: object, **k: object) -> None:
        raise RuntimeError("disk on fire")

    cli("list")  # create the database first, so its one-line notice is not in the way
    monkeypatch.setattr(cameras_service, "list_cameras", boom)
    result = cli("list")
    assert result.exit_code == 1
    lines = result.stderr.splitlines()
    assert lines[0].startswith("evalens: unexpected error")
    assert lines[1] == "RuntimeError: disk on fire"
    assert lines[-1] == f"full traceback: {cli.data_dir / 'logs' / 'evalens.log'}"
    assert "Traceback" in (cli.data_dir / "logs" / "evalens.log").read_text()
    assert "Traceback" not in result.stderr
    verbose = cli("-v", "list")
    assert "Traceback (most recent call last)" in verbose.stderr
