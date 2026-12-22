from __future__ import annotations

from datetime import timedelta

from autoburn import demo
from autoburn.clock import Clock
from autoburn.db import DB
from autoburn.scheduler import Scheduler
from autoburn.util import iso, utc_now


def _scheduler(settings):
    db = DB(settings.db_path)
    clock = Clock(db, 1.0)
    return db, clock, Scheduler(db, settings, clock)


def test_first_wave_respects_five_hour_cap(settings):
    demo.setup(settings)
    db, clock, scheduler = _scheduler(settings)
    result = scheduler.run_once()
    assert len(result["executed"]) == 3
    assert all(item["ok"] for item in result["executed"])
    jobs = db.one(
        "SELECT COUNT(*) AS n FROM jobs j JOIN accounts a ON a.id=j.account_id "
        "WHERE a.name='demo-1' AND j.state='done'"
    )["n"]
    assert jobs == 3


def test_reset_stops_and_then_reopens(settings):
    demo.setup(settings)
    db, clock, scheduler = _scheduler(settings)
    scheduler.run_once()
    window = db.one(
        "SELECT w.* FROM windows w JOIN pools p ON p.id=w.pool_id WHERE p.name='demo-main' AND w.kind='5h'"
    )
    reset_at = __import__("autoburn.util", fromlist=["parse_iso"]).parse_iso(window["reset_at"])
    clock.set(reset_at - timedelta(minutes=4))
    scheduler.refresh_usage()
    scheduler._reconcile()
    plan = scheduler.plan()
    decision = next(d for d in plan.decisions if d.account_name == "demo-1")
    assert "pre-reset" in decision.reason
    assert not [c for c in plan.candidates if c.account_id == decision.account_id]

    clock.set(reset_at + timedelta(minutes=1))
    scheduler.run_once()
    jobs = db.one(
        "SELECT COUNT(*) AS n FROM jobs j JOIN accounts a ON a.id=j.account_id "
        "WHERE a.name='demo-1' AND j.state='done'"
    )["n"]
    assert jobs == 6


def test_stale_readings_pause_dispatch(settings):
    demo.setup(settings)
    db, clock, scheduler = _scheduler(settings)
    clock.advance(3 * 3600)
    plan = scheduler.plan()
    decision = next(d for d in plan.decisions if d.account_name == "demo-1")
    assert decision.state == "blocked"
    assert "stale" in decision.reason
    assert not [c for c in plan.candidates if c.account_id == decision.account_id]


def test_conflicting_shared_pool_readings_block(settings):
    demo.setup(settings)
    db, clock, scheduler = _scheduler(settings)
    window = db.one(
        "SELECT w.* FROM windows w JOIN pools p ON p.id=w.pool_id WHERE p.name='demo-shared'"
    )
    accounts = db.q("SELECT * FROM accounts WHERE pool_id = ? ORDER BY id", (int(window["pool_id"]),))
    now = clock.now()
    for account, remaining in zip(accounts, (18.0, 10.0)):
        db.save(
            "INSERT INTO usage_snapshots(account_id, pool_id, window_id, ts, used, remaining, "
            "limit_amount, unit, source, precision, reset_at) VALUES (?, ?, ?, ?, ?, ?, 40, 'credits', "
            "'simulator', 'provider', ?)",
            (
                int(account["id"]),
                int(window["pool_id"]),
                int(window["id"]),
                iso(now),
                40 - remaining,
                remaining,
                window["reset_at"],
            ),
        )
    plan = scheduler.plan()
    decision = next(d for d in plan.decisions if d.account_name == "demo-shared-a")
    assert decision.state == "blocked"
    assert "conflicting" in decision.reason


def test_paid_fallback_confirmation_blocks_real_provider(settings):
    demo.setup(settings)
    db, clock, scheduler = _scheduler(settings)
    pool_id = int(db.one("SELECT id FROM pools WHERE name='demo-main'")["id"])
    window_id = int(db.one("SELECT id FROM windows WHERE pool_id=? AND kind='monthly'", (pool_id,))["id"])
    account_id = db.save(
        "INSERT INTO accounts(name, provider, harness, model, pool_id, enabled, opt_in, "
        "subscription_only, paid_fallback_disabled, home_dir, models_json, created_at) "
        "VALUES ('real-opencode', 'opencode', 'opencode', 'm', ?, 1, 1, 1, 0, '/tmp', '[]', ?)",
        (pool_id, iso(clock.now())),
    )
    db.save(
        "INSERT INTO usage_snapshots(account_id, pool_id, window_id, ts, used, remaining, "
        "limit_amount, unit, source, precision, reset_at) VALUES (?, ?, ?, ?, 0, 100, 100, 'percent', "
        "'manual', 'manual', ?)",
        (account_id, pool_id, window_id, iso(clock.now()), iso(clock.now() + timedelta(days=1))),
    )
    plan = scheduler.plan()
    decision = next(d for d in plan.decisions if d.account_name == "real-opencode")
    assert decision.state == "blocked"
    assert "paid fallback" in decision.reason


def test_duplicate_reservation_cannot_dispatch_twice(settings):
    demo.setup(settings)
    db, clock, scheduler = _scheduler(settings)
    plan = scheduler.plan(max_candidates=1)
    candidate = plan.candidates[0]
    first = scheduler._reserve(candidate)
    second = scheduler._reserve(candidate)
    assert first is not None
    assert second is None
    count = db.one("SELECT COUNT(*) AS n FROM jobs WHERE dedupe_key = ?", (candidate.dedupe,))["n"]
    assert count == 1


def test_delayed_debit_stays_reserved_until_observed(settings):
    demo.setup(settings)
    db, clock, scheduler = _scheduler(settings)
    account = db.one("SELECT * FROM accounts WHERE name='demo-2'")
    window = db.one(
        "SELECT * FROM windows WHERE pool_id=? AND kind='monthly'", (int(account["pool_id"]),)
    )
    baseline = db.one(
        "SELECT * FROM usage_snapshots WHERE window_id=? ORDER BY id DESC LIMIT 1", (int(window["id"]),)
    )
    repo = db.one("SELECT * FROM repos WHERE slug='demo/other'")
    job_id = db.save(
        "INSERT INTO jobs(repo_id, account_id, pool_id, state, sha, scope, prompt_name, prompt_version, "
        "dedupe_key, estimated_cost_json, created_at, finished_at) VALUES (?, ?, ?, 'done', 'x', "
        "'s', 'p', 1, 'delayed', '{\"monthly\": 2}', ?, ?)",
        (int(repo["id"]), int(account["id"]), int(account["pool_id"]), iso(clock.now()), iso(clock.now())),
    )
    reservation_id = db.save(
        "INSERT INTO reservations(job_id, window_id, amount, unit, state, created_at, baseline_snapshot_id) "
        "VALUES (?, ?, 2, 'credits', 'held', ?, ?)",
        (job_id, int(window["id"]), iso(clock.now()), int(baseline["id"])),
    )
    db.save(
        "INSERT INTO usage_snapshots(account_id, pool_id, window_id, ts, used, remaining, limit_amount, "
        "unit, source, precision, reset_at) VALUES (?, ?, ?, ?, 60, 40, 100, 'credits', 'manual', "
        "'manual', ?)",
        (int(account["id"]), int(account["pool_id"]), int(window["id"]), iso(clock.now()), window["reset_at"]),
    )
    scheduler._reconcile()
    held = db.one("SELECT state FROM reservations WHERE id=?", (reservation_id,))["state"]
    assert held == "held"

    db.save(
        "INSERT INTO usage_snapshots(account_id, pool_id, window_id, ts, used, remaining, limit_amount, "
        "unit, source, precision, reset_at) VALUES (?, ?, ?, ?, 62, 38, 100, 'credits', 'manual', "
        "'manual', ?)",
        (int(account["id"]), int(account["pool_id"]), int(window["id"]), iso(clock.now()), window["reset_at"]),
    )
    scheduler._reconcile()
    state = db.one("SELECT state FROM reservations WHERE id=?", (reservation_id,))["state"]
    assert state == "consumed"


def test_dry_run_never_reserves(settings):
    demo.setup(settings)
    db, clock, scheduler = _scheduler(settings)
    scheduler.set_dry_run(True)
    before = db.one("SELECT COUNT(*) AS n FROM jobs")["n"]
    result = scheduler.run_once()
    after = db.one("SELECT COUNT(*) AS n FROM jobs")["n"]
    assert result["executed"] == []
    assert before == after
    assert any("dry-run" in note for note in result["plan"]["notes"])


def test_empty_backlog_does_no_work(settings):
    demo.setup(settings)
    db, clock, scheduler = _scheduler(settings)
    db.save("UPDATE tasks SET state='done'")
    result = scheduler.run_once()
    assert result["executed"] == []


def test_recovery_blocks_blind_rerun_and_resume_is_explicit(settings):
    demo.setup(settings)
    db, clock, scheduler = _scheduler(settings)
    account = db.one("SELECT * FROM accounts WHERE name='demo-2'")
    repo = db.one("SELECT * FROM repos WHERE slug='demo/other'")
    window = db.one("SELECT * FROM windows WHERE pool_id=? AND kind='monthly'", (int(account["pool_id"]),))
    prompt = db.one("SELECT * FROM prompts WHERE name='review-regressions' ORDER BY version DESC LIMIT 1")
    task_id = db.save(
        "INSERT INTO tasks(repo_id, kind, title, prompt_id, priority, state, created_at, updated_at) "
        "VALUES (?, 'explicit', 'interrupt', ?, 5, 'open', ?, ?)",
        (int(repo["id"]), int(prompt["id"]), iso(clock.now()), iso(clock.now())),
    )
    from autoburn.util import sha256_text

    head_sha, _ = scheduler._resolve(repo)
    assert head_sha
    scope = f"since:root:task:{task_id}"
    dedupe = sha256_text(f"{int(repo['id'])}|{head_sha}|{scope}|review-regressions|{int(prompt['version'])}")
    job_id = db.save(
        "INSERT INTO jobs(repo_id, task_id, account_id, pool_id, state, sha, scope, prompt_name, "
        "prompt_version, dedupe_key, estimated_cost_json, started_at, created_at) VALUES "
        "(?, ?, ?, ?, 'running', ?, ?, 'review-regressions', ?, ?, '{\"monthly\": 2}', ?, ?)",
        (
            int(repo["id"]),
            task_id,
            int(account["id"]),
            int(account["pool_id"]),
            head_sha,
            scope,
            int(prompt["version"]),
            dedupe,
            iso(clock.now()),
            iso(clock.now()),
        ),
    )
    db.save(
        "INSERT INTO reservations(job_id, window_id, amount, unit, state, created_at) "
        "VALUES (?, ?, 2, 'credits', 'held', ?)",
        (job_id, int(window["id"]), iso(clock.now())),
    )
    assert scheduler.recover_interrupted() == 1
    assert db.one("SELECT state FROM jobs WHERE id=?", (job_id,))["state"] == "interrupted"
    plan = scheduler.plan()
    assert not [c for c in plan.candidates if c.task_id == task_id]
    ok, _ = scheduler.resume_job(job_id)
    assert ok
    scheduler.run_once()
    assert db.one("SELECT state FROM jobs WHERE id=?", (job_id,))["state"] == "done"


def test_usage_reader_can_create_missing_windows(settings, db, monkeypatch):
    from autoburn.providers.base import UsageMeter
    from autoburn.scheduler import Scheduler

    pool_id = db.save(
        "INSERT INTO pools(name, provider, created_at) VALUES ('omp-pool', 'omp', ?)",
        (iso(utc_now()),),
    )
    db.save(
        "INSERT INTO accounts(name, provider, harness, model, pool_id, enabled, opt_in, "
        "paid_fallback_disabled, home_dir, models_json, created_at) VALUES "
        "('omp-test', 'omp', 'omp', 'zai/glm-5.3-flash', ?, 1, 1, 1, '/tmp', '[]', ?)",
        (pool_id, iso(utc_now())),
    )

    class FakeProvider:
        name = "omp"
        supports_usage = True
        usage_note = "test"

        def read_usage(self, *args, **kwargs):
            return [
                UsageMeter(
                    kind="weekly",
                    unit="credits",
                    used=1,
                    remaining=9,
                    limit=10,
                    reset_at=None,
                )
            ]

    monkeypatch.setattr("autoburn.scheduler.get_provider", lambda name: FakeProvider())
    scheduler = Scheduler(db, settings)
    errors = scheduler.refresh_usage()
    assert errors == []
    window = db.one("SELECT * FROM windows WHERE pool_id = ? AND kind = 'weekly'", (pool_id,))
    assert window is not None and float(window["limit_amount"]) == 10.0
