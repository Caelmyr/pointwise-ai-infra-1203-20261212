from __future__ import annotations

from windmerge.dispatch_ledger import (
    DispatchLedger,
    LedgerConflict,
    MissingRecord,
    StaleGeneration,
)
from windmerge.dispatch_planner import DispatchPlan

from .contracts import (
    GridState,
    HandoffFailure,
    HandoffReceipt,
    SubmissionDecision,
)


class GridHandoff:
    def __init__(self, ledger: DispatchLedger) -> None:
        self.ledger = ledger

    def submit(self, plan: DispatchPlan) -> HandoffReceipt:
        if not plan.issues_instruction:
            raise HandoffFailure(f"plan state {plan.state} cannot be dispatched")
        try:
            stored, created = self.ledger.record_dispatch(plan)
        except StaleGeneration as exc:
            raise HandoffFailure(f"stale_generation:{exc}") from exc
        except LedgerConflict as exc:
            raise HandoffFailure(f"ledger_conflict:{exc}") from exc
        return HandoffReceipt(
            instruction_id=stored.instruction_id,
            plan_id=stored.plan_id,
            window_id=stored.window_id,
            generation=stored.generation,
            baseline_mw=stored.baseline_mw,
            commitment_mw=stored.commitment_mw,
            strategy=stored.strategy,
            replayed=not created,
        )

    def submit_saved(self, plan_id: str) -> HandoffReceipt:
        plan = self.ledger.get_plan(plan_id)
        return self.submit(plan)

    def read(self, instruction_id: str) -> HandoffReceipt:
        stored = self.ledger.instruction(instruction_id)
        return HandoffReceipt(
            stored.instruction_id,
            stored.plan_id,
            stored.window_id,
            stored.generation,
            stored.baseline_mw,
            stored.commitment_mw,
            stored.strategy,
            False,
        )

    def state(self, window_id: str) -> GridState:
        commitment = self.ledger.current_commitment(window_id)
        instructions = self.ledger.instructions_for_window(window_id)
        return GridState(window_id, str(commitment), len(instructions))

    def history(self, window_id: str) -> tuple[HandoffReceipt, ...]:
        return tuple(
            HandoffReceipt(
                item.instruction_id,
                item.plan_id,
                item.window_id,
                item.generation,
                item.baseline_mw,
                item.commitment_mw,
                item.strategy,
                False,
            )
            for item in self.ledger.instructions_for_window(window_id)
        )

    def inspect_submission(self, plan: DispatchPlan) -> SubmissionDecision:
        if not plan.issues_instruction:
            return SubmissionDecision(
                False, "not_dispatchable", f"plan state is {plan.state}"
            )
        try:
            active = self.ledger.active_version().version
            stored = self.ledger.get_plan(plan.plan_id)
            current = self.ledger.current_commitment(plan.window_id)
        except Exception as exc:
            return SubmissionDecision(False, "missing_record", str(exc))
        if stored != plan:
            return SubmissionDecision(
                False, "plan_mismatch", "submitted plan differs from persisted plan"
            )
        if active != plan.generation:
            return SubmissionDecision(
                False, "stale_generation", f"active generation is {active}"
            )
        existing = self.ledger.instructions_for_window(plan.window_id)
        if any(item.plan_id == plan.plan_id for item in existing):
            return SubmissionDecision(
                True, "replay", "this plan already has a grid receipt"
            )
        if current != plan.baseline_mw:
            return SubmissionDecision(
                False, "baseline_mismatch", f"grid is at {current} MW"
            )
        return SubmissionDecision(True, "new_instruction", "plan can be submitted")

    def submit_checked(self, plan: DispatchPlan) -> HandoffReceipt:
        decision = self.inspect_submission(plan)
        if not decision.allowed:
            raise HandoffFailure(decision.code)
        return self.submit(plan)

    def receipt_exists(self, plan: DispatchPlan) -> bool:
        return any(
            item.plan_id == plan.plan_id
            for item in self.ledger.instructions_for_window(plan.window_id)
        )

    def replayable(self, plan: DispatchPlan) -> bool:
        return self.receipt_exists(plan)

    def generation_active(self, plan: DispatchPlan) -> bool:
        try:
            return self.ledger.active_version().version == plan.generation
        except MissingRecord:
            return False
