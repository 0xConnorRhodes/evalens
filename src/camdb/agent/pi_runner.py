"""The Pi runner: a debug-only AgentRunner over the host's local Pi install.

Mechanism (verified against Pi 1.7.0 on the owner's host, 2026-11-30): a
headless ``pi -p --mode json`` process per camera, with the camdb tools
registered by a Pi extension passed with ``-e``. An extension is the
thinnest route: Pi loads it in-process, ``pi.registerTool`` declares the
tools to the model directly, and no MCP server configuration has to be
written anywhere (the alternatives were a project ``.pi/mcp.json``, which
needs project trust and pollutes the user's tree, or ``--agent-dir``,
which would lose the user's Pi auth and model catalog). Pi's built-in
tools are disabled (``--no-builtin-tools``). Web search and fetch are
provided by the camdb extension itself, implemented in the tool host
alongside the five shared tools: ``web_fetch`` goes through the same
Fetcher as ``fetch_datasheet``, and ``web_search`` queries a keyless
public search endpoint and records which endpoint answered. The run
records the model id and writes its full tool list into the run
transcript before the first tool call.

Each extension tool call shells out to ``python -m camdb.agent.pi_tool_host``,
which runs the same AgentTools implementation as every other runner
against the same database, so evidence verification, the database hard
rules, and run recording are identical. The driver reads Pi's JSONL event
stream until ``agent_settled``, then terminates the process (Pi may
linger after settling when user extensions keep handles open).

Selecting this runner is a debug path only: it consumes no Claude credits
unless the chosen Pi model itself routes through Claude.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from camdb.agent import AgentResult, AgentTask
from camdb.agent.pi_tool_host import SEARCH_ENDPOINTS
from camdb.agent.tools import AgentTools
from camdb.services.errors import UsageError

TOOL_NAMES = (
    "fetch_datasheet",
    "read_datasheet",
    "search_datasheet",
    "set_fields",
    "finish",
    "web_search",
    "web_fetch",
)

EXTENSION_TS = """
import { execFile } from "node:child_process";

function callHost(tool: string, args: unknown): Promise<string> {
  return new Promise((resolve) => {
    const python = process.env.CAMDB_PI_PYTHON || "python3";
    const child = execFile(
      python,
      ["-m", "camdb.agent.pi_tool_host"],
      { timeout: 300000, maxBuffer: 16 * 1024 * 1024 },
      (error, stdout, stderr) => {
        if (error) {
          resolve(JSON.stringify({ error: String(stderr || error.message || error) }));
        } else {
          resolve(stdout.trim());
        }
      },
    );
    child.stdin?.end(JSON.stringify({ tool, args }));
  });
}

export default function (pi: any) {
  const defs: Array<[string, string, any]> = [
    ["fetch_datasheet",
     "Fetch a datasheet PDF URL into the cache and record it for this camera.",
     { type: "object", properties: { url: { type: "string" } }, required: ["url"] }],
    ["read_datasheet", "Read extracted page text of a cached datasheet.",
     { type: "object", properties: { datasheet_id: { type: "integer" },
       pages: { type: "array", items: { type: "integer" } } },
      required: ["datasheet_id"] }],
    ["search_datasheet", "Search cached datasheet page text for a string.",
     { type: "object", properties: { query: { type: "string" },
       datasheet_id: { type: "integer" } }, required: ["query"] }],
    ["set_fields",
     "Record researched fields. Each value (except datasheet) is an object "
     + "{value, page, quote} with a verbatim quote from that datasheet page.",
     { type: "object", properties: { values: { type: "object" } }, required: ["values"] }],
    ["finish", "End the task: outcome success, partial, or failed, plus a note.",
     { type: "object", properties: { outcome: { type: "string" },
       note: { type: "string" } }, required: ["outcome"] }],
    ["web_search",
     "Search the web for this camera's datasheet (title, URL, snippet per "
     + "result). Use it to find the datasheet PDF URL, then fetch_datasheet.",
     { type: "object", properties: { query: { type: "string" },
       limit: { type: "integer" } }, required: ["query"] }],
    ["web_fetch",
     "Fetch a web page and return its text. For datasheet PDFs use "
     + "fetch_datasheet instead; snippets and pages are not evidence.",
     { type: "object", properties: { url: { type: "string" },
       max_chars: { type: "integer" } }, required: ["url"] }],
  ];
  for (const [name, description, parameters] of defs) {
    pi.registerTool({
      name,
      label: name,
      description,
      parameters,
      async execute(_id: string, params: any) {
        const text = await callHost(name, params);
        return { content: [{ type: "text", text }], details: {} };
      },
    });
  }
}
"""


def pi_binary() -> str:
    found = shutil.which("pi")
    if not found:
        raise UsageError(
            "the Pi runner needs pi on PATH", fix="install Pi, or use research.runner=claude"
        )
    return found


def check_model(model: str, *, binary: str | None = None, timeout: float = 60.0) -> None:
    """The model id must exist in the local Pi catalog (``pi --list-models``)."""
    if "/" not in model:
        raise UsageError(
            f"research.pi_model {model!r} is not in <provider>/<model> form",
            fix="camdb config set research.pi_model muse/muse-coding",
        )
    proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [binary or pi_binary(), "--list-models"],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    provider, _, model_id = model.partition("/")
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == provider and parts[1] == model_id:
            return
    raise UsageError(
        f"Pi model {model!r} is not in the local Pi catalog",
        fix="run `pi --list-models`, then camdb config set research.pi_model <provider>/<model>",
    )


class PiRunner:
    auth_route = "pi"

    def __init__(
        self,
        model: str,
        *,
        db_path: Path,
        data_dir: Path,
        datasheets_dir: Path,
        impersonate: bool = True,
        timeout_s: float = 900.0,
        binary: str | None = None,
    ) -> None:
        self.model = model
        self.db_path = db_path
        self.data_dir = data_dir
        self.datasheets_dir = datasheets_dir
        self.impersonate = impersonate
        self.timeout_s = timeout_s
        self.binary = binary or pi_binary()

    def command(self, extension: Path, prompt: str) -> list[str]:
        return [
            self.binary,
            "-p",
            "--mode",
            "json",
            "--model",
            self.model,
            "--no-builtin-tools",
            "--no-skills",
            "--no-context-files",
            "--no-mcp",
            "--no-session",
            "-e",
            str(extension),
            "--tools",
            ",".join(TOOL_NAMES),
            prompt,
        ]

    def run(self, task: AgentTask, tools: AgentTools) -> AgentResult:
        run_id = tools.run_id
        transcript = (
            self.data_dir
            / "logs"
            / "runs"
            / str(run_id)
            / f"{task.manufacturer}-{task.model}.jsonl"
        )
        started = time.monotonic()
        transcript.parent.mkdir(parents=True, exist_ok=True)
        with transcript.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "runner": "pi",
                        "model": self.model,
                        "tools": list(TOOL_NAMES),
                        "web_search_endpoints": list(SEARCH_ENDPOINTS),
                    }
                )
                + "\n"
            )
        with tempfile.TemporaryDirectory(prefix="camdb-pi-") as tmp:
            workdir = Path(tmp)
            extension = workdir / "camdb-tools.ts"
            extension.write_text(EXTENSION_TS, encoding="utf-8")
            state = {
                "db_path": str(self.db_path),
                "camera_id": task.camera_id,
                "run_id": run_id,
                "datasheets_dir": str(self.datasheets_dir),
                "manufacturer": task.manufacturer,
                "impersonate": self.impersonate,
                "transcript_path": str(transcript),
            }
            state_path = workdir / "state.json"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            env = dict(os.environ)
            env["CAMDB_PI_STATE"] = str(state_path)
            env["CAMDB_PI_PYTHON"] = sys.executable
            prompt = (
                task.prompt + f"\n\nBegin now: research {task.manufacturer} {task.model}"
                " and call finish when done."
            )
            proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                self.command(extension, prompt),
                cwd=workdir,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            turns = 0
            cost = 0.0
            error_text: str | None = None
            try:
                if proc.stdout is None:  # pragma: no cover - Popen with PIPE sets it
                    raise RuntimeError("pi process has no stdout pipe")
                deadline = started + self.timeout_s
                for line in proc.stdout:
                    if time.monotonic() > deadline:
                        error_text = f"pi run exceeded {self.timeout_s:.0f}s"
                        break
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if event.get("type") == "message_end":
                        message = event.get("message") or {}
                        if message.get("role") == "assistant":
                            turns += 1
                            usage = message.get("usage") or {}
                            total = (usage.get("cost") or {}).get("total")
                            if isinstance(total, (int, float)):
                                cost += float(total)
                            if message.get("errorMessage"):
                                error_text = str(message["errorMessage"])
                    elif event.get("type") == "agent_settled":
                        break
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
        duration = time.monotonic() - started
        outcome, note = self._outcome_from_transcript(transcript)
        if outcome is None:
            if error_text:
                kind = "rate_limit" if "rate" in error_text.casefold() else None
                return AgentResult(
                    "failed",
                    error_text,
                    turns=turns or None,
                    cost_usd=cost or None,
                    duration_s=duration,
                    error=kind,
                )
            return AgentResult(
                "failed",
                "pi run ended without a finish call",
                turns=turns or None,
                cost_usd=cost or None,
                duration_s=duration,
            )
        return AgentResult(
            outcome, note, turns=turns or None, cost_usd=cost or None, duration_s=duration
        )

    @staticmethod
    def _outcome_from_transcript(transcript: Path) -> tuple[str | None, str]:
        if not transcript.is_file():
            return None, ""
        finished: tuple[str, str] | None = None
        changed = False
        for line in transcript.read_text(encoding="utf-8").splitlines():
            try:
                entry: dict[str, Any] = json.loads(line)
            except json.JSONDecodeError:
                continue
            if entry.get("tool") == "finish":
                args = entry.get("args") or {}
                finished = (str(args.get("outcome", "failed")), str(args.get("note", "")))
            if entry.get("tool") == "set_fields":
                result = entry.get("result") or {}
                if result.get("changed"):
                    changed = True
        if finished is not None:
            return finished
        if changed:
            return "success", "pi run recorded changes (no finish call)"
        return None, ""
