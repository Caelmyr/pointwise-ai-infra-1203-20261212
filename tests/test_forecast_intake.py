from __future__ import annotations

import unittest

from windmerge.forecast_intake import ForecastIntake


def row(**changes: object) -> dict[str, object]:
    data = {
        "site_id": "alpha",
        "window_id": "north-20261213-0600",
        "interval_start": "2026-12-13T05:00:00+00:00",
        "interval_end": "2026-12-13T05:15:00+00:00",
        "forecast_mw": "40 MW",
        "observed_mw": "38 MW",
        "weight_minutes": 15,
        "revision": 1,
        "source": "station-a",
    }
    data.update(changes)
    return data


class TestForecastIntake(unittest.TestCase):
    def setUp(self) -> None:
        self.intake = ForecastIntake()

    def test_units_and_seconds_are_normalized(self) -> None:
        item = self.intake.process([row()]).slices[0]
        self.assertEqual(str(item.forecast_mw), "40")
        self.assertEqual(item.interval_start, "2026-12-13T05:00:00Z")
        self.assertEqual(item.interval_end, "2026-12-13T05:15:00Z")

    def test_offset_time_is_converted_to_utc(self) -> None:
        item = self.intake.process(
            [row(interval_start="2026-12-13T13:00:00+08:00")]
        ).slices[0]
        self.assertEqual(item.interval_start, "2026-12-13T05:00:00Z")

    def test_missing_observation_is_retained_as_missing(self) -> None:
        batch = self.intake.process([row(observed_mw="-")])
        self.assertTrue(batch.slices)
        self.assertIsNone(batch.slices[0].observed_mw)

    def test_missing_forecast_is_quarantined_for_site(self) -> None:
        batch = self.intake.process([row(forecast_mw="N/A")])
        self.assertEqual(batch.slices, ())
        self.assertIn("alpha", batch.blocked_sites)

    def test_equal_revision_resend_is_idempotent(self) -> None:
        batch = self.intake.process([row(), row()])
        self.assertEqual(len(batch.slices), 1)
        self.assertEqual(batch.problems, ())

    def test_conflicting_same_revision_blocks_only_site(self) -> None:
        rows = [
            row(),
            row(observed_mw="39"),
            row(site_id="beta"),
        ]
        batch = self.intake.process(rows)
        self.assertIn("alpha", batch.blocked_sites)
        self.assertNotIn("beta", batch.blocked_sites)

    def test_revision_gap_is_rejected(self) -> None:
        rows = [row(revision=1), row(revision=3, observed_mw="39")]
        batch = self.intake.process(rows)
        self.assertIn("revision_gap", [item.code for item in batch.problems])

    def test_timezone_less_timestamp_is_rejected(self) -> None:
        batch = self.intake.process([row(interval_start="2026-12-13T05:00:00")])
        self.assertIn("timezone_required", batch.problems[0].message)


if __name__ == "__main__":
    unittest.main()
