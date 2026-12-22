-- Initial schema. SQLite, WAL, one process writes at a time (scheduler),
-- API reads use independent connections.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pools (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL,
    notes TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL,
    harness TEXT NOT NULL,
    model TEXT NOT NULL,
    pool_id INTEGER NOT NULL REFERENCES pools(id),
    enabled INTEGER NOT NULL DEFAULT 0,
    opt_in INTEGER NOT NULL DEFAULT 0,
    subscription_only INTEGER NOT NULL DEFAULT 1,
    paid_fallback_disabled INTEGER NOT NULL DEFAULT 0,
    key_ref TEXT,
    home_dir TEXT,
    models_json TEXT NOT NULL DEFAULT '[]',
    exec_template TEXT,
    trusted_tools INTEGER NOT NULL DEFAULT 0,
    paused INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_usage_ts TEXT,
    last_usage_status TEXT,
    last_usage_error TEXT
);

CREATE TABLE IF NOT EXISTS windows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pool_id INTEGER NOT NULL REFERENCES pools(id),
    kind TEXT NOT NULL,
    unit TEXT NOT NULL,
    limit_amount REAL,
    reset_at TEXT,
    reset_interval_seconds INTEGER,
    default_job_cost REAL,
    default_duration_minutes REAL,
    reserve_amount REAL,
    forecast_override REAL,
    created_at TEXT NOT NULL,
    UNIQUE (pool_id, kind)
);

CREATE TABLE IF NOT EXISTS usage_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER REFERENCES accounts(id),
    pool_id INTEGER NOT NULL REFERENCES pools(id),
    window_id INTEGER NOT NULL REFERENCES windows(id),
    ts TEXT NOT NULL,
    used REAL,
    remaining REAL,
    limit_amount REAL,
    unit TEXT NOT NULL,
    source TEXT NOT NULL,
    precision TEXT NOT NULL DEFAULT 'unknown',
    reset_at TEXT,
    raw_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_snapshots_window_ts ON usage_snapshots(window_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_snapshots_account_ts ON usage_snapshots(account_id, ts DESC);

CREATE TABLE IF NOT EXISTS repos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    default_ref TEXT NOT NULL DEFAULT 'main',
    local_path TEXT,
    read_only INTEGER NOT NULL DEFAULT 1,
    checks_json TEXT NOT NULL DEFAULT '[]',
    prompts_json TEXT NOT NULL DEFAULT '[]',
    last_reviewed_sha TEXT,
    last_dispatch_at TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS repo_accounts (
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    model TEXT,
    PRIMARY KEY (repo_id, account_id)
);

CREATE TABLE IF NOT EXISTS prompts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    version INTEGER NOT NULL,
    body TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (name, version)
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT,
    prompt_id INTEGER REFERENCES prompts(id),
    priority INTEGER NOT NULL DEFAULT 5,
    state TEXT NOT NULL DEFAULT 'open',
    dedupe_key TEXT,
    issue_number INTEGER,
    force INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_state_priority ON tasks(state, priority);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    task_id INTEGER REFERENCES tasks(id),
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    pool_id INTEGER NOT NULL REFERENCES pools(id),
    state TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 5,
    sha TEXT,
    scope TEXT,
    prompt_name TEXT,
    prompt_version INTEGER,
    dedupe_key TEXT,
    estimated_cost_json TEXT,
    estimated_minutes REAL,
    started_at TEXT,
    finished_at TEXT,
    error TEXT,
    findings_count INTEGER NOT NULL DEFAULT 0,
    usage_delta_json TEXT,
    created_at TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_jobs_state ON jobs(state);
CREATE INDEX IF NOT EXISTS idx_jobs_pool_state ON jobs(pool_id, state);
CREATE INDEX IF NOT EXISTS idx_jobs_dedupe ON jobs(dedupe_key);

CREATE TABLE IF NOT EXISTS reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    window_id INTEGER NOT NULL REFERENCES windows(id),
    amount REAL NOT NULL,
    unit TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'held',
    created_at TEXT NOT NULL,
    reconciled_at TEXT,
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_reservations_window_state ON reservations(window_id, state);
CREATE INDEX IF NOT EXISTS idx_reservations_job ON reservations(job_id);

CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    file TEXT,
    line INTEGER,
    title TEXT NOT NULL,
    impact TEXT,
    evidence TEXT,
    regression_test TEXT,
    severity TEXT,
    state TEXT NOT NULL DEFAULT 'open',
    dedupe_hash TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_findings_state ON findings(state);
CREATE INDEX IF NOT EXISTS idx_findings_dedupe ON findings(dedupe_hash);

CREATE TABLE IF NOT EXISTS artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    sha256 TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS commit_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    sha TEXT NOT NULL,
    scope TEXT NOT NULL,
    prompt_name TEXT NOT NULL,
    prompt_version INTEGER NOT NULL,
    job_id INTEGER,
    created_at TEXT NOT NULL,
    UNIQUE (repo_id, sha, scope, prompt_name, prompt_version)
);

CREATE TABLE IF NOT EXISTS job_stats (
    scope_key TEXT PRIMARY KEY,
    window_kind TEXT NOT NULL,
    unit TEXT NOT NULL,
    cost_mean REAL NOT NULL,
    duration_mean REAL NOT NULL,
    samples INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts DESC);

CREATE TABLE IF NOT EXISTS sim_state (
    window_id INTEGER PRIMARY KEY REFERENCES windows(id),
    used REAL NOT NULL DEFAULT 0,
    limit_amount REAL,
    reset_at TEXT,
    last_ts TEXT,
    interactive_per_hour REAL NOT NULL DEFAULT 0
);
