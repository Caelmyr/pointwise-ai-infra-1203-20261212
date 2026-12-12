"""Acceptance scenarios for the north-20261213-0600 dispatch window.

The scenario deliberately injects:

* ``epsilon``  - a row missing mandatory forecast data (bad required field);
* ``gamma``    - a same-revision, different-value resend (revision conflict).

Neither injection may perturb the healthy stations.
"""
from __future__ import annotations

import random
from decimal import Decimal
from typing import Any

from windmerge.batch_replay.replay import ENDS, STARTS, WINDOW, scenario_rows
from windmerge.forecast_intake import ForecastIntake
from windmerge.forecast_intake.contracts import MISSING_TOKENS
from windmerge.readiness_gate import ReadinessGate
from windmerge.station_reducer import StationReducer

REGION_SITES = ("alpha", "beta", "gamma", "delta")
OPTIONAL_SITES = ("epsilon",)
ALL_SITES = REGION_SITES + OPTIONAL_SITES


def expected_intervals_stressed() -> dict[str, tuple[str, ...]]:
    return {site: STARTS for site in ALL_SITES}


def stressed_rows(
    *,
    delta_complete: bool = False,
    timezone_mix: bool = False,
) -> list[dict[str, Any]]:
    """Base scenario plus the two mandated fault injections."""
    rows = scenario_rows(delta_complete=delta_complete)
    gamma_conflict = dict(rows[8])  # first gamma interval, revision 1
    gamma_conflict["observed_mw"] = "11.5"  # same revision, different payload
    rows.append(gamma_conflict)
    epsilon_bad = {
        "site_id": "epsilon",
        "window_id": WINDOW,
        "interval_start": STARTS[0],
        "interval_end": ENDS[0],
        "forecast_mw": "n/a",  # mandatory field unusable
        "observed_mw": "12",
        "weight_minutes": 15,
        "revision": 1,
        "source": "station-a",
    }
    rows.append(epsilon_bad)
    if timezone_mix:
        # Alpha first interval re-sent using a +08:00 style for the same instant.
        mixed = dict(rows[0])
        mixed["interval_start"] = "2026-12-13T13:00:00+08:00"
        mixed["interval_end"] = "2026-12-13T13:15:00+08:00"
        rows.append(mixed)
    return rows


def translate_rows(
    rows: list[dict[str, Any]], shift_mw: Decimal
) -> list[dict[str, Any]]:
    """Add the same constant to every forecast and observed MW value."""
    translated: list[dict[str, Any]] = []
    for row in rows:
        clone = dict(row)
        token = str(row["forecast_mw"]).strip().lower()
        if token in MISSING_TOKENS:
            translated.append(clone)  # keep the bad row exactly as-is
            continue
        forecast = Decimal(str(row["forecast_mw"])) + shift_mw
        clone["forecast_mw"] = str(forecast)
        if row.get("observed_mw") is not None:
            observed = Decimal(str(row["observed_mw"])) + shift_mw
            clone["observed_mw"] = str(observed)
        translated.append(clone)
    return translated


def scale_rows(rows: list[dict[str, Any]], factor: Decimal) -> list[dict[str, Any]]:
    scaled: list[dict[str, Any]] = []
    for row in rows:
        clone = dict(row)
        token = str(row["forecast_mw"]).strip().lower()
        if token in MISSING_TOKENS:
            scaled.append(clone)
            continue
        clone["forecast_mw"] = str(
            (Decimal(str(row["forecast_mw"])) * factor).quantize(Decimal("0.001"))
        )
        if row.get("observed_mw") is not None:
            clone["observed_mw"] = str(
                (Decimal(str(row["observed_mw"])) * factor).quantize(Decimal("0.001"))
            )
        scaled.append(clone)
    return scaled


def reduce_pipeline(
    rows: list[dict[str, Any]],
    expected: dict[str, tuple[str, ...]],
    *,
    rule_factor: Decimal = Decimal("1"),
    batch_width: int = 7,
) -> dict[str, Any]:
    intake = ForecastIntake()
    batch = intake.process(rows)
    grouped = intake.group_by_site(batch)
    # Drive the reducer through the chunked path so batching is exercised.
    flat = [item for group in grouped.values() for item in group]
    reduction = StationReducer().reduce_shards(
        iter(flat), rule_factor, batch_width=batch_width
    )
    readiness = ReadinessGate().evaluate(
        reduction, expected, blocked_sites=batch.blocked_sites
    )
    return {
        "batch": batch,
        "reduction": reduction,
        "readiness": readiness,
        "corrections": {
            item.site_id: (
                None if item.correction_mw is None else str(item.correction_mw)
            )
            for item in reduction.stations
        },
    }


def arrival_variants(
    rows: list[dict[str, Any]], seed: int = 20261213
) -> list[tuple[str, list[dict[str, Any]], int]]:
    """Deterministic arrival orders and batch widths for one evidence set."""
    rng = random.Random(seed)
    shuffled = list(rows)
    rng.shuffle(shuffled)
    duplicates = shuffled + [dict(item) for item in shuffled[:4]]
    return [
        ("ordered_width_7", list(rows), 7),
        ("shuffled_width_1", shuffled, 1),
        ("shuffled_width_3", shuffled, 3),
        ("resends_non_divisible_width_5", duplicates, 5),
        ("resends_width_11", duplicates, 11),
    ]


def stable_fingerprint(result: dict[str, Any]) -> tuple[object, ...]:
    readiness = result["readiness"]
    return (
        tuple(sorted(result["corrections"].items())),
        readiness.ready_sites,
        readiness.held_sites,
        tuple(sorted(result["batch"].blocked_sites)),
    )
