from __future__ import annotations

import random
import time
import tracemalloc
from decimal import Decimal
from typing import Any

from windmerge.forecast_intake import ForecastIntake
from windmerge.station_reducer import StationReducer

from .contracts import FuzzSummary, ReplayCheck


WINDOW = "north-20261213-0600"
STARTS = (
    "2026-12-13T05:00:00Z",
    "2026-12-13T05:15:00Z",
    "2026-12-13T05:30:00Z",
    "2026-12-13T05:45:00Z",
)
ENDS = (
    "2026-12-13T05:15:00Z",
    "2026-12-13T05:30:00Z",
    "2026-12-13T05:45:00Z",
    "2026-12-13T06:00:00Z",
)


def scenario_rows(*, delta_complete: bool = False) -> list[dict[str, Any]]:
    definitions = {
        "alpha": ([40, 42, 44, 45], [38, 40, 42, 43]),
        "beta": ([30, 32, 34, 35], [26, 28, 30, 31]),
        "gamma": ([20, 22, 24, 25], [14, 16, 18, 19]),
        "delta": ([18, 19, 20, 21], [15, 16, 17, 18]),
    }
    rows: list[dict[str, Any]] = []
    for site, (forecasts, observations) in definitions.items():
        for index, (forecast, observed) in enumerate(zip(forecasts, observations)):
            if site == "delta" and index == 3 and not delta_complete:
                observed_value: int | None = None
            else:
                observed_value = observed
            rows.append(
                {
                    "site_id": site,
                    "window_id": WINDOW,
                    "interval_start": STARTS[index],
                    "interval_end": ENDS[index],
                    "forecast_mw": str(forecast),
                    "observed_mw": None
                    if observed_value is None
                    else str(observed_value),
                    "weight_minutes": 15,
                    "revision": 1,
                    "source": "station-a",
                }
            )
    return rows


def expected_intervals() -> dict[str, tuple[str, ...]]:
    return {
        site: STARTS for site in ("alpha", "beta", "delta", "gamma")
    }


def reduce_rows(
    rows: list[dict[str, Any]],
    factor: Decimal = Decimal("1"),
    batch_width: int = 7,
) -> dict[str, object]:
    intake = ForecastIntake()
    batch = intake.process(rows)
    grouped = intake.group_by_site(batch)
    reduced = StationReducer().reduce_shards(
        (item for group in grouped.values() for item in group),
        factor,
        batch_width=batch_width,
    )
    return {
        "problems": len(batch.problems),
        "blocked_sites": sorted(batch.blocked_sites),
        "stations": [item.as_dict() for item in reduced.stations],
    }


def permutation_check(seed: int) -> ReplayCheck:
    rng = random.Random(seed)
    rows = scenario_rows()
    baseline = reduce_rows(rows, batch_width=4)
    shuffled = list(rows)
    rng.shuffle(shuffled)
    with_duplicates = shuffled + [dict(item) for item in shuffled[:3]]
    replayed = reduce_rows(with_duplicates, batch_width=rng.randint(1, 9))
    passed = baseline == replayed
    return ReplayCheck(
        "shuffle_duplicate_batching",
        passed,
        "reversed/randomized arrival and equal-value resend preserve station output",
    )


def incomplete_is_held_check() -> ReplayCheck:
    partial = reduce_rows(scenario_rows(delta_complete=False))
    complete = reduce_rows(scenario_rows(delta_complete=True))
    partial_delta = next(
        item for item in partial["stations"] if item["site_id"] == "delta"
    )
    complete_delta = next(
        item for item in complete["stations"] if item["site_id"] == "delta"
    )
    passed = (
        partial_delta["correction_mw"] == "-3.000"
        and partial_delta["observed_count"] == 3
        and complete_delta["correction_mw"] == "-3.000"
    )
    return ReplayCheck(
        "incomplete_interval_mask",
        passed,
        "delta remains non-deployable with one missing interval and becomes -3 on completion",
    )


def run_fuzz(iterations: int = 40, seed: int = 1699) -> FuzzSummary:
    if iterations < 1:
        raise ValueError("iterations must be positive")
    checks = [incomplete_is_held_check()]
    for index in range(iterations):
        checks.append(permutation_check(seed + index))
    return FuzzSummary(iterations, tuple(checks))


class BatchReplay:
    def scenario(self) -> list[dict[str, Any]]:
        return scenario_rows()

    def complete_scenario(self) -> list[dict[str, Any]]:
        return scenario_rows(delta_complete=True)

    def fuzz(self, iterations: int = 40) -> FuzzSummary:
        return run_fuzz(iterations)

    def bench(self, items: int = 2000) -> dict[str, float | int]:
        if items < 20:
            raise ValueError("items must be at least 20")
        rows = scenario_rows(delta_complete=True)
        data: list[dict[str, Any]] = []
        for index in range(items):
            item = rows[index % len(rows)]
            clone = dict(item)
            clone["site_id"] = f"{item['site_id']}-{index // len(rows):05d}"
            data.append(clone)
        tracemalloc.start()
        start = time.perf_counter()
        latencies: list[float] = []
        width = 32
        for offset in range(0, len(data), width):
            tick = time.perf_counter()
            reduce_rows(data[offset : offset + width], batch_width=7)
            latencies.append((time.perf_counter() - tick) * 1000)
        elapsed = time.perf_counter() - start
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        ordered = sorted(latencies)
        p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
        return {
            "items": len(data),
            "elapsed_seconds": round(elapsed, 6),
            "throughput_per_second": round(len(data) / elapsed, 3),
            "p95_batch_ms": round(p95, 6),
            "peak_memory_bytes": peak,
        }
