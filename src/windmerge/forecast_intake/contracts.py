from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


MISSING_TOKENS = frozenset({"", "-", "--", "n/a", "na", "null", "none", "缺测"})


class IntakeFailure(ValueError):
    pass


@dataclass(frozen=True)
class ForecastSlice:
    site_id: str
    window_id: str
    interval_start: str
    interval_end: str
    forecast_mw: Decimal
    observed_mw: Decimal | None
    weight_minutes: int
    revision: int
    source: str
    tz_offset_minutes: int = 0

    def shard_key(self) -> tuple[str, str, str, str]:
        return (
            self.site_id,
            self.window_id,
            self.interval_start,
            self.source,
        )


@dataclass(frozen=True)
class IntakeProblem:
    source_row: int
    site_id: str | None
    code: str
    message: str


@dataclass(frozen=True)
class IntakeBatch:
    slices: tuple[ForecastSlice, ...] = field(default_factory=tuple)
    problems: tuple[IntakeProblem, ...] = field(default_factory=tuple)
    seen_rows: int = 0
    notices: tuple[IntakeProblem, ...] = field(default_factory=tuple)

    @property
    def blocked_sites(self) -> frozenset[str]:
        return frozenset(
            item.site_id
            for item in self.problems
            if item.site_id and item.code != "duplicate_ignored"
        )

    def notices_for(self, site_id: str) -> tuple[IntakeProblem, ...]:
        return tuple(item for item in self.notices if item.site_id == site_id)
