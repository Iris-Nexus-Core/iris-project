"""Tool interfaces. Every V1 tool is a stub: it validates its request, returns
status 'stub', and makes no external call."""
from dataclasses import dataclass, field


@dataclass
class ToolResult:
    status: str               # "ok", "stub", "error"
    data: dict = field(default_factory=dict)
    note: str = ""


class Tool:
    name = "tool"
    description = ""

    def run(self, payload: dict) -> ToolResult:  # pragma: no cover - interface
        raise NotImplementedError


def registry() -> dict:
    from .pilot_v1 import PILOT_V1_TOOLS
    return {t.name: t for t in PILOT_V1_TOOLS}
