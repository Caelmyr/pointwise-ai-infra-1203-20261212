from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from .contracts import (
    MISSING_TOKENS,
    ForecastSlice,
    IntakeBatch,
    IntakeFailure,
    IntakeProblem,
)


def _plain(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def parse_mw(value: Any, field_name: str, *, missing_ok: bool = False) -> Decimal | None:
    token = _plain(value)
    if token.lower() in MISSING_TOKENS:
        if missing_ok:
            return None
        raise IntakeFailure(f"{field_name}:missing")
    if token.lower().endswith("mw"):
        token = token[:-2].strip()
    try:
        amount = Decimal(token)
    except (InvalidOperation, ValueError) as exc:
        raise IntakeFailure(f"{field_name}:invalid_decimal") from exc
    if not amount.is_finite():
        raise IntakeFailure(f"{field_name}:non_finite")
    if amount < 0:
        raise IntakeFailure(f"{field_name}:negative")
    return amount


def parse_instant(value: Any, field_name: str) -> datetime:
    token = _plain(value)
    if not token:
        raise IntakeFailure(f"{field_name}:missing")
    candidate = token[:-1] + "+00:00" if token.endswith("Z") else token
    try:
        moment = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise IntakeFailure(f"{field_name}:bad_iso8601") from exc
    if moment.tzinfo is None:
        raise IntakeFailure(f"{field_name}:timezone_required")
    return moment.astimezone(timezone.utc)


def canonical_instant(value: Any, field_name: str) -> str:
    return parse_instant(value, field_name).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


def parse_slice(row: dict[str, Any]) -> ForecastSlice:
    site_id = _plain(row.get("site_id"))
    window_id = _plain(row.get("window_id"))
    if not site_id or len(site_id) > 40:
        raise IntakeFailure("site_id:invalid")
    if not window_id or len(window_id) > 64:
        raise IntakeFailure("window_id:invalid")
    start = parse_instant(row.get("interval_start"), "interval_start")
    end = parse_instant(row.get("interval_end"), "interval_end")
    if end <= start:
        raise IntakeFailure("interval:empty_or_reversed")
    try:
        weight = int(row.get("weight_minutes", 15))
        revision = int(row.get("revision", 1))
    except (TypeError, ValueError) as exc:
        raise IntakeFailure("weight_or_revision:not_integer") from exc
    if weight <= 0 or weight > 1440:
        raise IntakeFailure("weight_minutes:out_of_range")
    if revision < 1:
        raise IntakeFailure("revision:positive_required")
    forecast = parse_mw(row.get("forecast_mw"), "forecast_mw")
    observed = parse_mw(row.get("observed_mw"), "observed_mw", missing_ok=True)
    source = _plain(row.get("source")) or "station"
    if len(source) > 40:
        raise IntakeFailure("source:invalid")
    assert forecast is not None
    return ForecastSlice(
        site_id=site_id,
        window_id=window_id,
        interval_start=start.isoformat(timespec="seconds").replace("+00:00", "Z"),
        interval_end=end.isoformat(timespec="seconds").replace("+00:00", "Z"),
        forecast_mw=forecast,
        observed_mw=observed,
        weight_minutes=weight,
        revision=revision,
        source=source,
    )


def _payload(slice_row: ForecastSlice) -> tuple[object, ...]:
    return (
        slice_row.interval_end,
        slice_row.forecast_mw,
        slice_row.observed_mw,
        slice_row.weight_minutes,
    )


def reconcile_revisions(
    rows: Iterable[ForecastSlice],
) -> tuple[tuple[ForecastSlice, ...], tuple[tuple[str, str], ...]]:
    buckets: dict[tuple[str, str, str, str], list[ForecastSlice]] = {}
    for row in rows:
        buckets.setdefault(row.shard_key(), []).append(row)
    selected: list[ForecastSlice] = []
    problems: list[tuple[str, str]] = []
    for key, versions in sorted(buckets.items()):
        versions.sort(key=lambda item: item.revision, reverse=True)
        highest = versions[0]
        same_revision = [item for item in versions if item.revision == highest.revision]
        distinct_payloads = {_payload(item) for item in same_revision}
        if len(distinct_payloads) > 1:
            problems.append(("/".join(key), "same_revision_conflict"))
            continue
        revisions = sorted({item.revision for item in versions})
        if revisions and revisions[-1] - revisions[0] + 1 != len(revisions):
            problems.append(("/".join(key), "revision_gap"))
            continue
        selected.append(highest)
    selected.sort(
        key=lambda item: (
            item.window_id,
            item.site_id,
            item.interval_start,
            item.source,
        )
    )
    return tuple(selected), tuple(sorted(set(problems)))


class ForecastIntake:
    def process(self, rows: Iterable[dict[str, Any]]) -> IntakeBatch:
        parsed: list[ForecastSlice] = []
        problems: list[IntakeProblem] = []
        seen = 0
        for seen, row in enumerate(rows, 1):
            try:
                parsed.append(parse_slice(row))
            except (IntakeFailure, TypeError, AttributeError) as exc:
                problems.append(
                    IntakeProblem(
                        seen,
                        str(row.get("site_id", "")) or None,
                        "invalid_slice",
                        str(exc),
                    )
                )
        accepted, revision_problems = reconcile_revisions(parsed)
        for offset, (identity, code) in enumerate(revision_problems, 1):
            site = identity.split("/", 1)[0]
            problems.append(
                IntakeProblem(
                    seen + offset,
                    site,
                    code,
                    f"conflicting shard {identity}",
                )
            )
        return IntakeBatch(accepted, tuple(problems), seen)

    def group_by_site(
        self, batch: IntakeBatch
    ) -> dict[str, tuple[ForecastSlice, ...]]:
        groups: dict[str, list[ForecastSlice]] = {}
        for item in batch.slices:
            groups.setdefault(item.site_id, []).append(item)
        return {
            site: tuple(sorted(items, key=lambda x: (x.interval_start, x.source)))
            for site, items in sorted(groups.items())
        }
