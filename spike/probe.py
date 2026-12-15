"""One SDK query with options from argv[1] (JSON). Prints a JSON summary to stdout."""

import asyncio
import json
import os
import re
import sys
import traceback
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
    tool,
)
from claude_agent_sdk import __version__ as sdk_version

CALLS: list[dict[str, Any]] = []  # in-process tool calls land here


@tool(
    "lookup_camera",
    "Look up a camera by manufacturer and model. Returns structured specs.",
    {
        "type": "object",
        "properties": {
            "manufacturer": {"type": "string"},
            "model": {"type": "string"},
            "fields": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["manufacturer", "model", "fields"],
    },
)
async def lookup_camera(args: dict[str, Any]) -> dict[str, Any]:
    CALLS.append({"pid": os.getpid(), "args": args, "arg_types": {k: type(v).__name__ for k, v in args.items()}})
    result = {"manufacturer": args["manufacturer"], "model": args["model"], "resolution_mp": 8, "ir": True, "pid": os.getpid()}
    return {
        "content": [{"type": "text", "text": json.dumps(result)}],
        "structuredContent": result,
    }


def redact(s: str) -> str:
    s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<email>", s)
    s = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<uuid>", s)
    return s


async def main(cfg: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"sdk_version": sdk_version, "parent_pid": os.getpid(), "messages": [], "stderr": []}
    opts: dict[str, Any] = dict(cfg.get("options", {}))
    if cfg.get("custom_tool"):
        server = create_sdk_mcp_server("evalens", version="0.0.0", tools=[lookup_camera])
        opts["mcp_servers"] = {"evalens": server}
    opts["stderr"] = lambda line: out["stderr"].append(line)
    options = ClaudeAgentOptions(**opts)
    try:
        async with ClaudeSDKClient(options=options) as client:
            if cfg.get("server_info"):
                info = await client.get_server_info()
                out["server_info_keys"] = sorted(info) if info else None
                out["server_info_account"] = (info or {}).get("account")
            await client.query(cfg["prompt"])
            async for msg in client.receive_response():
                if isinstance(msg, SystemMessage) and msg.subtype == "init":
                    d = msg.data
                    out["init"] = {
                        k: d.get(k)
                        for k in ("apiKeySource", "model", "tools", "mcp_servers", "skills", "plugins",
                                  "slash_commands", "agents", "output_style", "permissionMode",
                                  "claude_code_version", "memory_paths")
                    }
                    out["init_keys"] = sorted(d)
                elif isinstance(msg, AssistantMessage):
                    for b in msg.content:
                        if isinstance(b, TextBlock):
                            out["messages"].append({"assistant_text": b.text})
                        elif isinstance(b, ToolUseBlock):
                            out["messages"].append({"tool_use": b.name, "input": b.input})
                    if msg.error:
                        out["messages"].append({"assistant_error": msg.error})
                elif isinstance(msg, UserMessage) and isinstance(msg.content, list):
                    for b in msg.content:
                        c = getattr(b, "content", None)
                        if c is not None:
                            out["messages"].append({"tool_result": c, "is_error": getattr(b, "is_error", None)})
                elif isinstance(msg, ResultMessage):
                    out["result"] = {
                        k: getattr(msg, k)
                        for k in ("subtype", "is_error", "num_turns", "total_cost_usd", "usage", "model_usage",
                                  "duration_ms", "result", "errors", "api_error_status", "terminal_reason",
                                  "permission_denials", "stop_reason")
                    }
                    out["result"]["model_usage"] = {
                        k: (v if isinstance(v, dict) else vars(v)) for k, v in (msg.model_usage or {}).items()
                    }
                elif isinstance(msg, SystemMessage):
                    out["messages"].append({"system": msg.subtype})
    except Exception as e:  # noqa: BLE001 - the spike records failure shapes
        out["exception"] = {
            "type": f"{type(e).__module__}.{type(e).__qualname__}",
            "message": str(e),
            "attrs": {k: repr(v)[:500] for k, v in vars(e).items()} if hasattr(e, "__dict__") else {},
            "traceback_tail": traceback.format_exc().splitlines()[-6:],
        }
    out["in_process_calls"] = CALLS
    return out


if __name__ == "__main__":
    result = asyncio.run(main(json.loads(sys.argv[1])))
    print(redact(json.dumps(result, default=str, indent=1)))
