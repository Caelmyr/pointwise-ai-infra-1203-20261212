from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from .batch_replay import BatchReplay, expected_intervals, scenario_rows
from .dispatch_ledger import DispatchLedger, LedgerConflict, MissingRecord
from .dispatch_planner import DispatchPlan, DispatchPlanner
from .forecast_intake import ForecastIntake
from .grid_handoff import GridHandoff
from .readiness_gate import ReadinessGate
from .reconcile_audit import DispatchAuditor
from .station_reducer import StationReducer


class WindDispatchApplication:
    def __init__(self, database: str | Path = ":memory:") -> None:
        self.database = str(database)
        self.ledger = DispatchLedger(database)
        self.intake = ForecastIntake()
        self.reducer = StationReducer()
        self.gate = ReadinessGate()
        self.planner = DispatchPlanner()
        self.handoff = GridHandoff(self.ledger)
        self.auditor = DispatchAuditor()

    def close(self) -> None:
        self.ledger.close()

    def __enter__(self) -> "WindDispatchApplication":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def bootstrap(
        self,
        version: str = "v1",
        factor: Decimal = Decimal("1"),
        parent: str | None = None,
    ) -> str:
        exists = True
        try:
            self.ledger.version(version)
        except Exception:
            exists = False
        if not exists:
            self.ledger.register_version(
                version, factor, parent=parent, activate=True
            )
        else:
            self.ledger.activate(version)
        return self.ledger.active_version().version

    def prepare(
        self,
        rows: list[dict[str, Any]],
        window_id: str,
        generation: str,
        strategy: str,
        baseline_mw: Decimal,
        expected: dict[str, tuple[str, ...]],
        applied_sites: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        version = self.ledger.version(generation)
        batch = self.intake.process(rows)
        grouped = self.intake.group_by_site(batch)
        reduction = self.reducer.reduce(grouped, Decimal(version.correction_factor))
        readiness = self.gate.evaluate(
            reduction,
            expected,
            blocked_sites=batch.blocked_sites,
        )
        plan = self.planner.plan(
            readiness,
            generation,
            baseline_mw,
            strategy,
            applied_sites=applied_sites,
        )
        try:
            current = self.ledger.current_commitment(window_id)
        except MissingRecord:
            self.ledger.ensure_window(window_id, baseline_mw)
        else:
            if current != baseline_mw:
                raise LedgerConflict("baseline does not match current commitment")
        self.ledger.save_plan(plan)
        return {
            "intake": {
                "accepted": len(batch.slices),
                "blocked_sites": sorted(batch.blocked_sites),
                "problems": [
                    {
                        "site_id": item.site_id,
                        "code": item.code,
                        "message": item.message,
                    }
                    for item in batch.problems
                ],
            },
            "reduction": [item.as_dict() for item in reduction.stations],
            "readiness": readiness.as_dict(),
            "plan": plan.as_dict(),
        }

    def submit(self, plan_id: str) -> dict[str, object]:
        receipt = self.handoff.submit_saved(plan_id)
        plan = self.ledger.get_plan(plan_id)
        audit = self.auditor.audit_handoff(plan, receipt, self.ledger)
        return {"receipt": receipt.as_dict(), "audit": audit.as_dict()}

    def state(self, window_id: str) -> dict[str, object]:
        state = self.handoff.state(window_id)
        return {
            "window_id": state.window_id,
            "commitment_mw": state.commitment_mw,
            "instruction_count": state.instruction_count,
            "history": [item.as_dict() for item in self.handoff.history(window_id)],
        }

    def instruction(self, instruction_id: str) -> dict[str, object]:
        return self.handoff.read(instruction_id).as_dict()

    def demo(self, delta_complete: bool = False) -> dict[str, object]:
        self.bootstrap("v1")
        expected = expected_intervals()
        partial_rows = scenario_rows(delta_complete=False)
        scoped = self.prepare(
            partial_rows,
            "north-20261213-0600",
            "v1",
            "scoped",
            Decimal("100"),
            expected,
        )
        atomic = self.prepare(
            partial_rows,
            "north-20261213-0600",
            "v1",
            "atomic",
            Decimal("100"),
            expected,
        )
        first = self.submit(scoped["plan"]["plan_id"])
        complete_rows = scenario_rows(delta_complete=True)
        followup = self.prepare(
            complete_rows,
            "north-20261213-0600",
            "v1",
            "scoped",
            Decimal("88"),
            expected,
            applied_sites=("alpha", "beta", "gamma"),
        )
        second = self.submit(followup["plan"]["plan_id"])
        replay = self.submit(scoped["plan"]["plan_id"])
        final = self.state("north-20261213-0600")
        return {
            "scoped_initial": scoped,
            "atomic_alternative": atomic,
            "initial_handoff": first,
            "delta_followup": followup,
            "incremental_handoff": second,
            "replayed_initial": replay,
            "final_state": final,
            "alternatives": {
                "scoped_first_mw": scoped["plan"]["next_mw"],
                "atomic_first_mw": atomic["plan"]["next_mw"],
            },
        }

    def probe(self) -> BatchReplay:
        return BatchReplay()
