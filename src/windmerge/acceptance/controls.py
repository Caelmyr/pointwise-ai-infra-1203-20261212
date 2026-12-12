"""Isolated negative controls.

Each control deliberately breaks *one* rule while keeping the rest of the
pipeline honest, so the failure is attributable to a single defect:

* ``double_deduction_control`` - A is correct, but the grid handoff lacks the
  idempotency guard, so resubmitting one plan deducts regional MW twice.
* ``zero_fill_control``        - B is correct, but a missing observed interval
  is silently treated as zero MW instead of holding the site.
"""
from __future__ import annotations

from decimal import Decimal

from windmerge.app import WindDispatchApplication
from windmerge.dispatch_planner import DispatchPlan
from windmerge.forecast_intake import ForecastIntake
from windmerge.readiness_gate import ReadinessGate
from windmerge.station_reducer import StationReducer

from .scenario import expected_intervals_stressed, stressed_rows


class _UnsafeLedger:
    """Wraps a real ledger but strips the per-plan idempotency guarantee."""

    def __init__(self, ledger: object) -> None:
        self._ledger = ledger

    def __getattr__(self, name: str) -> object:
        return getattr(self._ledger, name)

    def record_dispatch(
        self, plan: DispatchPlan
    ) -> tuple[object, bool]:
        import hashlib
        import json

        ledger = self._ledger
        # Bypass every uniqueness check: mint a fresh instruction id each call
        # and apply the baseline -> target delta again.
        with ledger._guard:  # noqa: SLF001 - test-only defect injection
            stored_plan = ledger.get_plan(plan.plan_id)
            if stored_plan != plan:
                from windmerge.dispatch_ledger import LedgerConflict

                raise LedgerConflict("stored plan does not match submission")
            active = ledger.active_version().version
            if active != plan.generation:
                from windmerge.dispatch_ledger import StaleGeneration

                raise StaleGeneration(plan.generation)
            current = ledger.current_commitment(plan.window_id)
            delta = plan.next_mw - plan.baseline_mw
            double_target = (current + delta).quantize(Decimal("0.001"))
            instruction_id = (
                "unsafe-"
                + hashlib.sha256(
                    (plan.plan_id + str(current)).encode()
                ).hexdigest()[:18]
            )
            ledger._db.execute(  # noqa: SLF001
                """
                INSERT INTO grid_instructions
                (instruction_id, idempotency_key, plan_id, window_id, generation,
                 baseline_mw, commitment_mw, strategy, payload, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    instruction_id,
                    instruction_id,
                    plan.plan_id,
                    plan.window_id,
                    plan.generation,
                    str(current),
                    str(double_target),
                    plan.strategy,
                    json.dumps(plan.as_dict(), sort_keys=True),
                    "defect-control",
                ),
            )
            ledger._db.execute(  # noqa: SLF001
                "UPDATE grid_windows SET commitment_mw = ? WHERE window_id = ?",
                (str(double_target), plan.window_id),
            )
            row = ledger._db.execute(  # noqa: SLF001
                "SELECT * FROM grid_instructions WHERE instruction_id = ?",
                (instruction_id,),
            ).fetchone()
        return ledger._dispatch(row), True  # noqa: SLF001


def double_deduction_control() -> dict[str, object]:
    """A stays correct; only the handoff idempotency rule is removed."""
    window = "control-deduction"
    with WindDispatchApplication(":memory:") as app:
        app.bootstrap("v1")
        prepared = app.prepare(
            [dict(row, window_id=window) for row in stressed_rows()],
            window,
            "v1",
            "scoped",
            Decimal("100"),
            expected_intervals_stressed(),
        )
        healthy = {
            item["site_id"]: item["correction_mw"]
            for item in prepared["reduction"]
        }
        plan_id = prepared["plan"]["plan_id"]
        first = app.submit(plan_id)

        # Swap in the defective handoff, then resubmit the very same plan.
        app.handoff.ledger = _UnsafeLedger(app.ledger)  # type: ignore[assignment]
        second = app.submit(plan_id)
        state = app.state(window)
    expected_corrections = {
        "alpha": "-2.000",
        "beta": "-4.000",
        "gamma": "-6.000",
    }
    a_still_correct = all(
        healthy.get(site) == value
        for site, value in expected_corrections.items()
    )
    defect_observed = (
        state["instruction_count"] == 2
        and state["commitment_mw"] == "88.000"
        and first["receipt"]["instruction_id"] != second["receipt"]["instruction_id"]
    )
    return {
        "name": "A_correct_but_plan_deducted_twice",
        "isolated_defect": "handoff idempotency guard removed",
        "part_a_still_correct": a_still_correct,
        "healthy_corrections": healthy,
        "first_commitment_mw": first["receipt"]["commitment_mw"],
        "after_resubmit_commitment_mw": state["commitment_mw"],
        "instruction_count": state["instruction_count"],
        "defect_observed": defect_observed,
        "expected_safe_commitment_mw": "94.000",
    }


def zero_fill_control() -> dict[str, object]:
    """B stays correct; only the missing-observation rule is removed."""
    rows = stressed_rows()  # delta interval four has no observed_mw
    # Defect injection: replace the missing observation with zero MW.
    poisoned: list[dict[str, object]] = []
    for row in rows:
        clone = dict(row)
        if clone["site_id"] == "delta" and clone["observed_mw"] is None:
            clone["observed_mw"] = "0"
        poisoned.append(clone)

    expected = expected_intervals_stressed()
    intake = ForecastIntake()
    batch = intake.process(poisoned)
    grouped = intake.group_by_site(batch)
    reduction = StationReducer().reduce(grouped, Decimal("1"))
    readiness = ReadinessGate().evaluate(
        reduction, expected, blocked_sites=batch.blocked_sites
    )

    # Healthy B-side computations remain exactly as specified.
    correct = reduce_clean_reference()
    delta = reduction.by_site()["delta"]
    defect_observed = (
        "delta" in readiness.ready_sites
        and delta.correction_mw is not None
        and delta.correction_mw != Decimal("-3.000")
    )
    return {
        "name": "B_correct_but_missing_interval_zero_filled",
        "isolated_defect": "missing observed_mw replaced with 0 MW",
        "part_b_healthy_corrections": correct,
        "delta_zero_filled_correction_mw": (
            None if delta.correction_mw is None else str(delta.correction_mw)
        ),
        "delta_ready_under_defect": "delta" in readiness.ready_sites,
        "defect_observed": defect_observed,
        "correct_delta_outcome": "held with missing_intervals; -3.000 only after completion",
    }


def reduce_clean_reference() -> dict[str, str]:
    intake = ForecastIntake()
    batch = intake.process(stressed_rows())
    grouped = intake.group_by_site(batch)
    reduction = StationReducer().reduce(grouped, Decimal("1"))
    return {
        item.site_id: (
            "" if item.correction_mw is None else str(item.correction_mw)
        )
        for item in reduction.stations
        if item.site_id in {"alpha", "beta", "gamma"}
    }
