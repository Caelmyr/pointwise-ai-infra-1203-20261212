from __future__ import annotations

import unittest
from decimal import Decimal

from windmerge.batch_replay import scenario_rows
from windmerge.forecast_intake import ForecastIntake
from windmerge.station_reducer import StationReducer


class TestStationReducer(unittest.TestCase):
    def setUp(self) -> None:
        self.intake = ForecastIntake()
        self.reducer = StationReducer()

    def reduce(self, rows, factor: str = "1", width: int = 4):
        batch = self.intake.process(rows)
        grouped = self.intake.group_by_site(batch)
        return self.reducer.reduce_shards(
            (item for group in grouped.values() for item in group),
            Decimal(factor),
            batch_width=width,
        )

    def test_site_corrections_match_weighted_intervals(self) -> None:
        result = self.reduce(scenario_rows())
        values = {item.site_id: item.correction_mw for item in result.stations}
        self.assertEqual(values["alpha"], Decimal("-2.000"))
        self.assertEqual(values["beta"], Decimal("-4.000"))
        self.assertEqual(values["gamma"], Decimal("-6.000"))

    def test_missing_interval_keeps_site_defined_but_short(self) -> None:
        result = self.reduce(scenario_rows())
        delta = result.by_site()["delta"]
        self.assertEqual(delta.observed_count, 3)
        self.assertEqual(delta.skipped_count, 1)
        self.assertEqual(delta.correction_mw, Decimal("-3.000"))

    def test_chunk_width_does_not_change_result(self) -> None:
        one = self.reduce(scenario_rows(), width=1)
        odd = self.reduce(scenario_rows(), width=7)
        self.assertEqual(one, odd)

    def test_positive_factor_scales_exact_correction(self) -> None:
        result = self.reduce(scenario_rows(), factor="2.5")
        self.assertEqual(
            result.by_site()["alpha"].correction_mw,
            Decimal("-5.000"),
        )

    def test_no_observed_weight_has_no_correction(self) -> None:
        rows = []
        for item in scenario_rows():
            clone = dict(item)
            if clone["site_id"] == "delta":
                clone["observed_mw"] = None
            rows.append(clone)
        delta = self.reduce(rows).by_site()["delta"]
        self.assertIsNone(delta.correction_mw)
        self.assertEqual(delta.state, "no_observed_weight")

    def test_mixed_windows_are_rejected(self) -> None:
        rows = scenario_rows()
        rows[1] = dict(rows[1], window_id="another-window")
        with self.assertRaises(ValueError):
            self.reduce(rows)


if __name__ == "__main__":
    unittest.main()
