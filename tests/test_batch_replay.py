from __future__ import annotations

import threading
import unittest
import urllib.request

from windmerge.app import WindDispatchApplication
from windmerge.batch_replay import BatchReplay, reduce_rows, scenario_rows
from windmerge.http_api import build_server


class TestBatchReplay(unittest.TestCase):
    def test_scenario_has_expected_station_corrections(self) -> None:
        result = reduce_rows(scenario_rows(), batch_width=3)
        values = {
            item["site_id"]: item["correction_mw"] for item in result["stations"]
        }
        self.assertEqual(values["alpha"], "-2.000")
        result = reduce_rows(scenario_rows(), batch_width=3)
        delta = next(item for item in result["stations"] if item["site_id"] == "delta")
        self.assertEqual(delta["correction_mw"], "-3.000")
        self.assertEqual(delta["observed_count"], 3)

    def test_complete_delta_reaches_minus_three(self) -> None:
        result = reduce_rows(scenario_rows(delta_complete=True))
        delta = next(item for item in result["stations"] if item["site_id"] == "delta")
        self.assertEqual(delta["correction_mw"], "-3.000")

    def test_fuzz_preserves_permutation_and_batching(self) -> None:
        result = BatchReplay().fuzz(4)
        self.assertTrue(result.passed)
        self.assertGreaterEqual(len(result.checks), 5)

    def test_benchmark_is_linear_observable(self) -> None:
        result = BatchReplay().bench(100)
        self.assertEqual(result["items"], 100)
        self.assertGreater(result["throughput_per_second"], 0)
        self.assertGreater(result["peak_memory_bytes"], 0)

    def test_app_stages_scoped_delivery_then_increment(self) -> None:
        with WindDispatchApplication(":memory:") as app:
            result = app.demo()
        self.assertEqual(result["alternatives"]["scoped_first_mw"], "88.000")
        self.assertEqual(result["alternatives"]["atomic_first_mw"], "100.000")
        self.assertEqual(result["final_state"]["commitment_mw"], "85.000")
        self.assertTrue(result["replayed_initial"]["receipt"]["replayed"])
        self.assertTrue(result["replayed_initial"]["audit"]["passed"])

    def test_http_health_endpoint(self) -> None:
        with WindDispatchApplication(":memory:") as app:
            server = build_server(app, "127.0.0.1", 0)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            port = server.server_address[1]
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/healthz", timeout=2
            ) as response:
                self.assertEqual(response.status, 200)
            server.shutdown()
            server.server_close()
            worker.join(timeout=1)


if __name__ == "__main__":
    unittest.main()
