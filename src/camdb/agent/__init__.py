"""Research agent: runners behind the AgentRunner seam, the tools, the orchestrator.

Talks to the database only through camdb.services. The orchestrator owns
control flow; a runner only drives one model through one camera's task
package with the shared tool implementations (docs/spec/research.md).
"""

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class AgentTask:
    """One camera's task package: prompt plus the facts the runners record."""

    camera_id: int
    manufacturer: str
    model: str
    fields: list[str]
    prompt: str
    candidates: list[int] = field(default_factory=list)  # datasheet ids from the pre-steps


@dataclass(frozen=True, slots=True)
class AgentResult:
    outcome: str  # 'success', 'partial', or 'failed'
    note: str = ""
    turns: int | None = None
    cost_usd: float | None = None
    duration_s: float | None = None
    error: str | None = None  # machine-readable kind, e.g. 'rate_limit', 'auth'


class AgentRunner(Protocol):
    """Seam between the orchestrator and a model (docs/spec/research.md).

    ``tools`` is the per-camera :class:`camdb.agent.tools.AgentTools`; every
    runner drives the same single Python tool implementations through it.
    """

    model: str
    auth_route: str

    def run(self, task: AgentTask, tools: Any) -> AgentResult: ...
