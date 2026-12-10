"""Security policy and tool risk classification."""
from enum import Enum
from typing import Iterable, Literal, Optional, Set


class RiskLevel(str, Enum):
    """Risk classification for agent tools."""

    READ_ONLY = "read_only"
    WRITE = "write"
    DANGEROUS = "dangerous"


PolicyDecision = Literal["allow", "require_approval", "deny"]


class SecurityPolicy:
    """Evaluates whether a tool call can auto-run, requires HITL approval, or is denied."""

    def __init__(
        self,
        require_approval_for: Optional[Iterable[RiskLevel]] = None,
        blocked_tools: Optional[Iterable[str]] = None,
    ) -> None:
        self.require_approval_for: Set[RiskLevel] = (
            set(require_approval_for)
            if require_approval_for is not None
            else {RiskLevel.WRITE, RiskLevel.DANGEROUS}
        )
        self.blocked_tools: Set[str] = set(blocked_tools or [])

    def evaluate(self, tool_name: str, risk_level: RiskLevel) -> PolicyDecision:
        """Return policy decision for a given tool name and risk level."""
        if tool_name in self.blocked_tools:
            return "deny"
        if risk_level in self.require_approval_for:
            return "require_approval"
        return "allow"
