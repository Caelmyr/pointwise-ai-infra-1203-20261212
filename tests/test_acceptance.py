from __future__ import annotations

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from windmerge.acceptance import (
    double_deduction_control,
    expected_intervals_stressed,
    reduce_pipeline,
    run_full_acceptance,
    stressed_rows,
    zero_fill_control,
)
from windmerge.acceptance.scenario import (
    arrival_variants,
    stable_fingerprint,
    translate_rows,
)
from windmerge.app import WindDispatchApplication
from windmerge.forecast_intake import IntakeFailure


class TestPartAAlignment(unittest.TestCase):
    def test_arrival_variants_share_one_fingerprint(self) -> None:
        expected = expected_intervals_stressed()
        rows = stressed_rows()
        fingerprints = set()
        for _label, variant, width in arrival_variants(rows):
            result = reduce_pipeline(variant, expected, batch_width=width)
            fingerprints.add(stable_fingerprint(result))
        self.assertEqual(len(fingerprints), 1)

    def test_healthy_stations_keep_mandated_corrections(self) -> None:
        result = reduce_pipeline(
            stressed_rows(), expected_intervals_stressed()
        )
        self.assertEqual(result["corrections"]["alpha"], "-2.000")
        self.assertEqual(result["corrections"]["beta"], "-4.000")
        self.assertEqual(result["corrections"]["gamma"], "-6.000")

    def test_conflict_and_bad_row_are_isolated(self) -> None:
        result = reduce_pipeline(
            stressed_rows(), expected_intervals_stressed()
        )
        held = set(result["readiness"].held_sites)
        blocked = set(result["batch"].blocked_sites)
        self.assertEqual(blocked, {"epsilon", "gamma"})
        self.assertIn("delta", held)
        self.assertIn("gamma", held)
        self.assertIn("epsilon", held)
        # Healthy stations stay ready.
        self.assertEqual(
            result["readiness"].ready_sites, ("alpha", "beta")
        )

    def test_translation_leaves_corrections_unchanged(self) -> None:
        expected = expected_intervals_stressed()
        base = reduce_pipeline(stressed_rows(), expected)
        moved = reduce_pipeline(
            translate_rows(stressed_rows(), Decimal("37.5")), expected
        )
        self.assertEqual(moved["corrections"], base["corrections"])

    def test_empty_input_never_builds_a_zero_plan(self) -> None:
        result = reduce_pipeline([], expected_intervals_stressed())
        self.assertEqual(result["reduction"].stations, ())
        self.assertFalse(result["readiness"].fully_ready)

    def test_application_rejects_empty_input_and_empty_expected(self) -> None:
        with WindDispatchApplication(":memory:") as app:
            app.bootstrap("v1")
            with self.assertRaises(IntakeFailure):
                app.prepare(
                    [],
                    "north-20261213-0600",
                    "v1",
                    "scoped",
                    Decimal("100"),
                    expected_intervals_stressed(),
                )
            with self.assertRaises(IntakeFailure):
                app.prepare(
                    stressed_rows(),
                    "north-20261213-0600",
                    "v1",
                    "scoped",
                    Decimal("100"),
                    {"alpha": tuple()},
                )

    def test_foreign_window_rows_are_quarantined_not_reduced(self) -> None:
        with WindDispatchApplication(":memory:") as app:
            app.bootstrap("v1")
            target = "north-20261213-0600"
            rows = [
                dict(row, window_id="other-window")
                for row in stressed_rows()[:1]
            ] + stressed_rows()
            prepared = app.prepare(
                rows,
                target,
                "v1",
                "scoped",
                Decimal("100"),
                expected_intervals_stressed(),
            )
            codes = [p["code"] for p in prepared["intake"]["problems"]]
            self.assertIn("unexpected_window", codes)


class TestNegativeControls(unittest.TestCase):
    def test_double_deduction_control_shows_single_defect(self) -> None:
        report = double_deduction_control()
        self.assertTrue(report["part_a_still_correct"])
        self.assertTrue(report["defect_observed"])
        self.assertEqual(report["after_resubmit_commitment_mw"], "88.000")
        self.assertEqual(report["expected_safe_commitment_mw"], "94.000")

    def test_zero_fill_control_shows_single_defect(self) -> None:
        report = zero_fill_control()
        self.assertTrue(report["defect_observed"])
        self.assertTrue(report["delta_ready_under_defect"])
        self.assertNotEqual(
            report["delta_zero_filled_correction_mw"], "-3.000"
        )


class TestFullAcceptanceRecord(unittest.TestCase):
    def test_full_record_passes_and_survives_restart(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "accept.sqlite3"
            record = run_full_acceptance(db_path)
            self.assertTrue(record["passed"], record["checks"])
            self.assertTrue(
                (Path(directory) / "accept.sqlite3").exists()
            )


if __name__ == "__main__":
    unittest.main()
