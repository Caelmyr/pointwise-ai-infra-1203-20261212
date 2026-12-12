from __future__ import annotations

import hashlib
import json
from decimal import Decimal, localcontext

from windmerge.readiness_gate import RegionReadiness

from .contracts import DispatchPlan, SiteAdjustment


VALID_STRATEGIES = frozenset({"scoped", "atomic"})


def _plan_key(
    window_id: str,
    generation: str,
    strategy: str,
    baseline: Decimal,
    adjustments: tuple[SiteAdjustment, ...],
    applied: tuple[str, ...],
) -> str:
    canonical = {
        "window": window_id,
        "generation": generation,
        "strategy": strategy,
        "baseline": str(baseline),
        "applied": list(applied),
        "adjustments": [item.as_dict() for item in adjustments],
    }
    digest = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return "dispatch-" + digest[:18]


def _target(
    baseline: Decimal,
    adjustments: tuple[SiteAdjustment, ...],
    reserve_floor: Decimal,
) -> Decimal:
    with localcontext() as context:
        context.prec = 28
        target = baseline + sum(
            (item.correction_mw for item in adjustments), Decimal(0)
        )
    target = target.quantize(Decimal("0.001"))
    if target < reserve_floor:
        raise ValueError("dispatch target is below the reserve floor")
    return target


def plan_dispatch(
    readiness: RegionReadiness,
    baseline_mw: Decimal,
    strategy: str,
    *,
    applied_sites: tuple[str, ...] | set[str] = (),
    reserve_floor_mw: Decimal = Decimal(0),
) -> DispatchPlan:
    normalized = strategy.strip().lower()
    if normalized not in VALID_STRATEGIES:
        raise ValueError("strategy must be scoped or atomic")
    if baseline_mw < 0:
        raise ValueError("baseline_mw cannot be negative")
    applied = tuple(sorted(set(applied_sites)))
    actual_adjustments = tuple(
        SiteAdjustment(item.site_id, item.correction_mw or Decimal(0))
        for item in readiness.stations
        if item.ready
        and item.correction_mw is not None
        and item.site_id not in applied
    )
    if normalized == "atomic" and not readiness.fully_ready:
        adjustments: tuple[SiteAdjustment, ...] = tuple()
        next_mw = baseline_mw.quantize(Decimal("0.001"))
        state = "held_atomic"
        note = "region evidence is not complete"
    elif not actual_adjustments:
        adjustments = tuple()
        next_mw = baseline_mw.quantize(Decimal("0.001"))
        state = "no_change"
        note = "no newly deployable station correction"
    else:
        adjustments = actual_adjustments
        next_mw = _target(baseline_mw, adjustments, reserve_floor_mw)
        partial = bool(readiness.held_sites)
        incremental = bool(applied)
        if incremental:
            state = "incremental_deploy"
            note = "previously deployed sites are excluded"
        elif partial:
            state = "partial_deploy"
            note = "ready stations deploy while held stations retain their prior value"
        else:
            state = "ready"
            note = "complete region plan is ready"
    identifier = _plan_key(
        readiness.window_id,
        readiness.window_id.split("|", 1)[0],
        normalized,
        baseline_mw,
        adjustments,
        applied,
    )
    return DispatchPlan(
        plan_id=identifier,
        window_id=readiness.window_id,
        generation="",
        strategy=normalized,
        baseline_mw=baseline_mw.quantize(Decimal("0.001")),
        next_mw=next_mw,
        adjustments=adjustments,
        ready_sites=readiness.ready_sites,
        held_sites=readiness.held_sites,
        applied_sites=applied,
        state=state,
        note=note,
    )


def with_generation(plan: DispatchPlan, generation: str) -> DispatchPlan:
    if not generation.strip():
        raise ValueError("generation is required")
    payload = plan.as_dict()
    payload["generation"] = generation
    payload["plan_id"] = _plan_key(
        plan.window_id,
        generation,
        plan.strategy,
        plan.baseline_mw,
        plan.adjustments,
        plan.applied_sites,
    )
    return DispatchPlan.from_dict(payload)


def compare_strategies(
    readiness: RegionReadiness,
    baseline_mw: Decimal,
    applied_sites: tuple[str, ...] = (),
) -> tuple[DispatchPlan, DispatchPlan]:
    scoped = plan_dispatch(
        readiness, baseline_mw, "scoped", applied_sites=applied_sites
    )
    atomic = plan_dispatch(
        readiness, baseline_mw, "atomic", applied_sites=applied_sites
    )
    return scoped, atomic


class DispatchPlanner:
    def plan(
        self,
        readiness: RegionReadiness,
        generation: str,
        baseline_mw: Decimal,
        strategy: str,
        applied_sites: tuple[str, ...] = (),
        reserve_floor_mw: Decimal = Decimal(0),
    ) -> DispatchPlan:
        base = plan_dispatch(
            readiness,
            baseline_mw,
            strategy,
            applied_sites=applied_sites,
            reserve_floor_mw=reserve_floor_mw,
        )
        return with_generation(base, generation)

    def alternatives(
        self,
        readiness: RegionReadiness,
        generation: str,
        baseline_mw: Decimal,
    ) -> tuple[DispatchPlan, DispatchPlan]:
        scoped, atomic = compare_strategies(readiness, baseline_mw)
        return with_generation(scoped, generation), with_generation(atomic, generation)

    def describe(self, plan: DispatchPlan) -> str:
        return (
            f"{plan.window_id} {plan.strategy}: {plan.baseline_mw} -> "
            f"{plan.next_mw} MW across {len(plan.adjustments)} sites"
        )
