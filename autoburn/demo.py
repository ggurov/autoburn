"""Credential-free demo: local Git fixture, simulator providers, virtual clock."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import bootstrap, queueing
from .accounting import headroom_of, jobs_that_fit, latest_safe_start
from .clock import Clock
from .config import Settings
from .db import DB
from .scheduler import Scheduler
from .util import ensure_dir, iso, parse_iso, sha256_text, utc_now

DEMO_NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
MONTHLY_RESET = datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc)
FIVE_H_RESET = datetime(2026, 12, 22, 18, 0, tzinfo=timezone.utc)


def _db(settings: Settings) -> DB:
    settings.ensure_dirs()
    return DB(settings.db_path)


def _demo_ids(db: DB) -> dict:
    account_rows = db.q("SELECT id, name FROM accounts WHERE name LIKE 'demo-%'")
    account_ids = {int(r["id"]) for r in account_rows}
    repo_rows = db.q("SELECT id, slug FROM repos WHERE slug LIKE 'demo/%'")
    repo_ids = {int(r["id"]) for r in repo_rows}
    return {"accounts": account_ids, "repos": repo_ids}


def _clear_demo(db: DB) -> None:
    ids = _demo_ids(db)
    accounts = ids["accounts"] or {-1}
    repos = ids["repos"] or {-1}
    placeholders_a = ",".join("?" for _ in accounts)
    placeholders_r = ",".join("?" for _ in repos)
    for table, column in (
        ("findings", "repo_id"),
    ):
        db.save(f"DELETE FROM {table} WHERE {column} IN ({placeholders_r})", tuple(repos))
    db.save(
        f"DELETE FROM artifacts WHERE job_id IN (SELECT id FROM jobs WHERE repo_id IN ({placeholders_r}))",
        tuple(repos),
    )
    db.save(f"DELETE FROM reservations WHERE job_id IN (SELECT id FROM jobs WHERE repo_id IN ({placeholders_r}))", tuple(repos))
    db.save(f"DELETE FROM jobs WHERE repo_id IN ({placeholders_r})", tuple(repos))
    db.save(f"DELETE FROM commit_reviews WHERE repo_id IN ({placeholders_r})", tuple(repos))
    db.save(f"DELETE FROM tasks WHERE repo_id IN ({placeholders_r})", tuple(repos))
    db.save(f"DELETE FROM repo_accounts WHERE repo_id IN ({placeholders_r})", tuple(repos))
    db.save(f"DELETE FROM repos WHERE id IN ({placeholders_r})", tuple(repos))
    db.save(
        f"DELETE FROM sim_state WHERE window_id IN (SELECT id FROM windows WHERE pool_id IN "
        f"(SELECT id FROM pools WHERE name LIKE 'demo-%'))"
    )
    db.save(f"DELETE FROM usage_snapshots WHERE account_id IN ({placeholders_a})", tuple(accounts))
    db.save(f"DELETE FROM windows WHERE pool_id IN (SELECT id FROM pools WHERE name LIKE 'demo-%')")
    db.save(f"DELETE FROM accounts WHERE id IN ({placeholders_a})", tuple(accounts))
    db.save("DELETE FROM pools WHERE name LIKE 'demo-%'")


def _git(cwd: Path, *args: str) -> str:
    env = {
        "HOME": str(cwd.parent),
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    proc = subprocess.run(
        ["git", "-c", "user.name=autoburn demo", "-c", "user.email=demo@example.invalid", *args],
        cwd=str(cwd),
        env=env,
        text=True,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout.strip()


def make_fixture(settings: Settings) -> Path:
    root = ensure_dir(settings.data_dir / "demo", 0o700)
    repo = root / "fixture-repo"
    if (repo / ".git").exists():
        return repo
    if repo.exists():
        shutil.rmtree(repo)
    repo.mkdir(parents=True)
    (repo / "parser.py").write_text(
        "# AUTOBURN-FIXTURE-BUG: parse_port accepts out-of-range ports\n"
        "def parse_port(text):\n"
        "    port = int(text)\n"
        "    return port\n",
        encoding="utf-8",
    )
    (repo / "tests").mkdir()
    (repo / "tests" / "test_parser.py").write_text(
        "import unittest\n"
        "from parser import parse_port\n\n\n"
        "class ParserTest(unittest.TestCase):\n"
        "    def test_parses_ephemeral_port(self):\n"
        "        self.assertEqual(parse_port(\"8080\"), 8080)\n",
        encoding="utf-8",
    )
    (repo / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "README.md").write_text(
        "# demo fixture\n\nA tiny local repository used by the autoburn demo.\n",
        encoding="utf-8",
    )
    _git(repo, "init", "-b", "main")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "fixture: initial")
    return repo


def _insert_account(db: DB, settings: Settings, name: str, pool_id: int) -> int:
    home = ensure_dir(settings.account_home(name), 0o700)
    return db.save(
        "INSERT INTO accounts(name, provider, harness, model, pool_id, enabled, opt_in, "
        "subscription_only, paid_fallback_disabled, key_ref, home_dir, models_json, created_at) "
        "VALUES (?, 'simulator', 'simulator', 'sim-1', ?, 1, 1, 1, 1, NULL, ?, '[\"sim-1\"]', ?)",
        (name, pool_id, str(home), iso(utc_now())),
    )


def _insert_pool(db: DB, name: str) -> int:
    return db.save(
        "INSERT INTO pools(name, provider, notes, created_at) VALUES (?, 'simulator', 'demo', ?)",
        (name, iso(utc_now())),
    )


def _insert_window(
    db: DB,
    pool_id: int,
    kind: str,
    limit: float,
    reset_at: datetime,
    interval_hours: float,
    *,
    cost: float = 2.0,
    reserve: float | None = None,
    forecast: float | None = None,
) -> int:
    return db.save(
        "INSERT INTO windows(pool_id, kind, unit, limit_amount, reset_at, reset_interval_seconds, "
        "default_job_cost, default_duration_minutes, reserve_amount, forecast_override, created_at) "
        "VALUES (?, ?, 'credits', ?, ?, ?, ?, 15, ?, ?, ?)",
        (
            pool_id,
            kind,
            limit,
            iso(reset_at),
            int(interval_hours * 3600),
            cost,
            reserve,
            forecast,
            iso(utc_now()),
        ),
    )


def _insert_sim(db: DB, window_id: int, used: float, limit: float, reset_at: datetime) -> None:
    db.save(
        "INSERT OR REPLACE INTO sim_state(window_id, used, limit_amount, reset_at, last_ts, "
        "interactive_per_hour) VALUES (?, ?, ?, ?, ?, 0)",
        (window_id, used, limit, iso(reset_at), iso(DEMO_NOW)),
    )


def _insert_repo(db: DB, slug: str, fixture: Path, accounts: list[int], checks: list[str]) -> int:
    repo_id = db.save(
        "INSERT INTO repos(slug, default_ref, local_path, read_only, checks_json, prompts_json, "
        "created_at) VALUES (?, 'main', ?, 1, ?, '[]', ?)",
        (slug, str(fixture), json.dumps(checks), iso(utc_now())),
    )
    for account_id in accounts:
        db.save(
            "INSERT INTO repo_accounts(repo_id, account_id, model) VALUES (?, ?, 'sim-1')",
            (repo_id, account_id),
        )
    return repo_id


def _add_tasks(db: DB, repo_id: int, count: int, title: str, prompt_id: int | None) -> None:
    for index in range(count):
        queueing.add_task(
            db,
            repo_id,
            kind="explicit",
            title=f"{title} #{index + 1}",
            body="Simulated review task.",
            prompt_id=prompt_id,
            priority=5,
        )


def setup(settings: Settings) -> dict:
    settings.ensure_dirs()
    bootstrap.init_install(settings, quiet=True)
    db = _db(settings)
    _clear_demo(db)
    fixture = make_fixture(settings)
    sha = _git(fixture, "rev-parse", "HEAD")
    clock = Clock(db, 1.0)
    clock.set_scale(1.0)
    clock.set(DEMO_NOW)

    main_pool = _insert_pool(db, "demo-main")
    other_pool = _insert_pool(db, "demo-other")
    shared_pool = _insert_pool(db, "demo-shared")
    spike_pool = _insert_pool(db, "demo-spike")
    demo1 = _insert_account(db, settings, "demo-1", main_pool)
    demo2 = _insert_account(db, settings, "demo-2", other_pool)
    shared_a = _insert_account(db, settings, "demo-shared-a", shared_pool)
    shared_b = _insert_account(db, settings, "demo-shared-b", shared_pool)
    spike = _insert_account(db, settings, "demo-spike-1", spike_pool)

    main_monthly = _insert_window(db, main_pool, "monthly", 100, MONTHLY_RESET, 720, reserve=5, forecast=23)
    main_5h = _insert_window(db, main_pool, "5h", 20, FIVE_H_RESET, 5, reserve=0, forecast=0)
    other_monthly = _insert_window(db, other_pool, "monthly", 100, MONTHLY_RESET, 720, reserve=5, forecast=12)
    shared_monthly = _insert_window(db, shared_pool, "monthly", 40, MONTHLY_RESET, 720, reserve=0, forecast=0)
    spike_monthly = _insert_window(db, spike_pool, "monthly", 40, MONTHLY_RESET, 720, reserve=2, forecast=0)
    _insert_sim(db, main_monthly, 60, 100, MONTHLY_RESET)
    _insert_sim(db, main_5h, 14, 20, FIVE_H_RESET)
    _insert_sim(db, other_monthly, 60, 100, MONTHLY_RESET)
    _insert_sim(db, shared_monthly, 20, 40, MONTHLY_RESET)
    _insert_sim(db, spike_monthly, 10, 40, MONTHLY_RESET)

    checks = ["python -m unittest discover -q"]
    main_repo = _insert_repo(db, "demo/main", fixture, [demo1], checks)
    other_repo = _insert_repo(db, "demo/other", fixture, [demo2], checks)
    shared_repo = _insert_repo(db, "demo/shared", fixture, [shared_a, shared_b], checks)
    spike_repo = _insert_repo(db, "demo/spike", fixture, [spike], checks)

    prompt = queueing.latest_prompt(db, "review-regressions")
    _add_tasks(db, main_repo, 10, "review main", int(prompt["id"]) if prompt else None)
    scheduler = Scheduler(db, settings, clock)
    scheduler.refresh_usage()
    return {
        "fixture": str(fixture),
        "sha": sha,
        "repos": {
            "main": main_repo,
            "other": other_repo,
            "shared": shared_repo,
            "spike": spike_repo,
        },
        "accounts": {
            "demo-1": demo1,
            "demo-2": demo2,
            "demo-shared-a": shared_a,
            "demo-shared-b": shared_b,
            "demo-spike-1": spike,
        },
        "pools": {
            "main": main_pool,
            "other": other_pool,
            "shared": shared_pool,
            "spike": spike_pool,
        },
    }


class Recorder:
    def __init__(self, verbose: bool = True):
        self.results: list[tuple[str, bool, str]] = []
        self.verbose = verbose

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        self.results.append((name, bool(ok), detail))
        if self.verbose:
            print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

    @property
    def failed(self) -> int:
        return sum(1 for _, ok, _ in self.results if not ok)


def _latest_remaining(db: DB, account_id: int, kind: str) -> float | None:
    row = db.one(
        "SELECT s.remaining FROM usage_snapshots s JOIN windows w ON w.id = s.window_id "
        "WHERE s.account_id = ? AND w.kind = ? ORDER BY s.id DESC LIMIT 1",
        (account_id, kind),
    )
    return float(row["remaining"]) if row and row["remaining"] is not None else None


def _plan_for(plan, account_name: str):
    return next((d for d in plan.decisions if d.account_name == account_name), None)


def _candidates_for(plan, account_name: str) -> list:
    ids = {d.account_id for d in plan.decisions if d.account_name == account_name}
    return [c for c in plan.candidates if c.account_id in ids]


def run(settings: Settings, verbose: bool = True) -> int:
    setup(settings)
    db = _db(settings)
    clock = Clock(db, 1.0)
    clock.set_scale(1.0)
    clock.set(DEMO_NOW)
    scheduler = Scheduler(db, settings, clock)
    rec = Recorder(verbose)
    prompt = queueing.latest_prompt(db, "review-regressions")

    # 1. The stated scheduler case, computed in isolation.
    available = headroom_of(40, 12, 5, 3)
    first_wave = min(jobs_that_fit(available, 2), jobs_that_fit(6, 2))
    wasted = max(0.0, available - (first_wave * 2 + jobs_that_fit(6, 2) * 2))
    start_by = latest_safe_start(FIVE_H_RESET, 4, 15, 1, 10)
    rec.check(
        "scheduler case: 40 - 12 - 5 - 3 = 20 available, 6-credit cap = 3 jobs now",
        abs(available - 20) < 1e-9 and first_wave == 3,
        f"available={available}, first_wave={first_wave}, remaining jobs={10 - first_wave}",
    )
    rec.check(
        "scheduler case: 8 of 20 credits stay unused if only 6 more credits fit",
        abs(wasted - 8) < 1e-9,
        f"wasted={wasted}",
    )
    rec.check(
        "latest safe start for 4 x 15 min jobs before 18:00 UTC is 16:50 UTC",
        start_by is not None and start_by.strftime("%H:%M") == "16:50",
        start_by.strftime("%Y-%m-%d %H:%M UTC") if start_by else "none",
    )

    # 2. Execute the first wave; the 5-hour cap allows exactly three 2-credit jobs.
    result = scheduler.run_once()
    main_jobs = db.one(
        "SELECT COUNT(*) AS n FROM jobs j JOIN accounts a ON a.id = j.account_id "
        "WHERE a.name = 'demo-1' AND j.state = 'done'"
    )["n"]
    rec.check(
        "first wave runs three jobs under the 5-hour cap",
        main_jobs == 3,
        f"jobs={main_jobs}, tick executed={len(result['executed'])}",
    )
    demo1 = db.one("SELECT * FROM accounts WHERE name = 'demo-1'")
    rec.check(
        "monthly remaining decreases once per job, not per window",
        _latest_remaining(db, int(demo1["id"]), "monthly") == 34,
        f"remaining={_latest_remaining(db, int(demo1['id']), 'monthly')} (expected 34)",
    )

    # 3. Stop before the reset; then a fresh reading after reset reopens work.
    clock.set(FIVE_H_RESET - timedelta(minutes=4))
    scheduler.refresh_usage()
    scheduler._reconcile()
    plan = scheduler.plan()
    decision = _plan_for(plan, "demo-1")
    rec.check(
        "scheduler stops inside the pre-reset margin and waits for a fresh reading",
        decision is not None and "pre-reset" in decision.reason and not _candidates_for(plan, "demo-1"),
        decision.reason if decision else "no decision",
    )
    clock.set(FIVE_H_RESET + timedelta(minutes=1))
    scheduler.refresh_usage()
    scheduler.run_once()
    main_jobs = db.one(
        "SELECT COUNT(*) AS n FROM jobs j JOIN accounts a ON a.id = j.account_id "
        "WHERE a.name = 'demo-1' AND j.state = 'done'"
    )["n"]
    rec.check(
        "after the 5-hour reset, three more jobs run (six total)",
        main_jobs == 6,
        f"jobs={main_jobs}",
    )

    # 4. Two independent accounts are on separate pools.
    plan = scheduler.plan()
    d1 = _plan_for(plan, "demo-1")
    d2 = _plan_for(plan, "demo-2")
    rec.check(
        "two logins have independent pools and independent headroom",
        d1 is not None and d2 is not None and d1.pool_id != d2.pool_id,
        f"demo-1 pool={d1.pool_id if d1 else '-'}, demo-2 pool={d2.pool_id if d2 else '-'}",
    )

    # 5. Shared caps: both accounts see one pool and only one job may reserve it.
    scheduler.db.save(
        "INSERT OR IGNORE INTO tasks(repo_id, kind, title, body, prompt_id, priority, state, created_at, updated_at) "
        "VALUES ((SELECT id FROM repos WHERE slug='demo/shared'), 'explicit', 'shared review', '', ?, 5, 'open', ?, ?)",
        (int(prompt["id"]) if prompt else None, iso(clock.now()), iso(clock.now())),
    )
    plan = scheduler.plan()
    shared_ids = {
        int(row["id"]) for row in db.q("SELECT id FROM accounts WHERE name LIKE 'demo-shared-%'")
    }
    shared_candidates = [c for c in plan.candidates if c.account_id in shared_ids]
    rec.check(
        "shared pool yields at most one reservation across two accounts",
        len(shared_candidates) <= 1,
        f"candidates={len(shared_candidates)}",
    )
    scheduler.run_once()
    shared_remaining = _latest_remaining(
        db, int(db.one("SELECT id FROM accounts WHERE name='demo-shared-a'")["id"]), "monthly"
    )
    rec.check(
        "a shared pool is debited once",
        shared_remaining == 18,
        f"remaining={shared_remaining} (expected 18 from 20)",
    )

    # 6. Interactive spike shrinks the plan immediately.
    db.save(
        "INSERT OR IGNORE INTO tasks(repo_id, kind, title, body, prompt_id, priority, state, created_at, updated_at) "
        "VALUES ((SELECT id FROM repos WHERE slug='demo/spike'), 'explicit', 'spike review', '', ?, 5, 'open', ?, ?)",
        (int(prompt["id"]) if prompt else None, iso(clock.now()), iso(clock.now())),
    )
    plan = scheduler.plan()
    before = len(_candidates_for(plan, "demo-spike-1"))
    spike_account = db.one("SELECT * FROM accounts WHERE name = 'demo-spike-1'")
    scheduler.manual_usage(
        spike_account, "monthly", remaining=0, limit=40, unit="credits",
        reset_at=MONTHLY_RESET, used=40, source="manual", precision="manual",
    )
    plan = scheduler.plan()
    after = len(_candidates_for(plan, "demo-spike-1"))
    rec.check(
        "an interactive usage spike shrinks the plan immediately",
        before >= 1 and after == 0,
        f"planned before={before}, after={after}",
    )

    # 7. Interrupted run: never rerun blindly; explicit resume works.
    other_repo = db.one("SELECT * FROM repos WHERE slug = 'demo/other'")
    other_account = db.one("SELECT * FROM accounts WHERE name = 'demo-2'")
    other_window = db.one(
        "SELECT * FROM windows WHERE pool_id = ? AND kind = 'monthly'",
        (int(other_account["pool_id"]),),
    )
    task_id = queueing.add_task(
        db, int(other_repo["id"]), kind="explicit", title="interrupt me",
        body="", prompt_id=int(prompt["id"]) if prompt else None, priority=5,
    )
    head_row = db.one("SELECT sha FROM jobs WHERE sha IS NOT NULL ORDER BY id LIMIT 1")
    head_sha = head_row["sha"] if head_row else "0" * 40
    prompt_name = prompt["name"] if prompt else "review-regressions"
    prompt_version = int(prompt["version"]) if prompt else 1
    scope = f"since:root:task:{task_id}"
    dedupe = sha256_text(
        f"{int(other_repo['id'])}|{head_sha}|{scope}|{prompt_name}|{prompt_version}"
    )
    job_id = db.save(
        "INSERT INTO jobs(repo_id, task_id, account_id, pool_id, state, priority, sha, scope, "
        "prompt_name, prompt_version, dedupe_key, estimated_cost_json, estimated_minutes, "
        "started_at, created_at) VALUES (?, ?, ?, ?, 'running', 5, ?, ?, ?, ?, ?, ?, 15, ?, ?)",
        (
            int(other_repo["id"]),
            task_id,
            int(other_account["id"]),
            int(other_account["pool_id"]),
            head_sha,
            scope,
            prompt_name,
            prompt_version,
            dedupe,
            json.dumps({"monthly": 2}),
            iso(clock.now()),
            iso(clock.now()),
        ),
    )
    db.save(
        "INSERT INTO reservations(job_id, window_id, amount, unit, state, created_at) "
        "VALUES (?, ?, 2, 'credits', 'held', ?)",
        (job_id, int(other_window["id"]), iso(clock.now())),
    )
    recovered = scheduler.recover_interrupted()
    job = db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
    held = db.one("SELECT COUNT(*) AS n FROM reservations WHERE job_id = ? AND state = 'held'", (job_id,))["n"]
    plan = scheduler.plan()
    matching = [c for c in plan.candidates if c.task_id == task_id]
    rec.check(
        "restart recovery marks the run interrupted and blocks a blind rerun",
        recovered >= 1 and job["state"] == "interrupted" and held == 1 and not matching,
        f"state={job['state']}, held={held}, candidates={len(matching)}",
    )
    ok, message = scheduler.resume_job(job_id)
    scheduler.run_once()
    resumed = db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
    rec.check(
        "explicit resume queues the existing job and runs it once",
        ok and resumed["state"] == "done",
        f"{message}; state={resumed['state']}",
    )

    # 8. Empty backlog does no work.
    db.save(
        "UPDATE tasks SET state = 'done' WHERE repo_id = (SELECT id FROM repos WHERE slug = 'demo/other')"
    )
    plan = scheduler.plan()
    rec.check(
        "empty backlog produces no new work",
        not _candidates_for(plan, "demo-2"),
        f"candidates={len(_candidates_for(plan, 'demo-2'))}",
    )

    # 9. A reviewable result: finding with evidence, diff and checks.
    finding = db.one(
        "SELECT f.* FROM findings f JOIN jobs j ON j.id = f.job_id WHERE j.repo_id = "
        "(SELECT id FROM repos WHERE slug = 'demo/main') ORDER BY f.id LIMIT 1"
    )
    artifact = db.one(
        "SELECT * FROM artifacts WHERE job_id IN (SELECT id FROM jobs WHERE repo_id = "
        "(SELECT id FROM repos WHERE slug = 'demo/main')) AND kind = 'diff.patch' LIMIT 1"
    )
    rec.check(
        "a reviewable finding has file, line and evidence",
        bool(finding and finding["file"] and finding["line"] and finding["evidence"]),
        f"{finding['file']}:{finding['line']}" if finding else "no finding",
    )
    diff_ok = False
    if artifact:
        diff_path = settings.data_dir / artifact["path"]
        if diff_path.exists():
            diff_ok = "port out of range" in diff_path.read_text(encoding="utf-8", errors="replace")
    rec.check("the saved diff contains the suggested patch", diff_ok, artifact["path"] if artifact else "no diff")
    if finding:
        queueing.set_finding_state(db, int(finding["id"]), "accepted")
    accepted = db.one("SELECT COUNT(*) AS n FROM findings WHERE state = 'accepted'")["n"]
    rec.check("findings can be accepted for per-subscription accounting", accepted >= 1, f"accepted={accepted}")

    report = ["# autoburn demo report", "", f"at {iso(clock.now())}", ""]
    for name, ok, detail in rec.results:
        report.append(f"- {'PASS' if ok else 'FAIL'} — {name}" + (f" ({detail})" if detail else ""))
    report.append("")
    ensure_dir(settings.data_dir / "demo", 0o700)
    (settings.data_dir / "demo" / "report.md").write_text("\n".join(report), encoding="utf-8")
    if verbose:
        print("\nreport:", settings.data_dir / "demo" / "report.md")
        print(f"{len(rec.results) - rec.failed}/{len(rec.results)} scenarios passed")
    return 0 if rec.failed == 0 else 1


def advance(settings: Settings, minutes: float) -> None:
    db = _db(settings)
    clock = Clock(db, 1.0)
    when = clock.advance(minutes * 60)
    print(f"demo clock advanced to {iso(when)}")


def reset(settings: Settings) -> None:
    db = _db(settings)
    _clear_demo(db)
    print("demo data cleared")
