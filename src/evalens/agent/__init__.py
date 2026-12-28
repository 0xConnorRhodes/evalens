"""Research agent: runners behind the AgentRunner seam, the tools, the orchestrator.

Talks to the database only through evalens.services. The orchestrator owns
control flow; a runner only drives one model through one camera's task
package with the shared tool implementations.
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
    external_cost_usd: float | None = None  # search/fetch fees, counted by --max-cost
    duration_s: float | None = None
    error: str | None = None  # machine-readable kind, e.g. 'rate_limit', 'auth'
    input_tokens: int | None = None
    output_tokens: int | None = None
    prompt_hash: str | None = None  # the request actually sent, when the runner builds its own


class AgentRunner(Protocol):
    """Seam between the orchestrator and a model.

    ``tools`` is the per-camera :class:`evalens.agent.tools.AgentTools`; every
    runner drives the same single Python tool implementations through it.
    """

    model: str
    auth_route: str

    def run(self, task: AgentTask, tools: Any) -> AgentResult: ...
