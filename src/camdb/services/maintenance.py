"""Database maintenance and diagnostics: backup, check, doctor."""

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from camdb import __version__, db
from camdb.services.errors import ConflictError

#: Oldest SQLite with everything the schema uses (STRICT tables, RETURNING, json).
MIN_SQLITE = (3, 37, 0)

Level = Literal["ok", "warn", "fail"]


@dataclass(frozen=True, slots=True)
class Finding:
    check: str
    level: Level
    detail: str


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)

    def add(self, check: str, level: Level, detail: str) -> None:
        self.findings.append(Finding(check, level, detail))

    @property
    def ok(self) -> bool:
        return all(f.level != "fail" for f in self.findings)


def backup(conn: db.Connection, backups_dir: Path, target: Path | None = None) -> Path:
    """Online backup to ``target`` or ``backups/camdb-v{N}-{timestamp}-manual.db``."""
    if target is None:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        target = backups_dir / f"camdb-v{db.schema_version(conn)}-{stamp}-manual.db"
        n = 1
        while target.exists():
            target = backups_dir / f"camdb-v{db.schema_version(conn)}-{stamp}-manual-{n}.db"
            n += 1
    elif target.exists():
        raise ConflictError(f"{target} already exists", fix="choose a new backup path")
    return db.backup(conn, target)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check(conn: db.Connection, datasheets_dir: Path) -> Report:
    """Integrity, foreign keys, and cached datasheet files against their hashes."""
    report = Report()
    problems = db.integrity_check(conn)
    if problems:
        for p in problems:
            report.add("integrity", "fail", p)
    else:
        report.add("integrity", "ok", "PRAGMA integrity_check: ok")
    violations = db.foreign_key_check(conn)
    if violations:
        for v in violations:
            report.add("foreign_keys", "fail", f"violation: {v}")
    else:
        report.add("foreign_keys", "ok", "no violations")
    rows = conn.execute(
        "SELECT id, url, local_path, sha256 FROM datasheet WHERE local_path IS NOT NULL ORDER BY id"
    ).fetchall()
    missing = mismatched = 0
    for r in rows:
        path = Path(r["local_path"])
        if not path.is_absolute():
            path = datasheets_dir / path
        if not path.is_file():
            missing += 1
            report.add(
                "datasheets",
                "warn",
                f"datasheet {r['id']}: file missing: {path}"
                + (
                    " (re-downloaded lazily from its URL once the fetcher lands, M4)"
                    if r["url"]
                    else ""
                ),
            )
        elif r["sha256"] and _sha256(path) != r["sha256"]:
            mismatched += 1
            report.add("datasheets", "fail", f"datasheet {r['id']}: hash mismatch: {path}")
    if not missing and not mismatched:
        report.add("datasheets", "ok", f"{len(rows)} cached file(s) verified")
    return report


@dataclass(frozen=True, slots=True)
class DoctorInputs:
    sqlite_version: str
    data_dir: Path
    db_path: Path
    datasheets_dir: Path
    user_config: Path
    local_config: Path | None
    claude_cli: str | None


def doctor(conn: db.Connection | None, inputs: DoctorInputs) -> Report:
    report = Report()
    report.add("camdb", "ok", __version__)
    parts = tuple(int(p) for p in inputs.sqlite_version.split(".")[:3])
    report.add(
        "sqlite",
        "ok" if parts >= MIN_SQLITE else "fail",
        inputs.sqlite_version
        + ("" if parts >= MIN_SQLITE else f" (need {'.'.join(map(str, MIN_SQLITE))} or newer)"),
    )
    report.add("data_dir", "ok", str(inputs.data_dir))
    if conn is None:
        report.add("database", "fail", f"{inputs.db_path}: could not be opened")
    else:
        report.add("database", "ok", f"{inputs.db_path} (schema v{db.schema_version(conn)})")
        cams = conn.execute("SELECT count(*) FROM camera").fetchone()[0]
        mfrs = conn.execute("SELECT count(*) FROM manufacturer").fetchone()[0]
        report.add("contents", "ok", f"{cams} camera(s), {mfrs} manufacturer(s)")
    report.add(
        "user_config",
        "ok",
        f"{inputs.user_config}" + ("" if inputs.user_config.exists() else " (not created yet)"),
    )
    report.add(
        "local_config",
        "ok",
        str(inputs.local_config) if inputs.local_config else "none in the working directory",
    )
    report.add(
        "claude",
        "ok" if inputs.claude_cli else "warn",
        (
            f"Claude Code CLI at {inputs.claude_cli}"
            if inputs.claude_cli
            else "Claude Code CLI not found on PATH"
        )
        + "; login state is checked by research preflight (M4)",
    )
    ds = inputs.datasheets_dir
    if ds.is_dir():
        count = sum(1 for p in ds.rglob("*.pdf"))
        report.add("datasheets", "ok", f"{ds} ({count} PDF file(s))")
    else:
        report.add("datasheets", "ok", f"{ds} (not created yet; the cache lands in M4)")
    return report
