"""The Pi runner: an AgentRunner over the host's local Pi install.

Mechanism (verified against Pi 1.7.0 on the owner's host, 2026-11-30): a
headless ``pi -p --mode json`` process per camera, with the evalens tools
registered by a Pi extension passed with ``-e``. An extension is the
thinnest route: Pi loads it in-process, ``pi.registerTool`` declares the
tools to the model directly, and no MCP server configuration has to be
written anywhere (the alternatives were a project ``.pi/mcp.json``, which
needs project trust and pollutes the user's tree, or ``--agent-dir``,
which would lose the user's Pi auth and model catalog). Pi's built-in
tools are disabled (``--no-builtin-tools``). Web search and fetch come
from the owner's proven ``open-websearch`` MCP server (npm package
``open-websearch``, stdio transport), bridged into Pi by the generated
extension with the same spawn-and-register mechanism the old research
agent's bridge used: the extension spawns the server with
``MODE=stdio``, runs the MCP handshake, and registers each of its
tools as ``open_websearch_<name>`` alongside the five evalens tools.
That server provides both the search tool and a general
``fetchWebContent`` page fetch, so evalens builds no search or fetch
backend of its own for this runner.

Teardown: each Pi process starts in its own session (its own process
group), its event stream is read with ``select`` against the run
deadline (never a blocking line iteration: a finished camera may go
silent, and a lingering grandchild inherits the output pipe, so EOF
and the deadline cannot be trusted to arrive), and at the camera's
end the whole process group is terminated, TERM first and KILL for
anything still alive, leader or not. A Pi process whose agent has
settled, or whose MCP server keeps its event loop alive, therefore
cannot hold the run command open. Before launching, the runner
probes the server (same handshake) to learn its tool names for the
``--tools`` allowlist, and writes the full recorded tool list into
the run transcript before the first tool call.

Each extension tool call shells out to ``python -m evalens.agent.pi_tool_host``,
which runs the same AgentTools implementation as every other runner
against the same database, so evidence verification, the database hard
rules, and run recording are identical. The driver reads Pi's JSONL event
stream until ``agent_settled``, then terminates the process (Pi may
linger after settling when user extensions keep handles open).

This runner consumes no Claude credits unless the chosen Pi model
itself routes through Claude.
"""

import contextlib
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from evalens import tracing
from evalens.agent import AgentResult, AgentTask
from evalens.agent.providers import ProviderConfig
from evalens.agent.tools import AgentTools
from evalens.services.errors import UsageError

TOOL_NAMES = ("fetch_datasheet", "read_datasheet", "search_datasheet", "set_fields", "finish")

EXTENSION_TS = """
import { execFile, spawn } from "node:child_process";
import { createInterface } from "node:readline";

function callHost(tool: string, args: unknown): Promise<string> {
  return new Promise((resolve) => {
    const python = process.env.EVALENS_PI_PYTHON || "python3";
    const child = execFile(
      python,
      ["-m", "evalens.agent.pi_tool_host"],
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


class McpStdioClient {
  constructor(cmd, args) {
    this.cmd = cmd;
    this.args = args;
    this.nextId = 1;
    this.pending = new Map();
    this.tools = [];
  }
  start() {
    // MODE=stdio disables the server's bundled HTTP listener so
    // concurrent Pi sessions do not fight over its port.
    this.proc = spawn(this.cmd, this.args, {
      stdio: ["pipe", "pipe", "pipe"],
      env: { ...process.env, MODE: "stdio",
        DEFAULT_SEARCH_ENGINE: (process.env.EVALENS_OWS_ENGINES || "bing").split(",")[0],
        SEARCH_ENGINES: process.env.EVALENS_OWS_ENGINES || "bing" },
    });
    this.proc.on("error", (err) => this.failAll(err));
    this.proc.on("exit", (code) =>
      this.failAll(new Error(`MCP server exited (code ${code})`)));
    const rl = createInterface({ input: this.proc.stdout });
    rl.on("line", (line) => this.handleLine(line));
    this.proc.stderr?.on("data", (d) => process.stderr.write(d));
  }
  failAll(err) {
    for (const p of this.pending.values()) p.reject(err);
    this.pending.clear();
  }
  handleLine(line) {
    const trimmed = line.trim();
    if (!trimmed) return;
    let msg;
    try { msg = JSON.parse(trimmed); } catch { return; }
    if (typeof msg.id === "number" && this.pending.has(msg.id)) {
      const p = this.pending.get(msg.id);
      this.pending.delete(msg.id);
      if (msg.error) p.reject(new Error(msg.error.message ?? "MCP error"));
      else p.resolve(msg.result);
    }
  }
  request(method, params) {
    if (!this.proc?.stdin?.writable)
      return Promise.reject(new Error("MCP server not running"));
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(
        () => reject(new Error(`MCP request ${method} timed out`)), 120000);
      this.pending.set(id, {
        resolve: (v) => { clearTimeout(timer); resolve(v); },
        reject: (e) => { clearTimeout(timer); reject(e); },
      });
      this.proc.stdin.write(
        JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\\n");
    });
  }
  notify(method, params) {
    this.proc?.stdin?.write(
      JSON.stringify({ jsonrpc: "2.0", method, params }) + "\\n");
  }
  async initialize() {
    await this.request("initialize", {
      protocolVersion: "2024-11-05",
      capabilities: {},
      clientInfo: { name: "evalens-pi-bridge", version: "1.0.0" },
    });
    this.notify("notifications/initialized", {});
    const res = await this.request("tools/list", {});
    this.tools = res?.tools ?? [];
  }
  async callTool(name, args) {
    return this.request("tools/call", { name, arguments: args });
  }
  stop() { try { this.proc?.kill(); } catch {} }
}

function sanitizeMcpName(mcpName) {
  return `open_websearch_${mcpName.replace(/[^a-zA-Z0-9]/g, "_").toLowerCase()}`;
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
  ];
  if (process.env.EVALENS_WEB_SEARCH === "parallel") {
    defs.push(["web_search",
      "Search the web. Give an objective and 1 to 5 keyword search_queries.",
      { type: "object", properties: { objective: { type: "string" },
        search_queries: { type: "array", items: { type: "string" } } },
        required: ["objective", "search_queries"] }]);
  } else if (process.env.EVALENS_WEB_SEARCH === "exa") {
    defs.push(["web_search", "Search the web with one query string.",
      { type: "object", properties: { query: { type: "string" } }, required: ["query"] }]);
  }
  if (["exa", "parallel"].includes(process.env.EVALENS_WEB_FETCH || "")) {
    defs.push(["web_fetch", "Fetch one URL as text.",
      { type: "object", properties: { url: { type: "string" } }, required: ["url"] }]);
  }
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
  // The open-websearch bridge: same spawn-and-register mechanism as the
  // old research agent's bridge extension. The server is spawned per
  // session; its tools register as open_websearch_<name>.
  let mcpClient: any;
  let mcpStarted = false;
  async function startMcp(ctx: any) {
    const attempts: Array<[string, string[]]> = [
      ["open-websearch", []],
      ["npx", ["-y", "open-websearch"]],
    ];
    for (const [cmd, args] of attempts) {
      const candidate = new McpStdioClient(cmd, args);
      try {
        candidate.start();
        await candidate.initialize();
        mcpClient = candidate;
        const wantSearch = !process.env.EVALENS_WEB_SEARCH
          || process.env.EVALENS_WEB_SEARCH === "open-websearch";
        const wantFetch = !process.env.EVALENS_WEB_FETCH
          || process.env.EVALENS_WEB_FETCH === "open-websearch";
        for (const tool of candidate.tools) {
          if (tool.name === "search" && !wantSearch) continue;
          if (tool.name === "fetchWebContent" && !wantFetch) continue;
          pi.registerTool({
            name: sanitizeMcpName(tool.name),
            label: tool.name,
            description: tool.description?.trim()
              || `open-websearch MCP tool: ${tool.name}`,
            parameters: tool.inputSchema
              ?? { type: "object", properties: {} },
            async execute(_id: string, params: any) {
              if (!mcpClient) throw new Error("MCP server not running");
              const result: any = await mcpClient.callTool(tool.name, params);
              const text = (result.content ?? [])
                .map((c: any) => (c.type === "text" ? (c.text ?? "") : JSON.stringify(c)))
                .join("\\n");
              return {
                content: [{
                  type: "text",
                  text: result.isError ? `ERROR: ${text}` : text,
                }],
                details: { mcpTool: tool.name },
              };
            },
          });
        }
        try {
          ctx.ui?.notify?.(
            `open-websearch: registered ${candidate.tools.length} tools`, "info");
        } catch {}
        return;
      } catch {
        candidate.stop();
      }
    }
    try { ctx.ui?.notify?.("open-websearch bridge failed to start", "error"); } catch {}
  }
  pi.on("session_start", async (_event: any, ctx: any) => {
    if (process.env.EVALENS_OPEN_WEBSEARCH !== "1") return;
    if (mcpStarted) return;
    mcpStarted = true;
    await startMcp(ctx);
  });
  pi.on("session_end", async () => { mcpClient?.stop(); });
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
            fix="evalens config set research.pi_model provider/model",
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
        fix="run `pi --list-models`, then evalens config set research.pi_model <provider>/<model>",
    )


def _signal_group(proc: subprocess.Popen[bytes], sig: signal.Signals) -> None:
    """Signal the child's whole process group.

    Runners start Pi with ``start_new_session=True``, so the child's
    pid is its process-group id by construction, and signalling that
    group reaches the MCP server and anything else Pi spawned. The
    group is addressed by that id directly, never through
    ``os.getpgid``: once the leader has exited and been reaped,
    ``getpgid`` fails, but the group itself lives on for as long as
    a grandchild holds it, and that grandchild is exactly what must
    be signalled. A group that no longer exists raises
    ProcessLookupError and is done.
    """
    try:
        os.killpg(proc.pid, sig)
        return
    except (ProcessLookupError, PermissionError, AttributeError):
        pass
    with contextlib.suppress(ProcessLookupError, ValueError):
        proc.send_signal(sig)


def _group_alive(proc: subprocess.Popen[bytes]) -> bool:
    try:
        os.killpg(proc.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except AttributeError:
        return proc.poll() is None
    return True


def terminate_process_tree(
    proc: subprocess.Popen[bytes], *, term_timeout: float = 5.0, kill_timeout: float = 5.0
) -> None:
    """End a child process tree promptly: TERM the group, then KILL it.

    The group is signalled even when the leader has already exited,
    because a lingering grandchild (the bridged MCP server is one)
    keeps the group, and the output pipes, alive after Pi is gone.
    Waits are bounded throughout; this never blocks indefinitely.
    """
    if proc.poll() is None:
        _signal_group(proc, signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=term_timeout)
    if _group_alive(proc):
        _signal_group(proc, signal.SIGKILL)
    if proc.poll() is None:
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=kill_timeout)
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            with contextlib.suppress(Exception):
                stream.close()


def sanitize_open_websearch_name(mcp_name: str) -> str:
    """The bridge's naming rule: ``open_websearch_<sanitized lowercase>``."""
    return "open_websearch_" + re.sub(r"[^a-zA-Z0-9]", "_", mcp_name).lower()


def resolve_open_websearch_command() -> list[str] | None:
    """How to spawn the open-websearch MCP server: PATH binary, else npx."""
    found = shutil.which("open-websearch")
    if found:
        return [found]
    npx = shutil.which("npx")
    if npx:
        return [npx, "-y", "open-websearch"]
    return None


def list_open_websearch_tools(
    command: list[str], *, timeout: float = 20.0
) -> tuple[list[str], str | None]:
    """Probe the MCP server (initialize + tools/list) for its tool names.

    Returns (sanitized tool names, error). The names feed the ``--tools``
    allowlist and the run's recorded tool list; on any failure the run
    proceeds with the five evalens tools and the error is recorded instead.
    """
    env = dict(os.environ)
    env["MODE"] = "stdio"
    try:
        proc = subprocess.Popen(  # noqa: S603 - resolved binary, fixed argv
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            bufsize=0,
            start_new_session=True,
        )
    except OSError as exc:
        return [], f"{type(exc).__name__}: {exc}"
    try:
        assert proc.stdin is not None and proc.stdout is not None  # noqa: S101 - Popen pipes
        fd = proc.stdout.fileno()
        buf = b""

        def send(payload: dict[str, Any]) -> None:
            assert proc.stdin is not None  # noqa: S101 - set above
            proc.stdin.write((json.dumps(payload) + "\n").encode())
            proc.stdin.flush()

        def read_result(want_id: int) -> dict[str, Any]:
            nonlocal buf
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if msg.get("id") == want_id:
                        if "error" in msg:
                            raise RuntimeError(f"MCP error: {msg['error']}")
                        result = msg.get("result") or {}
                        return result if isinstance(result, dict) else {}
                    continue
                ready, _, _ = select.select([fd], [], [], max(0.0, deadline - time.monotonic()))
                if not ready:
                    break
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                buf += chunk
            raise TimeoutError(f"no MCP response to id {want_id} within {timeout:.0f}s")

        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "evalens-pi-runner", "version": "1.0.0"},
                },
            }
        )
        read_result(1)
        send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        result = read_result(2)
        names = [
            sanitize_open_websearch_name(str(tool["name"]))
            for tool in result.get("tools", [])
            if isinstance(tool, dict) and tool.get("name")
        ]
        return names, None
    except Exception as exc:
        return [], f"{type(exc).__name__}: {exc}"
    finally:
        terminate_process_tree(proc, term_timeout=2.0, kill_timeout=2.0)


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
        web_tools: list[str] | None = None,
        probe_timeout: float = 20.0,
        providers: ProviderConfig | None = None,
    ) -> None:
        self.model = model
        self.db_path = db_path
        self.data_dir = data_dir
        self.datasheets_dir = datasheets_dir
        self.impersonate = impersonate
        self.timeout_s = timeout_s
        self.binary = binary or pi_binary()
        self._web_tools = web_tools  # None: probe the MCP server on first use
        self._probe_timeout = probe_timeout
        self.web_tools_error: str | None = None
        self.providers = providers

    def tool_names(self) -> tuple[str, ...]:
        cfg = self.providers
        if cfg is not None and "open-websearch" not in (cfg.search, cfg.fetch):
            return tuple(cfg.tool_names("pi"))
        if self._web_tools is None:
            command = resolve_open_websearch_command()
            if command is None:
                self._web_tools = []
                self.web_tools_error = "open-websearch not on PATH and npx not found"
            else:
                names, error = list_open_websearch_tools(command, timeout=self._probe_timeout)
                self._web_tools = names
                self.web_tools_error = error
        if cfg is None:
            return TOOL_NAMES + tuple(self._web_tools)
        # Mixed providers: keep only the bridged tool for the side that
        # selected open-websearch; the other side gets its own tool.
        web: list[str] = []
        if cfg.search in ("exa", "parallel"):
            web.append("web_search")
        elif cfg.search == "open-websearch" and "open_websearch_search" in self._web_tools:
            web.append("open_websearch_search")
        if cfg.fetch in ("exa", "parallel"):
            web.append("web_fetch")
        elif cfg.fetch == "open-websearch" and "open_websearch_fetchwebcontent" in self._web_tools:
            web.append("open_websearch_fetchwebcontent")
        return TOOL_NAMES + tuple(web)

    def command(self, extension: Path, prompt: str) -> list[str]:
        argv = [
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
            # Host user extensions may register tools whose names collide
            # with the evalens ones (observed: web_search/web_fetch), which
            # aborts pi before the first turn; evalens sessions are hermetic.
            "--no-extensions",
            "-e",
            str(extension),
        ]
        # The tracing extension joins the run's Phoenix trace; loaded only
        # when tracing is on, so untraced runs load no extension.
        if tracing.enabled():
            trace_extension = tracing.extension_path()
            if trace_extension is not None:
                argv += ["-e", str(trace_extension)]
        return [
            *argv,
            "--tools",
            ",".join(self.tool_names()),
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
            header: dict[str, Any] = {
                "runner": "pi",
                "model": self.model,
                "tools": list(self.tool_names()),
                "open_websearch_tools": list(self._web_tools or []),
            }
            if self.web_tools_error:
                header["open_websearch_error"] = self.web_tools_error
            fh.write(json.dumps(header) + "\n")
        with tempfile.TemporaryDirectory(prefix="evalens-pi-") as tmp:
            workdir = Path(tmp)
            extension = workdir / "evalens-tools.ts"
            extension.write_text(EXTENSION_TS, encoding="utf-8")
            state = {
                "db_path": str(self.db_path),
                "camera_id": task.camera_id,
                "run_id": run_id,
                "datasheets_dir": str(self.datasheets_dir),
                "manufacturer": task.manufacturer,
                "impersonate": self.impersonate,
                "transcript_path": str(transcript),
                "providers": None
                if self.providers is None
                else {
                    "search": self.providers.search,
                    "fetch": self.providers.fetch,
                    "exa_search_type": self.providers.exa_search_type,
                    "parallel_search_mode": self.providers.parallel_search_mode,
                    "parallel_extract_mode": self.providers.parallel_extract_mode,
                    "open_websearch_engines": list(self.providers.open_websearch_engines),
                },
            }
            state_path = workdir / "state.json"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            env = dict(os.environ)
            env["EVALENS_PI_STATE"] = str(state_path)
            env["EVALENS_PI_PYTHON"] = sys.executable
            cfg = self.providers
            env["EVALENS_WEB_SEARCH"] = cfg.search if cfg else ""
            env["EVALENS_WEB_FETCH"] = cfg.fetch if cfg else ""
            env["EVALENS_OPEN_WEBSEARCH"] = (
                "1" if cfg is None or "open-websearch" in (cfg.search, cfg.fetch) else "0"
            )
            env["EVALENS_OWS_ENGINES"] = ",".join(cfg.open_websearch_engines) if cfg else "bing"
            env.update(
                tracing.pi_extension_env(
                    {
                        "mode": "2"
                        if cfg is not None
                        and (
                            "exa" in (cfg.search, cfg.fetch)
                            or "parallel" in (cfg.search, cfg.fetch)
                        )
                        else "1",
                        "runner": "pi",
                        "model": self.model,
                        "manufacturer": task.manufacturer,
                        "camera_model": task.model,
                    }
                )
            )
            prompt = (
                task.prompt + f"\n\nBegin now: research {task.manufacturer} {task.model}"
                " and call finish when done."
            )
            proc = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
                self.command(extension, prompt),
                cwd=workdir,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                start_new_session=True,
            )
            turns = 0
            cost = 0.0
            in_tok = out_tok = None
            error_text: str | None = None
            try:
                if proc.stdout is None:  # pragma: no cover - Popen with PIPE sets it
                    raise RuntimeError("pi process has no stdout pipe")
                fd = proc.stdout.fileno()
                deadline = started + self.timeout_s
                buffer = b""
                settled = False
                last_text: str | None = None

                def handle_line(raw: bytes) -> None:
                    nonlocal turns, cost, error_text, settled, in_tok, out_tok, last_text
                    try:
                        event = json.loads(raw.decode("utf-8", errors="replace"))
                    except json.JSONDecodeError:
                        return
                    if not isinstance(event, dict):
                        return
                    if event.get("type") == "message_end":
                        message = event.get("message") or {}
                        if message.get("role") == "assistant":
                            turns += 1
                            for block in message.get("content") or []:
                                if (
                                    isinstance(block, dict)
                                    and block.get("type") == "text"
                                    and isinstance(block.get("text"), str)
                                    and block["text"].strip()
                                ):
                                    last_text = block["text"]
                            usage = message.get("usage") or {}
                            total = (usage.get("cost") or {}).get("total")
                            if isinstance(total, (int, float)):
                                cost += float(total)
                            if isinstance(usage.get("input"), int):
                                in_tok = (in_tok or 0) + usage["input"]
                            if isinstance(usage.get("output"), int):
                                out_tok = (out_tok or 0) + usage["output"]
                            if message.get("errorMessage"):
                                error_text = str(message["errorMessage"])
                    elif event.get("type") == "agent_settled":
                        settled = True

                # select, never a blocking iteration: a finished camera
                # may go silent with its process (and an MCP grandchild
                # holding the pipe) still alive, so neither the next
                # line, EOF, nor the deadline can be trusted to arrive
                # on a plain read.
                while not settled:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        error_text = f"pi run exceeded {self.timeout_s:.0f}s"
                        break
                    ready, _, _ = select.select([fd], [], [], min(remaining, 0.5))
                    if not ready:
                        if proc.poll() is not None:
                            break  # leader gone; a grandchild holding the pipe is not our wait
                        continue
                    chunk = os.read(fd, 65536)
                    if not chunk:
                        break  # EOF: every writer closed the pipe
                    buffer += chunk
                    while b"\n" in buffer and not settled:
                        raw, buffer = buffer.split(b"\n", 1)
                        handle_line(raw)
                if not settled and buffer.strip():
                    handle_line(buffer)  # a final line with no trailing newline
            finally:
                terminate_process_tree(proc)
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
            note = "pi run ended without a finish call"
            if last_text:
                # The model ended its turn with prose instead of the finish
                # tool; its closing words are the only account of why.
                summary = " ".join(last_text.split())
                if len(summary) > 200:
                    summary = summary[:197] + "..."
                note += f"; model said: {summary}"
            return AgentResult(
                "failed",
                note,
                turns=turns or None,
                cost_usd=cost or None,
                duration_s=duration,
            )
        return AgentResult(
            outcome,
            note,
            turns=turns or None,
            cost_usd=cost or None,
            duration_s=duration,
            input_tokens=in_tok,
            output_tokens=out_tok,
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
