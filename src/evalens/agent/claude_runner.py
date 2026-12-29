"""The Claude Agent SDK runner.

Every M0 spike answer is applied here:

- auth is owned by the unmodified Claude Code CLI; the SDK inherits it;
- before any work, ``claude auth status`` runs under the same scrubbed
  environment the run will use, and the route (with org/email for the
  login route) is reported; ``research.auth`` picks the mode;
- the run's own route is confirmed from the init message's apiKeySource;
- auth failure arrives as a result with ``is_error`` set while the subtype
  still reads success, so ``is_error`` is what is checked;
- isolation: ``setting_sources=[]``, ``strict_mcp_config=True``, the
  allowlist through both the ``tools`` option (the real allowlist) and
  ``allowed_tools`` (custom tools must be in both), auto-memory disabled
  through the child environment, a dedicated empty working directory;
- cost comes from ``total_cost_usd``; on the login route it is a
  list-price estimate and is labeled as such.
"""

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evalens import tracing
from evalens.agent import AgentResult, AgentTask
from evalens.agent.providers import ProviderConfig
from evalens.agent.tools import AgentTools
from evalens.services.errors import UsageError

SCRUBBED = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_BEDROCK_BASE_URL",
    "ANTHROPIC_VERTEX_BASE_URL",
    "ANTHROPIC_AWS_BASE_URL",
    "ANTHROPIC_FOUNDRY_BASE_URL",
    "ANTHROPIC_CUSTOM_HEADERS",
    "ANTHROPIC_MODEL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_USE_MANTLE",
    "CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST",
    "CLAUDE_CODE_SUBSCRIPTION_TYPE",
    "CLAUDE_CODE_SKIP_BEDROCK_AUTH",
    "CLAUDE_CODE_SKIP_VERTEX_AUTH",
    "CLAUDE_CODE_SKIP_FOUNDRY_AUTH",
    "CLAUDE_CODE_SKIP_MANTLE_AUTH",
)
CUSTOM_TOOLS = ("fetch_datasheet", "read_datasheet", "search_datasheet", "set_fields", "finish")
BUILTIN_TOOLS = ("WebSearch", "WebFetch")


@dataclass(frozen=True, slots=True)
class AuthInfo:
    route: str  # 'login', 'api_key', 'inherit', 'third_party'
    label: str  # printed before the run


def scrub_env(mode: str, base: dict[str, str] | None = None) -> dict[str, str]:
    """The child environment for a run. Blanked, not deleted: the SDK's env
    option can override an inherited variable but never unset it, and a
    blank key reads as unset while beating the inherited value."""
    env = dict(os.environ if base is None else base)
    if mode != "inherit":
        for name in SCRUBBED:
            env[name] = ""
    env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    env["DISABLE_TELEMETRY"] = "1"
    return env


def claude_cli() -> str:
    """The bundled CLI path, falling back to a claude on PATH."""
    import claude_agent_sdk

    bundled = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
    if bundled.is_file():
        return str(bundled)
    found = shutil.which("claude")
    if found:
        return found
    raise UsageError("the Claude Code CLI was not found", fix="install Claude Code, then retry")


def preflight(mode: str, *, cli: str | None = None, timeout: float = 30.0) -> AuthInfo:
    """Run ``claude auth status`` under the scrubbed environment and decide the route."""
    env = scrub_env(mode)
    if mode == "api_key" and not (os.environ.get("ANTHROPIC_API_KEY") or "").strip():
        raise UsageError(
            "research.auth is api_key but ANTHROPIC_API_KEY is not set",
            fix="export ANTHROPIC_API_KEY=... or set research.auth to login",
        )
    proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [cli or claude_cli(), "auth", "status"],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    status: dict[str, Any] = {}
    try:
        status = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        status = {}
    if proc.returncode != 0 or not status.get("loggedIn"):
        raise UsageError(
            "the Claude CLI reports no authentication for this run",
            fix="run `claude` once and sign in, or set ANTHROPIC_API_KEY and research.auth=api_key",
        )
    method = str(status.get("authMethod") or "")
    if mode == "login" and method != "claude.ai":
        raise UsageError(
            f"research.auth is login but the CLI route is {method or 'unknown'}",
            fix="sign in with `claude`, or set research.auth to auto",
        )
    if method == "claude.ai":
        who = status.get("email") or ""
        org = status.get("orgName") or ""
        detail = ", ".join(part for part in (str(who), str(org)) if part)
        return AuthInfo(
            "login", f"Claude login route ({detail})" if detail else "Claude login route"
        )
    if method == "api_key":
        return AuthInfo("api_key", "Claude API key route (ANTHROPIC_API_KEY)")
    if mode == "inherit":
        return AuthInfo("inherit", f"Claude inherited environment route ({method or 'unknown'})")
    return AuthInfo("third_party", f"Claude third-party route ({method or 'unknown'})")


def route_from_api_key_source(source: str | None, fallback: str) -> str:
    if source == "none":
        return "login"
    if source == "ANTHROPIC_API_KEY":
        return "api_key"
    return fallback


class ClaudeRunner:
    """Drives one camera per SDK session, in a dedicated empty directory."""

    def __init__(
        self,
        model: str,
        auth: AuthInfo,
        *,
        mode: str = "auto",
        providers: ProviderConfig | None = None,
    ) -> None:
        self.model = model
        self.auth_route = auth.route
        self.auth = auth
        self.mode = mode
        self.providers = providers

    def tool_names(self) -> list[str]:
        cfg = self.providers
        names = [f"mcp__evalens__{n}" for n in CUSTOM_TOOLS]
        if cfg is None:
            return [*BUILTIN_TOOLS, *names]
        return cfg.tool_names("claude")

    def _mcp_servers(self, server: Any) -> dict[str, Any]:
        servers: dict[str, Any] = {"evalens": server}
        cfg = self.providers
        if cfg is not None and "open-websearch" in (cfg.search, cfg.fetch):
            from evalens.agent.pi_runner import resolve_open_websearch_command

            command = resolve_open_websearch_command()
            if not command:
                raise UsageError("open-websearch is not on PATH and npx was not found")
            servers["open-websearch"] = {
                "type": "stdio",
                "command": command[0],
                "args": command[1:],
                "env": {
                    "MODE": "stdio",
                    "DEFAULT_SEARCH_ENGINE": cfg.open_websearch_engines[0],
                    "SEARCH_ENGINES": ",".join(cfg.open_websearch_engines),
                },
            }
        return servers

    def run(self, task: AgentTask, tools: AgentTools) -> AgentResult:
        return asyncio.run(self._run(task, tools))

    async def _run(self, task: AgentTask, tools: AgentTools) -> AgentResult:
        from claude_agent_sdk import (
            AssistantMessage,
            ClaudeAgentOptions,
            ClaudeSDKClient,
            ResultMessage,
            SystemMessage,
            create_sdk_mcp_server,
            tool,
        )

        def wrap(name: str, description: str, schema: dict[str, Any]) -> Any:
            async def handler(args: dict[str, Any]) -> dict[str, Any]:
                result = tools.call(name, args)
                return {"content": [{"type": "text", "text": json.dumps(result)}]}

            return tool(name, description, schema)(handler)

        obj = {"type": "object", "properties": {}, "required": []}
        custom = [
            wrap(
                "fetch_datasheet",
                "Fetch a datasheet PDF URL into the cache.",
                {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
            ),
            wrap(
                "read_datasheet",
                "Read extracted page text of a cached datasheet.",
                {
                    "type": "object",
                    "properties": {
                        "datasheet_id": {"type": "integer"},
                        "pages": {"type": "array", "items": {"type": "integer"}},
                    },
                    "required": ["datasheet_id"],
                },
            ),
            wrap(
                "search_datasheet",
                "Search cached datasheet page text for a string.",
                {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "datasheet_id": {"type": "integer"},
                    },
                    "required": ["query"],
                },
            ),
            wrap(
                "set_fields",
                "Record researched fields with page and verbatim quote evidence.",
                {"type": "object", "properties": {"values": obj}, "required": ["values"]},
            ),
            wrap(
                "finish",
                "End the task: outcome success, partial, or failed, plus a note.",
                {
                    "type": "object",
                    "properties": {"outcome": {"type": "string"}, "note": {"type": "string"}},
                    "required": ["outcome"],
                },
            ),
        ]
        cfg = self.providers
        if cfg is not None and cfg.search in ("exa", "parallel"):
            if cfg.search == "parallel":
                schema = {
                    "type": "object",
                    "properties": {
                        "objective": {"type": "string"},
                        "search_queries": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["objective", "search_queries"],
                }
                desc = "Search the web. Give an objective and 1 to 5 keyword search_queries."
            else:
                schema = {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                }
                desc = "Search the web with one query string."
            custom.append(wrap("web_search", desc, schema))
        if cfg is not None and cfg.fetch in ("exa", "parallel"):
            custom.append(
                wrap(
                    "web_fetch",
                    "Fetch one URL as text.",
                    {
                        "type": "object",
                        "properties": {"url": {"type": "string"}},
                        "required": ["url"],
                    },
                )
            )
        server = create_sdk_mcp_server("evalens", version="1", tools=custom)
        names = self.tool_names()
        env = scrub_env(self.mode)
        env["PWD"] = ""
        env.update(
            tracing.claude_telemetry_env(
                {
                    "evalens.runner": "claude",
                    "evalens.camera": f"{task.manufacturer} {task.model}",
                }
            )
        )
        with tempfile.TemporaryDirectory(prefix="evalens-research-") as workdir:
            options = ClaudeAgentOptions(
                model=self.model,
                system_prompt=task.prompt,
                tools=names,
                allowed_tools=names,
                mcp_servers=self._mcp_servers(server),
                strict_mcp_config=True,
                setting_sources=[],
                skills=[],
                cwd=workdir,
                cli_path=claude_cli(),
                env=env,
            )
            route = self.auth_route
            result_message: Any = None
            auth_failed = False
            async with ClaudeSDKClient(options=options) as client:
                await client.query(
                    f"Research {task.manufacturer} {task.model} now, following the procedure."
                )
                async for msg in client.receive_response():
                    if isinstance(msg, SystemMessage) and msg.subtype == "init":
                        route = route_from_api_key_source(msg.data.get("apiKeySource"), route)
                    elif isinstance(msg, AssistantMessage) and msg.error == "authentication_failed":
                        auth_failed = True
                    elif isinstance(msg, ResultMessage):
                        result_message = msg
            if tools.finished is not None:
                outcome, note = tools.finished
            elif auth_failed or (result_message is not None and result_message.is_error):
                errors = getattr(result_message, "errors", None) or []
                note = "; ".join(str(e) for e in errors) or "the agent run failed"
                kind = "auth" if auth_failed or "authentication" in note.casefold() else None
                if "rate_limit" in note.casefold() or "rate limit" in note.casefold():
                    kind = "rate_limit"
                return AgentResult(
                    "failed",
                    note,
                    turns=getattr(result_message, "num_turns", None),
                    cost_usd=getattr(result_message, "total_cost_usd", None),
                    duration_s=(getattr(result_message, "duration_ms", 0) or 0) / 1000 or None,
                    error=kind,
                    input_tokens=(getattr(result_message, "usage", None) or {}).get("input_tokens"),
                    output_tokens=(getattr(result_message, "usage", None) or {}).get(
                        "output_tokens"
                    ),
                )
            else:
                outcome, note = "failed", "the agent ended without calling finish"
            return AgentResult(
                outcome,
                note,
                turns=getattr(result_message, "num_turns", None),
                cost_usd=getattr(result_message, "total_cost_usd", None),
                duration_s=(getattr(result_message, "duration_ms", 0) or 0) / 1000 or None,
                input_tokens=(getattr(result_message, "usage", None) or {}).get("input_tokens"),
                output_tokens=(getattr(result_message, "usage", None) or {}).get("output_tokens"),
            )
