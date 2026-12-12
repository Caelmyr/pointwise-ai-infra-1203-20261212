from __future__ import annotations

import unittest
from decimal import Decimal

from windmerge.dispatch_planner import DispatchPlanner
from windmerge.readiness_gate import ReadinessGate, RegionReadiness, StationReadiness


def readiness(partial: bool = True) -> RegionReadiness:
    stations = (
        StationReadiness("alpha", True, Decimal("-2"), 4, 4, ()),
        StationReadiness("beta", True, Decimal("-4"), 4, 4, ()),
        StationReadiness(
            "delta",
            not partial,
            Decimal("-3") if not partial else None,
            4 if not partial else 3,
            4,
            () if not partial else ("missing_intervals",),
        ),
        StationReadiness("gamma", True, Decimal("-6"), 4, 4, ()),
    )
    return RegionReadiness(
        "north-20261213-0600",
        stations,
        tuple(item.site_id for item in stations if item.ready),
        tuple(item.site_id for item in stations if not item.ready),
        (),
    )


class TestDispatchPlanner(unittest.TestCase):
    def setUp(self) -> None:
        self.planner = DispatchPlanner()

    def test_scoped_partial_plan_reaches_88(self) -> None:
        plan = self.planner.plan(readiness(), "v1", Decimal("100"), "scoped")
        self.assertEqual(plan.next_mw, Decimal("88.000"))
        self.assertEqual(plan.state, "partial_deploy")
        self.assertEqual(plan.held_sites, ("delta",))

    def test_atomic_partial_plan_holds_baseline(self) -> None:
        plan = self.planner.plan(readiness(), "v1", Decimal("100"), "atomic")
        self.assertEqual(plan.next_mw, Decimal("100.000"))
        self.assertEqual(plan.adjustments, ())
        self.assertFalse(plan.issues_instruction)

    def test_complete_atomic_plan_reaches_85(self) -> None:
        plan = self.planner.plan(
            readiness(partial=False), "v1", Decimal("100"), "atomic"
        )
        self.assertEqual(plan.next_mw, Decimal("85.000"))
        self.assertEqual(plan.state, "ready")

    def test_applied_sites_make_incremental_plan(self) -> None:
        plan = self.planner.plan(
            readiness(partial=False),
            "v1",
            Decimal("88"),
            "scoped",
            ("alpha", "beta", "gamma"),
        )
        self.assertEqual(plan.next_mw, Decimal("85.000"))
        self.assertEqual([item.site_id for item in plan.adjustments], ["delta"])
        self.assertEqual(plan.state, "incremental_deploy")

    def test_plan_identity_is_stable_but_strategy_specific(self) -> None:
        first = self.planner.plan(readiness(), "v1", Decimal("100"), "scoped")
        second = self.planner.plan(readiness(), "v1", Decimal("100"), "scoped")
        atomic = self.planner.plan(readiness(), "v1", Decimal("100"), "atomic")
        self.assertEqual(first.plan_id, second.plan_id)
        self.assertNotEqual(first.plan_id, atomic.plan_id)

    def test_reserve_floor_prevents_negative_commitment(self) -> None:
        with self.assertRaises(ValueError):
            self.planner.plan(readiness(), "v1", Decimal("1"), "scoped")

    def test_invalid_strategy_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.planner.plan(readiness(), "v1", Decimal("100"), "automatic")


if __name__ == "__main__":
    unittest.main()
