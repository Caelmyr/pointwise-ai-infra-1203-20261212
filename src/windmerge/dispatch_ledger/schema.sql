CREATE TABLE IF NOT EXISTS rule_versions (
    version TEXT PRIMARY KEY,
    correction_factor TEXT NOT NULL,
    parent_version TEXT,
    active INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_wind_rule
ON rule_versions(active) WHERE active = 1;
CREATE TABLE IF NOT EXISTS dispatch_plans (
    plan_id TEXT PRIMARY KEY,
    window_id TEXT NOT NULL,
    generation TEXT NOT NULL,
    strategy TEXT NOT NULL,
    baseline_mw TEXT NOT NULL,
    next_mw TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS grid_windows (
    window_id TEXT PRIMARY KEY,
    generation TEXT NOT NULL,
    commitment_mw TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS grid_instructions (
    instruction_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    plan_id TEXT NOT NULL,
    window_id TEXT NOT NULL,
    generation TEXT NOT NULL,
    baseline_mw TEXT NOT NULL,
    commitment_mw TEXT NOT NULL,
    strategy TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);
