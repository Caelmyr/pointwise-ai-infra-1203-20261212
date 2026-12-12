from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class StationReadiness:
    site_id: str
    ready: bool
    correction_mw: Decimal | None
    valid_intervals: int
    expected_intervals: int
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "site_id": self.site_id,
            "ready": self.ready,
            "correction_mw": None
            if self.correction_mw is None
            else str(self.correction_mw),
            "valid_intervals": self.valid_intervals,
            "expected_intervals": self.expected_intervals,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class RegionReadiness:
    window_id: str
    stations: tuple[StationReadiness, ...]
    ready_sites: tuple[str, ...]
    held_sites: tuple[str, ...]
    problems: tuple[str, ...]

    @property
    def fully_ready(self) -> bool:
        return bool(self.stations) and not self.held_sites and not self.problems

    def as_dict(self) -> dict[str, object]:
        return {
            "window_id": self.window_id,
            "stations": [item.as_dict() for item in self.stations],
            "ready_sites": list(self.ready_sites),
            "held_sites": list(self.held_sites),
            "fully_ready": self.fully_ready,
            "problems": list(self.problems),
        }
