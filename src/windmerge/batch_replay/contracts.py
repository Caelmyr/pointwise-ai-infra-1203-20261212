from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ReplayCheck:
    name: str
    passed: bool
    detail: str

    def as_dict(self) -> dict[str, object]:
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


@dataclass(frozen=True)
class FuzzSummary:
    iterations: int
    checks: tuple[ReplayCheck, ...]

    @property
    def passed(self) -> bool:
        return all(item.passed for item in self.checks)

    def as_dict(self) -> dict[str, object]:
        return {
            "iterations": self.iterations,
            "passed": self.passed,
            "checks": [item.as_dict() for item in self.checks],
        }
