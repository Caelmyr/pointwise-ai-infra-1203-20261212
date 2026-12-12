from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class SiteAdjustment:
    site_id: str
    correction_mw: Decimal
    action: str = "deploy_correction"

    def as_dict(self) -> dict[str, object]:
        return {
            "site_id": self.site_id,
            "correction_mw": str(self.correction_mw),
            "action": self.action,
        }


@dataclass(frozen=True)
class DispatchPlan:
    plan_id: str
    window_id: str
    generation: str
    strategy: str
    baseline_mw: Decimal
    next_mw: Decimal
    adjustments: tuple[SiteAdjustment, ...]
    ready_sites: tuple[str, ...]
    held_sites: tuple[str, ...]
    applied_sites: tuple[str, ...]
    state: str
    note: str

    @property
    def issues_instruction(self) -> bool:
        return self.state in {"ready", "partial_deploy", "incremental_deploy"}

    def as_dict(self) -> dict[str, object]:
        return {
            "plan_id": self.plan_id,
            "window_id": self.window_id,
            "generation": self.generation,
            "strategy": self.strategy,
            "baseline_mw": str(self.baseline_mw),
            "next_mw": str(self.next_mw),
            "adjustments": [item.as_dict() for item in self.adjustments],
            "ready_sites": list(self.ready_sites),
            "held_sites": list(self.held_sites),
            "applied_sites": list(self.applied_sites),
            "state": self.state,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "DispatchPlan":
        return cls(
            plan_id=str(payload["plan_id"]),
            window_id=str(payload["window_id"]),
            generation=str(payload["generation"]),
            strategy=str(payload["strategy"]),
            baseline_mw=Decimal(str(payload["baseline_mw"])),
            next_mw=Decimal(str(payload["next_mw"])),
            adjustments=tuple(
                SiteAdjustment(
                    str(item["site_id"]),
                    Decimal(str(item["correction_mw"])),
                    str(item.get("action", "deploy_correction")),
                )
                for item in payload["adjustments"]
            ),
            ready_sites=tuple(str(item) for item in payload["ready_sites"]),
            held_sites=tuple(str(item) for item in payload["held_sites"]),
            applied_sites=tuple(str(item) for item in payload["applied_sites"]),
            state=str(payload["state"]),
            note=str(payload["note"]),
        )
