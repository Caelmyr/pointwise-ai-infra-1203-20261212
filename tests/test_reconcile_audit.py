from __future__ import annotations

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from windmerge.dispatch_ledger import DispatchLedger
from windmerge.dispatch_planner import DispatchPlan, SiteAdjustment
from windmerge.grid_handoff import GridHandoff
from windmerge.reconcile_audit import DispatchAuditor


def good_plan() -> DispatchPlan:
    actions = (
        SiteAdjustment("alpha", Decimal("-2")),
        SiteAdjustment("beta", Decimal("-4")),
        SiteAdjustment("gamma", Decimal("-6")),
    )
    return DispatchPlan(
        "plan-audit",
        "north-20261213-0600",
        "v1",
        "scoped",
        Decimal("100"),
        Decimal("88"),
        actions,
        ("alpha", "beta", "gamma"),
        ("delta",),
        (),
        "partial_deploy",
        "audit",
    )


class TestReconcileAudit(unittest.TestCase):
    def setUp(self) -> None:
        self.auditor = DispatchAuditor()

    def test_conserving_plan_passes(self) -> None:
        report = self.auditor.audit_plan(good_plan())
        self.assertTrue(report.passed)
        self.assertEqual(report.failures, ())

    def test_commitment_mismatch_is_reported(self) -> None:
        plan = good_plan()
        broken = DispatchPlan(
            plan.plan_id,
            plan.window_id,
            plan.generation,
            plan.strategy,
            plan.baseline_mw,
            Decimal("87"),
            plan.adjustments,
            plan.ready_sites,
            plan.held_sites,
            plan.applied_sites,
            plan.state,
            plan.note,
        )
        self.assertIn("commitment_conservation", self.auditor.audit_plan(broken).failures)

    def test_duplicate_site_adjustment_is_reported(self) -> None:
        plan = good_plan()
        broken = DispatchPlan(
            plan.plan_id,
            plan.window_id,
            plan.generation,
            plan.strategy,
            plan.baseline_mw,
            plan.next_mw,
            plan.adjustments + (SiteAdjustment("alpha", Decimal(0)),),
            plan.ready_sites,
            plan.held_sites,
            plan.applied_sites,
            plan.state,
            plan.note,
        )
        self.assertIn("unique_sites", self.auditor.audit_plan(broken).failures)

    def test_applied_site_cannot_be_reapplied(self) -> None:
        plan = good_plan()
        broken = DispatchPlan(
            plan.plan_id,
            plan.window_id,
            plan.generation,
            plan.strategy,
            plan.baseline_mw,
            plan.next_mw,
            plan.adjustments,
            plan.ready_sites,
            plan.held_sites,
            ("alpha",),
            plan.state,
            plan.note,
        )
        self.assertIn("no_reapplication", self.auditor.audit_plan(broken).failures)

    def test_held_shape_requires_no_changes(self) -> None:
        plan = good_plan()
        held = DispatchPlan(
            "held",
            plan.window_id,
            "v1",
            "atomic",
            Decimal("100"),
            Decimal("100"),
            plan.adjustments,
            plan.ready_sites,
            plan.held_sites,
            (),
            "held_atomic",
            "held",
        )
        self.assertIn("held_plan_shape", self.auditor.audit_plan(held).failures)

    def test_handoff_audit_and_replay_are_consistent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with DispatchLedger(Path(directory) / "audit.sqlite3") as ledger:
                ledger.register_version("v1", Decimal("1"), activate=True)
                ledger.ensure_window("north-20261213-0600", Decimal("100"))
                plan = good_plan()
                ledger.save_plan(plan)
                handoff = GridHandoff(ledger)
                first = handoff.submit(plan)
                self.assertTrue(self.auditor.audit_handoff(plan, first, ledger).passed)
                replay = handoff.submit(plan)
                self.assertTrue(replay.replayed)
                self.assertTrue(self.auditor.audit_handoff(plan, replay, ledger).passed)


if __name__ == "__main__":
    unittest.main()
