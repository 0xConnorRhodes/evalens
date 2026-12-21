"""Tool host for the Pi runner: one tool call per process.

The Pi extension (see pi_runner.py) spawns ``python -m evalens.agent.pi_tool_host``
with a JSON request ``{"tool": name, "args": {...}}`` on stdin and a state
file path in ``EVALENS_PI_STATE`` (database path, camera id, run id,
datasheets dir, manufacturer, impersonation setting). The host opens the
database, runs the same :class:`evalens.agent.tools.AgentTools` implementation
the other runners use, and prints the JSON result on stdout. Tool-call
activity is recorded against the run item here, because the orchestrator's
own connection never sees these calls.
"""

import json
import os
import sys
from pathlib import Path
from typing import Any

from evalens import db
from evalens.agent.providers import ProviderConfig, ProviderTools
from evalens.agent.tools import AgentTools
from evalens.services import fetching


def main() -> int:
    state = json.loads(Path(os.environ["EVALENS_PI_STATE"]).read_text(encoding="utf-8"))
    request: dict[str, Any] = json.load(sys.stdin)
    conn = db.open_database(Path(state["db_path"]), notify=lambda _line: None)
    try:

        def record(name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
            with db.transaction(conn):
                conn.execute(
                    "UPDATE research_run_item SET activity = ? WHERE run_id = ? AND camera_id = ?",
                    (name, state["run_id"], state["camera_id"]),
                )
                conn.execute(
                    "UPDATE research_run SET heartbeat_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
                    " WHERE id = ?",
                    (state["run_id"],),
                )
            log = Path(state["transcript_path"])
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"tool": name, "args": args, "result": result}) + "\n")

        tools = AgentTools(
            conn,
            int(state["camera_id"]),
            int(state["run_id"]),
            Path(state["datasheets_dir"]),
            fetching.HttpFetcher(impersonate=bool(state.get("impersonate", True))),
            str(state["manufacturer"]),
            record=record,
            provider_tools=(
                ProviderTools(
                    ProviderConfig(
                        search=state["providers"]["search"],
                        fetch=state["providers"]["fetch"],
                        exa_search_type=state["providers"]["exa_search_type"],
                        parallel_search_mode=state["providers"]["parallel_search_mode"],
                        parallel_extract_mode=state["providers"]["parallel_extract_mode"],
                        open_websearch_engines=tuple(state["providers"]["open_websearch_engines"]),
                    )
                )
                if state.get("providers")
                else None
            ),
        )
        result = tools.call(str(request["tool"]), dict(request.get("args") or {}))
        print(json.dumps(result))  # noqa: T201 - stdout is the tool protocol channel
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
