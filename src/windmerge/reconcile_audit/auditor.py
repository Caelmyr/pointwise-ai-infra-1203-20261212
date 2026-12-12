from __future__ import annotations

from decimal import Decimal

from windmerge.dispatch_ledger import DispatchLedger
from windmerge.dispatch_planner import DispatchPlan
from windmerge.grid_handoff import HandoffReceipt

from .contracts import AuditCheck, AuditReport


class DispatchAuditor:
    def audit_plan(self, plan: DispatchPlan) -> AuditReport:
        sites = [item.site_id for item in plan.adjustments]
        adjustments = sum(
            (item.correction_mw for item in plan.adjustments), Decimal(0)
        )
        expected_delta = (plan.next_mw - plan.baseline_mw).quantize(
            Decimal("0.001")
        )
        checks = (
            AuditCheck(
                "unique_sites",
                len(sites) == len(set(sites)),
                f"{len(sites)} adjustments, {len(set(sites))} unique sites",
            ),
            AuditCheck(
                "ready_scope",
                all(site in plan.ready_sites for site in sites),
                "all changed sites are ready",
            ),
            AuditCheck(
                "no_reapplication",
                not (set(sites) & set(plan.applied_sites)),
                "applied sites are excluded",
            ),
            AuditCheck(
                "commitment_conservation",
                adjustments.quantize(Decimal("0.001")) == expected_delta,
                f"site corrections total {adjustments}, target delta {expected_delta}",
            ),
            AuditCheck(
                "nonnegative_commitment",
                plan.next_mw >= 0,
                f"commitment {plan.next_mw} MW",
            ),
            AuditCheck(
                "held_plan_shape",
                plan.state != "held_atomic"
                or (not plan.adjustments and plan.next_mw == plan.baseline_mw),
                "an atomic hold has no adjustments",
            ),
        )
        return AuditReport(plan.plan_id, checks)

    def audit_handoff(
        self,
        plan: DispatchPlan,
        receipt: HandoffReceipt,
        ledger: DispatchLedger,
    ) -> AuditReport:
        stored_plan = ledger.get_plan(plan.plan_id)
        current = ledger.current_commitment(plan.window_id)
        history = ledger.instructions_for_window(plan.window_id)
        same_instruction = sum(
            item.instruction_id == receipt.instruction_id for item in history
        )
        checks = (
            AuditCheck(
                "plan_identity",
                stored_plan.plan_id == plan.plan_id,
                "persisted plan matches submission",
            ),
            AuditCheck(
                "receipt_plan",
                receipt.plan_id == plan.plan_id,
                "receipt points to the submitted plan",
            ),
            AuditCheck(
                "commitment_match",
                current == plan.next_mw
                if not receipt.replayed
                else any(
                    item.commitment_mw == str(plan.next_mw)
                    and item.instruction_id == receipt.instruction_id
                    for item in history
                ),
                "historical replay matches the original instruction"
                if receipt.replayed
                else f"grid current {current} equals planned {plan.next_mw}",
            ),
            AuditCheck(
                "single_instruction",
                same_instruction == 1,
                f"instruction appears {same_instruction} time(s)",
            ),
            AuditCheck(
                "receipt_commitment",
                Decimal(receipt.commitment_mw) == plan.next_mw,
                "receipt commitment equals plan",
            ),
        )
        return AuditReport(receipt.instruction_id, checks)

    def replay_digest(self, plan: DispatchPlan) -> tuple[str, int]:
        sites = tuple(item.site_id for item in plan.adjustments)
        return ("|".join(sites), len(sites))

    def metrics(self, plan: DispatchPlan) -> dict[str, str | int]:
        delta = plan.next_mw - plan.baseline_mw
        return {
            "window_id": plan.window_id,
            "generation": plan.generation,
            "adjustment_count": len(plan.adjustments),
            "ready_count": len(plan.ready_sites),
            "held_count": len(plan.held_sites),
            "commitment_delta_mw": str(delta),
            "next_mw": str(plan.next_mw),
            "state": plan.state,
            "instruction_expected": plan.issues_instruction,
        }

    def audit_scope(self, plan: DispatchPlan) -> AuditReport:
        changed = {item.site_id for item in plan.adjustments}
        ready = set(plan.ready_sites)
        held = set(plan.held_sites)
        checks = (
            AuditCheck(
                "ready_set_disjoint",
                not (ready & held),
                "a site cannot be both ready and held",
            ),
            AuditCheck(
                "changed_within_ready",
                changed <= ready,
                "all changed sites belong to the ready set",
            ),
            AuditCheck(
                "held_not_changed",
                not (changed & held),
                "held sites do not receive dispatch actions",
            ),
            AuditCheck(
                "empty_scope_shape",
                plan.issues_instruction or not changed,
                "non-dispatchable plans carry no site actions",
            ),
        )
        return AuditReport(plan.plan_id, checks)
