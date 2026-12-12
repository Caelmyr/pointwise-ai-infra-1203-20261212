from __future__ import annotations

import unittest
from decimal import Decimal

from windmerge.batch_replay import expected_intervals, scenario_rows
from windmerge.forecast_intake import ForecastIntake
from windmerge.readiness_gate import ReadinessGate
from windmerge.station_reducer import StationReducer


class TestReadinessGate(unittest.TestCase):
    def readiness(self, rows, blocked=frozenset()):
        intake = ForecastIntake()
        batch = intake.process(rows)
        grouped = intake.group_by_site(batch)
        reduction = StationReducer().reduce(grouped, Decimal("1"))
        return ReadinessGate().evaluate(
            reduction, expected_intervals(), blocked_sites=blocked
        )

    def test_complete_region_is_fully_ready(self) -> None:
        result = self.readiness(scenario_rows(delta_complete=True))
        self.assertTrue(result.fully_ready)
        self.assertEqual(result.ready_sites, ("alpha", "beta", "delta", "gamma"))

    def test_missing_delta_interval_is_held(self) -> None:
        result = self.readiness(scenario_rows(delta_complete=False))
        self.assertEqual(result.held_sites, ("delta",))
        self.assertIn(
            "missing_intervals",
            ReadinessGate().station(result, "delta").reasons,
        )

    def test_conflict_blocks_even_complete_interval_count(self) -> None:
        result = self.readiness(
            scenario_rows(delta_complete=True), blocked=frozenset({"beta"})
        )
        self.assertFalse(result.fully_ready)
        self.assertIn(
            "input_conflict", ReadinessGate().station(result, "beta").reasons
        )

    def test_extra_interval_is_held(self) -> None:
        rows = scenario_rows(delta_complete=True)
        extra = dict(rows[0])
        extra["interval_start"] = "2026-12-13T04:45:00Z"
        extra["interval_end"] = "2026-12-13T05:00:00Z"
        result = self.readiness(rows + [extra])
        self.assertIn("unexpected_intervals", ReadinessGate().station(result, "alpha").reasons)

    def test_unexpected_site_is_reported(self) -> None:
        rows = scenario_rows(delta_complete=True)
        rows[-1] = dict(rows[-1], site_id="omega")
        result = self.readiness(rows)
        self.assertIn("unexpected_site:omega", result.problems)

    def test_empty_expected_window_is_not_ready(self) -> None:
        intake = ForecastIntake()
        batch = intake.process([])
        result = ReadinessGate().evaluate(
            StationReducer().reduce(intake.group_by_site(batch), Decimal("1")),
            {"alpha": tuple()},
        )
        self.assertFalse(result.fully_ready)
        self.assertIn(
            "empty_expected_window",
            ReadinessGate().station(result, "alpha").reasons,
        )


if __name__ == "__main__":
    unittest.main()
