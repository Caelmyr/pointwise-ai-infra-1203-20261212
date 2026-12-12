from __future__ import annotations

from collections.abc import Iterable, Sequence
from decimal import Decimal, localcontext

from windmerge.forecast_intake import ForecastSlice

from .contracts import ReductionBatch, StationCorrection


def _quantized(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.001"))


def reduce_site(
    site_id: str,
    window_id: str,
    slices: Sequence[ForecastSlice],
    rule_factor: Decimal,
) -> StationCorrection:
    if rule_factor <= 0:
        raise ValueError("rule_factor must be positive")
    ordered = sorted(slices, key=lambda item: (item.interval_start, item.source))
    weighted_delta = Decimal(0)
    total_weight = 0
    intervals: list[str] = []
    skipped = 0
    for item in ordered:
        if item.observed_mw is None or item.weight_minutes <= 0:
            skipped += 1
            continue
        weighted_delta += (item.observed_mw - item.forecast_mw) * item.weight_minutes
        total_weight += item.weight_minutes
        intervals.append(item.interval_start)
    if total_weight == 0:
        return StationCorrection(
            site_id,
            window_id,
            None,
            0,
            tuple(),
            0,
            skipped,
            "no_observed_weight",
        )
    with localcontext() as context:
        context.prec = 28
        correction = _quantized(
            weighted_delta / Decimal(total_weight) * rule_factor
        )
    return StationCorrection(
        site_id,
        window_id,
        correction,
        total_weight,
        tuple(intervals),
        len(intervals),
        skipped,
        "defined",
    )


class StationReducer:
    def reduce(
        self,
        grouped: dict[str, tuple[ForecastSlice, ...]],
        rule_factor: Decimal,
    ) -> ReductionBatch:
        if not grouped:
            return ReductionBatch("", tuple())
        window_ids = {
            item.window_id for slices in grouped.values() for item in slices
        }
        if len(window_ids) != 1:
            raise ValueError("a reduction must contain exactly one dispatch window")
        window_id = next(iter(window_ids))
        stations = tuple(
            reduce_site(site, window_id, slices, rule_factor)
            for site, slices in sorted(grouped.items())
        )
        return ReductionBatch(window_id, stations)

    def reduce_shards(
        self,
        rows: Iterable[ForecastSlice],
        rule_factor: Decimal,
        batch_width: int = 8,
    ) -> ReductionBatch:
        if batch_width < 1:
            raise ValueError("batch_width must be positive")
        grouped: dict[str, list[ForecastSlice]] = {}
        window_id = ""
        pending: list[ForecastSlice] = []
        count = 0
        for row in rows:
            if window_id and row.window_id != window_id:
                raise ValueError("mixed dispatch windows")
            window_id = row.window_id
            pending.append(row)
            count += 1
            if count == batch_width:
                for item in pending:
                    grouped.setdefault(item.site_id, []).append(item)
                pending = []
                count = 0
        for item in pending:
            grouped.setdefault(item.site_id, []).append(item)
        normalized = {
            site: tuple(sorted(items, key=lambda x: (x.interval_start, x.source)))
            for site, items in grouped.items()
        }
        return self.reduce(normalized, rule_factor)

    def correction_map(
        self, reduction: ReductionBatch
    ) -> dict[str, Decimal | None]:
        return {
            item.site_id: item.correction_mw for item in reduction.stations
        }

    def coverage(
        self,
        reduction: ReductionBatch,
        expected_counts: dict[str, int],
    ) -> dict[str, dict[str, object]]:
        report: dict[str, dict[str, object]] = {}
        for item in reduction.stations:
            expected = expected_counts.get(item.site_id, 0)
            ratio = (
                round(item.observed_count / expected, 6)
                if expected > 0
                else 0.0
            )
            report[item.site_id] = {
                "observed": item.observed_count,
                "expected": expected,
                "ratio": ratio,
                "complete": expected > 0 and item.observed_count == expected,
            }
        return report
