from __future__ import annotations

import unittest

from windmerge.forecast_intake import ForecastIntake


def row(**changes: object) -> dict[str, object]:
    data = {
        "site_id": "alpha",
        "window_id": "north-20261213-0600",
        "interval_start": "2026-12-13T05:00:00+00:00",
        "interval_end": "2026-12-13T05:15:00+00:00",
        "forecast_mw": "40",
        "observed_mw": "38",
        "weight_minutes": 15,
        "revision": 1,
        "source": "station-a",
    }
    data.update(changes)
    return data


class TestIntakeNotices(unittest.TestCase):
    def setUp(self) -> None:
        self.intake = ForecastIntake()

    def test_duplicate_resend_emits_notice_but_stays_idempotent(self) -> None:
        batch = self.intake.process([row(), row()])
        self.assertEqual(len(batch.slices), 1)
        self.assertEqual(batch.problems, ())
        codes = {item.code for item in batch.notices}
        self.assertIn("duplicate_ignored", codes)

    def test_mixed_timezone_styles_are_reported_per_site(self) -> None:
        rows = [
            row(),
            row(
                interval_start="2026-12-13T13:15:00+08:00",
                interval_end="2026-12-13T13:30:00+08:00",
            ),
        ]
        batch = self.intake.process(rows)
        self.assertEqual(len(batch.slices), 2)  # aligned to distinct UTC instants
        notice = batch.notices_for("alpha")
        self.assertTrue(
            any(item.code == "timezone_style_mixed" for item in notice)
        )
        self.assertEqual(
            batch.slices[1].interval_start, "2026-12-13T05:15:00Z"
        )

    def test_same_instant_offset_style_is_deduped_and_flagged(self) -> None:
        rows = [
            row(),
            row(
                interval_start="2026-12-13T13:00:00+08:00",
                interval_end="2026-12-13T13:15:00+08:00",
            ),
        ]
        batch = self.intake.process(rows)
        self.assertEqual(len(batch.slices), 1)
        codes = {item.code for item in batch.notices}
        self.assertIn("timezone_style_mixed", codes)

    def test_bad_required_field_is_locatable(self) -> None:
        batch = self.intake.process([row(site_id="epsilon", forecast_mw=None)])
        self.assertEqual(batch.slices, ())
        problem = batch.problems[0]
        self.assertEqual(problem.site_id, "epsilon")
        self.assertEqual(problem.code, "invalid_slice")
        self.assertIn("forecast_mw:missing", problem.message)

    def test_legal_incremental_revision_replaces_old_value(self) -> None:
        rows = [
            row(revision=1, observed_mw="38"),
            row(revision=2, observed_mw="33"),
        ]
        batch = self.intake.process(rows)
        self.assertEqual(len(batch.slices), 1)
        self.assertEqual(batch.slices[0].revision, 2)
        self.assertEqual(str(batch.slices[0].observed_mw), "33")
        self.assertEqual(batch.problems, ())


if __name__ == "__main__":
    unittest.main()
