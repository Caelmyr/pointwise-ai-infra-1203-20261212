from __future__ import annotations

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from windmerge.dispatch_ledger import DispatchLedger
from windmerge.dispatch_planner import DispatchPlan, SiteAdjustment
from windmerge.grid_handoff import GridHandoff, HandoffFailure


def plan(
    identifier: str = "plan-a",
    generation: str = "v1",
    baseline: str = "100",
    state: str = "ready",
    actions: tuple[SiteAdjustment, ...] = (SiteAdjustment("alpha", Decimal("-15")),),
) -> DispatchPlan:
    total = sum((item.correction_mw for item in actions), Decimal(0))
    return DispatchPlan(
        identifier,
        "north-20261213-0600",
        generation,
        "atomic",
        Decimal(baseline),
        Decimal(baseline) + total,
        actions,
        ("alpha", "beta", "delta", "gamma"),
        (),
        (),
        state,
        "test",
    )


class TestGridHandoff(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "handoff.sqlite3"
        self.ledger = DispatchLedger(self.path)
        self.ledger.register_version("v1", Decimal("1"), activate=True)
        self.ledger.ensure_window("north-20261213-0600", Decimal("100"))
        self.handoff = GridHandoff(self.ledger)

    def tearDown(self) -> None:
        self.ledger.close()
        self.temp.cleanup()

    def test_submit_returns_receipt_and_changes_commitment(self) -> None:
        current = plan()
        self.ledger.save_plan(current)
        receipt = self.handoff.submit(current)
        self.assertFalse(receipt.replayed)
        self.assertEqual(receipt.commitment_mw, "85")
        self.assertEqual(self.handoff.state(current.window_id).commitment_mw, "85")

    def test_replay_returns_same_receipt(self) -> None:
        current = plan()
        self.ledger.save_plan(current)
        first = self.handoff.submit(current)
        second = self.handoff.submit(current)
        self.assertTrue(second.replayed)
        self.assertEqual(first.instruction_id, second.instruction_id)
        self.assertEqual(self.handoff.state(current.window_id).instruction_count, 1)

    def test_held_plan_cannot_be_sent(self) -> None:
        held = plan(identifier="held", state="held_atomic", actions=())
        self.ledger.save_plan(held)
        with self.assertRaises(HandoffFailure):
            self.handoff.submit(held)

    def test_old_plan_cannot_be_submitted_after_rollback(self) -> None:
        self.ledger.register_version("v0", Decimal("1"))
        current = plan()
        self.ledger.save_plan(current)
        self.ledger.activate("v0")
        with self.assertRaises(HandoffFailure):
            self.handoff.submit(current)

    def test_read_receipt_after_reopen(self) -> None:
        current = plan()
        self.ledger.save_plan(current)
        receipt = self.handoff.submit(current)
        self.ledger.close()
        with DispatchLedger(self.path) as reopened:
            restored = GridHandoff(reopened).read(receipt.instruction_id)
        self.assertEqual(restored.commitment_mw, "85")
        self.assertEqual(restored.plan_id, "plan-a")
        self.ledger = DispatchLedger(":memory:")

    def test_history_is_in_submission_order(self) -> None:
        first = plan()
        second = plan(identifier="plan-b", baseline="85", actions=(SiteAdjustment("beta", Decimal("-4")),))
        self.ledger.save_plan(first)
        self.handoff.submit(first)
        self.ledger.save_plan(second)
        self.handoff.submit(second)
        history = self.handoff.history(first.window_id)
        self.assertEqual([item.plan_id for item in history], ["plan-a", "plan-b"])
        self.assertEqual(history[-1].commitment_mw, "81")


if __name__ == "__main__":
    unittest.main()
