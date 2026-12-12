from __future__ import annotations

import json
import threading
import unittest
import urllib.request
from decimal import Decimal

from windmerge.app import WindDispatchApplication
from windmerge.batch_replay import expected_intervals, scenario_rows
from windmerge.dispatch_ledger import LedgerConflict
from windmerge.forecast_intake import IntakeFailure
from windmerge.grid_handoff import HandoffFailure
from windmerge.http_api import build_server


WINDOW = "north-20261213-0600"


def rows_for(window: str, *, complete: bool = False) -> list[dict[str, object]]:
    return [
        dict(row, window_id=window)
        for row in scenario_rows(delta_complete=complete)
    ]


class TestAuthoritativeAppliedSites(unittest.TestCase):
    def test_applied_set_comes_from_grid_history(self) -> None:
        with WindDispatchApplication(":memory:") as app:
            app.bootstrap("v1")
            first = app.prepare(
                rows_for(WINDOW),
                WINDOW,
                "v1",
                "scoped",
                Decimal("100"),
                expected_intervals(),
            )
            app.submit(first["plan"]["plan_id"])
            followup = app.prepare(
                rows_for(WINDOW, complete=True),
                WINDOW,
                "v1",
                "scoped",
                Decimal("88"),
                expected_intervals(),
                # The caller cannot fabricate history.
                applied_sites=("alpha", "delta"),
            )
            self.assertEqual(
                followup["applied_sites"]["sites"],
                ["alpha", "beta", "gamma"],
            )
            self.assertEqual(
                followup["applied_sites"]["ignored_unverified"], ["delta"]
            )
            self.assertEqual(
                [a["site_id"] for a in followup["plan"]["adjustments"]],
                ["delta"],
            )

    def test_reserve_floor_blocks_undercommitted_plan(self) -> None:
        with WindDispatchApplication(":memory:") as app:
            app.bootstrap("v1")
            with self.assertRaises(ValueError):
                app.prepare(
                    rows_for(WINDOW),
                    WINDOW,
                    "v1",
                    "scoped",
                    Decimal("5"),
                    expected_intervals(),
                    reserve_floor_mw=Decimal("10"),
                )

    def test_wrong_baseline_submission_does_not_move_grid(self) -> None:
        with WindDispatchApplication(":memory:") as app:
            app.bootstrap("v1")
            first = app.prepare(
                rows_for(WINDOW),
                WINDOW,
                "v1",
                "scoped",
                Decimal("100"),
                expected_intervals(),
            )
            app.submit(first["plan"]["plan_id"])
            # A plan whose baseline does not match the current 88 MW commitment.
            with self.assertRaises(LedgerConflict):
                app.prepare(
                    rows_for(WINDOW, complete=True),
                    WINDOW,
                    "v1",
                    "scoped",
                    Decimal("100"),
                    expected_intervals(),
                )
            self.assertEqual(
                app.state(WINDOW)["commitment_mw"], "88.000"
            )

    def test_atomic_held_plan_is_not_dispatchable(self) -> None:
        with WindDispatchApplication(":memory:") as app:
            app.bootstrap("v1")
            held = app.prepare(
                rows_for(WINDOW),
                WINDOW,
                "v1",
                "atomic",
                Decimal("100"),
                expected_intervals(),
            )
            self.assertEqual(held["plan"]["next_mw"], "100.000")
            with self.assertRaises(HandoffFailure):
                app.submit(held["plan"]["plan_id"])
            self.assertEqual(app.state(WINDOW)["instruction_count"], 0)


class TestHttpApi(unittest.TestCase):
    def test_versions_endpoint_and_plan_submit(self) -> None:
        with WindDispatchApplication(":memory:") as app:
            app.bootstrap("v1")
            server = build_server(app, "127.0.0.1", 0)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            port = server.server_address[1]
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/versions", timeout=2
                ) as response:
                    payload = json.loads(response.read())
                self.assertEqual(
                    [item["version"] for item in payload["versions"]], ["v1"]
                )
                request = {
                    "window_id": WINDOW,
                    "generation": "v1",
                    "strategy": "scoped",
                    "baseline_mw": "100",
                    "expected_intervals": expected_intervals(),
                    "rows": rows_for(WINDOW),
                }
                data = json.dumps(request).encode()
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/dispatch/plan",
                    data=data,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=2) as response:
                    planned = json.loads(response.read())
                self.assertEqual(planned["plan"]["next_mw"], "88.000")
                plan_id = planned["plan"]["plan_id"]
                with urllib.request.urlopen(
                    urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/dispatch/{plan_id}/submit",
                        data=b"{}",
                        method="POST",
                    ),
                    timeout=2,
                ) as response:
                    receipt = json.loads(response.read())
                self.assertEqual(
                    receipt["receipt"]["commitment_mw"], "88.000"
                )
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/state?window_id={WINDOW}",
                    timeout=2,
                ) as response:
                    state = json.loads(response.read())
                self.assertEqual(state["commitment_mw"], "88.000")
            finally:
                server.shutdown()
                server.server_close()
                worker.join(timeout=1)


if __name__ == "__main__":
    unittest.main()
