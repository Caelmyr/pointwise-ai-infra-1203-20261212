from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from .batch_replay import BatchReplay, expected_intervals, scenario_rows
from .dispatch_ledger import DispatchLedger, LedgerConflict, MissingRecord
from .dispatch_planner import DispatchPlan, DispatchPlanner
from .forecast_intake import ForecastIntake, IntakeFailure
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

    def _ingest(
        self, rows: list[dict[str, Any]], window_id: str
    ) -> tuple[dict[str, Any], dict[str, tuple[Any, ...]]]:
        if not rows:
            raise IntakeFailure("empty_input:no shards were provided")
        # Rows aimed at another window are quarantined with the owning site so
        # one foreign shard cannot poison the reduction of the target window.
        in_window: list[dict[str, Any]] = []
        foreign: list[dict[str, Any]] = []
        for index, row in enumerate(rows, 1):
            if str(row.get("window_id", "")).strip() == window_id:
                in_window.append(row)
            else:
                foreign.append(
                    {
                        "source_row": index,
                        "site_id": str(row.get("site_id", "")) or None,
                        "code": "unexpected_window",
                        "message": (
                            f"row belongs to {row.get('window_id')!r}, "
                            f"target is {window_id!r}"
                        ),
                    }
                )
        if not in_window:
            raise IntakeFailure(
                "empty_input:no shard covers the requested window"
            )
        batch = self.intake.process(in_window)
        grouped = self.intake.group_by_site(batch)
        intake_view = {
            "accepted": len(batch.slices),
            "seen_rows": batch.seen_rows,
            "blocked_sites": sorted(batch.blocked_sites),
            "problems": [
                {
                    "site_id": item.site_id,
                    "code": item.code,
                    "message": item.message,
                }
                for item in batch.problems
            ]
            + foreign,
            "notices": [
                {
                    "site_id": item.site_id,
                    "code": item.code,
                    "message": item.message,
                }
                for item in batch.notices
            ],
        }
        return intake_view, grouped

    def prepare(
        self,
        rows: list[dict[str, Any]],
        window_id: str,
        generation: str,
        strategy: str,
        baseline_mw: Decimal,
        expected: dict[str, tuple[str, ...]],
        applied_sites: tuple[str, ...] = (),
        reserve_floor_mw: Decimal = Decimal(0),
    ) -> dict[str, Any]:
        if not expected or any(not slots for slots in expected.values()):
            raise IntakeFailure(
                "empty_expected_window:each site must declare its intervals"
            )
        version = self.ledger.version(generation)
        intake_view, grouped = self._ingest(rows, window_id)
        reduction = self.reducer.reduce(
            grouped, Decimal(version.correction_factor)
        )
        readiness = self.gate.evaluate(
            reduction,
            expected,
            blocked_sites=frozenset(intake_view["blocked_sites"]),
        )
        # The applied set is authoritative grid history. Caller-supplied lists
        # are never trusted to skip or replay a site.
        authoritative = (
            self.ledger.applied_sites(window_id)
            if self.ledger.has_window(window_id)
            else tuple()
        )
        ignored = tuple(
            sorted(set(applied_sites) - set(authoritative))
        ) if applied_sites else tuple()
        plan = self.planner.plan(
            readiness,
            generation,
            baseline_mw,
            strategy,
            applied_sites=authoritative,
            reserve_floor_mw=reserve_floor_mw,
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
            "intake": intake_view,
            "reduction": [item.as_dict() for item in reduction.stations],
            "readiness": readiness.as_dict(),
            "applied_sites": {
                "source": "grid_instruction_history",
                "sites": list(authoritative),
                "caller_supplied": list(applied_sites),
                "ignored_unverified": list(ignored),
            },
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
            "applied_sites": list(self.ledger.applied_sites(window_id)),
            "history": [item.as_dict() for item in self.handoff.history(window_id)],
        }

    def instruction(self, instruction_id: str) -> dict[str, object]:
        return self.handoff.read(instruction_id).as_dict()

    def versions(self) -> list[dict[str, object]]:
        return [
            {
                "version": item.version,
                "correction_factor": item.correction_factor,
                "parent_version": item.parent,
                "active": item.active,
            }
            for item in self.ledger.list_versions()
        ]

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
        # No caller-applied list: the window history itself excludes alpha/beta/gamma.
        followup = self.prepare(
            complete_rows,
            "north-20261213-0600",
            "v1",
            "scoped",
            Decimal("88"),
            expected,
        )
        second = self.submit(followup["plan"]["plan_id"])
        replay = self.submit(scoped["plan"]["plan_id"])
        final = self.state("north-20261213-0600")

        # Parallel atomic track on its own window: hold at 100, then one full
        # four-site instruction 100 -> 85 once delta completes.
        atomic_window = "north-20261213-0600-atomic"
        atomic_partial = [
            dict(item, window_id=atomic_window) for item in partial_rows
        ]
        atomic_complete = [
            dict(item, window_id=atomic_window) for item in complete_rows
        ]
        held = self.prepare(
            atomic_partial,
            atomic_window,
            "v1",
            "atomic",
            Decimal("100"),
            expected,
        )
        atomic_full = self.prepare(
            atomic_complete,
            atomic_window,
            "v1",
            "atomic",
            Decimal("100"),
            expected,
        )
        atomic_receipt = self.submit(atomic_full["plan"]["plan_id"])
        atomic_state = self.state(atomic_window)
        return {
            "scoped_initial": scoped,
            "atomic_alternative": atomic,
            "initial_handoff": first,
            "delta_followup": followup,
            "incremental_handoff": second,
            "replayed_initial": replay,
            "final_state": final,
            "atomic_track": {
                "held_plan": held["plan"],
                "full_plan": atomic_full["plan"],
                "receipt": atomic_receipt,
                "state": atomic_state,
            },
            "alternatives": {
                "scoped_first_mw": scoped["plan"]["next_mw"],
                "atomic_first_mw": atomic["plan"]["next_mw"],
            },
        }

    def probe(self) -> BatchReplay:
        return BatchReplay()
