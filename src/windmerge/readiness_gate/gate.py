from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping

from windmerge.station_reducer import ReductionBatch

from .contracts import RegionReadiness, StationReadiness


def evaluation_reasons(
    actual_intervals: tuple[str, ...],
    expected_intervals: tuple[str, ...],
    blocked: bool,
) -> tuple[str, ...]:
    expected = set(expected_intervals)
    actual = set(actual_intervals)
    reasons: list[str] = []
    if blocked:
        reasons.append("input_conflict")
    missing = expected - actual
    extra = actual - expected
    duplicates = len(actual_intervals) != len(actual)
    if missing:
        reasons.append("missing_intervals")
    if extra:
        reasons.append("unexpected_intervals")
    if duplicates:
        reasons.append("duplicate_interval_sources")
    if not expected_intervals:
        reasons.append("empty_expected_window")
    return tuple(reasons)


class ReadinessGate:
    def evaluate(
        self,
        reduction: ReductionBatch,
        expected_intervals: Mapping[str, tuple[str, ...]],
        blocked_sites: frozenset[str] = frozenset(),
    ) -> RegionReadiness:
        corrections = reduction.by_site()
        statuses: list[StationReadiness] = []
        for site_id, expected in sorted(expected_intervals.items()):
            correction = corrections.get(site_id)
            actual = tuple() if correction is None else correction.valid_intervals
            reasons = evaluation_reasons(actual, expected, site_id in blocked_sites)
            if correction is None or not correction.defined:
                reasons = tuple(dict.fromkeys(reasons + ("no_defined_correction",)))
            ready = not reasons
            statuses.append(
                StationReadiness(
                    site_id,
                    ready,
                    None if correction is None else correction.correction_mw,
                    len(actual),
                    len(expected),
                    reasons,
                )
            )
        unexpected = tuple(sorted(set(corrections) - set(expected_intervals)))
        problems = tuple(f"unexpected_site:{site}" for site in unexpected)
        return RegionReadiness(
            reduction.window_id,
            tuple(statuses),
            tuple(item.site_id for item in statuses if item.ready),
            tuple(item.site_id for item in statuses if not item.ready),
            problems,
        )

    def station(
        self, readiness: RegionReadiness, site_id: str
    ) -> StationReadiness:
        for item in readiness.stations:
            if item.site_id == site_id:
                return item
        raise KeyError(site_id)

    def counts(self, readiness: RegionReadiness) -> tuple[int, int]:
        return len(readiness.ready_sites), len(readiness.held_sites)

    def admissible_sites(self, readiness: RegionReadiness) -> tuple[str, ...]:
        if readiness.problems:
            return tuple(
                site
                for site in readiness.ready_sites
                if f"unexpected_site:{site}" not in readiness.problems
            )
        return readiness.ready_sites

    def window_signature(
        self,
        window_id: str,
        expected_intervals: Mapping[str, tuple[str, ...]],
    ) -> str:
        payload = {
            "window": window_id,
            "intervals": {
                site: list(intervals)
                for site, intervals in sorted(expected_intervals.items())
            },
        }
        encoded = json.dumps(
            payload, sort_keys=True, separators=(",", ":")
        ).encode()
        return hashlib.sha256(encoded).hexdigest()

    def reasons_by_site(
        self, readiness: RegionReadiness
    ) -> dict[str, tuple[str, ...]]:
        return {
            item.site_id: item.reasons
            for item in readiness.stations
            if item.reasons
        }

    def deployable(self, readiness: RegionReadiness, site_id: str) -> bool:
        return site_id in self.admissible_sites(readiness)

    def held_summary(self, readiness: RegionReadiness) -> dict[str, list[str]]:
        return {
            item.site_id: list(item.reasons)
            for item in readiness.stations
            if not item.ready
        }
