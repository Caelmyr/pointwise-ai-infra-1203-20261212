from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from windmerge.app import WindDispatchApplication
from windmerge.batch_replay import expected_intervals, scenario_rows
from windmerge.forecast_intake import ForecastIntake
from windmerge.grid_handoff import HandoffFailure

from .scenario import (
    REGION_SITES,
    arrival_variants,
    expected_intervals_stressed,
    reduce_pipeline,
    scale_rows,
    stable_fingerprint,
    stressed_rows,
    translate_rows,
)

WINDOW = "north-20261213-0600"
EXPECTED_CORRECTIONS = {
    "alpha": "-2.000",
    "beta": "-4.000",
    "gamma": "-6.000",
}


def _check(name: str, passed: bool, detail: str) -> dict[str, object]:
    return {"name": name, "passed": bool(passed), "detail": detail}


def part_a_invariants() -> list[dict[str, object]]:
    checks: list[dict[str, object]] = []
    expected = expected_intervals_stressed()
    rows = stressed_rows()

    # 1) Arrival order / batch width / resends cannot change the outcome.
    fingerprints = {}
    for label, variant_rows, width in arrival_variants(rows):
        result = reduce_pipeline(variant_rows, expected, batch_width=width)
        fingerprints[label] = stable_fingerprint(result)
    unique = set(fingerprints.values())
    checks.append(
        _check(
            "A1_arrival_order_batching_resend_invariant",
            len(unique) == 1,
            f"{len(fingerprints)} arrival variants share one fingerprint",
        )
    )

    reference = reduce_pipeline(rows, expected, batch_width=7)
    # 2) Healthy stations keep their mandated corrections.
    corrections = reference["corrections"]
    healthy_ok = all(
        corrections.get(site) == value
        for site, value in EXPECTED_CORRECTIONS.items()
    )
    checks.append(
        _check(
            "A2_healthy_corrections_minus_2_4_6",
            healthy_ok,
            f"corrections={corrections}",
        )
    )

    # 3) gamma conflict and epsilon bad row are isolated; delta held missing.
    readiness = reference["readiness"]
    held = set(readiness.held_sites)
    blocked = set(reference["batch"].blocked_sites)
    checks.append(
        _check(
            "A3_gamma_conflict_is_held",
            "gamma" in held and "gamma" in blocked,
            f"held={sorted(held)} blocked={sorted(blocked)}",
        )
    )
    gamma_reasons = dict(
        (item.site_id, item.reasons) for item in readiness.stations
    ).get("gamma", ())
    checks.append(
        _check(
            "A3b_gamma_conflict_reason_explicit",
            "input_conflict" in gamma_reasons,
            f"gamma reasons={gamma_reasons}",
        )
    )
    checks.append(
        _check(
            "A4_epsilon_bad_required_field_is_held",
            "epsilon" in held and "epsilon" in blocked,
            "epsilon row had an unusable mandatory forecast_mw",
        )
    )
    delta_reasons = dict(
        (item.site_id, item.reasons) for item in readiness.stations
    ).get("delta", ())
    checks.append(
        _check(
            "A5_delta_missing_interval_held_not_zero_filled",
            "delta" in held and "missing_intervals" in delta_reasons,
            f"delta reasons={delta_reasons}",
        )
    )

    # 4) Whole-column translation leaves every correction unchanged.
    translated = translate_rows(rows, Decimal("37.5"))
    moved = reduce_pipeline(translated, expected)
    checks.append(
        _check(
            "A6_column_translation_invariant",
            moved["corrections"] == corrections,
            f"translated corrections={moved['corrections']}",
        )
    )

    # 5) Uniform positive scaling scales every correction by the same factor.
    factor = Decimal("2.5")
    scaled = reduce_pipeline(scale_rows(rows, factor), expected)
    scaled_expected = {
        site: str((Decimal(value) * factor).quantize(Decimal("0.001")))
        for site, value in corrections.items()
        if value is not None
    }
    checks.append(
        _check(
            "A7_uniform_scaling_proportional",
            all(scaled["corrections"].get(k) == v for k, v in scaled_expected.items()),
            f"scaled corrections={scaled['corrections']}",
        )
    )

    # 6) Empty input and empty expected windows give locatable failures.
    empty = reduce_pipeline([], expected)
    checks.append(
        _check(
            "A8_empty_input_no_zero_plan",
            not empty["reduction"].stations and not empty["readiness"].fully_ready,
            "empty intake produces no stations and no ready region",
        )
    )
    zero_weight = [dict(item, weight_minutes=0) for item in rows]
    zero_batch = ForecastIntake().process(zero_weight)
    zero_messages = " ".join(item.message for item in zero_batch.problems)
    checks.append(
        _check(
            "A9_zero_weight_rejected",
            "weight_minutes:out_of_range" in zero_messages
            and zero_batch.blocked_sites,
            zero_messages or "every zero-weight row was rejected",
        )
    )

    # 7) Time-zone mixing is reported per site without breaking alignment.
    mixed_rows = stressed_rows(timezone_mix=True)
    mixed = reduce_pipeline(mixed_rows, expected)
    notice_codes = {item.code for item in mixed["batch"].notices}
    checks.append(
        _check(
            "A10_timezone_mix_notice_and_utc_alignment",
            "timezone_style_mixed" in notice_codes
            and mixed["corrections"].get("alpha") == EXPECTED_CORRECTIONS["alpha"],
            f"notices={sorted(notice_codes)}",
        )
    )
    return checks


def _for_window(rows: list[dict[str, Any]], window_id: str) -> list[dict[str, Any]]:
    return [dict(row, window_id=window_id) for row in rows]


def part_b_scoped_flow(app: WindDispatchApplication) -> dict[str, object]:
    window = "scoped-" + WINDOW
    rows = _for_window(stressed_rows(), window)
    expected = expected_intervals_stressed()
    first = app.prepare(
        rows, window, "v1", "scoped", Decimal("100"), expected
    )
    receipt1 = app.submit(first["plan"]["plan_id"])
    state1 = app.state(window)

    complete = _for_window(stressed_rows(delta_complete=True), window)
    # Caller tries to lie about applied sites (claims delta already applied);
    # the history-derived set wins and only delta receives an increment.
    followup = app.prepare(
        complete,
        window,
        "v1",
        "scoped",
        Decimal("94"),
        expected,
        applied_sites=("delta",),
    )
    lie_ignored = "delta" in followup["applied_sites"]["ignored_unverified"]
    delta_only = [item["site_id"] for item in followup["plan"]["adjustments"]]
    receipt2 = app.submit(followup["plan"]["plan_id"])
    replay = app.submit(first["plan"]["plan_id"])
    final = app.state(window)
    checks = [
        _check(
            "B1_scoped_first_round_deploys_only_alpha_beta_to_94",
            [a["site_id"] for a in first["plan"]["adjustments"]]
            == ["alpha", "beta"]
            and first["plan"]["next_mw"] == "94.000"
            and state1["commitment_mw"] == "94.000",
            f"first next={first['plan']['next_mw']}, "
            f"actions={[a['site_id'] for a in first['plan']['adjustments']]}",
        ),
        _check(
            "B2_caller_applied_sites_not_trusted",
            lie_ignored
            and followup["applied_sites"]["sites"] == ["alpha", "beta"],
            f"ignored={followup['applied_sites']['ignored_unverified']}",
        ),
        _check(
            "B3_completion_emits_delta_only_increment",
            delta_only == ["delta"]
            and followup["plan"]["next_mw"] == "91.000",
            f"increment actions={delta_only}",
        ),
        _check(
            "B4_scoped_ends_at_91_with_two_instructions",
            final["commitment_mw"] == "91.000"
            and final["instruction_count"] == 2
            and replay["receipt"]["replayed"],
            f"state={final['commitment_mw']}, count={final['instruction_count']}",
        ),
    ]
    return {
        "checks": checks,
        "first_receipt": receipt1["receipt"],
        "increment_receipt": receipt2["receipt"],
        "final_state": final,
    }


def part_b_atomic_flow(app: WindDispatchApplication) -> dict[str, object]:
    # The atomic end-to-end track uses the clean four-site scenario (no fault
    # injection): it must hold at 100 while delta is short, then issue one
    # complete four-site instruction 100 -> 85 after delta completes.
    window = "atomic-" + WINDOW
    expected = expected_intervals()
    rows = [
        dict(row, window_id=window)
        for row in scenario_rows(delta_complete=False)
    ]
    held = app.prepare(rows, window, "v1", "atomic", Decimal("100"), expected)
    held_state = app.state(window)
    try:
        app.submit(held["plan"]["plan_id"])
        submit_rejected = False
        detail = "held plan was accepted"
    except HandoffFailure as exc:
        submit_rejected = True
        detail = str(exc)
    complete = [
        dict(row, window_id=window)
        for row in scenario_rows(delta_complete=True)
    ]
    full = app.prepare(
        complete, window, "v1", "atomic", Decimal("100"), expected
    )
    receipt = app.submit(full["plan"]["plan_id"])
    final = app.state(window)
    checks = [
        _check(
            "B5_atomic_holds_at_100_without_instruction",
            held["plan"]["next_mw"] == "100.000"
            and held_state["instruction_count"] == 0
            and submit_rejected,
            detail,
        ),
        _check(
            "B6_atomic_single_full_plan_100_to_85",
            {a["site_id"] for a in full["plan"]["adjustments"]}
            == set(REGION_SITES)
            and final["commitment_mw"] == "85.000"
            and final["instruction_count"] == 1,
            f"final={final['commitment_mw']}, count={final['instruction_count']}",
        ),
        _check("B7_atomic_receipt_identity", bool(receipt["receipt"]["instruction_id"]),
               receipt["receipt"]["instruction_id"]),
    ]
    return {"checks": checks, "held_plan": held["plan"], "final_state": final}


def part_c_generation_and_restart(db_path: str | Path) -> tuple[list[dict[str, object]], dict[str, object]]:
    checks: list[dict[str, object]] = []
    window = "rollback-" + WINDOW
    expected = expected_intervals()
    clean_rows = [
        dict(row, window_id=window) for row in scenario_rows()
    ]
    with WindDispatchApplication(db_path) as app:
        app.bootstrap("v0")
        app.ledger.register_version("v1", Decimal("1"), parent="v0", activate=True)
        parents = {item["version"]: item["parent_version"] for item in app.versions()}
        checks.append(
            _check(
                "C1_v1_registered_with_parent_v0",
                parents.get("v1") == "v0",
                f"parents={parents}",
            )
        )
        first = app.prepare(
            clean_rows,
            window,
            "v1",
            "scoped",
            Decimal("100"),
            expected,
        )
        receipt = app.submit(first["plan"]["plan_id"])
        instruction_id = receipt["receipt"]["instruction_id"]
        plan_id = first["plan"]["plan_id"]

        pending_window = window + "-pending"
        pending_rows = [
            dict(row, window_id=pending_window)
            for row in scenario_rows(delta_complete=True)
        ]
        # A second, not-yet-dispatched v1 plan prepared before rollback.
        pending = app.prepare(
            pending_rows,
            pending_window,
            "v1",
            "scoped",
            Decimal("100"),
            expected,
        )
        pending_id = pending["plan"]["plan_id"]

        app.ledger.activate("v0")
        try:
            app.submit(pending_id)
            stale_blocked = False
            stale_detail = "stale plan was accepted"
        except HandoffFailure as exc:
            # StaleGeneration surfaces through the handoff boundary; the
            # message carries the offending generation name.
            stale_blocked = True
            stale_detail = f"stale_generation:{exc}"
        checks.append(
            _check("C2_undispatched_v1_plan_blocked_under_v0", stale_blocked, stale_detail)
        )

        # The already-receipted v1 instruction stays readable under v0.
        historical = app.instruction(instruction_id)
        checks.append(
            _check(
                "C3_receipted_v1_instruction_readable_under_v0",
                historical["instruction_id"] == instruction_id
                and historical["generation"] == "v1",
                f"receipt generation={historical['generation']}",
            )
        )

        app.ledger.activate("v1")
        replay_receipt = app.submit(plan_id)
        checks.append(
            _check(
                "C4_reactivation_returns_original_receipt",
                replay_receipt["receipt"]["instruction_id"] == instruction_id
                and replay_receipt["receipt"]["replayed"],
                f"id={instruction_id}",
            )
        )
        commitment_before_close = app.state(window)["commitment_mw"]
        history_count = app.state(window)["instruction_count"]

    # Restart: reopen the same database file.
    with WindDispatchApplication(db_path) as reopened:
        restored_state = reopened.state(window)
        restored_receipt = reopened.instruction(instruction_id)
        checks.append(
            _check(
                "C5_restart_readback_commitment_plans_receipts",
                restored_state["commitment_mw"] == commitment_before_close
                and restored_state["instruction_count"] == history_count
                and restored_receipt["instruction_id"] == instruction_id
                and reopened.ledger.get_plan(plan_id).plan_id == plan_id,
                f"commitment={restored_state['commitment_mw']}, "
                f"count={restored_state['instruction_count']}",
            )
        )
        evidence = {
            "commitment_before_close": commitment_before_close,
            "restored_state": restored_state,
            "restored_receipt": restored_receipt,
        }
    return checks, evidence


def run_full_acceptance(db_path: str | Path) -> dict[str, object]:
    part_a = part_a_invariants()
    with WindDispatchApplication(":memory:") as app:
        app.bootstrap("v1")
        scoped = part_b_scoped_flow(app)
        atomic = part_b_atomic_flow(app)
    part_c, evidence = part_c_generation_and_restart(db_path)
    all_checks = (
        part_a
        + scoped["checks"]
        + atomic["checks"]
        + part_c
    )
    return {
        "passed": all(item["passed"] for item in all_checks),
        "checks": all_checks,
        "scoped_track": {
            "first_receipt": scoped["first_receipt"],
            "increment_receipt": scoped["increment_receipt"],
            "final_state": scoped["final_state"],
        },
        "atomic_track": atomic["final_state"],
        "restart_evidence": evidence,
    }
