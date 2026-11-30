"""Research orchestrator and agent tools. Talks to the database only through camdb.services."""

from typing import Any, Protocol


class AgentRunner(Protocol):
    """Seam between the orchestrator and the Claude Agent SDK (docs/spec/research.md)."""

    def run(self, task: str, tools: list[Any]) -> Any: ...
