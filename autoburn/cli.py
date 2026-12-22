"""autoburn command line."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, bootstrap, github, importer, queueing
from .clock import Clock
from .config import Settings
from .db import DB
from .providers import get_provider, normalize, providers, store_key
from .providers.base import ProviderUnavailable, account_key, base_env, read_secret_ref
from .scheduler import Scheduler
from .util import ensure_dir, iso, parse_iso, utc_now

DEFAULT_MODELS = {
    "simulator": "sim-1",
    "opencode": "opencode/grok-code",
    "command-code": "glm-5.4",
    "claude": "sonnet",
    "codex": "gpt-6.1-codex",
    "cursor": "grok-4.7",
    "zai": "glm-5.4",
    "gemini": "gemini-3-pro",
    "omp": "zai/glm-5.3-flash",
}

DEFAULT_HARNESS = {
    "simulator": "simulator",
    "opencode": "opencode",
    "command-code": "cmd",
    "claude": "claude",
    "codex": "codex-app-server",
    "cursor": "grok",
    "zai": "claude",
    "gemini": "antigravity",
    "omp": "omp",
}

HARNESS_BINARY = {
    "simulator": None,
    "opencode": "opencode",
    "command-code": "cmd",
    "claude": "claude",
    "codex": "codex",
    "cursor": "grok",
    "zai": "claude",
    "gemini": "antigravity",
    "omp": "omp",
}


def _settings(args) -> Settings:
    settings = Settings.load()
    if getattr(args, "data", None):
        settings.data_dir = Path(args.data)
    if getattr(args, "config", None):
        settings.config_dir = Path(args.config)
    return settings


def _db(settings: Settings) -> DB:
    settings.ensure_dirs()
    return DB(settings.db_path)


def _print_table(headers: list[str], rows: list[list[str]]) -> None:
    if not rows:
        print("(none)")
        return
    widths = [len(h) for h in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(str(cell)))
    print("  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)))
    for row in rows:
        print("  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row)))


def _account_env(settings: Settings, account) -> dict[str, str]:
    home = Path(account["home_dir"] or settings.account_home(account["name"]))
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["AUTOBURN_ACCOUNT"] = account["name"]
    env["PATH"] = env.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    try:
        key = account_key(account)
    except ProviderUnavailable:
        key = None
    provider = account["provider"]
    if provider == "omp":
        env["PI_CODING_AGENT_DIR"] = str(settings.omp_agent_dir)
    if key and provider == "command-code":
        env["COMMAND_CODE_API_KEY"] = key
    elif key and provider == "cursor":
        env["XAI_API_KEY"] = key
    elif key and provider == "zai":
        env["ANTHROPIC_AUTH_TOKEN"] = key
        env["ANTHROPIC_BASE_URL"] = "https://api.z.ai/api/anthropic"
        env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = account["model"]
        env["ANTHROPIC_DEFAULT_SONNET_MODEL"] = account["model"]
        env["ANTHROPIC_DEFAULT_OPUS_MODEL"] = account["model"]
    return env


# Commands -----------------------------------------------------------------

def cmd_init(args) -> int:
    settings = _settings(args)
    bootstrap.init_install(settings, quiet=args.quiet)
    return 0


def _ensure_pool(db: DB, name: str, provider: str) -> int:
    row = db.one("SELECT id FROM pools WHERE name = ?", (name,))
    if row:
        return int(row["id"])
    return db.save(
        "INSERT INTO pools(name, provider, notes, created_at) VALUES (?, ?, NULL, ?)",
        (name, provider, iso(utc_now())),
    )


def cmd_account_add(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    provider_id = normalize(args.provider)
    try:
        provider = get_provider(provider_id)
    except ProviderUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    name = args.name or provider_id
    if db.one("SELECT id FROM accounts WHERE name = ?", (name,)):
        print(f"error: account {name!r} already exists", file=sys.stderr)
        return 2
    pool_name = args.pool or name
    pool_id = _ensure_pool(db, pool_name, provider_id)
    model = args.model or DEFAULT_MODELS.get(provider_id, "default")
    models = [item.strip() for item in (args.models or model).split(",") if item.strip()]
    harness = args.harness or DEFAULT_HARNESS.get(provider_id, provider_id)
    home = ensure_dir(settings.account_home(name), 0o700)
    key_ref = args.key_ref
    if args.key_stdin:
        if key_ref:
            print("error: use either --key-stdin or --key-ref", file=sys.stderr)
            return 2
        key = sys.stdin.readline().strip()
        if not key:
            key = getpass.getpass("key: ")
        key_ref = f"file:{store_key(settings, name, key)}"
    if key_ref and not (key_ref.startswith("env:") or key_ref.startswith("file:")):
        print("error: --key-ref must be env:NAME or file:/path", file=sys.stderr)
        return 2
    paid_fallback_disabled = 1 if (args.no_paid_fallback or provider_id == "simulator") else 0
    account_id = db.save(
        "INSERT INTO accounts(name, provider, harness, model, pool_id, enabled, opt_in, "
        "subscription_only, paid_fallback_disabled, key_ref, home_dir, models_json, exec_template, "
        "created_at) VALUES (?, ?, ?, ?, ?, 0, 0, 1, ?, ?, ?, ?, ?, ?)",
        (
            name,
            provider_id,
            harness,
            model,
            pool_id,
            paid_fallback_disabled,
            key_ref,
            str(home),
            json.dumps(models),
            args.exec_template,
            iso(utc_now()),
        ),
    )
    print(f"account {name} added (id {account_id}, provider {provider_id}, pool {pool_name})")
    if provider.needs_fallback_confirmation and not paid_fallback_disabled:
        print("note: enabling will ask you to confirm a subscription-only setup:")
        print("      " + provider.fallback_setting)
    if not provider.supports_usage:
        print("note: usage is not machine-readable; import readings with `autoburn usage record`")
    return 0


def cmd_account_list(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    rows = db.q(
        "SELECT a.*, p.name AS pool_name FROM accounts a JOIN pools p ON p.id = a.pool_id ORDER BY a.name"
    )
    out = []
    for row in rows:
        out.append(
            [
                row["name"],
                row["provider"],
                row["pool_name"],
                row["model"],
                "on" if row["enabled"] else "off",
                "yes" if row["opt_in"] else "no",
                "paused" if row["paused"] else "-",
                row["last_usage_status"] or "-",
            ]
        )
    _print_table(["name", "provider", "pool", "model", "enabled", "opt-in", "state", "usage"], out)
    return 0


def cmd_account_show(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    row = db.one(
        "SELECT a.*, p.name AS pool_name FROM accounts a JOIN pools p ON p.id = a.pool_id WHERE a.name = ?",
        (args.name,),
    )
    if not row:
        print("account not found", file=sys.stderr)
        return 2
    data = {key: row[key] for key in row.keys()}
    key_ref = data.pop("key_ref", None)
    data["key_ref"] = key_ref
    data["home_dir"] = data.get("home_dir")
    data["windows"] = [dict(w) for w in db.q("SELECT * FROM windows WHERE pool_id = ?", (int(row["pool_id"]),))]
    data["recent_snapshots"] = [
        dict(s)
        for s in db.q(
            "SELECT ts, used, remaining, limit_amount, unit, source, precision, reset_at "
            "FROM usage_snapshots WHERE account_id = ? ORDER BY id DESC LIMIT 20",
            (int(row["id"]),),
        )
    ]
    print(json.dumps(data, indent=2, default=str))
    return 0


def _confirm_fallback(account, provider, args) -> bool:
    if not provider.needs_fallback_confirmation or account["paid_fallback_disabled"]:
        return True
    print("This account needs a subscription-only confirmation:")
    print("  " + provider.fallback_setting)
    if getattr(args, "yes", False):
        return True
    if sys.stdin.isatty():
        answer = input("Confirm this external setting is in place [y/N]: ").strip().lower()
        return answer == "y"
    print("refusing to enable without confirmation; pass --yes after checking the setting", file=sys.stderr)
    return False


def _enable_account(args, enable: bool) -> int:
    settings = _settings(args)
    db = _db(settings)
    row = db.one("SELECT * FROM accounts WHERE name = ?", (args.account,))
    if not row:
        print(f"account {args.account!r} not found", file=sys.stderr)
        return 2
    if not enable:
        db.save("UPDATE accounts SET enabled = 0 WHERE id = ?", (int(row["id"]),))
        print(f"account {args.account} disabled")
        return 0
    provider = get_provider(row["provider"])
    if not _confirm_fallback(row, provider, args):
        return 2
    db.save(
        "UPDATE accounts SET enabled = 1, opt_in = 1, paid_fallback_disabled = ?, paused = 0 WHERE id = ?",
        (1 if (row["paid_fallback_disabled"] or provider.needs_fallback_confirmation) else 0, int(row["id"])),
    )
    print(f"account {args.account} enabled and opted in")
    if not provider.supports_usage:
        print("note: " + provider.usage_note)
    if not db.one("SELECT id FROM windows WHERE pool_id = ?", (int(row["pool_id"]),)):
        print("warning: this pool has no allowance windows; add them with `autoburn usage record`")
    return 0


def cmd_account_pause(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    if args.name:
        db.save("UPDATE accounts SET paused = ? WHERE name = ?", (1 if args.pause else 0, args.name))
    else:
        db.set_setting("paused", "1" if args.pause else "0")
    print("paused" if args.pause else "resumed")
    return 0


def cmd_account_login(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    row = db.one("SELECT * FROM accounts WHERE name = ?", (args.name,))
    if not row:
        print("account not found", file=sys.stderr)
        return 2
    provider = get_provider(row["provider"])
    key_ref = row["key_ref"]
    if args.key_stdin or (provider.name in ("zai",) and not key_ref):
        key = sys.stdin.readline().strip()
        if not key:
            key = getpass.getpass(f"secret for {args.name}: ")
        if not key:
            print("no key provided", file=sys.stderr)
            return 2
        ref = f"file:{store_key(settings, args.name, key)}"
        db.save("UPDATE accounts SET key_ref = ? WHERE id = ?", (ref, int(row["id"])))
        row = db.one("SELECT * FROM accounts WHERE id = ?", (int(row["id"]),))
        print(f"stored secret for {args.name} at {ref[5:]}")
        if provider.name == "zai":
            print("Z.ai quota: check the subscription page; no usage API is used.")
            return 0
    argv = provider.login_argv(row, settings)
    if not argv:
        print(provider.login_hint(row, settings))
        return 0
    env = _account_env(settings, row)
    try:
        proc = subprocess.run(argv, env=env, cwd=env["HOME"])
    except FileNotFoundError:
        print(f"error: {argv[0]} is not installed in this container", file=sys.stderr)
        print(provider.login_hint(row, settings))
        return 2
    if proc.returncode != 0:
        print(f"login command exited {proc.returncode}", file=sys.stderr)
        return proc.returncode
    print("login command finished; verify with `autoburn doctor`")
    return 0


def cmd_shell(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    env = os.environ.copy()
    if getattr(args, "account", None):
        row = db.one("SELECT * FROM accounts WHERE name = ?", (args.account,))
        if not row:
            print("account not found", file=sys.stderr)
            return 2
        env = _account_env(settings, row)
        print(f"account-scoped shell: {row['name']} (HOME={env['HOME']})")
    shell = env.get("SHELL") or "/bin/bash"
    if not Path(shell).exists():
        shell = "/bin/sh"
    try:
        os.chdir(env.get("HOME", str(settings.data_dir)))
    except OSError:
        pass
    os.execvpe(shell, [shell], env)
    return 0


def cmd_github_login(args) -> int:
    settings = _settings(args)
    settings.ensure_dirs()
    try:
        if args.device:
            info = github.device_login(settings, args.client_id)
        else:
            token_value = sys.stdin.readline().strip() if args.token_stdin else ""
            if not token_value:
                token_value = getpass.getpass("GitHub token (fine-grained read-only preferred): ")
            if not token_value:
                print("no token provided", file=sys.stderr)
                return 2
            info = github.login_with_token(settings, token_value)
    except github.GitHubError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(f"GitHub login verified for {info['login']}")
    print(f"scopes: {info['scopes'] or '(fine-grained / app)'}")
    for warning in info.get("warnings", []):
        print("warning: " + warning)
    return 0


def cmd_github_status(args) -> int:
    settings = _settings(args)
    data = github.load_token(settings)
    if not data:
        print("no GitHub token stored")
        return 1
    print(f"login: {data.get('login')}")
    print(f"scopes: {data.get('scopes') or '(fine-grained / app)'}")
    print(f"verified: {data.get('verified_at')}")
    for warning in data.get("warnings", []):
        print("warning: " + warning)
    return 0


def cmd_repo_add(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    slug = args.slug.strip()
    if not args.local_path and "/" not in slug:
        print("error: slug must be owner/repo unless --local-path is used", file=sys.stderr)
        return 2
    checks = args.checks.split(",") if args.checks else []
    prompts = args.prompts.split(",") if args.prompts else ["review-regressions", "missing-tests", "docs-vs-code"]
    existing = db.one("SELECT id FROM repos WHERE slug = ?", (slug,))
    now = iso(utc_now())
    if existing:
        repo_id = int(existing["id"])
        db.save(
            "UPDATE repos SET default_ref = ?, local_path = ?, checks_json = ?, prompts_json = ? WHERE id = ?",
            (args.ref, args.local_path, json.dumps(checks), json.dumps(prompts), repo_id),
        )
    else:
        repo_id = db.save(
            "INSERT INTO repos(slug, default_ref, local_path, read_only, checks_json, prompts_json, "
            "created_at) VALUES (?, ?, ?, 1, ?, ?, ?)",
            (slug, args.ref, args.local_path, json.dumps(checks), json.dumps(prompts), now),
        )
    account_names = [item.strip() for item in args.accounts.split(",")] if args.accounts else [
        row["name"] for row in db.q("SELECT name FROM accounts ORDER BY name")
    ]
    models = [item.strip() for item in args.models.split(",")] if args.models else []
    if not account_names:
        print("warning: no accounts exist yet; the repo has no eligible subscription")
    for index, name in enumerate(account_names):
        account = db.one("SELECT * FROM accounts WHERE name = ?", (name,))
        if not account:
            print(f"error: unknown account {name!r}", file=sys.stderr)
            return 2
        model = models[index] if index < len(models) else account["model"]
        db.save(
            "INSERT OR REPLACE INTO repo_accounts(repo_id, account_id, model) VALUES (?, ?, ?)",
            (repo_id, int(account["id"]), model),
        )
    print(f"repo {slug} added/updated (ref {args.ref}, {len(account_names)} account(s))")
    if not checks:
        print("note: no checks configured; job results will report checks as unrun")
    return 0


def cmd_repo_list(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    rows = db.q("SELECT * FROM repos ORDER BY slug")
    out = []
    for row in rows:
        accounts = db.q(
            "SELECT a.name, r.model FROM repo_accounts r JOIN accounts a ON a.id = r.account_id "
            "WHERE r.repo_id = ? ORDER BY a.name",
            (int(row["id"]),),
        )
        out.append(
            [
                row["slug"],
                row["default_ref"],
                row["last_reviewed_sha"][:12] if row["last_reviewed_sha"] else "-",
                ", ".join(f"{a['name']}:{a['model']}" for a in accounts) or "(none)",
            ]
        )
    _print_table(["repo", "ref", "last reviewed", "accounts:model"], out)
    return 0


def cmd_repo_issues(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    repo = db.one("SELECT * FROM repos WHERE slug = ?", (args.slug,))
    if not repo:
        print("repo not found", file=sys.stderr)
        return 2
    try:
        created = github.import_issues(db, settings, repo, args.label)
    except github.GitHubError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"imported {created} issue(s)")
    return 0


def cmd_prompt_add(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    path = Path(args.path)
    if not path.exists():
        print(f"error: {path} not found", file=sys.stderr)
        return 2
    body = path.read_text(encoding="utf-8")
    latest = queueing.latest_prompt(db, args.name)
    if latest and latest["sha256"] == queueing.sha256_text(body):
        print(f"prompt {args.name} unchanged at version {latest['version']}")
        return 0
    prompt_id = queueing.add_prompt(db, args.name, body)
    row = db.one("SELECT * FROM prompts WHERE id = ?", (prompt_id,))
    print(f"prompt {args.name} version {row['version']} added")
    return 0


def cmd_prompt_list(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    rows = db.q(
        "SELECT p.* FROM prompts p JOIN (SELECT name, MAX(version) AS v FROM prompts GROUP BY name) x "
        "ON x.name = p.name AND x.v = p.version ORDER BY p.name"
    )
    _print_table(
        ["name", "version", "sha256", "created"],
        [[r["name"], r["version"], r["sha256"][:12], r["created_at"]] for r in rows],
    )
    return 0


def cmd_task_add(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    repo = db.one("SELECT * FROM repos WHERE slug = ?", (args.repo,))
    if not repo:
        print("repo not found", file=sys.stderr)
        return 2
    prompt = queueing.latest_prompt(db, args.prompt) if args.prompt else None
    if args.prompt and not prompt:
        print(f"prompt {args.prompt!r} not found; add it first", file=sys.stderr)
        return 2
    body = ""
    if args.body_file:
        body = Path(args.body_file).read_text(encoding="utf-8")
    task_id = queueing.add_task(
        db,
        int(repo["id"]),
        kind="explicit",
        title=args.title,
        body=body,
        prompt_id=int(prompt["id"]) if prompt else None,
        priority=args.priority,
        force=args.force,
    )
    if not task_id:
        print("duplicate task ignored (use --force to add anyway)")
        return 0
    print(f"task {task_id} queued")
    return 0


def cmd_task_list(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    rows = db.q(
        "SELECT t.*, r.slug FROM tasks t JOIN repos r ON r.id = t.repo_id ORDER BY t.state, t.priority, t.id"
    )
    _print_table(
        ["id", "repo", "kind", "priority", "state", "title"],
        [[r["id"], r["slug"], r["kind"], r["priority"], r["state"], r["title"]] for r in rows],
    )
    return 0


def cmd_usage_record(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    account = db.one("SELECT * FROM accounts WHERE name = ?", (args.account,))
    if not account:
        print("account not found", file=sys.stderr)
        return 2
    scheduler = Scheduler(db, settings)
    reset_at = parse_iso(args.reset_at) if args.reset_at else None
    scheduler.manual_usage(
        account,
        args.kind,
        remaining=args.remaining,
        limit=args.limit,
        unit=args.unit,
        reset_at=reset_at,
        used=args.used,
        source=args.source,
    )
    print(f"recorded {args.kind} reading for {args.account}: remaining={args.remaining} {args.unit}")
    return 0


def cmd_usage_show(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    rows = db.q(
        "SELECT a.name AS account, w.kind, w.unit, s.ts, s.used, s.remaining, s.limit_amount, "
        "s.source, s.precision, s.reset_at FROM usage_snapshots s "
        "JOIN windows w ON w.id = s.window_id JOIN accounts a ON a.id = s.account_id "
        "WHERE s.id IN (SELECT MAX(id) FROM usage_snapshots GROUP BY window_id, account_id) "
        "ORDER BY a.name, w.kind"
    )
    _print_table(
        ["account", "window", "unit", "used", "remaining", "limit", "source", "as of", "reset"],
        [
            [
                r["account"],
                r["kind"],
                r["unit"],
                r["used"],
                r["remaining"],
                r["limit_amount"],
                r["source"],
                r["ts"],
                r["reset_at"],
            ]
            for r in rows
        ],
    )
    return 0


def _doctor(settings: Settings, db: DB) -> list[tuple[str, str]]:
    checks: list[tuple[str, str]] = []
    checks.append(("ok", f"data dir {settings.data_dir}"))
    try:
        probe = settings.data_dir / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        checks.append(("ok", "data dir is writable"))
    except OSError as exc:
        checks.append(("fail", f"data dir is not writable: {exc}"))
    migrations = db.q("SELECT version FROM schema_migrations")
    checks.append(("ok", f"{len(migrations)} migration(s) applied"))
    prompts = db.q("SELECT name FROM prompts GROUP BY name")
    if prompts:
        checks.append(("ok", f"{len(prompts)} prompt(s): " + ", ".join(r["name"] for r in prompts)))
    else:
        checks.append(("warn", "no prompts; run `autoburn prompt add`"))
    accounts = db.q("SELECT a.*, p.name AS pool_name FROM accounts a JOIN pools p ON p.id = a.pool_id")
    if not accounts:
        checks.append(("warn", "no accounts configured"))
    for account in accounts:
        provider = get_provider(account["provider"])
        prefix = f"account {account['name']}"
        if account["paused"]:
            checks.append(("warn", f"{prefix} is paused"))
        if not account["enabled"]:
            checks.append(("warn", f"{prefix} is disabled"))
        if provider.needs_fallback_confirmation and not account["paid_fallback_disabled"]:
            checks.append(("warn", f"{prefix} has not confirmed: {provider.fallback_setting}"))
        windows = db.q("SELECT kind FROM windows WHERE pool_id = ?", (int(account["pool_id"]),))
        if not windows:
            checks.append(("warn", f"{prefix} pool has no windows"))
        binary = HARNESS_BINARY.get(account["provider"])
        if binary and not shutil.which(binary):
            checks.append(("warn", f"{prefix}: harness binary {binary!r} not found"))
        if account["key_ref"]:
            try:
                if read_secret_ref(account["key_ref"]) is None:
                    checks.append(("warn", f"{prefix}: key reference is unresolved"))
                else:
                    checks.append(("ok", f"{prefix}: secret reference resolves"))
            except (PermissionError, ValueError) as exc:
                checks.append(("fail", f"{prefix}: {exc}"))
        if provider.supports_usage:
            checks.append(("ok", f"{prefix}: usage via {provider.usage_note}"))
        else:
            checks.append(("warn", f"{prefix}: {provider.usage_note}"))
        if not provider.supports_execution:
            checks.append(("warn", f"{prefix}: execution disabled ({provider.usage_note})"))
        if provider.name == "omp":
            if not settings.omp_agent_dir.is_dir():
                checks.append(("fail", f"{prefix}: OMP agent dir {settings.omp_agent_dir} is missing"))
            else:
                checks.append(("ok", f"{prefix}: OMP agent dir {settings.omp_agent_dir}"))
            omp_env = settings.omp_agent_dir / ".env"
            if omp_env.exists() and (omp_env.stat().st_mode & 0o077):
                checks.append(("fail", f"{prefix}: {omp_env} is group/world readable"))
    repos = db.q("SELECT * FROM repos")
    for repo in repos:
        mapped = db.q("SELECT * FROM repo_accounts WHERE repo_id = ?", (int(repo["id"]),))
        if not mapped:
            checks.append(("warn", f"repo {repo['slug']} has no allowed accounts"))
        if repo["local_path"] and not Path(repo["local_path"]).exists():
            checks.append(("fail", f"repo {repo['slug']} local path missing"))
        if not repo["local_path"] and not github.token(settings):
            checks.append(("warn", f"repo {repo['slug']} needs a GitHub token"))
    if github.token(settings):
        checks.append(("ok", "GitHub token stored"))
        for warning in (github.load_token(settings) or {}).get("warnings", []):
            checks.append(("warn", warning))
    else:
        checks.append(("warn", "no GitHub token; remote repos cannot run"))
    if Path("/var/run/docker.sock").exists():
        checks.append(("warn", "Docker socket is visible; ensure it is never mounted into this container"))
    else:
        checks.append(("ok", "no Docker socket in the container"))
    secrets = settings.secrets_dir
    if secrets.exists():
        bad = [p.name for p in secrets.iterdir() if p.is_file() and (p.stat().st_mode & 0o077)]
        if bad:
            checks.append(("fail", f"secret files with loose permissions: {', '.join(bad)}"))
        else:
            checks.append(("ok", "secret files are 0600 or tighter"))
    return checks


def cmd_doctor(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    checks = _doctor(settings, db)
    if args.json:
        print(json.dumps({"checks": [{"level": level, "message": msg} for level, msg in checks]}, indent=2))
    else:
        for level, message in checks:
            print(f"[{level.upper():4}] {message}")
        failures = sum(1 for level, _ in checks if level == "fail")
        warnings = sum(1 for level, _ in checks if level == "warn")
        print(f"\n{failures} failure(s), {warnings} warning(s)")
    return 1 if any(level == "fail" for level, _ in checks) else 0


def _print_plan(plan) -> None:
    print(f"plan at {iso(plan.now)}")
    if not plan.decisions:
        print("  no enabled accounts")
    for decision in plan.decisions:
        print(f"\n[{decision.account_name}] {decision.provider} · {decision.model} · pool {decision.pool_name}")
        print(f"  state: {decision.state} — {decision.reason}")
        for window in decision.windows:
            print(
                "  {kind:<8} {unit:<8} remaining={remaining} forecast={forecast} reserve={reserve} "
                "committed={committed} headroom={headroom} cost/job={cost} fits={jobs_fit}".format(
                    kind=window["kind"],
                    unit=window["unit"],
                    remaining=window["remaining"],
                    forecast=round(window["forecast"], 2),
                    reserve=round(window["reserve"], 2),
                    committed=round(window["committed"], 2),
                    headroom=round(window["headroom"], 2),
                    cost=round(window["cost"], 2),
                    jobs_fit=window["jobs_fit"],
                )
            )
            print(
                f"           reset={window['reset_at']} start_by={window['latest_start']} "
                f"projected_waste={round(window['projected_waste'], 2)} basis={window['forecast_basis']}"
            )
        print(f"  next start: {decision.next_start or '-'}  latest safe start: {decision.latest_start or '-'}")
    if plan.candidates:
        print("\nwould reserve and dispatch (dry run):")
        for candidate in plan.candidates:
            print(
                f"  task {candidate.task_id} · {candidate.prompt_name} v{candidate.prompt_version} · "
                f"account {candidate.account_id} · sha {candidate.sha[:12]} · cost {candidate.cost_json}"
            )
    else:
        print("\nno task fits right now")
    for note in plan.notes:
        print("note: " + note)


def cmd_plan(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    scheduler = Scheduler(db, settings)
    errors = scheduler.refresh_usage()
    scheduler._reconcile()
    plan = scheduler.plan()
    if args.json:
        payload = plan.as_dict()
        payload["usage_errors"] = errors
        print(json.dumps(payload, indent=2))
    else:
        _print_plan(plan)
        for error in errors:
            print(f"usage error: {error}")
    return 0


def cmd_enable(args) -> int:
    return _enable_account(args, True)


def cmd_disable(args) -> int:
    return _enable_account(args, False)


def cmd_pause(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    db.set_setting("paused", "1")
    print("global pause is on")
    return 0


def cmd_resume(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    if args.account:
        db.save("UPDATE accounts SET paused = 0 WHERE name = ?", (args.account,))
    else:
        db.set_setting("paused", "0")
        print("global pause is off")
    return 0


def cmd_dry_run(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    if args.state == "status":
        print("on" if db.setting("dry_run", "0") == "1" else "off")
        return 0
    db.set_setting("dry_run", "1" if args.state == "on" else "0")
    print(f"dry-run {args.state}")
    return 0


def _summary(result: dict) -> str:
    lines = [
        f"tick {result['tick']}: {len(result['executed'])} job(s)",
    ]
    for item in result["executed"]:
        status = "ok" if item["ok"] else f"failed: {item['error']}"
        lines.append(f"  job {item['job']}: {status} ({item['findings']} finding(s))")
    if result["recovered"]:
        lines.append(f"  recovered {result['recovered']} interrupted job(s)")
    for error in result["usage_errors"]:
        lines.append("  usage error: " + error)
    return "\n".join(lines)


def cmd_run(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    scheduler = Scheduler(db, settings)
    if args.once:
        print(_summary(scheduler.run_once()))
        return 0
    print("scheduler loop; Ctrl-C to stop")
    try:
        scheduler.loop()
    except KeyboardInterrupt:
        print("stopped")
    return 0


def cmd_serve(args) -> int:
    settings = _settings(args)
    settings.ensure_dirs()
    db = DB(settings.db_path)
    Scheduler(db, settings).recover_interrupted()
    from .web.app import create_app

    import uvicorn

    host = args.host or settings.host
    port = args.port or settings.port
    print(f"dashboard: http://{host}:{port}/")
    uvicorn.run(create_app(settings), host=host, port=port, log_level="info")
    return 0


def cmd_supervisor(args) -> int:
    settings = _settings(args)
    settings.ensure_dirs()
    db = DB(settings.db_path)
    scheduler = Scheduler(db, settings)
    scheduler.recover_interrupted()
    stop = threading.Event()
    thread = threading.Thread(target=scheduler.loop, args=(stop,), name="autoburn-scheduler", daemon=True)
    thread.start()
    try:
        from .web.app import create_app
        import uvicorn

        uvicorn.run(
            create_app(settings),
            host=settings.host,
            port=settings.port,
            log_level="info",
        )
    finally:
        stop.set()
    return 0


def cmd_job_list(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    rows = db.q(
        "SELECT j.*, a.name AS account, r.slug FROM jobs j JOIN accounts a ON a.id = j.account_id "
        "JOIN repos r ON r.id = j.repo_id ORDER BY j.id DESC LIMIT ?",
        (args.limit,),
    )
    _print_table(
        ["id", "repo", "account", "state", "sha", "findings", "started", "finished"],
        [
            [
                r["id"],
                r["slug"],
                r["account"],
                r["state"],
                (r["sha"] or "")[:12],
                r["findings_count"],
                r["started_at"] or "-",
                r["finished_at"] or "-",
            ]
            for r in rows
        ],
    )
    return 0


def cmd_job_show(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    job = db.one(
        "SELECT j.*, a.name AS account, r.slug FROM jobs j JOIN accounts a ON a.id = j.account_id "
        "JOIN repos r ON r.id = j.repo_id WHERE j.id = ?",
        (args.id,),
    )
    if not job:
        print("job not found", file=sys.stderr)
        return 2
    print(json.dumps({key: job[key] for key in job.keys()}, indent=2, default=str))
    print("\nfindings:")
    for finding in db.q("SELECT * FROM findings WHERE job_id = ? ORDER BY id", (args.id,)):
        print(
            f"  #{finding['id']} [{finding['state']}] {finding['file']}:{finding['line']} "
            f"{finding['title']}"
        )
    print("\nartifacts:")
    for artifact in db.q("SELECT kind, path, sha256 FROM artifacts WHERE job_id = ?", (args.id,)):
        print(f"  {artifact['kind']}: {artifact['path']} ({artifact['sha256'][:12]})")
    print("\nreservations:")
    for reservation in db.q(
        "SELECT r.*, w.kind FROM reservations r JOIN windows w ON w.id = r.window_id WHERE r.job_id = ?",
        (args.id,),
    ):
        print(f"  {reservation['kind']}: {reservation['amount']} {reservation['unit']} · {reservation['state']} {reservation['note'] or ''}")
    diff_path = settings.data_dir / "artifacts" / str(args.id) / "diff.patch"
    if diff_path.exists():
        print("\ndiff:\n" + diff_path.read_text(encoding="utf-8")[:60_000])
    checks_path = settings.data_dir / "artifacts" / str(args.id) / "checks.json"
    if checks_path.exists():
        print("\nchecks:")
        for check in json.loads(checks_path.read_text(encoding="utf-8")):
            print(f"  [{check['state']}] {check['command']} (exit {check['exit_code']})")
    return 0


def _job_action(args, action: str) -> int:
    settings = _settings(args)
    db = _db(settings)
    scheduler = Scheduler(db, settings)
    ok, message = getattr(scheduler, action)(args.id)
    print(message)
    return 0 if ok else 2


def cmd_findings_list(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    rows = db.q(
        "SELECT f.*, a.name AS account FROM findings f JOIN jobs j ON j.id = f.job_id "
        "JOIN accounts a ON a.id = j.account_id ORDER BY f.id DESC LIMIT 200"
    )
    _print_table(
        ["id", "state", "account", "file:line", "title"],
        [
            [
                r["id"],
                r["state"],
                r["account"],
                f"{r['file']}:{r['line']}",
                r["title"][:80],
            ]
            for r in rows
        ],
    )
    return 0


def cmd_findings_action(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    if not queueing.set_finding_state(db, args.id, args.state):
        print("invalid state", file=sys.stderr)
        return 2
    print(f"finding {args.id} -> {args.state}")
    return 0


def cmd_status(args) -> int:
    settings = _settings(args)
    db = _db(settings)
    counts = {
        "accounts": db.one("SELECT COUNT(*) AS n FROM accounts")["n"],
        "enabled": db.one("SELECT COUNT(*) AS n FROM accounts WHERE enabled = 1")["n"],
        "repos": db.one("SELECT COUNT(*) AS n FROM repos")["n"],
        "open tasks": db.one("SELECT COUNT(*) AS n FROM tasks WHERE state = 'open'")["n"],
        "jobs done": db.one("SELECT COUNT(*) AS n FROM jobs WHERE state = 'done'")["n"],
        "findings open": db.one("SELECT COUNT(*) AS n FROM findings WHERE state = 'open'")["n"],
        "findings accepted": db.one("SELECT COUNT(*) AS n FROM findings WHERE state = 'accepted'")["n"],
        "paused": db.setting("paused", "0"),
        "dry-run": db.setting("dry_run", "0"),
        "last tick": db.setting("last_tick", "-"),
    }
    for key, value in counts.items():
        print(f"{key}: {value}")
    accepted = queueing.accepted_by_account(db)
    if accepted:
        print("\naccepted work per subscription:")
        for row in accepted:
            print(f"  {row['account']}: {row['accepted']}")
    return 0


def cmd_config_import(args) -> int:
    settings = _settings(args)
    settings.ensure_dirs()
    try:
        counts = importer.import_config(settings, Path(args.path))
    except importer.ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print("imported: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    print("accounts stay disabled; run `autoburn enable --account <name>`")
    return 0


def cmd_providers_matrix(args) -> int:
    from .providers.matrix import render_markdown

    print(render_markdown())
    return 0


def cmd_demo(args) -> int:
    from . import demo

    settings = _settings(args)
    if args.action == "setup":
        demo.setup(settings)
        return 0
    if args.action == "run":
        return demo.run(settings, verbose=not args.quiet)
    if args.action == "advance":
        demo.advance(settings, args.minutes)
        return 0
    if args.action == "reset":
        demo.reset(settings)
        return 0
    return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="autoburn", description="Spend expiring subscription allowance on reviewable work.")
    parser.add_argument("--version", action="version", version=f"autoburn {__version__}")
    parser.add_argument("--data", help="data directory (default /data)")
    parser.add_argument("--config", help="config directory (default /config)")
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("init", help="initialise directories, database, prompts")
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("sh", help="open a shell inside the container")
    p.add_argument("--account")
    p.set_defaults(func=cmd_shell)

    account = sub.add_parser("account", help="manage subscriptions")
    account_sub = account.add_subparsers(dest="account_command")
    p = account_sub.add_parser("add", help="add a subscription account")
    p.add_argument("provider")
    p.add_argument("--name")
    p.add_argument("--pool")
    p.add_argument("--model")
    p.add_argument("--models")
    p.add_argument("--harness")
    p.add_argument("--key-ref")
    p.add_argument("--key-stdin", action="store_true", help="read a secret from stdin and store it 0600")
    p.add_argument("--no-paid-fallback", action="store_true")
    p.add_argument("--exec-template", help="NUL-separated argv template with {model} and {prompt}")
    p.set_defaults(func=cmd_account_add)
    p = account_sub.add_parser("list")
    p.set_defaults(func=cmd_account_list)
    p = account_sub.add_parser("show")
    p.add_argument("name")
    p.set_defaults(func=cmd_account_show)
    p = account_sub.add_parser("login")
    p.add_argument("name")
    p.add_argument("--key-stdin", action="store_true")
    p.set_defaults(func=cmd_account_login)
    p = account_sub.add_parser("shell")
    p.add_argument("name")
    p.set_defaults(func=lambda args: cmd_shell(argparse.Namespace(**{**vars(args), "account": args.name})))
    p = account_sub.add_parser("enable")
    p.add_argument("name")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=lambda args: _enable_account(argparse.Namespace(**{**vars(args), "account": args.name}), True))
    p = account_sub.add_parser("disable")
    p.add_argument("name")
    p.set_defaults(func=lambda args: _enable_account(argparse.Namespace(**{**vars(args), "account": args.name}), False))
    p = account_sub.add_parser("pause")
    p.add_argument("name")
    p.set_defaults(func=lambda args: cmd_account_pause(argparse.Namespace(**{**vars(args), "name": args.name, "pause": True})))
    p = account_sub.add_parser("resume")
    p.add_argument("name")
    p.set_defaults(func=lambda args: cmd_resume(argparse.Namespace(**{**vars(args), "account": args.name})))

    github_parser = sub.add_parser("github", help="GitHub login")
    github_sub = github_parser.add_subparsers(dest="github_command")
    p = github_sub.add_parser("login")
    p.add_argument("--token-stdin", action="store_true")
    p.add_argument("--device", action="store_true")
    p.add_argument("--client-id")
    p.set_defaults(func=cmd_github_login)
    p = github_sub.add_parser("status")
    p.set_defaults(func=cmd_github_status)

    repo = sub.add_parser("repo", help="repositories")
    repo_sub = repo.add_subparsers(dest="repo_command")
    p = repo_sub.add_parser("add")
    p.add_argument("slug")
    p.add_argument("--ref", default="main")
    p.add_argument("--accounts")
    p.add_argument("--models")
    p.add_argument("--checks")
    p.add_argument("--prompts")
    p.add_argument("--local-path")
    p.set_defaults(func=cmd_repo_add)
    p = repo_sub.add_parser("list")
    p.set_defaults(func=cmd_repo_list)
    p = repo_sub.add_parser("issues")
    p.add_argument("slug")
    p.add_argument("--label", default="autoburn")
    p.set_defaults(func=cmd_repo_issues)

    prompt = sub.add_parser("prompt", help="recurring prompts")
    prompt_sub = prompt.add_subparsers(dest="prompt_command")
    p = prompt_sub.add_parser("add")
    p.add_argument("name")
    p.add_argument("path")
    p.set_defaults(func=cmd_prompt_add)
    p = prompt_sub.add_parser("list")
    p.set_defaults(func=cmd_prompt_list)

    task = sub.add_parser("task", help="backlog")
    task_sub = task.add_subparsers(dest="task_command")
    p = task_sub.add_parser("add")
    p.add_argument("--repo", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--body-file")
    p.add_argument("--prompt")
    p.add_argument("--priority", type=int, default=5)
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_task_add)
    p = task_sub.add_parser("list")
    p.set_defaults(func=cmd_task_list)

    usage = sub.add_parser("usage", help="usage readings")
    usage_sub = usage.add_subparsers(dest="usage_command")
    p = usage_sub.add_parser("record")
    p.add_argument("--account", required=True)
    p.add_argument("--kind", required=True)
    p.add_argument("--remaining", type=float)
    p.add_argument("--limit", type=float)
    p.add_argument("--used", type=float)
    p.add_argument("--unit", default="percent")
    p.add_argument("--reset-at")
    p.add_argument("--source", default="manual")
    p.set_defaults(func=cmd_usage_record)
    p = usage_sub.add_parser("show")
    p.set_defaults(func=cmd_usage_show)

    p = sub.add_parser("doctor")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("plan", help="show scheduling decisions")
    p.add_argument("--explain", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("enable")
    p.add_argument("--account", required=True)
    p.add_argument("--yes", action="store_true")
    p.set_defaults(func=cmd_enable)
    p = sub.add_parser("disable")
    p.add_argument("--account", required=True)
    p.set_defaults(func=cmd_disable)
    p = sub.add_parser("pause")
    p.set_defaults(func=cmd_pause)
    p = sub.add_parser("resume")
    p.add_argument("--account")
    p.set_defaults(func=cmd_resume)
    p = sub.add_parser("dry-run")
    p.add_argument("state", choices=["on", "off", "status"])
    p.set_defaults(func=cmd_dry_run)
    p = sub.add_parser("run")
    p.add_argument("--once", action="store_true")
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("serve")
    p.add_argument("--host")
    p.add_argument("--port", type=int)
    p.set_defaults(func=cmd_serve)
    p = sub.add_parser("supervisor")
    p.set_defaults(func=cmd_supervisor)

    job = sub.add_parser("job", help="durable jobs")
    job_sub = job.add_subparsers(dest="job_command")
    p = job_sub.add_parser("list")
    p.add_argument("--limit", type=int, default=30)
    p.set_defaults(func=cmd_job_list)
    p = job_sub.add_parser("show")
    p.add_argument("id", type=int)
    p.set_defaults(func=cmd_job_show)
    p = job_sub.add_parser("cancel")
    p.add_argument("id", type=int)
    p.set_defaults(func=lambda args: _job_action(args, "cancel_job"))
    p = job_sub.add_parser("release")
    p.add_argument("id", type=int)
    p.set_defaults(func=lambda args: _job_action(args, "release_job"))
    p = job_sub.add_parser("resume")
    p.add_argument("id", type=int)
    p.set_defaults(func=lambda args: _job_action(args, "resume_job"))

    findings = sub.add_parser("findings", help="review findings")
    findings_sub = findings.add_subparsers(dest="findings_command")
    p = findings_sub.add_parser("list")
    p.set_defaults(func=cmd_findings_list)
    p = findings_sub.add_parser("accept")
    p.add_argument("id", type=int)
    p.set_defaults(func=lambda args: (setattr(args, "state", "accepted"), cmd_findings_action(args))[1])
    p = findings_sub.add_parser("dismiss")
    p.add_argument("id", type=int)
    p.set_defaults(func=lambda args: (setattr(args, "state", "dismissed"), cmd_findings_action(args))[1])
    p = findings_sub.add_parser("duplicate")
    p.add_argument("id", type=int)
    p.set_defaults(func=lambda args: (setattr(args, "state", "duplicate"), cmd_findings_action(args))[1])

    p = sub.add_parser("status")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("config", help="config import")
    config_sub = p.add_subparsers(dest="config_command")
    p2 = config_sub.add_parser("import")
    p2.add_argument("path")
    p2.set_defaults(func=cmd_config_import)

    providers_parser = sub.add_parser("providers", help="provider matrix")
    providers_sub = providers_parser.add_subparsers(dest="providers_command")
    p = providers_sub.add_parser("matrix")
    p.set_defaults(func=cmd_providers_matrix)

    p = sub.add_parser("demo", help="credential-free demonstration")
    p.add_argument("action", choices=["setup", "run", "advance", "reset"])
    p.add_argument("--minutes", type=float, default=60)
    p.add_argument("--quiet", action="store_true")
    p.set_defaults(func=cmd_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except ProviderUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


def cli() -> None:
    sys.exit(main())


if __name__ == "__main__":
    cli()
