from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class StationCorrection:
    site_id: str
    window_id: str
    correction_mw: Decimal | None
    total_weight: int
    valid_intervals: tuple[str, ...]
    observed_count: int
    skipped_count: int
    state: str

    @property
    def defined(self) -> bool:
        return self.correction_mw is not None

    def as_dict(self) -> dict[str, object]:
        return {
            "site_id": self.site_id,
            "window_id": self.window_id,
            "correction_mw": None
            if self.correction_mw is None
            else str(self.correction_mw),
            "total_weight": self.total_weight,
            "valid_intervals": list(self.valid_intervals),
            "observed_count": self.observed_count,
            "skipped_count": self.skipped_count,
            "state": self.state,
        }


@dataclass(frozen=True)
class ReductionBatch:
    window_id: str
    stations: tuple[StationCorrection, ...]

    def by_site(self) -> dict[str, StationCorrection]:
        return {item.site_id: item for item in self.stations}
