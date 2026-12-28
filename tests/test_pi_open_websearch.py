"""Pi runner open-websearch bridge: naming, MCP probe, allowlist, transcript."""

import json
import shutil
import sys
from pathlib import Path

from evalens.agent import AgentTask
from evalens.agent.pi_runner import (
    EXTENSION_TS,
    TOOL_NAMES,
    PiRunner,
    list_open_websearch_tools,
    sanitize_open_websearch_name,
)

WEB_TOOLS = ["open_websearch_search", "open_websearch_fetchwebcontent"]

FAKE_MCP = """
import json, sys
for line in sys.stdin:
    try:
        msg = json.loads(line)
    except Exception:
        continue
    if msg.get("method") == "initialize":
        reply = {"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2024-11-05"}}
        print(json.dumps(reply), flush=True)
    elif msg.get("method") == "tools/list":
        tools = [{"name": "search"}, {"name": "fetchWebContent"}]
        reply = {"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": tools}}
        print(json.dumps(reply), flush=True)
"""


def test_sanitize_matches_the_old_bridge_rule() -> None:
    assert sanitize_open_websearch_name("search") == "open_websearch_search"
    assert sanitize_open_websearch_name("fetchWebContent") == "open_websearch_fetchwebcontent"
    assert sanitize_open_websearch_name("fetch-github") == "open_websearch_fetch_github"


def test_probe_lists_sanitized_tools(tmp_path: Path) -> None:
    server = tmp_path / "fake_mcp.py"
    server.write_text(FAKE_MCP, encoding="utf-8")
    names, error = list_open_websearch_tools([sys.executable, str(server)], timeout=10)
    assert error is None
    assert names == WEB_TOOLS


def test_probe_failure_records_error() -> None:
    names, error = list_open_websearch_tools(["/nonexistent/open-websearch"], timeout=5)
    assert names == []
    assert error is not None


def _runner(tmp_path: Path) -> PiRunner:
    return PiRunner(
        "provider/model",
        db_path=tmp_path / "x.db",
        data_dir=tmp_path / "data",
        datasheets_dir=tmp_path / "ds",
        binary=shutil.which("true") or "true",
        web_tools=list(WEB_TOOLS),
    )


def test_allowlist_is_evalens_tools_plus_bridged_tools(tmp_path: Path) -> None:
    runner = _runner(tmp_path)
    assert runner.tool_names() == TOOL_NAMES + tuple(WEB_TOOLS)
    cmd = runner.command(tmp_path / "ext.ts", "prompt")
    assert cmd[cmd.index("--tools") + 1] == ",".join(TOOL_NAMES + tuple(WEB_TOOLS))
    assert "--no-builtin-tools" in cmd
    assert "--no-extensions" in cmd


def test_extension_bridges_open_websearch() -> None:
    assert '"open-websearch"' in EXTENSION_TS
    assert 'MODE: "stdio"' in EXTENSION_TS
    assert '"tools/call"' in EXTENSION_TS
    assert "session_start" in EXTENSION_TS
    assert "sanitizeMcpName" in EXTENSION_TS
    assert "web_search" not in TOOL_NAMES  # no evalens-built search backend
    # The MCP writes are newline-delimited JSON: the extension source must
    # carry the two-character escape, not a literal newline in the string.
    assert 'params }) + "' + chr(92) + 'n"' in EXTENSION_TS


class _StubTools:
    run_id = 7


def test_run_records_full_tool_list_in_transcript(tmp_path: Path) -> None:
    runner = _runner(tmp_path)
    task = AgentTask(1, "Axis", "P3717-PLE", [], "prompt")
    result = runner.run(task, _StubTools())  # type: ignore[arg-type]
    assert result.outcome == "failed"  # `true` never calls finish
    transcript = tmp_path / "data" / "logs" / "runs" / "7" / "Axis-P3717-PLE.jsonl"
    header = json.loads(transcript.read_text(encoding="utf-8").splitlines()[0])
    assert header["tools"] == list(TOOL_NAMES) + WEB_TOOLS
    assert header["open_websearch_tools"] == WEB_TOOLS
