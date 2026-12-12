from __future__ import annotations

from dataclasses import dataclass


class LedgerFailure(RuntimeError):
    pass


class StaleGeneration(LedgerFailure):
    pass


class LedgerConflict(LedgerFailure):
    pass


class MissingRecord(LedgerFailure):
    pass


@dataclass(frozen=True)
class RuleVersion:
    version: str
    correction_factor: str
    parent: str | None
    active: bool


@dataclass(frozen=True)
class StoredDispatch:
    instruction_id: str
    idempotency_key: str
    plan_id: str
    window_id: str
    generation: str
    baseline_mw: str
    commitment_mw: str
    strategy: str
    payload: str

    def as_dict(self) -> dict[str, object]:
        return {
            "instruction_id": self.instruction_id,
            "idempotency_key": self.idempotency_key,
            "plan_id": self.plan_id,
            "window_id": self.window_id,
            "generation": self.generation,
            "baseline_mw": self.baseline_mw,
            "commitment_mw": self.commitment_mw,
            "strategy": self.strategy,
        }
