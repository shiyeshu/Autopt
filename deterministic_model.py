"""Deterministic model substitute for offline mission regression tests."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class DeterministicDecisionModel:
    decisions: list[dict[str, Any]]
    calls: int = 0

    def invoke(self, _messages: Any = None) -> dict[str, Any]:
        index = min(self.calls, max(0, len(self.decisions) - 1))
        self.calls += 1
        if not self.decisions:
            return {"decision": "stop", "reason": "no fixture decision"}
        return dict(self.decisions[index])
