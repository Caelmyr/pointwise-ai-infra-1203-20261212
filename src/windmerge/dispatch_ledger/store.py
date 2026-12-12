from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from windmerge.dispatch_planner import DispatchPlan

from .contracts import (
    LedgerConflict,
    MissingRecord,
    RuleVersion,
    StaleGeneration,
    StoredDispatch,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _instruction_id(plan: DispatchPlan) -> str:
    seed = f"{plan.window_id}|{plan.generation}|{plan.plan_id}".encode()
    return "grid-" + hashlib.sha256(seed).hexdigest()[:20]


class DispatchLedger:
    def __init__(self, database: str | Path = ":memory:") -> None:
        if str(database) != ":memory:":
            Path(database).parent.mkdir(parents=True, exist_ok=True)
        self._guard = threading.RLock()
        self._db = sqlite3.connect(
            str(database), check_same_thread=False, isolation_level=None
        )
        self._db.row_factory = sqlite3.Row
        with self._guard:
            if str(database) != ":memory:":
                self._db.execute("PRAGMA journal_mode = WAL")
            schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
            self._db.executescript(schema)

    def close(self) -> None:
        with self._guard:
            self._db.close()

    def __enter__(self) -> "DispatchLedger":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def register_version(
        self,
        version: str,
        correction_factor: Decimal,
        parent: str | None = None,
        *,
        activate: bool = False,
    ) -> RuleVersion:
        if not version.strip(): raise ValueError("version is required")
        if correction_factor <= 0:
            raise ValueError("correction_factor must be positive")
        with self._guard:
            row = self._db.execute(
                "SELECT * FROM rule_versions WHERE version = ?", (version,)
            ).fetchone()
            if row:
                if Decimal(row["correction_factor"]) != correction_factor:
                    raise LedgerConflict("version reused with another factor")
            else:
                if parent:
                    parent_row = self._db.execute(
                        "SELECT 1 FROM rule_versions WHERE version = ?", (parent,)
                    ).fetchone()
                    if parent_row is None:
                        raise MissingRecord(parent)
                self._db.execute(
                    """
                    INSERT INTO rule_versions
                    (version, correction_factor, parent_version, active, created_at)
                    VALUES (?, ?, ?, 0, ?)
                    """,
                    (version, str(correction_factor), parent, _now()),
                )
            if activate:
                self.activate(version)
            current = self._db.execute(
                "SELECT * FROM rule_versions WHERE version = ?", (version,)
            ).fetchone()
        return self._version(current)

    def activate(self, version: str) -> RuleVersion:
        with self._guard:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute(
                    "SELECT * FROM rule_versions WHERE version = ?", (version,)
                ).fetchone()
                if row is None:
                    raise MissingRecord(version)
                self._db.execute("UPDATE rule_versions SET active = 0 WHERE active = 1")
                self._db.execute(
                    "UPDATE rule_versions SET active = 1 WHERE version = ?", (version,)
                )
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        return self.active_version()

    def active_version(self) -> RuleVersion:
        with self._guard:
            row = self._db.execute(
                "SELECT * FROM rule_versions WHERE active = 1"
            ).fetchone()
        if row is None:
            raise MissingRecord("no active rule version")
        return self._version(row)

    def version(self, name: str) -> RuleVersion:
        with self._guard:
            row = self._db.execute(
                "SELECT * FROM rule_versions WHERE version = ?", (name,)
            ).fetchone()
        if row is None:
            raise MissingRecord(name)
        return self._version(row)

    def ensure_window(self, window_id: str, baseline_mw: Decimal) -> str:
        if baseline_mw < 0: raise ValueError("baseline_mw cannot be negative")
        with self._guard:
            row = self._db.execute(
                "SELECT * FROM grid_windows WHERE window_id = ?", (window_id,)
            ).fetchone()
            if row:
                value = str(Decimal(row["commitment_mw"]))
                if value != str(baseline_mw):
                    raise LedgerConflict("window already has another commitment")
                return value
            version = self.active_version().version
            self._db.execute(
                """
                INSERT INTO grid_windows(window_id, generation, commitment_mw, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (window_id, version, str(baseline_mw), _now()),
            )
            return str(baseline_mw)

    def current_commitment(self, window_id: str) -> Decimal:
        with self._guard:
            row = self._db.execute(
                "SELECT commitment_mw FROM grid_windows WHERE window_id = ?",
                (window_id,),
            ).fetchone()
        if row is None:
            raise MissingRecord(window_id)
        return Decimal(row["commitment_mw"])

    def save_plan(self, plan: DispatchPlan) -> None:
        payload = json.dumps(plan.as_dict(), sort_keys=True, separators=(",", ":"))
        with self._guard:
            row = self._db.execute(
                "SELECT payload FROM dispatch_plans WHERE plan_id = ?",
                (plan.plan_id,),
            ).fetchone()
            if row:
                if row["payload"] != payload:
                    raise LedgerConflict("plan id reused with another payload")
                return
            self._db.execute(
                """
                INSERT INTO dispatch_plans
                (plan_id, window_id, generation, strategy, baseline_mw, next_mw, payload)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan.plan_id,
                    plan.window_id,
                    plan.generation,
                    plan.strategy,
                    str(plan.baseline_mw),
                    str(plan.next_mw),
                    payload,
                ),
            )

    def get_plan(self, plan_id: str) -> DispatchPlan:
        with self._guard:
            row = self._db.execute(
                "SELECT payload FROM dispatch_plans WHERE plan_id = ?", (plan_id,)
            ).fetchone()
        if row is None:
            raise MissingRecord(plan_id)
        return DispatchPlan.from_dict(json.loads(row["payload"]))

    def record_dispatch(self, plan: DispatchPlan) -> tuple[StoredDispatch, bool]:
        if not plan.issues_instruction:
            raise LedgerConflict("plan has no dispatchable instruction")
        with self._guard:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                active = self.active_version().version
                if active != plan.generation:
                    raise StaleGeneration(plan.generation)
                planned = self.get_plan(plan.plan_id)
                if planned != plan:
                    raise LedgerConflict("stored plan does not match submission")
                idempotency_key = f"{plan.window_id}|{plan.generation}|{plan.plan_id}"
                existing = self._db.execute(
                    "SELECT * FROM grid_instructions WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing:
                    self._db.execute("COMMIT")
                    return self._dispatch(existing), False
                current = self.current_commitment(plan.window_id)
                if current != plan.baseline_mw:
                    raise LedgerConflict("plan baseline is not the current commitment")
                instruction_id = _instruction_id(plan)
                payload = json.dumps(
                    plan.as_dict(), sort_keys=True, separators=(",", ":")
                )
                self._db.execute(
                    """
                    INSERT INTO grid_instructions
                    (instruction_id, idempotency_key, plan_id, window_id, generation,
                     baseline_mw, commitment_mw, strategy, payload, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        instruction_id,
                        idempotency_key,
                        plan.plan_id,
                        plan.window_id,
                        plan.generation,
                        str(plan.baseline_mw),
                        str(plan.next_mw),
                        plan.strategy,
                        payload,
                        _now(),
                    ),
                )
                self._db.execute(
                    """
                    UPDATE grid_windows
                    SET generation = ?, commitment_mw = ?, updated_at = ?
                    WHERE window_id = ?
                    """,
                    (plan.generation, str(plan.next_mw), _now(), plan.window_id),
                )
                row = self._db.execute(
                    "SELECT * FROM grid_instructions WHERE instruction_id = ?",
                    (instruction_id,),
                ).fetchone()
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        return self._dispatch(row), True

    def instruction(self, instruction_id: str) -> StoredDispatch:
        with self._guard:
            row = self._db.execute(
                "SELECT * FROM grid_instructions WHERE instruction_id = ?",
                (instruction_id,),
            ).fetchone()
        if row is None:
            raise MissingRecord(instruction_id)
        return self._dispatch(row)

    def instructions_for_window(self, window_id: str) -> tuple[StoredDispatch, ...]:
        with self._guard:
            rows = self._db.execute(
                """
                SELECT * FROM grid_instructions
                WHERE window_id = ? ORDER BY rowid
                """,
                (window_id,),
            ).fetchall()
        return tuple(self._dispatch(row) for row in rows)

    def applied_sites(self, window_id: str) -> tuple[str, ...]:
        """Authoritative set of sites already covered by *issued* instructions.

        Derived from the real grid history, never from caller input. Replaying
        the same plan returns the same instruction row, so a resend cannot add
        a site twice.
        """
        applied: set[str] = set()
        for item in self.instructions_for_window(window_id):
            payload = json.loads(item.payload)
            applied.update(str(adj["site_id"]) for adj in payload["adjustments"])
        return tuple(sorted(applied))

    def list_versions(self) -> tuple[RuleVersion, ...]:
        with self._guard:
            rows = self._db.execute(
                "SELECT * FROM rule_versions ORDER BY rowid"
            ).fetchall()
        return tuple(self._version(row) for row in rows)

    def has_window(self, window_id: str) -> bool:
        with self._guard:
            row = self._db.execute(
                "SELECT 1 FROM grid_windows WHERE window_id = ?", (window_id,)
            ).fetchone()
        return row is not None

    @staticmethod
    def _version(row: sqlite3.Row) -> RuleVersion:
        return RuleVersion(
            row["version"],
            row["correction_factor"],
            row["parent_version"],
            bool(row["active"]),
        )

    @staticmethod
    def _dispatch(row: sqlite3.Row) -> StoredDispatch:
        return StoredDispatch(
            instruction_id=row["instruction_id"],
            idempotency_key=row["idempotency_key"],
            plan_id=row["plan_id"],
            window_id=row["window_id"],
            generation=row["generation"],
            baseline_mw=row["baseline_mw"],
            commitment_mw=row["commitment_mw"],
            strategy=row["strategy"],
            payload=row["payload"],
        )
