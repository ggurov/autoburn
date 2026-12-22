"""The scheduler: refresh readings, decide, reserve atomically, execute, reconcile."""

from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import github as github_mod
from . import queueing
from .accounting import (
    apply_projected_waste,
    estimate_for,
    latest_safe_start,
    pool_window_plans,
    window_plan,
)
from .clock import Clock
from .config import Settings
from .db import DB
from .gitops import GitError, resolve_sha
from .providers import get_provider
from .providers.base import ProviderUnavailable
from .runner import RunOutcome, execute_job
from .util import iso, parse_iso, sha256_text, utc_now


@dataclass
class Decision:
    account_id: int
    account_name: str
    provider: str
    model: str
    pool_id: int
    pool_name: str
    state: str
    reason: str
    windows: list[dict] = field(default_factory=list)
    next_start: str | None = None
    latest_start: str | None = None
    projected_waste: float = 0.0

    def as_dict(self) -> dict:
        return {
            "account_id": self.account_id,
            "account": self.account_name,
            "provider": self.provider,
            "model": self.model,
            "pool": self.pool_name,
            "state": self.state,
            "reason": self.reason,
            "windows": self.windows,
            "next_start": self.next_start,
            "latest_start": self.latest_start,
            "projected_waste": self.projected_waste,
        }


@dataclass
class Candidate:
    task_id: int
    account_id: int
    pool_id: int
    repo_id: int
    sha: str
    scope: str
    prompt_name: str
    prompt_version: int
    dedupe: str
    priority: int
    model: str
    cost: dict[int, float]
    cost_json: dict[str, float]
    minutes: float
    headroom: dict[int, float]
    committed: dict[int, float]
    reason: str = ""
    existing_job_id: int | None = None


@dataclass
class Plan:
    now: datetime
    decisions: list[Decision] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "now": iso(self.now),
            "accounts": [d.as_dict() for d in self.decisions],
            "candidates": [c.__dict__ | {"cost": c.cost_json, "headroom": {str(k): v for k, v in c.headroom.items()}} for c in self.candidates],
            "notes": self.notes,
        }


class Scheduler:
    def __init__(self, db: DB, settings: Settings, clock: Clock | None = None):
        self.db = db
        self.settings = settings
        self.clock = clock or Clock(db, settings.clock_scale)
        self._sha_cache: dict[int, tuple[float, str | None, str | None]] = {}
        self.last_tick: str | None = None
        self.last_error: str | None = None

    # Controls --------------------------------------------------------------
    @property
    def paused(self) -> bool:
        return self.db.setting("paused", "0") == "1"

    @property
    def dry_run(self) -> bool:
        raw = self.db.setting("dry_run")
        return self.settings.dry_run if raw is None else raw == "1"

    def set_paused(self, value: bool) -> None:
        self.db.set_setting("paused", "1" if value else "0")

    def set_dry_run(self, value: bool) -> None:
        self.db.set_setting("dry_run", "1" if value else "0")

    # Usage -----------------------------------------------------------------
    def manual_usage(
        self,
        account_row,
        kind: str,
        *,
        remaining: float | None,
        limit: float | None,
        unit: str,
        reset_at: datetime | None,
        used: float | None = None,
        source: str = "manual",
        precision: str = "manual",
    ) -> int:
        pool_id = int(account_row["pool_id"])
        window = self.db.one(
            "SELECT * FROM windows WHERE pool_id = ? AND kind = ?", (pool_id, kind)
        )
        now = self.clock.now()
        if window is None:
            window_id = self.db.save(
                "INSERT INTO windows(pool_id, kind, unit, limit_amount, reset_at, "
                "reset_interval_seconds, default_job_cost, default_duration_minutes, created_at) "
                "VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?)",
                (
                    pool_id,
                    kind,
                    unit,
                    limit,
                    iso(reset_at) if reset_at else None,
                    5.0 if unit == "percent" else 2.0,
                    self.settings.default_duration_minutes,
                    iso(now),
                ),
            )
        else:
            window_id = int(window["id"])
            self.db.save(
                "UPDATE windows SET unit = ?, limit_amount = COALESCE(?, limit_amount), "
                "reset_at = COALESCE(?, reset_at) WHERE id = ?",
                (unit, limit, iso(reset_at) if reset_at else None, window_id),
            )
        return self.db.save(
            "INSERT INTO usage_snapshots(account_id, pool_id, window_id, ts, used, remaining, "
            "limit_amount, unit, source, precision, reset_at, raw_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(account_row["id"]),
                pool_id,
                window_id,
                iso(now),
                used,
                remaining,
                limit,
                unit,
                source,
                precision,
                iso(reset_at) if reset_at else None,
                json.dumps({"imported": True}),
            ),
        )

    def refresh_usage(self) -> list[str]:
        errors: list[str] = []
        accounts = self.db.q(
            "SELECT a.*, p.name AS pool_name FROM accounts a JOIN pools p ON p.id = a.pool_id "
            "WHERE a.enabled = 1 ORDER BY a.id"
        )
        for account in accounts:
            provider = get_provider(account["provider"])
            windows = self.db.q(
                "SELECT * FROM windows WHERE pool_id = ? ORDER BY id", (int(account["pool_id"]),)
            )
            if not windows and not provider.supports_usage:
                errors.append(f"{account['name']}: no windows configured")
                continue
            if not provider.supports_usage:
                self.db.save(
                    "UPDATE accounts SET last_usage_ts = ?, last_usage_status = 'manual', "
                    "last_usage_error = ? WHERE id = ?",
                    (iso(self.clock.now()), "manual import only", int(account["id"])),
                )
                continue
            try:
                meters = provider.read_usage(
                    self.db, account, account["pool_name"], windows, self.clock.now(), self.settings
                )
            except ProviderUnavailable as exc:
                self.db.save(
                    "UPDATE accounts SET last_usage_ts = ?, last_usage_status = 'error', "
                    "last_usage_error = ? WHERE id = ?",
                    (iso(self.clock.now()), str(exc)[:500], int(account["id"])),
                )
                self.db.event(
                    "usage_error",
                    json.dumps({"account": account["name"], "error": str(exc)[:500]}),
                )
                errors.append(f"{account['name']}: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001
                self.db.event(
                    "usage_error",
                    json.dumps({"account": account["name"], "error": f"{type(exc).__name__}: {exc}"}),
                )
                errors.append(f"{account['name']}: {type(exc).__name__}: {exc}")
                continue
            if not meters:
                self.db.save(
                    "UPDATE accounts SET last_usage_ts = ?, last_usage_status = 'empty', "
                    "last_usage_error = NULL WHERE id = ?",
                    (iso(self.clock.now()), int(account["id"])),
                )
                continue
            now = self.clock.now()
            for meter in meters:
                window = self.db.one(
                    "SELECT * FROM windows WHERE pool_id = ? AND kind = ?",
                    (int(account["pool_id"]), meter.kind),
                )
                if window is None:
                    window_id = self.db.save(
                        "INSERT INTO windows(pool_id, kind, unit, limit_amount, reset_at, "
                        "reset_interval_seconds, default_job_cost, default_duration_minutes, created_at) "
                        "VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?)",
                        (
                            int(account["pool_id"]),
                            meter.kind,
                            meter.unit,
                            meter.limit,
                            iso(meter.reset_at) if meter.reset_at else None,
                            5.0 if meter.unit == "percent" else 2.0,
                            self.settings.default_duration_minutes,
                            iso(now),
                        ),
                    )
                else:
                    window_id = int(window["id"])
                    self.db.save(
                        "UPDATE windows SET unit = ?, limit_amount = COALESCE(?, limit_amount), "
                        "reset_at = COALESCE(?, reset_at) WHERE id = ?",
                        (
                            meter.unit,
                            meter.limit,
                            iso(meter.reset_at) if meter.reset_at else None,
                            window_id,
                        ),
                    )
                self.db.save(
                    "INSERT INTO usage_snapshots(account_id, pool_id, window_id, ts, used, "
                    "remaining, limit_amount, unit, source, precision, reset_at, raw_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        int(account["id"]),
                        int(account["pool_id"]),
                        window_id,
                        iso(now),
                        meter.used,
                        meter.remaining,
                        meter.limit,
                        meter.unit,
                        provider.name,
                        meter.precision,
                        iso(meter.reset_at) if meter.reset_at else None,
                        json.dumps(meter.raw or {}),
                    ),
                )
            self.db.save(
                "UPDATE accounts SET last_usage_ts = ?, last_usage_status = 'ok', "
                "last_usage_error = NULL WHERE id = ?",
                (iso(now), int(account["id"])),
            )
        return errors

    # Recovery --------------------------------------------------------------
    def recover_interrupted(self) -> int:
        rows = self.db.q("SELECT * FROM jobs WHERE state IN ('running', 'reserved')")
        now = iso(self.clock.now())
        for job in rows:
            self.db.save(
                "UPDATE jobs SET state = 'interrupted', finished_at = ?, error = ? WHERE id = ?",
                (now, "interrupted by restart; not rerun automatically", int(job["id"])),
            )
            self.db.save(
                "UPDATE reservations SET note = ? WHERE job_id = ? AND state = 'held'",
                ("held after interruption; reconcile or release explicitly", int(job["id"])),
            )
            self.db.event("job_interrupted", json.dumps({"job": int(job["id"])}))
        return len(rows)

    # Planning --------------------------------------------------------------
    def _resolve(self, repo) -> tuple[str | None, str | None]:
        repo_id = int(repo["id"])
        cached = self._sha_cache.get(repo_id)
        if cached and time.monotonic() - cached[0] < 60:
            return cached[1], cached[2]
        token = None if repo["local_path"] else github_mod.token(self.settings)
        try:
            sha = resolve_sha(repo, self.settings, token)
            self._sha_cache[repo_id] = (time.monotonic(), sha, None)
            return sha, None
        except GitError as exc:
            self._sha_cache[repo_id] = (time.monotonic(), None, str(exc))
            return None, str(exc)

    def _pool_plans(self, pool_id: int, now: datetime, model: str) -> dict[int, object]:
        plans = pool_window_plans(self.db, pool_id, now, self.settings, model=model)
        return {p.window_id: p for p in plans}

    def _account_block(self, account, plans: dict, now: datetime) -> tuple[str, str]:
        provider = get_provider(account["provider"])
        if account["paused"]:
            return "waiting", "account paused"
        if not account["opt_in"]:
            return "blocked", "not opted in (run `autoburn enable --account " + account["name"] + "`)"
        if provider.needs_fallback_confirmation and not account["paid_fallback_disabled"]:
            return "blocked", "paid fallback not confirmed: " + provider.fallback_setting
        if not provider.supports_execution:
            return "blocked", provider.usage_note
        if not plans:
            return "blocked", "no allowance windows configured"
        stale, waiting = [], []
        for plan in plans.values():
            if plan.blocked:
                if any(token in plan.blocked for token in ("stale", "fresh reading", "conflicting")):
                    stale.append(f"{plan.kind}: {plan.blocked}")
                else:
                    waiting.append(f"{plan.kind}: {plan.blocked}")
            elif plan.jobs_fit <= 0:
                waiting.append(
                    f"{plan.kind}: no headroom ({plan.headroom:.2f} {plan.unit} after forecast, reserve and commitments)"
                )
        active = self.db.one(
            "SELECT COUNT(*) AS n FROM jobs WHERE pool_id = ? AND state IN ('reserved', 'running')",
            (int(account["pool_id"]),),
        )
        if active and int(active["n"]) >= self.settings.max_concurrent_per_pool:
            waiting.append("a job is already active on this pool")
        if stale:
            return "blocked", "; ".join(stale)
        if waiting:
            return "waiting", "; ".join(waiting)
        return "working", "capacity available"

    def plan(self, max_candidates: int | None = None, resolve_remotes: bool = True) -> Plan:
        now = self.clock.now()
        plan = Plan(now=now)

        repos = self.db.q("SELECT * FROM repos ORDER BY id")
        open_tasks = self.db.q("SELECT * FROM tasks WHERE state = 'open' ORDER BY id")
        repo_shas: dict[int, str | None] = {}
        repo_errors: dict[int, str] = {}
        for repo in repos:
            configured = False
            try:
                configured = bool(json.loads(repo["prompts_json"] or "[]"))
            except json.JSONDecodeError:
                configured = False
            if (open_tasks or configured) and (resolve_remotes or repo["local_path"]):
                sha, error = self._resolve(repo)
                repo_shas[int(repo["id"])] = sha
                if error:
                    repo_errors[int(repo["id"])] = error
        for repo in repos:
            if int(repo["id"]) in repo_shas:
                queueing.seed_idle_tasks(self.db, repo, repo_shas[int(repo["id"])])

        tasks = self.db.q(
            "SELECT * FROM tasks WHERE state = 'open' ORDER BY "
            "CASE WHEN kind = 'idle' THEN 1 ELSE 0 END, priority ASC, created_at ASC, id ASC"
        )
        if not tasks and not self.db.q("SELECT id FROM jobs WHERE state = 'queued'"):
            plan.notes.append("empty backlog: nothing queued, no idle prompt produced work")

        accounts = self.db.q(
            "SELECT a.*, p.name AS pool_name FROM accounts a JOIN pools p ON p.id = a.pool_id "
            "WHERE a.enabled = 1 ORDER BY a.id"
        )
        pool_cache: dict[int, dict] = {}
        for account in accounts:
            pool_id = int(account["pool_id"])
            if pool_id not in pool_cache:
                pool_cache[pool_id] = self._pool_plans(pool_id, now, account["model"])
            plans = pool_cache[pool_id]
            state, reason = self._account_block(account, plans, now)
            windows = [p.as_dict() for p in plans.values()]
            next_start = None
            latest_start = None
            if state == "working":
                next_start = iso(now)
                starts = [p.latest_start for p in plans.values() if p.latest_start and p.jobs_fit > 0]
                if starts:
                    latest_start = iso(min(starts))
            else:
                resets = [p.reset_at for p in plans.values() if p.reset_at and p.reset_at > now]
                if resets:
                    next_start = iso(min(resets))
            plan.decisions.append(
                Decision(
                    account_id=int(account["id"]),
                    account_name=account["name"],
                    provider=account["provider"],
                    model=account["model"],
                    pool_id=pool_id,
                    pool_name=account["pool_name"],
                    state=state,
                    reason=reason,
                    windows=windows,
                    next_start=next_start,
                    latest_start=latest_start,
                )
            )

        decision_by_account = {d.account_id: d for d in plan.decisions}
        headroom: dict[tuple[int, int], float] = {}
        committed: dict[tuple[int, int], float] = {}
        pool_planned: dict[int, int] = {}
        for pool_id, plans in pool_cache.items():
            for window_id, p in plans.items():
                headroom[(pool_id, window_id)] = p.headroom
                committed[(pool_id, window_id)] = p.committed

        repo_rows = {int(r["id"]): r for r in repos}
        allow = self.db.q("SELECT * FROM repo_accounts")
        allow_by_repo: dict[int, list] = {}
        for row in allow:
            allow_by_repo.setdefault(int(row["repo_id"]), []).append(row)

        # Explicit queue first, then idle prompts; fair across repositories.
        def task_key(task):
            repo = repo_rows.get(int(task["repo_id"]))
            last = repo["last_dispatch_at"] if repo else None
            return (
                0 if task["kind"] != "idle" else 1,
                int(task["priority"]),
                last or "0000",
                task["created_at"],
                int(task["id"]),
            )

        candidates: list[Candidate] = []
        queued_task_ids: set[int] = set()
        for qjob in self.db.q(
            "SELECT * FROM jobs WHERE state = 'queued' ORDER BY priority ASC, created_at ASC"
        ):
            if max_candidates and len(candidates) >= max_candidates:
                break
            account = self.db.one("SELECT * FROM accounts WHERE id = ?", (int(qjob["account_id"]),))
            decision = decision_by_account.get(int(account["id"])) if account else None
            repo = repo_rows.get(int(qjob["repo_id"]))
            if qjob["task_id"]:
                task_row = self.db.one("SELECT * FROM tasks WHERE id = ?", (int(qjob["task_id"]),))
                if not task_row or task_row["state"] != "open":
                    continue
            if not account or not decision or decision.state != "working" or not repo:
                continue
            plans = pool_cache.get(int(account["pool_id"]), {})
            try:
                estimates = json.loads(qjob["estimated_cost_json"] or "{}")
            except json.JSONDecodeError:
                estimates = {}
            costs = {}
            fits = True
            for window_id, p in plans.items():
                amount = float(estimates.get(p.kind, 0.0))
                if amount <= 0 or p.blocked or headroom.get((int(account["pool_id"]), window_id), 0.0) < amount:
                    fits = False
                    break
                costs[window_id] = amount
            if not fits or not costs:
                continue
            pool_id = int(account["pool_id"])
            candidates.append(
                Candidate(
                    task_id=int(qjob["task_id"] or 0),
                    account_id=int(account["id"]),
                    pool_id=pool_id,
                    repo_id=int(qjob["repo_id"]),
                    sha=qjob["sha"],
                    scope=qjob["scope"] or "",
                    prompt_name=qjob["prompt_name"] or "review-regressions",
                    prompt_version=int(qjob["prompt_version"] or 0),
                    dedupe=qjob["dedupe_key"] or "",
                    priority=int(qjob["priority"]),
                    model=account["model"],
                    cost=costs,
                    cost_json={plans[wid].kind: amount for wid, amount in costs.items()},
                    minutes=float(qjob["estimated_minutes"] or self.settings.default_duration_minutes),
                    headroom={wid: headroom[(pool_id, wid)] for wid in costs},
                    committed={wid: committed[(pool_id, wid)] for wid in costs},
                    reason=f"explicit resume of job {qjob['id']}",
                    existing_job_id=int(qjob["id"]),
                )
            )
            queued_task_ids.add(int(qjob["task_id"] or 0))
            pool_planned[pool_id] = pool_planned.get(pool_id, 0) + 1
            for wid, amount in costs.items():
                headroom[(pool_id, wid)] = headroom.get((pool_id, wid), 0.0) - amount

        for task in sorted(tasks, key=task_key):
            repo = repo_rows.get(int(task["repo_id"]))
            if not repo:
                continue
            sha = repo_shas.get(int(repo["id"]))
            if not sha:
                plan.notes.append(
                    f"{repo['slug']}: cannot resolve {repo['default_ref']}"
                    + (f" ({repo_errors.get(int(repo['id']))})" if repo_errors.get(int(repo["id"])) else "")
                )
                continue
            if int(task["id"]) in queued_task_ids:
                continue
            last_fail = self.db.one(
                "SELECT finished_at FROM jobs WHERE task_id = ? AND state = 'failed' "
                "ORDER BY finished_at DESC LIMIT 1",
                (int(task["id"]),),
            )
            if last_fail:
                failed_at = parse_iso(last_fail["finished_at"])
                if failed_at and now - failed_at < timedelta(minutes=self.settings.failure_cooldown_minutes):
                    continue

            prompt = self.db.one("SELECT * FROM prompts WHERE id = ?", (task["prompt_id"],)) if task["prompt_id"] else None
            if prompt is None:
                prompt = queueing.latest_prompt(self.db, "review-regressions")
            if prompt is None:
                plan.notes.append(f"task {task['id']}: no prompt available")
                continue
            scope = f"since:{repo['last_reviewed_sha'] or 'root'}"
            if task["kind"] != "idle":
                scope += f":task:{task['id']}"
            dedupe = sha256_text(
                f"{repo['id']}|{sha}|{scope}|{prompt['name']}|{prompt['version']}"
            )
            if not task["force"]:
                reviewed = self.db.one(
                    "SELECT id FROM commit_reviews WHERE repo_id = ? AND sha = ? AND scope = ? "
                    "AND prompt_name = ? AND prompt_version = ?",
                    (int(repo["id"]), sha, scope, prompt["name"], int(prompt["version"])),
                )
                if reviewed:
                    continue
                interrupted = self.db.one(
                    "SELECT id FROM jobs WHERE dedupe_key = ? AND state IN "
                    "('reserved','running','done','interrupted')",
                    (dedupe,),
                )
                if interrupted:
                    continue
            options = []
            for mapping in allow_by_repo.get(int(repo["id"]), []):
                account = self.db.one("SELECT * FROM accounts WHERE id = ?", (int(mapping["account_id"]),))
                if not account:
                    continue
                decision = decision_by_account.get(int(account["id"]))
                if not decision or decision.state != "working":
                    continue
                model = mapping["model"] or account["model"]
                try:
                    allowed_models = json.loads(account["models_json"] or "[]")
                except json.JSONDecodeError:
                    allowed_models = []
                if isinstance(allowed_models, list) and allowed_models and model not in allowed_models:
                    continue
                pool_id = int(account["pool_id"])
                if pool_planned.get(pool_id, 0) >= self.settings.max_concurrent_per_pool:
                    continue
                plans = pool_cache.get(pool_id, {})
                costs, durations, fits = {}, [], True
                for window_id, p in plans.items():
                    cost, duration, _ = estimate_for(
                        self.db, self.db.one("SELECT * FROM windows WHERE id = ?", (window_id,)),
                        task["kind"], model, int(repo["id"]), self.settings,
                    )
                    if p.blocked or headroom.get((pool_id, window_id), 0.0) < cost:
                        fits = False
                        break
                    start_by = latest_safe_start(
                        p.reset_at, 1, duration, self.settings.max_concurrent_per_pool,
                        self.settings.margin_minutes,
                    )
                    if start_by and now > start_by:
                        fits = False
                        break
                    costs[window_id] = cost
                    durations.append(duration)
                    if cost <= 0:
                        fits = False
                        break
                if not fits or not costs:
                    continue
                resets = [p.reset_at for p in plans.values() if p.reset_at]
                min_reset = min(resets) if resets else now + timedelta(days=365)
                ratio = min(
                    headroom.get((pool_id, wid), 0.0) / cost for wid, cost in costs.items()
                )
                options.append((min_reset, -ratio, account, model, costs, max(durations), plans))
            if not options:
                continue
            options.sort(key=lambda item: (item[0], item[1], item[2]["id"]))
            _, _, account, model, costs, minutes, plans = options[0]
            pool_id = int(account["pool_id"])
            cost_json = {plans[wid].kind: amount for wid, amount in costs.items()}
            candidate = Candidate(
                task_id=int(task["id"]),
                account_id=int(account["id"]),
                pool_id=pool_id,
                repo_id=int(repo["id"]),
                sha=sha,
                scope=scope,
                prompt_name=prompt["name"],
                prompt_version=int(prompt["version"]),
                dedupe=dedupe,
                priority=int(task["priority"]),
                model=model,
                cost=costs,
                cost_json=cost_json,
                minutes=minutes,
                headroom={wid: headroom[(pool_id, wid)] for wid in costs},
                committed={wid: committed[(pool_id, wid)] for wid in costs},
                reason=(
                    f"task {task['kind']} fits every window on {account['name']}; "
                    f"earliest reset {iso(min(p.reset_at for p in plans.values() if p.reset_at)) if any(p.reset_at for p in plans.values()) else 'none'}"
                ),
            )
            candidates.append(candidate)
            pool_planned[pool_id] = pool_planned.get(pool_id, 0) + 1
            for wid, amount in costs.items():
                headroom[(pool_id, wid)] = headroom.get((pool_id, wid), 0.0) - amount
            if max_candidates and len(candidates) >= max_candidates:
                break

        plan.candidates = candidates

        # Projected waste per pool using the remaining backlog.
        for pool_id, plans in pool_cache.items():
            backlog = 0
            for candidate in candidates:
                if candidate.pool_id == pool_id:
                    backlog += 1
            for task in tasks:
                if any(d.account_id in [int(m["account_id"]) for m in allow_by_repo.get(int(task["repo_id"]), [])] for d in plan.decisions if d.pool_id == pool_id):
                    backlog += 1
            backlog = max(backlog, len([c for c in candidates if c.pool_id == pool_id]))
            apply_projected_waste(list(plans.values()), backlog, now, self.settings)
            waste = max((p.projected_waste for p in plans.values()), default=0.0)
            for decision in plan.decisions:
                if decision.pool_id == pool_id:
                    decision.projected_waste = waste
                    decision.windows = [p.as_dict() for p in plans.values()]
        return plan

    # Reservations ----------------------------------------------------------
    def _reserve(self, candidate: Candidate) -> int | None:
        account = self.db.one(
            "SELECT a.*, p.name AS pool_name FROM accounts a JOIN pools p ON p.id = a.pool_id WHERE a.id = ?",
            (candidate.account_id,),
        )
        if not account or not account["enabled"] or not account["opt_in"] or account["paused"]:
            return None
        provider = get_provider(account["provider"])
        if provider.needs_fallback_confirmation and not account["paid_fallback_disabled"]:
            return None
        with self.db.tx(immediate=True) as conn:
            active = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE pool_id = ? AND state IN ('reserved', 'running')",
                (candidate.pool_id,),
            ).fetchone()[0]
            if active >= self.settings.max_concurrent_per_pool:
                return None
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (candidate.task_id,)).fetchone()
            if not task or task["state"] != "open":
                return None
            if not task["force"]:
                reviewed = conn.execute(
                    "SELECT id FROM commit_reviews WHERE repo_id = ? AND sha = ? AND scope = ? "
                    "AND prompt_name = ? AND prompt_version = ?",
                    (candidate.repo_id, candidate.sha, candidate.scope, candidate.prompt_name, candidate.prompt_version),
                ).fetchone()
                if reviewed:
                    return None
                duplicate = conn.execute(
                    "SELECT id FROM jobs WHERE dedupe_key = ? AND state IN "
                    "('reserved','running','done','interrupted')",
                    (candidate.dedupe,),
                ).fetchone()
                if duplicate:
                    return None
            now = iso(self.clock.now())
            for window_id, amount in candidate.cost.items():
                current = conn.execute(
                    "SELECT COALESCE(SUM(amount),0) FROM reservations WHERE window_id = ? AND state = 'held'",
                    (window_id,),
                ).fetchone()[0]
                extra = max(0.0, float(current) - candidate.committed.get(window_id, 0.0))
                if candidate.headroom.get(window_id, 0.0) - extra < amount:
                    return None
            if candidate.existing_job_id:
                updated = conn.execute(
                    "UPDATE jobs SET state = 'reserved', error = NULL WHERE id = ? AND state = 'queued'",
                    (candidate.existing_job_id,),
                ).rowcount
                if not updated:
                    return None
                job_id = candidate.existing_job_id
            else:
                job_id = conn.execute(
                    "INSERT INTO jobs(repo_id, task_id, account_id, pool_id, state, priority, sha, scope, "
                    "prompt_name, prompt_version, dedupe_key, estimated_cost_json, estimated_minutes, created_at) "
                    "VALUES (?, ?, ?, ?, 'reserved', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        candidate.repo_id,
                        candidate.task_id,
                        candidate.account_id,
                        candidate.pool_id,
                        candidate.priority,
                        candidate.sha,
                        candidate.scope,
                        candidate.prompt_name,
                        candidate.prompt_version,
                        candidate.dedupe,
                        json.dumps(candidate.cost_json),
                        candidate.minutes,
                        now,
                    ),
                ).lastrowid
            for window_id, amount in candidate.cost.items():
                unit = conn.execute("SELECT unit FROM windows WHERE id = ?", (window_id,)).fetchone()[0]
                baseline = conn.execute(
                    "SELECT id FROM usage_snapshots WHERE window_id = ? ORDER BY id DESC LIMIT 1",
                    (window_id,),
                ).fetchone()
                conn.execute(
                    "INSERT INTO reservations(job_id, window_id, amount, unit, state, created_at, "
                    "baseline_snapshot_id) VALUES (?, ?, ?, ?, 'held', ?, ?)",
                    (
                        job_id,
                        window_id,
                        amount,
                        unit,
                        now,
                        int(baseline["id"]) if baseline else None,
                    ),
                )
            return int(job_id)

    # Execution -------------------------------------------------------------
    def _reconcile(self, only_job: int | None = None) -> None:
        query = (
            "SELECT r.*, j.state AS job_state, j.finished_at, j.account_id, a.provider "
            "FROM reservations r JOIN jobs j ON j.id = r.job_id JOIN accounts a ON a.id = j.account_id "
            "WHERE r.state = 'held'"
        )
        args: list = []
        if only_job:
            query += " AND r.job_id = ?"
            args.append(only_job)
        rows = self.db.q(query + " ORDER BY r.id", args)
        now = self.clock.now()
        for row in rows:
            if row["job_state"] in ("reserved", "running"):
                continue
            if row["job_state"] == "interrupted":
                # A restarted run may have been billed; keep it held for an
                # explicit reconcile or release.
                continue
            provider = get_provider(row["provider"])
            if not provider.supports_usage:
                self.db.save(
                    "UPDATE reservations SET state = 'consumed', reconciled_at = ?, note = ? WHERE id = ?",
                    (iso(now), "estimate: provider has no usage interface", int(row["id"])),
                )
                continue
            baseline_id = row["baseline_snapshot_id"]
            recent = parse_iso(row["finished_at"] or row["created_at"])
            if recent is None:
                continue
            if baseline_id:
                baseline = self.db.one(
                    "SELECT * FROM usage_snapshots WHERE id = ?", (int(baseline_id),)
                )
                after = self.db.q(
                    "SELECT * FROM usage_snapshots WHERE window_id = ? AND id > ? ORDER BY id",
                    (int(row["window_id"]), int(baseline_id)),
                )
            else:
                after = self.db.q(
                    "SELECT * FROM usage_snapshots WHERE window_id = ? AND ts > ? ORDER BY ts ASC, id ASC",
                    (int(row["window_id"]), iso(recent)),
                )
                baseline = self.db.one(
                    "SELECT * FROM usage_snapshots WHERE window_id = ? AND ts <= ? "
                    "ORDER BY ts DESC, id DESC LIMIT 1",
                    (int(row["window_id"]), row["created_at"]),
                )
            if not after:
                continue
            amount = float(row["amount"])

            def used_of(snapshot) -> float | None:
                if snapshot["used"] is not None:
                    return float(snapshot["used"])
                if snapshot["limit_amount"] is not None and snapshot["remaining"] is not None:
                    return float(snapshot["limit_amount"]) - float(snapshot["remaining"])
                return None

            last_used = used_of(after[-1])
            base_used = used_of(baseline) if baseline else None
            observed = None
            if last_used is not None and base_used is not None:
                observed = last_used - base_used
            if observed is not None and observed >= amount * 0.5 - 1e-9:
                self.db.save(
                    "UPDATE reservations SET state = 'consumed', reconciled_at = ?, note = ? WHERE id = ?",
                    (iso(now), "reconciled: reading shows the debit", int(row["id"])),
                )
            elif baseline is None:
                self.db.save(
                    "UPDATE reservations SET state = 'consumed', reconciled_at = ?, note = ? WHERE id = ?",
                    (iso(now), "reconciled: first reading after the job", int(row["id"])),
                )
            elif len(after) >= 2 and (now - recent).total_seconds() > 600:
                self.db.save(
                    "UPDATE reservations SET state = 'released', reconciled_at = ?, note = ? WHERE id = ?",
                    (iso(now), "no debit observed in two later readings", int(row["id"])),
                )

    def _mark_job_stats(self, job, outcome: RunOutcome) -> None:
        windows = self.db.q("SELECT * FROM windows WHERE pool_id = ?", (int(job["pool_id"]),))
        finished = parse_iso(job["finished_at"]) or self.clock.now()
        started = parse_iso(job["started_at"]) or finished
        duration = max(0.1, (finished - started).total_seconds() / 60)
        task = self.db.one("SELECT kind FROM tasks WHERE id = ?", (job["task_id"],)) if job["task_id"] else None
        account = self.db.one("SELECT model FROM accounts WHERE id = ?", (job["account_id"],))
        task_kind = task["kind"] if task else "review"
        model = account["model"] if account else "-"
        for window in windows:
            amount = outcome.usage_delta.get(window["kind"])
            if amount is None:
                try:
                    estimates = json.loads(job["estimated_cost_json"] or "{}")
                except json.JSONDecodeError:
                    estimates = {}
                amount = float(estimates.get(window["kind"], 0.0))
            queueing.update_job_stats(
                self.db, window, job, float(amount), duration, task_kind, model
            )

    def _execute(self, job_id: int) -> RunOutcome:
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        account = self.db.one("SELECT * FROM accounts WHERE id = ?", (int(job["account_id"]),))
        self.db.save(
            "UPDATE jobs SET state = 'running', started_at = ? WHERE id = ?",
            (iso(self.clock.now()), job_id),
        )
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        outcome = execute_job(self.db, self.settings, job)
        now = iso(self.clock.now())
        inserted = 0
        for finding in outcome.findings:
            if queueing.insert_finding(self.db, job, finding):
                inserted += 1
        try:
            estimates = json.loads(job["estimated_cost_json"] or "{}")
        except json.JSONDecodeError:
            estimates = {}
        delta = outcome.usage_delta or {kind: float(value) for kind, value in estimates.items()}
        state = "done" if outcome.ok else "failed"
        self.db.save(
            "UPDATE jobs SET state = ?, finished_at = ?, error = ?, findings_count = ?, "
            "usage_delta_json = ? WHERE id = ?",
            (
                state,
                now,
                (outcome.error or "")[:2000] or None,
                inserted,
                json.dumps(delta),
                job_id,
            ),
        )
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if outcome.ok:
            self.db.save(
                "INSERT OR IGNORE INTO commit_reviews(repo_id, sha, scope, prompt_name, prompt_version, "
                "job_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    int(job["repo_id"]),
                    job["sha"],
                    job["scope"],
                    job["prompt_name"],
                    int(job["prompt_version"] or 0),
                    job_id,
                    now,
                ),
            )
            self.db.save(
                "UPDATE repos SET last_reviewed_sha = COALESCE(?, last_reviewed_sha), "
                "last_dispatch_at = ? WHERE id = ?",
                (job["sha"], now, int(job["repo_id"])),
            )
            if job["task_id"]:
                self.db.save(
                    "UPDATE tasks SET state = 'done', updated_at = ? WHERE id = ?",
                    (now, int(job["task_id"])),
                )
            self._mark_job_stats(job, outcome)
        else:
            self.db.save(
                "UPDATE repos SET last_dispatch_at = ? WHERE id = ?", (now, int(job["repo_id"]))
            )
            if job["task_id"]:
                failures = self.db.one(
                    "SELECT COUNT(*) AS n FROM jobs WHERE task_id = ? AND state = 'failed'",
                    (int(job["task_id"]),),
                )
                if failures and int(failures["n"]) >= 2:
                    self.db.save(
                        "UPDATE tasks SET state = 'blocked', updated_at = ? WHERE id = ?",
                        (now, int(job["task_id"])),
                    )
            low = (outcome.error or "").lower()
            if account and any(token in low for token in ("auth", "401", "403", "rate limit", "429")):
                self.db.save("UPDATE accounts SET paused = 1 WHERE id = ?", (int(account["id"]),))
                self.db.event(
                    "account_paused",
                    json.dumps({"account": account["name"], "reason": outcome.error[:300]}),
                )
        return outcome

    # One tick --------------------------------------------------------------
    def run_once(self) -> dict:
        started = time.monotonic()
        self.last_tick = iso(self.clock.now())
        self.db.set_setting("last_tick", self.last_tick)
        recovered = self.recover_interrupted()
        errors = self.refresh_usage()
        self._reconcile()
        plan = self.plan()
        executed = []
        if self.paused:
            plan.notes.append("global pause is on; nothing dispatched")
        elif self.dry_run:
            plan.notes.append("dry-run is on; plan only, no reservations or dispatches")
        else:
            for _ in range(20):
                plan = self.plan(max_candidates=1)
                if not plan.candidates:
                    break
                candidate = plan.candidates[0]
                job_id = self._reserve(candidate)
                if not job_id:
                    plan.notes.append("reservation lost a race or was rejected")
                    break
                outcome = self._execute(job_id)
                self.refresh_usage()
                self._reconcile(only_job=job_id)
                executed.append(
                    {
                        "job": job_id,
                        "ok": outcome.ok,
                        "findings": len(outcome.findings),
                        "error": outcome.error,
                    }
                )
                if not outcome.ok:
                    # Re-plan after a failure; auth failures pause the account.
                    continue
        self._reconcile()
        self.last_error = "; ".join(errors) if errors else None
        return {
            "tick": self.last_tick,
            "recovered": recovered,
            "usage_errors": errors,
            "plan": plan.as_dict(),
            "executed": executed,
            "seconds": round(time.monotonic() - started, 3),
        }

    def loop(self, stop=None) -> None:
        failures = 0
        while stop is None or not stop.is_set():
            try:
                self.run_once()
                failures = 0
            except Exception as exc:  # noqa: BLE001
                failures += 1
                self.last_error = f"{type(exc).__name__}: {exc}"
                self.db.event(
                    "scheduler_error",
                    json.dumps({"error": self.last_error[:500], "failures": failures}),
                )
            jitter = random.uniform(0, max(0.0, self.settings.jitter_seconds))
            backoff = min(3600.0, self.settings.poll_seconds * (2 ** min(failures, 5)))
            wait = max(1.0, backoff + jitter)
            if stop is not None:
                stop.wait(wait)
            else:
                time.sleep(wait)

    # Controls --------------------------------------------------------------
    def cancel_job(self, job_id: int) -> tuple[bool, str]:
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if not job:
            return False, "job not found"
        if job["state"] not in ("reserved", "queued"):
            return False, f"job is {job['state']}; only reserved/queued jobs can be cancelled"
        with self.db.tx(immediate=True) as conn:
            conn.execute("UPDATE jobs SET state = 'cancelled', finished_at = ? WHERE id = ?",
                         (iso(self.clock.now()), job_id))
            conn.execute(
                "UPDATE reservations SET state = 'released', reconciled_at = ?, note = 'cancelled before start' "
                "WHERE job_id = ? AND state = 'held'",
                (iso(self.clock.now()), job_id),
            )
        return True, "cancelled"

    def release_job(self, job_id: int) -> tuple[bool, str]:
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if not job:
            return False, "job not found"
        with self.db.tx(immediate=True) as conn:
            changed = conn.execute(
                "UPDATE reservations SET state = 'released', reconciled_at = ?, "
                "note = 'released by operator' WHERE job_id = ? AND state = 'held'",
                (iso(self.clock.now()), job_id),
            ).rowcount
        return True, f"released {changed} reservation(s)"

    def resume_job(self, job_id: int) -> tuple[bool, str]:
        job = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if not job:
            return False, "job not found"
        if job["state"] not in ("interrupted", "failed"):
            return False, f"job is {job['state']}; only interrupted/failed jobs can be resumed"
        with self.db.tx(immediate=True) as conn:
            now = iso(self.clock.now())
            conn.execute(
                "UPDATE reservations SET state = 'consumed', reconciled_at = ?, "
                "note = 'prior attempt counted on explicit resume' WHERE job_id = ? AND state = 'held'",
                (now, job_id),
            )
            conn.execute(
                "UPDATE jobs SET state = 'queued', error = NULL, finished_at = NULL, "
                "started_at = NULL, attempt = attempt + 1 WHERE id = ?",
                (job_id,),
            )
            if job["task_id"]:
                conn.execute(
                    "UPDATE tasks SET state = 'open', updated_at = ? "
                    "WHERE id = ? AND state IN ('blocked', 'open')",
                    (now, int(job["task_id"])),
                )
        return True, f"queued job {job_id} for another attempt"
