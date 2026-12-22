"""Import an editable TOML config with secret references only."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from .config import Settings
from .db import DB
from .providers import get_provider, normalize
from .util import iso, parse_iso, utc_now


class ConfigError(ValueError):
    pass


def _check_secret_ref(ref: str | None) -> str | None:
    if not ref:
        return None
    if not (ref.startswith("env:") or ref.startswith("file:")):
        raise ConfigError(
            f"key_ref {ref!r} must be env:NAME or file:/path; inline secrets are refused"
        )
    return ref


def _pool(db: DB, name: str, provider: str) -> int:
    row = db.one("SELECT id FROM pools WHERE name = ?", (name,))
    if row:
        return int(row["id"])
    return db.save(
        "INSERT INTO pools(name, provider, notes, created_at) VALUES (?, ?, NULL, ?)",
        (name, normalize(provider), iso(utc_now())),
    )


def _account(db: DB, settings: Settings, spec: dict) -> int:
    name = str(spec.get("name") or "").strip()
    if not name:
        raise ConfigError("each [[account]] needs a name")
    provider_id = normalize(str(spec.get("provider") or ""))
    provider = get_provider(provider_id)
    pool_name = str(spec.get("pool") or name)
    pool_id = _pool(db, pool_name, provider_id)
    model = str(spec.get("model") or "default")
    models = spec.get("models") or [model]
    key_ref = _check_secret_ref(spec.get("key_ref"))
    home = settings.account_home(name)
    home.mkdir(parents=True, exist_ok=True)
    harness = str(spec.get("harness") or provider.name)
    exec_template = str(spec.get("exec_template") or "") or None
    existing = db.one("SELECT id FROM accounts WHERE name = ?", (name,))
    if existing:
        db.save(
            "UPDATE accounts SET provider = ?, harness = ?, model = ?, pool_id = ?, key_ref = ?, "
            "home_dir = ?, models_json = ?, exec_template = ? WHERE id = ?",
            (
                provider_id,
                harness,
                model,
                pool_id,
                key_ref,
                str(home),
                json.dumps(models),
                exec_template,
                int(existing["id"]),
            ),
        )
        return int(existing["id"])
    return db.save(
        "INSERT INTO accounts(name, provider, harness, model, pool_id, enabled, opt_in, "
        "subscription_only, paid_fallback_disabled, key_ref, home_dir, models_json, exec_template, "
        "created_at) VALUES (?, ?, ?, ?, ?, 0, 0, 1, 0, ?, ?, ?, ?, ?)",
        (
            name,
            provider_id,
            harness,
            model,
            pool_id,
            key_ref,
            str(home),
            json.dumps(models),
            exec_template,
            iso(utc_now()),
        ),
    )


def import_config(settings: Settings, path: Path) -> dict:
    if not path.exists():
        raise ConfigError(f"config not found: {path}")
    with open(path, "rb") as handle:
        data = tomllib.load(handle)
    db = DB(settings.db_path)
    counts = {"pools": 0, "accounts": 0, "windows": 0, "repos": 0}
    now = utc_now()

    for spec in data.get("pool", []):
        _pool(db, str(spec.get("name")), str(spec.get("provider") or "simulator"))
        counts["pools"] += 1

    for spec in data.get("window", []):
        pool_name = str(spec.get("pool") or "")
        pool = db.one("SELECT * FROM pools WHERE name = ?", (pool_name,))
        if not pool:
            raise ConfigError(f"window references unknown pool {pool_name!r}")
        kind = str(spec.get("kind") or "").strip()
        if not kind:
            raise ConfigError("window needs a kind (5h, weekly, monthly, ...)")
        unit = str(spec.get("unit") or "credits")
        limit = spec.get("limit")
        reset_at = parse_iso(str(spec.get("reset_at") or "")) if spec.get("reset_at") else None
        interval_hours = spec.get("reset_interval_hours")
        interval = int(float(interval_hours) * 3600) if interval_hours else None
        existing = db.one("SELECT id FROM windows WHERE pool_id = ? AND kind = ?", (int(pool["id"]), kind))
        values = (
            unit,
            limit,
            iso(reset_at) if reset_at else None,
            interval,
            spec.get("default_job_cost"),
            spec.get("default_duration_minutes"),
            spec.get("reserve_amount"),
            spec.get("forecast_override"),
        )
        if existing:
            db.save(
                "UPDATE windows SET unit = ?, limit_amount = ?, reset_at = ?, reset_interval_seconds = ?, "
                "default_job_cost = ?, default_duration_minutes = ?, reserve_amount = ?, "
                "forecast_override = ? WHERE id = ?",
                values + (int(existing["id"]),),
            )
        else:
            db.save(
                "INSERT INTO windows(pool_id, kind, unit, limit_amount, reset_at, reset_interval_seconds, "
                "default_job_cost, default_duration_minutes, reserve_amount, forecast_override, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(pool["id"]), kind) + values + (iso(now),),
            )
        counts["windows"] += 1

    for spec in data.get("account", []):
        _account(db, settings, spec)
        counts["accounts"] += 1

    for spec in data.get("repo", []):
        slug = str(spec.get("slug") or "").strip()
        if not slug:
            raise ConfigError("repo needs a slug")
        ref = str(spec.get("ref") or "main")
        checks = spec.get("checks") or []
        prompts = spec.get("prompts") or []
        local_path = spec.get("local_path")
        existing = db.one("SELECT id FROM repos WHERE slug = ?", (slug,))
        payload = (
            ref,
            str(local_path) if local_path else None,
            json.dumps(checks),
            json.dumps(prompts),
        )
        if existing:
            db.save(
                "UPDATE repos SET default_ref = ?, local_path = ?, checks_json = ?, prompts_json = ? "
                "WHERE id = ?",
                payload + (int(existing["id"]),),
            )
            repo_id = int(existing["id"])
        else:
            repo_id = db.save(
                "INSERT INTO repos(slug, default_ref, local_path, read_only, checks_json, prompts_json, "
                "created_at) VALUES (?, ?, ?, 1, ?, ?, ?)",
                (
                    slug,
                    ref,
                    str(local_path) if local_path else None,
                    json.dumps(checks),
                    json.dumps(prompts),
                    iso(now),
                ),
            )
        accounts = spec.get("accounts") or []
        if not accounts:
            accounts = [row["name"] for row in db.q("SELECT name FROM accounts")]
        models = spec.get("models") or []
        for index, account_name in enumerate(accounts):
            account = db.one("SELECT id, model FROM accounts WHERE name = ?", (account_name,))
            if not account:
                raise ConfigError(f"repo {slug} references unknown account {account_name!r}")
            model = models[index] if index < len(models) else None
            db.save(
                "INSERT OR REPLACE INTO repo_accounts(repo_id, account_id, model) VALUES (?, ?, ?)",
                (repo_id, int(account["id"]), model or account["model"]),
            )
        counts["repos"] += 1
    return counts
