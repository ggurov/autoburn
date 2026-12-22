from __future__ import annotations

from datetime import datetime, timedelta, timezone

from autoburn.accounting import (
    forecast_for,
    headroom_of,
    jobs_that_fit,
    latest_safe_start,
    reserve_for,
    window_plan,
)
from autoburn.util import iso

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


def test_stated_scheduler_case():
    available = headroom_of(40, 12, 5, 3)
    assert available == 20
    first = min(jobs_that_fit(available, 2), jobs_that_fit(6, 2))
    assert first == 3
    assert 10 - first == 7
    # One more 5-hour window allows six credits: 3 more jobs, 8 unused.
    wasted = available - (first * 2 + jobs_that_fit(6, 2) * 2)
    assert wasted == 8


def test_latest_safe_start_backwards_from_expiry():
    expiry = datetime(2026, 12, 22, 18, 0, tzinfo=timezone.utc)
    start = latest_safe_start(expiry, 4, 15, 1, 10)
    assert start == datetime(2026, 12, 22, 16, 50, tzinfo=timezone.utc)


def test_percent_windows_stay_in_percent_units():
    assert headroom_of(40, 12, 5, 3) == 20
    assert jobs_that_fit(headroom_of(10, 2, 5, 0), 5) == 0
    assert jobs_that_fit(headroom_of(100, 20, 5, 0), 5) == 15


def test_reserve_defaults_to_five_percent(settings):
    class Row(dict):
        def __getitem__(self, key):
            return dict.__getitem__(self, key)

    assert reserve_for(Row(limit_amount=100, reserve_amount=None), settings) == 5.0
    assert reserve_for(Row(limit_amount=100, reserve_amount=7), settings) == 7.0


def _pool_with_window(db, *, limit=100, reset_in_hours=12):
    pool_id = db.save(
        "INSERT INTO pools(name, provider, created_at) VALUES ('p', 'simulator', ?)",
        (iso(NOW),),
    )
    account_id = db.save(
        "INSERT INTO accounts(name, provider, harness, model, pool_id, created_at) "
        "VALUES ('a', 'simulator', 'simulator', 'm', ?, ?)",
        (pool_id, iso(NOW)),
    )
    window_id = db.save(
        "INSERT INTO windows(pool_id, kind, unit, limit_amount, reset_at, default_job_cost, "
        "default_duration_minutes, created_at) VALUES (?, 'monthly', 'credits', ?, ?, 2, 15, ?)",
        (pool_id, limit, iso(NOW + timedelta(hours=reset_in_hours)), iso(NOW)),
    )
    return pool_id, account_id, window_id


def test_forecast_subtracts_autoburn_and_uses_remaining_time(db, settings):
    pool_id, account_id, window_id = _pool_with_window(db)
    repo_id = db.save(
        "INSERT INTO repos(slug, default_ref, created_at) VALUES ('o/r', 'main', ?)", (iso(NOW),)
    )
    db.save(
        "INSERT INTO usage_snapshots(account_id, pool_id, window_id, ts, used, remaining, "
        "limit_amount, unit, source, precision, reset_at) VALUES (?, ?, ?, ?, 0, 100, 100, 'credits', "
        "'manual', 'manual', ?)",
        (account_id, pool_id, window_id, iso(NOW - timedelta(hours=4)), iso(NOW + timedelta(hours=12))),
    )
    db.save(
        "INSERT INTO usage_snapshots(account_id, pool_id, window_id, ts, used, remaining, "
        "limit_amount, unit, source, precision, reset_at) VALUES (?, ?, ?, ?, 10, 90, 100, 'credits', "
        "'manual', 'manual', ?)",
        (account_id, pool_id, window_id, iso(NOW - timedelta(hours=2)), iso(NOW + timedelta(hours=12))),
    )
    job_id = db.save(
        "INSERT INTO jobs(repo_id, account_id, pool_id, state, created_at) VALUES (?, ?, ?, 'done', ?)",
        (repo_id, account_id, pool_id, iso(NOW - timedelta(hours=2))),
    )
    db.save(
        "INSERT INTO reservations(job_id, window_id, amount, unit, state, created_at, reconciled_at) "
        "VALUES (?, ?, 4, 'credits', 'consumed', ?, ?)",
        (job_id, window_id, iso(NOW - timedelta(hours=3)), iso(NOW - timedelta(hours=1))),
    )
    window = db.one("SELECT * FROM windows WHERE id = ?", (window_id,))
    forecast = forecast_for(db, window, NOW, settings)
    assert forecast.basis == "measured_interactive"
    # 10 total - 4 autoburn = 6 over 2h = 3/h; 12h left = 36
    assert abs(forecast.demand - 36) < 0.01


def test_forecast_cold_start_is_conservative(db, settings):
    pool_id, account_id, window_id = _pool_with_window(db, limit=40)
    window = db.one("SELECT * FROM windows WHERE id = ?", (window_id,))
    forecast = forecast_for(db, window, NOW, settings)
    assert forecast.basis == "cold_start"
    assert forecast.demand == settings.cold_start_fraction * 40


def test_window_plan_blocks_stale_and_preset(db, settings):
    pool_id, account_id, window_id = _pool_with_window(db, reset_in_hours=12)
    db.save(
        "INSERT INTO usage_snapshots(account_id, pool_id, window_id, ts, used, remaining, "
        "limit_amount, unit, source, precision, reset_at) VALUES (?, ?, ?, ?, 10, 90, 100, 'credits', "
        "'manual', 'manual', ?)",
        (account_id, pool_id, window_id, iso(NOW - timedelta(hours=4)), iso(NOW + timedelta(hours=12))),
    )
    window = db.one("SELECT * FROM windows WHERE id = ?", (window_id,))
    plan = window_plan(db, window, NOW, settings)
    assert plan.blocked and "stale" in plan.blocked

    reset_soon = NOW + timedelta(minutes=3)
    db.save("UPDATE windows SET reset_at = ? WHERE id = ?", (iso(reset_soon), window_id))
    db.save(
        "INSERT INTO usage_snapshots(account_id, pool_id, window_id, ts, used, remaining, "
        "limit_amount, unit, source, precision, reset_at) VALUES (?, ?, ?, ?, 10, 90, 100, 'credits', "
        "'manual', 'manual', ?)",
        (account_id, pool_id, window_id, iso(NOW - timedelta(minutes=1)), iso(reset_soon)),
    )
    plan = window_plan(db, window, NOW, settings)
    assert plan.blocked and "pre-reset" in plan.blocked
