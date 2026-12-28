"""Required research spec selection: --spec, the fzf menu, and confirmation.

This is the one place evalens prompts, and only on a real terminal: when
--spec is omitted, an fzf multi-select menu picks the fields, and a yes/no
confirmation follows before anything mutates or spends. Non-TTY and --json
runs never prompt; a missing --spec there is a usage error, and an explicit
--spec is the approval. The confirmation reads only yes or no, never
credentials.
"""

import shutil
import subprocess
import sys
from collections.abc import Sequence

from evalens.cli._core import err, out, split_csv, usage
from evalens.services import fields as registry
from evalens.services.errors import UsageError
from evalens.services.research import check_fields

#: Every agent-writable field except datasheet, which the agent always
#: records before any other field, so flagging it would be redundant.
ALL_SPEC_FIELDS = [
    f.name for f in registry.FIELDS.values() if f.agent_writable and f.name != "datasheet"
]

_EXAMPLE = "--spec form_factor,resolution_mp (or --spec all for every field)"


def expand_spec(values: Sequence[str] | None) -> list[str] | None:
    """--spec values to a validated field list; None when the flag was omitted."""
    names = split_csv(values)
    if not names:
        return None
    if "all" in names:
        names = [n for n in names if n != "all"] + [n for n in ALL_SPEC_FIELDS if n not in names]
    return check_fields(names)


def _is_tty() -> bool:
    # A closed stdin (not just an empty one) leaves sys.stdin as None.
    stdin, stdout = sys.stdin, sys.stdout
    return bool(stdin and stdout and stdin.isatty() and stdout.isatty())


def _menu_lines(defaults: Sequence[str]) -> list[str]:
    lines = []
    for f in registry.FIELDS.values():
        if not f.agent_writable:
            continue
        mark = " (suggested)" if f.name in defaults else ""
        hint = f" - {f.research_hint}" if f.research_hint else ""
        lines.append(f"{f.name}\t{f.label}{mark}{hint}")
    return lines


def _run_fzf(lines: list[str]) -> list[str]:
    exe = shutil.which("fzf")
    if exe is None:
        usage(
            "fzf is not on PATH, so the spec menu cannot open",
            fix=f"install fzf, or pass {_EXAMPLE}",
        )
    proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            exe,
            "--multi",
            "--header",
            "Select research fields: Tab toggles a field, Enter confirms, Esc aborts.",
            "--prompt",
            "spec> ",
        ],
        input="\n".join(lines) + "\n",
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        usage("spec selection aborted; nothing was changed", fix=f"pass {_EXAMPLE}")
    picked = [line.split("\t", 1)[0] for line in proc.stdout.splitlines() if line.strip()]
    if not picked:
        usage("no fields selected; nothing was changed", fix=f"pass {_EXAMPLE}")
    return check_fields(picked)


def resolve_spec(
    values: Sequence[str] | None,
    *,
    defaults: Sequence[str],
    as_json: bool,
    command: str,
) -> list[str]:
    """The selected fields, from --spec or (on a TTY only) the fzf menu."""
    chosen = expand_spec(values)
    if chosen is not None:
        return chosen
    if as_json or not _is_tty():
        usage(
            f"{command} needs --spec: the research fields are required",
            fix=f"evalens {command} {_EXAMPLE}",
        )
    return _run_fzf(_menu_lines(defaults))


def confirm(summary: Sequence[str], *, yes: bool, as_json: bool) -> None:
    """Print what will happen and ask yes/no (No default) on a TTY.

    Skipped by --yes, by --json, and off a TTY, where the explicit --spec
    flag is the approval. A no answer aborts before any mutation.
    """
    if yes or as_json or not _is_tty():
        return
    for line in summary:
        out(line)
    try:
        answer = input("Proceed? [y/N] ")
    except (EOFError, KeyboardInterrupt):
        raise UsageError("aborted; nothing was changed") from None
    if answer.strip().casefold() not in ("y", "yes"):
        usage("aborted; nothing was changed", fix="rerun and answer yes, or pass --yes")
    err("evalens: proceeding")
