from __future__ import annotations

from dataclasses import dataclass


class HandoffFailure(RuntimeError):
    pass


@dataclass(frozen=True)
class HandoffReceipt:
    instruction_id: str
    plan_id: str
    window_id: str
    generation: str
    baseline_mw: str
    commitment_mw: str
    strategy: str
    replayed: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "instruction_id": self.instruction_id,
            "plan_id": self.plan_id,
            "window_id": self.window_id,
            "generation": self.generation,
            "baseline_mw": self.baseline_mw,
            "commitment_mw": self.commitment_mw,
            "strategy": self.strategy,
            "replayed": self.replayed,
        }


@dataclass(frozen=True)
class GridState:
    window_id: str
    commitment_mw: str
    instruction_count: int


@dataclass(frozen=True)
class SubmissionDecision:
    allowed: bool
    code: str
    detail: str

    def as_dict(self) -> dict[str, object]:
        return {
            "allowed": self.allowed,
            "code": self.code,
            "detail": self.detail,
        }
