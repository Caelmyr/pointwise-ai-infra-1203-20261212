from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AuditCheck:
    name: str
    passed: bool
    detail: str

    def as_dict(self) -> dict[str, object]:
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


@dataclass(frozen=True)
class AuditReport:
    subject_id: str
    checks: tuple[AuditCheck, ...]

    @property
    def passed(self) -> bool:
        return all(item.passed for item in self.checks)

    @property
    def failures(self) -> tuple[str, ...]:
        return tuple(item.name for item in self.checks if not item.passed)

    def as_dict(self) -> dict[str, object]:
        return {
            "subject_id": self.subject_id,
            "passed": self.passed,
            "failures": list(self.failures),
            "checks": [item.as_dict() for item in self.checks],
        }
