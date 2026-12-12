from __future__ import annotations

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from windmerge.dispatch_ledger import (
    DispatchLedger,
    LedgerConflict,
    StaleGeneration,
)
from windmerge.dispatch_planner import DispatchPlan, SiteAdjustment


def plan(
    generation: str = "v1",
    baseline: str = "100",
    identifier: str = "plan-one",
) -> DispatchPlan:
    return DispatchPlan(
        identifier,
        "north-20261213-0600",
        generation,
        "scoped",
        Decimal(baseline),
        Decimal(baseline) - Decimal("12"),
        (
            SiteAdjustment("alpha", Decimal("-2")),
            SiteAdjustment("beta", Decimal("-4")),
            SiteAdjustment("gamma", Decimal("-6")),
        ),
        ("alpha", "beta", "gamma"),
        ("delta",),
        (),
        "partial_deploy",
        "test",
    )


class TestDispatchLedger(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "wind.sqlite3"
        self.ledger = DispatchLedger(self.path)
        self.ledger.register_version("v1", Decimal("1"), activate=True)
        self.ledger.ensure_window("north-20261213-0600", Decimal("100"))

    def tearDown(self) -> None:
        self.ledger.close()
        self.temp.cleanup()

    def test_rule_version_is_active(self) -> None:
        self.assertEqual(self.ledger.active_version().version, "v1")
        self.assertEqual(self.ledger.active_version().correction_factor, "1")

    def test_parent_version_can_be_activated_again(self) -> None:
        self.ledger.register_version("v0", Decimal("0.9"))
        self.ledger.register_version("v2", Decimal("1.1"), "v1")
        self.ledger.activate("v0")
        self.assertEqual(self.ledger.active_version().version, "v0")

    def test_plan_and_dispatch_are_persisted(self) -> None:
        current = plan()
        self.ledger.save_plan(current)
        stored, created = self.ledger.record_dispatch(current)
        self.assertTrue(created)
        self.assertEqual(stored.commitment_mw, "88")
        self.assertEqual(self.ledger.current_commitment(current.window_id), Decimal("88"))

    def test_same_instruction_replay_does_not_apply_twice(self) -> None:
        current = plan()
        self.ledger.save_plan(current)
        first, created = self.ledger.record_dispatch(current)
        second, replayed = self.ledger.record_dispatch(current)
        self.assertTrue(created)
        self.assertFalse(replayed)
        self.assertEqual(first.instruction_id, second.instruction_id)
        self.assertEqual(self.ledger.current_commitment(current.window_id), Decimal("88"))

    def test_stale_generation_rejects_new_instruction(self) -> None:
        self.ledger.register_version("v0", Decimal("1"))
        current = plan()
        self.ledger.save_plan(current)
        self.ledger.activate("v0")
        with self.assertRaises(StaleGeneration):
            self.ledger.record_dispatch(current)

    def test_plan_with_wrong_baseline_conflicts(self) -> None:
        current = plan()
        self.ledger.save_plan(current)
        self.ledger.record_dispatch(current)
        later = plan(baseline="100", identifier="plan-two")
        self.ledger.save_plan(later)
        with self.assertRaises(LedgerConflict):
            self.ledger.record_dispatch(later)

    def test_rule_factor_change_on_same_version_conflicts(self) -> None:
        with self.assertRaises(LedgerConflict):
            self.ledger.register_version("v1", Decimal("1.2"))

    def test_receipt_survives_reopen(self) -> None:
        current = plan()
        self.ledger.save_plan(current)
        stored, _ = self.ledger.record_dispatch(current)
        self.ledger.close()
        with DispatchLedger(self.path) as reopened:
            restored = reopened.instruction(stored.instruction_id)
            commitment = reopened.current_commitment(current.window_id)
        self.assertEqual(restored.instruction_id, stored.instruction_id)
        self.assertEqual(commitment, Decimal("88"))
        self.ledger = DispatchLedger(":memory:")


if __name__ == "__main__":
    unittest.main()
