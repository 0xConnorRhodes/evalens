"""The scripted fake AgentRunner: tests exercise the real service paths
with no model (docs/spec/research.md, "Test seams").

A script is a list of ``(tool_name, args)`` pairs executed against the
real tool implementations, in order. When the script has no ``finish``
call, the runner finishes as success if any ``set_fields`` call changed a
field, else failed.
"""

from typing import Any

from camdb.agent import AgentResult, AgentTask
from camdb.agent.tools import AgentTools


class FakeRunner:
    model = "fake"
    auth_route = "login"

    def __init__(self, scripts: dict[int, list[tuple[str, dict[str, Any]]]] | None = None) -> None:
        # Keyed by camera id; a script under key 0 applies to every camera.
        self.scripts = scripts or {}
        self.seen: list[AgentTask] = []

    def run(self, task: AgentTask, tools: AgentTools) -> AgentResult:
        self.seen.append(task)
        script = self.scripts.get(task.camera_id, self.scripts.get(0, []))
        changed = False
        for name, args in script:
            result = tools.call(name, dict(args))
            if name == "set_fields" and result.get("changed"):
                changed = True
        if tools.finished is not None:
            outcome, note = tools.finished
            return AgentResult(outcome, note, turns=1, cost_usd=0.0, duration_s=0.0)
        if changed:
            return AgentResult("success", "scripted", turns=1, cost_usd=0.0, duration_s=0.0)
        return AgentResult(
            "failed", "script made no changes", turns=1, cost_usd=0.0, duration_s=0.0
        )
