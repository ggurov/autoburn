"""Allowance accounting: window headroom, forecasts, reservations, start times.

Every window is computed in its own native unit. No percentage is converted to
tokens or credits without a documented conversion, and overlapping windows are
never added together.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Iterable

from .config import Settings
from .db import DB
from .util import iso, parse_iso


@dataclass
class WindowState:
    window_id: int
    pool_id: int
    kind: str
    unit: str
    limit: float | None
    used: float | None
    remaining: float | None
    reset_at: datetime | None
    source: str
    precision: str
    ts: datetime | None


@dataclass
class Forecast:
    demand: float
    basis: str
    rate_per_day: float | None = None
    samples: int = 0
    span_hours: float = 0.0
    uncertainty: float = 0.0
    note: str = ""


@dataclass
class WindowPlan:
    window_id: int
    pool_id: int
    kind: str
    unit: str
    state: WindowState
    forecast: Forecast
    reserve: float
    committed: float
    headroom: float
    cost: float
    duration_minutes: float
    jobs_fit: int
    blocked: str | None = None
    reset_at: datetime | None = None
    latest_start: datetime | None = None
    projected_waste: float = 0.0

    def as_dict(self) -> dict:
        return {
            "window_id": self.window_id,
            "kind": self.kind,
            "unit": self.unit,
            "remaining": self.state.remaining,
            "forecast": self.forecast.demand,
            "forecast_basis": self.forecast.basis,
            "forecast_note": self.forecast.note,
            "forecast_uncertainty": self.forecast.uncertainty,
            "forecast_rate_per_day": self.forecast.rate_per_day,
            "forecast_samples": self.forecast.samples,
            "reserve": self.reserve,
            "committed": self.committed,
            "headroom": self.headroom,
            "cost": self.cost,
            "duration_minutes": self.duration_minutes,
            "jobs_fit": self.jobs_fit,
            "blocked": self.blocked,
            "reset_at": iso(self.reset_at) if self.reset_at else None,
            "latest_start": iso(self.latest_start) if self.latest_start else None,
            "projected_waste": self.projected_waste,
        }


def _number(value) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def latest_snapshot(db: DB, window_id: int):
    return db.one(
        "SELECT * FROM usage_snapshots WHERE window_id = ? ORDER BY ts DESC, id DESC LIMIT 1",
        (window_id,),
    )


def window_state(db: DB, window_row, now: datetime) -> WindowState:
    snap = latest_snapshot(db, int(window_row["id"]))
    if snap is None:
        return WindowState(
            window_id=int(window_row["id"]),
            pool_id=int(window_row["pool_id"]),
            kind=window_row["kind"],
            unit=window_row["unit"],
            limit=_number(window_row["limit_amount"]),
            used=None,
            remaining=None,
            reset_at=parse_iso(window_row["reset_at"]),
            source="none",
            precision="unknown",
            ts=None,
        )
    limit = _number(snap["limit_amount"])
    used = _number(snap["used"])
    remaining = _number(snap["remaining"])
    if remaining is None and limit is not None and used is not None:
        remaining = max(0.0, limit - used)
    if used is None and limit is not None and remaining is not None:
        used = max(0.0, limit - remaining)
    return WindowState(
        window_id=int(window_row["id"]),
        pool_id=int(window_row["pool_id"]),
        kind=window_row["kind"],
        unit=snap["unit"],
        limit=limit,
        used=used,
        remaining=remaining,
        reset_at=parse_iso(snap["reset_at"]) or parse_iso(window_row["reset_at"]),
        source=snap["source"],
        precision=snap["precision"],
        ts=parse_iso(snap["ts"]),
    )


def forecast_for(db: DB, window_row, now: datetime, settings: Settings) -> Forecast:
    override = _number(window_row["forecast_override"])
    if override is not None:
        return Forecast(demand=max(0.0, override), basis="manual_override", note="operator override")

    since = now - timedelta(days=settings.lookback_days)
    rows = db.q(
        "SELECT * FROM usage_snapshots WHERE window_id = ? AND ts >= ? ORDER BY ts ASC, id ASC",
        (int(window_row["id"]), iso(since)),
    )
    limit = _number(window_row["limit_amount"])
    if not rows:
        base = limit if limit is not None else 0.0
        return Forecast(
            demand=settings.cold_start_fraction * base,
            basis="cold_start",
            note="no snapshots yet; conservative fraction of limit",
        )

    # Keep the current reset cycle: the newest reset_at that is still ahead of
    # `now`. Older cycles must not leak into the forecast.
    future_resets = [parse_iso(r["reset_at"]) for r in rows]
    future_resets = [r for r in future_resets if r is not None and r > now]
    cycle_reset = max(future_resets) if future_resets else None
    cycle_rows = [
        r for r in rows if cycle_reset is None or parse_iso(r["reset_at"]) == cycle_reset
    ]
    if len(cycle_rows) < 2:
        base = limit if limit is not None else 0.0
        return Forecast(
            demand=settings.cold_start_fraction * base,
            basis="cold_start",
            samples=len(cycle_rows),
            note="fewer than two readings in this cycle",
        )

    first, last = cycle_rows[0], cycle_rows[-1]
    first_ts, last_ts = parse_iso(first["ts"]), parse_iso(last["ts"])
    span_hours = max(0.0, (last_ts - first_ts).total_seconds() / 3600) if first_ts and last_ts else 0.0
    if span_hours < 1.0:
        base = limit if limit is not None else 0.0
        return Forecast(
            demand=settings.cold_start_fraction * base,
            basis="cold_start",
            samples=len(cycle_rows),
            span_hours=span_hours,
            note="reading span under one hour",
        )

    def used_of(row) -> float:
        used = _number(row["used"])
        lim = _number(row["limit_amount"])
        rem = _number(row["remaining"])
        if used is not None:
            return used
        if lim is not None and rem is not None:
            return lim - rem
        return 0.0

    total_delta = max(0.0, used_of(last) - used_of(first))
    autoburn = db.one(
        "SELECT COALESCE(SUM(amount), 0) AS total FROM reservations "
        "WHERE window_id = ? AND state = 'consumed' AND reconciled_at >= ?",
        (int(window_row["id"]), iso(first_ts)),
    )
    autoburn_delta = float(autoburn["total"]) if autoburn else 0.0
    interactive = max(0.0, total_delta - autoburn_delta)
    span_days = span_hours / 24.0
    rate = interactive / span_days if span_days > 0 else 0.0

    reset_at = cycle_reset or parse_iso(window_row["reset_at"])
    hours_left = (reset_at - now).total_seconds() / 3600 if reset_at else 24.0
    demand = max(0.0, rate * max(0.0, hours_left) / 24.0)
    if limit is not None:
        demand = min(demand, limit)
    uncertainty = demand * 0.25
    return Forecast(
        demand=demand,
        basis="measured_interactive",
        rate_per_day=rate,
        samples=len(cycle_rows),
        span_hours=span_hours,
        uncertainty=uncertainty,
        note=(
            f"interactive delta {interactive:.2f} {window_row['unit']} over {span_hours:.1f}h; "
            f"excludes {autoburn_delta:.2f} attributable autoburn units; "
            "delayed provider reporting can raise this"
        ),
    )


def reserve_for(window_row, settings: Settings) -> float:
    explicit = _number(window_row["reserve_amount"])
    if explicit is not None:
        return max(0.0, explicit)
    limit = _number(window_row["limit_amount"]) or 0.0
    return max(0.0, settings.reserve_percent * limit)


def committed_for(db: DB, window_id: int) -> float:
    row = db.one(
        "SELECT COALESCE(SUM(amount), 0) AS total FROM reservations "
        "WHERE window_id = ? AND state = 'held'",
        (window_id,),
    )
    return float(row["total"]) if row else 0.0


def estimate_for(db: DB, window_row, task_kind: str, model: str, repo_id: int, settings: Settings):
    scope = f"{task_kind}|{model or '-'}|{repo_id}|{window_row['kind']}"
    stat = db.one("SELECT * FROM job_stats WHERE scope_key = ?", (scope,))
    if stat:
        return float(stat["cost_mean"]), float(stat["duration_mean"]), "measured"
    cost = _number(window_row["default_job_cost"])
    if cost is None:
        cost = 5.0 if window_row["unit"] == "percent" else 2.0
    duration = _number(window_row["default_duration_minutes"]) or settings.default_duration_minutes
    return max(0.0, cost), max(1.0, duration), "cold_start"


def latest_safe_start(
    reset_at: datetime | None,
    job_count: int,
    duration_minutes: float,
    concurrency: int,
    margin_minutes: float,
) -> datetime | None:
    """Work backwards from expiry: margin + sequential waves of jobs."""
    if reset_at is None or job_count <= 0:
        return None
    waves = math.ceil(job_count / max(1, concurrency))
    return reset_at - timedelta(minutes=margin_minutes + waves * max(0.0, duration_minutes))


def conflict_reason(db: DB, window_id: int, now: datetime) -> str | None:
    """Two fresh readings that disagree about the same shared pool."""
    rows = db.q(
        "SELECT * FROM usage_snapshots WHERE window_id = ? ORDER BY ts DESC, id DESC LIMIT 2",
        (window_id,),
    )
    if len(rows) < 2:
        return None
    if rows[0]["account_id"] == rows[1]["account_id"]:
        return None
    if "manual" in (rows[0]["source"], rows[1]["source"]):
        return None
    ts_a, ts_b = parse_iso(rows[0]["ts"]), parse_iso(rows[1]["ts"])
    if not ts_a or not ts_b or abs((ts_a - ts_b).total_seconds()) > 600:
        return None
    reset_a, reset_b = parse_iso(rows[0]["reset_at"]), parse_iso(rows[1]["reset_at"])
    if (
        reset_a and reset_b and reset_a > now and reset_b > now
        and abs((reset_a - reset_b).total_seconds()) > 60
    ):
        return "conflicting readings: two sources disagree about the reset time"
    rem_a, rem_b = _number(rows[0]["remaining"]), _number(rows[1]["remaining"])
    lim_a, lim_b = _number(rows[0]["limit_amount"]), _number(rows[1]["limit_amount"])
    limit = lim_a or lim_b
    if rem_a is not None and rem_b is not None and limit:
        if abs(rem_a - rem_b) > max(0.05 * limit, 1e-9):
            return "conflicting readings: two sources disagree about the remaining allowance"
    return None

def window_plan(
    db: DB,
    window_row,
    now: datetime,
    settings: Settings,
    task_kind: str = "review",
    model: str = "",
    repo_id: int = 0,
) -> WindowPlan:
    state = window_state(db, window_row, now)
    forecast = forecast_for(db, window_row, now, settings)
    reserve = reserve_for(window_row, settings)
    committed = committed_for(db, int(window_row["id"]))
    cost, duration, _ = estimate_for(db, window_row, task_kind, model, repo_id, settings)
    remaining = state.remaining if state.remaining is not None else 0.0
    headroom = max(0.0, remaining - forecast.demand - reserve - committed)
    jobs_fit = int(math.floor((headroom + 1e-9) / cost)) if cost > 0 else 0

    blocked = None
    if state.ts is None:
        blocked = "no usage reading yet"
    elif state.reset_at and now >= state.reset_at:
        blocked = "awaiting a fresh reading for the next cycle"
    elif state.reset_at and now >= state.reset_at - timedelta(minutes=settings.stop_before_reset_minutes):
        blocked = "inside pre-reset stop margin"
    elif (now - state.ts).total_seconds() > settings.stale_after_minutes * 60:
        blocked = f"stale reading ({state.ts.isoformat()} UTC)"
    conflict = conflict_reason(db, int(window_row["id"]), now)
    if conflict:
        blocked = conflict


    latest_start = latest_safe_start(
        state.reset_at,
        jobs_fit,
        duration,
        settings.max_concurrent_per_pool,
        settings.margin_minutes,
    )
    return WindowPlan(
        window_id=int(window_row["id"]),
        pool_id=int(window_row["pool_id"]),
        kind=window_row["kind"],
        unit=window_row["unit"],
        state=state,
        forecast=forecast,
        reserve=reserve,
        committed=committed,
        headroom=headroom,
        cost=cost,
        duration_minutes=duration,
        jobs_fit=jobs_fit,
        blocked=blocked,
        reset_at=state.reset_at,
        latest_start=latest_start,
    )


def pool_window_plans(
    db: DB,
    pool_id: int,
    now: datetime,
    settings: Settings,
    task_kind: str = "review",
    model: str = "",
    repo_id: int = 0,
) -> list[WindowPlan]:
    rows = db.q("SELECT * FROM windows WHERE pool_id = ? ORDER BY id", (pool_id,))
    return [window_plan(db, row, now, settings, task_kind, model, repo_id) for row in rows]


def apply_projected_waste(plans: list[WindowPlan], backlog_jobs: int, now: datetime, settings: Settings) -> int:
    """Fill projected_waste across a pool; return executable jobs before expiry.

    A job must fit every window of the pool. Time before each window's reset
    bounds how many sequential jobs can still complete.
    """
    if not plans:
        return 0
    executable = max(0, backlog_jobs)
    for plan in plans:
        executable = min(executable, plan.jobs_fit)
        if plan.reset_at is None:
            continue
        available_seconds = (plan.reset_at - now).total_seconds() - settings.margin_minutes * 60
        if available_seconds <= 0 or plan.duration_minutes <= 0:
            executable = 0
            continue
        waves = int(available_seconds // (plan.duration_minutes * 60))
        executable = min(executable, waves * settings.max_concurrent_per_pool)
    for plan in plans:
        plan.projected_waste = max(0.0, plan.headroom - executable * plan.cost)
    return executable


def rows_to_plans_summary(plans: Iterable[WindowPlan]) -> list[dict]:
    return [p.as_dict() for p in plans]


def headroom_of(remaining: float, forecast: float, reserve: float, committed: float) -> float:
    """Single definition of the headroom rule used everywhere."""
    return max(0.0, remaining - forecast - reserve - committed)


def jobs_that_fit(headroom: float, cost: float) -> int:
    if cost <= 0:
        return 0
    return max(0, int(math.floor((headroom + 1e-9) / cost)))
