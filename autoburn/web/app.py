"""FastAPI dashboard. Binds to host loopback by default; no credentials in HTML."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from .. import github as github_mod
from .. import queueing
from ..config import Settings
from ..db import DB
from ..providers.matrix import MATRIX
from ..scheduler import Scheduler
from ..util import iso, parse_iso, utc_now
from .charts import meter, sparkline


def _human_countdown(target: str | None, now: datetime) -> str:
    when = parse_iso(target)
    if not when:
        return "-"
    seconds = (when - now).total_seconds()
    if seconds <= 0:
        return "due"
    days, rem = divmod(int(seconds), 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def _fmt(value) -> str:
    if value is None:
        return "-"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{number:.2f}".rstrip("0").rstrip(".")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.load()
    settings.ensure_dirs()
    DB(settings.db_path)
    app = FastAPI(title="autoburn", docs_url=None, redoc_url=None)
    templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
    templates.env.filters["fmt"] = _fmt
    templates.env.filters["ago"] = _human_countdown

    def db() -> DB:
        return DB(settings.db_path)

    def context(request: Request, **extra):
        database = db()
        scheduler = Scheduler(database, settings)
        now = scheduler.clock.now()
        base = {
            "request": request,
            "now": now,
            "now_iso": iso(now),
            "paused": scheduler.paused,
            "dry_run": scheduler.dry_run,
            "last_tick": database.setting("last_tick", "-"),
            "meter": meter,
            "sparkline": sparkline,
        }
        base.update(extra)
        return base, database, scheduler

    @app.get("/healthz")
    def healthz():
        database = db()
        checks = []
        try:
            database.one("SELECT 1")
            checks.append("db")
        except Exception:  # noqa: BLE001
            return JSONResponse({"status": "error", "reason": "db"}, status_code=503)
        return {
            "status": "ok",
            "service": "autoburn",
            "checks": checks,
            "last_tick": database.setting("last_tick"),
            "paused": database.setting("paused", "0") == "1",
            "dry_run": database.setting("dry_run", "0") == "1",
        }

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        ctx, database, scheduler = context(request)
        try:
            plan = scheduler.plan(resolve_remotes=False)
        except Exception as exc:  # noqa: BLE001
            plan = None
            ctx["plan_error"] = f"{type(exc).__name__}: {exc}"
        decisions = []
        if plan:
            for decision in plan.decisions:
                windows = []
                for window in decision.windows:
                    history = database.q(
                        "SELECT ts, remaining FROM usage_snapshots WHERE window_id = ? "
                        "ORDER BY id DESC LIMIT 40",
                        (window["window_id"],),
                    )
                    values = [float(row["remaining"]) for row in reversed(history) if row["remaining"] is not None]
                    windows.append(
                        {
                            **window,
                            "history": values,
                            "spark": sparkline(values),
                            "bar": meter(
                                window["remaining"],
                                next(
                                    (
                                        float(row["limit_amount"])
                                        for row in database.q(
                                            "SELECT limit_amount FROM usage_snapshots WHERE window_id = ? "
                                            "ORDER BY id DESC LIMIT 1",
                                            (window["window_id"],),
                                        )
                                        if row["limit_amount"] is not None
                                    ),
                                    None,
                                ),
                                window["unit"],
                            ),
                        }
                    )
                decisions.append({"decision": decision, "windows": windows})
        active = database.q(
            "SELECT j.*, a.name AS account, r.slug FROM jobs j JOIN accounts a ON a.id = j.account_id "
            "JOIN repos r ON r.id = j.repo_id WHERE j.state IN ('reserved', 'running') ORDER BY j.id"
        )
        queued = database.q(
            "SELECT j.*, a.name AS account, r.slug FROM jobs j JOIN accounts a ON a.id = j.account_id "
            "JOIN repos r ON r.id = j.repo_id WHERE j.state = 'queued' ORDER BY j.id"
        )
        recent = database.q(
            "SELECT j.*, a.name AS account, r.slug FROM jobs j JOIN accounts a ON a.id = j.account_id "
            "JOIN repos r ON r.id = j.repo_id ORDER BY j.id DESC LIMIT 20"
        )
        findings = database.q(
            "SELECT f.*, a.name AS account FROM findings f JOIN jobs j ON j.id = f.job_id "
            "JOIN accounts a ON a.id = j.account_id WHERE f.state IN ('open', 'needs_evidence') "
            "ORDER BY f.id DESC LIMIT 15"
        )
        counts = {
            "open tasks": database.one("SELECT COUNT(*) AS n FROM tasks WHERE state = 'open'")["n"],
            "open findings": database.one("SELECT COUNT(*) AS n FROM findings WHERE state = 'open'")["n"],
            "accepted": database.one("SELECT COUNT(*) AS n FROM findings WHERE state = 'accepted'")["n"],
            "jobs done": database.one("SELECT COUNT(*) AS n FROM jobs WHERE state = 'done'")["n"],
        }
        ctx.update(
            {
                "decisions": decisions,
                "plan_notes": plan.notes if plan else [],
                "active": active,
                "queued": queued,
                "recent": recent,
                "findings": findings,
                "counts": counts,
                "accepted_by_account": queueing.accepted_by_account(database),
            }
        )
        return templates.TemplateResponse(request, "dashboard.html", ctx)

    @app.get("/repos", response_class=HTMLResponse)
    def repos_page(request: Request):
        ctx, database, _ = context(request)
        login_row = github_mod.load_token(settings) or {}
        configured = {
            row["slug"]: row
            for row in database.q(
                "SELECT r.*, (SELECT COUNT(*) FROM repo_accounts ra WHERE ra.repo_id = r.id) AS account_count "
                "FROM repos r ORDER BY r.slug"
            )
        }
        accounts = database.q(
            "SELECT a.*, p.name AS pool_name FROM accounts a JOIN pools p ON p.id = a.pool_id "
            "WHERE a.enabled = 1 ORDER BY a.name"
        )
        repo_accounts: dict[str, list[str]] = {}
        for row in database.q(
            "SELECT r.slug, a.name FROM repo_accounts ra JOIN repos r ON r.id = ra.repo_id "
            "JOIN accounts a ON a.id = ra.account_id ORDER BY r.slug, a.name"
        ):
            repo_accounts.setdefault(str(row["slug"]), []).append(str(row["name"]))
        repos = []
        error = None
        if login_row.get("token"):
            try:
                repos = github_mod.list_repositories(settings)
            except github_mod.GitHubError as exc:
                error = str(exc)
            except Exception as exc:  # noqa: BLE001
                error = f"{type(exc).__name__}: {exc}"
        ctx.update(
            {
                "github_login": login_row.get("login"),
                "github_connected": bool(login_row.get("token")),
                "github_repos": repos,
                "github_error": error,
                "configured": configured,
                "repo_accounts": repo_accounts,
                "accounts": accounts,
                "saved": request.query_params.get("saved"),
                "error": request.query_params.get("error"),
            }
        )
        return templates.TemplateResponse(request, "repos.html", ctx)

    @app.post("/repos/select")
    async def select_repos(request: Request):
        database = db()
        form = await request.form()
        slugs = [str(item).strip() for item in form.getlist("repos") if str(item).strip()]
        replace = str(form.get("replace") or "") == "on"
        if not slugs:
            return RedirectResponse(url="/repos?error=Select%20at%20least%20one%20repository", status_code=303)
        if len(slugs) > 25:
            return RedirectResponse(url="/repos?error=Select%20at%20most%2025%20repositories%20at%20once", status_code=303)
        accounts = database.q("SELECT * FROM accounts WHERE enabled = 1 ORDER BY name")
        by_name = {row["name"]: row for row in accounts}
        now = iso(utc_now())
        saved = 0
        skipped = []
        for slug in slugs:
            if (
                "/" not in slug
                or slug.startswith("/")
                or slug.endswith("/")
                or any(char.isspace() for char in slug)
                or ".." in slug
            ):
                skipped.append(slug)
                continue
            ref = str(form.get(f"ref:{slug}") or "main").strip()[:120] or "main"
            if ref.startswith("-") or any(char.isspace() for char in ref):
                ref = "main"
            existing = database.one("SELECT * FROM repos WHERE slug = ?", (slug,))
            if existing:
                repo_id = int(existing["id"])
                database.save("UPDATE repos SET default_ref = ? WHERE id = ?", (ref, repo_id))
            else:
                repo_id = database.save(
                    "INSERT INTO repos(slug, default_ref, local_path, read_only, checks_json, "
                    "prompts_json, created_at) VALUES (?, ?, NULL, 1, '[]', ?, ?)",
                    (slug, ref, json.dumps(["review-regressions", "missing-tests", "docs-vs-code"]), now),
                )
            selected = [
                str(item)
                for item in form.getlist(f"accounts:{slug}")
                if str(item) in by_name
            ]
            if replace:
                database.save("DELETE FROM repo_accounts WHERE repo_id = ?", (repo_id,))
            for name in selected:
                account = by_name[name]
                database.save(
                    "INSERT OR REPLACE INTO repo_accounts(repo_id, account_id, model) VALUES (?, ?, ?)",
                    (repo_id, int(account["id"]), account["model"]),
                )
            saved += 1
        message = f"saved={saved}"
        if skipped:
            message += "&error=" + quote("Skipped invalid repository name(s): " + ", ".join(skipped))
        return RedirectResponse(url="/repos?" + message, status_code=303)

    @app.post("/repos/{repo_id}/disable")
    def disable_repo(repo_id: int, request: Request):
        database = db()
        if not database.one("SELECT id FROM repos WHERE id = ?", (repo_id,)):
            raise HTTPException(status_code=404, detail="repository not found")
        database.save("DELETE FROM repo_accounts WHERE repo_id = ?", (repo_id,))
        return RedirectResponse(
            url=f"/repos?saved=0&error={quote('Repository scheduling disabled')}",
            status_code=303,
        )

    @app.get("/findings", response_class=HTMLResponse)
    def findings_page(request: Request):
        ctx, database, _ = context(request)
        rows = database.q(
            "SELECT f.*, a.name AS account, r.slug, j.sha FROM findings f JOIN jobs j ON j.id = f.job_id "
            "JOIN accounts a ON a.id = j.account_id JOIN repos r ON r.id = f.repo_id ORDER BY f.id DESC LIMIT 200"
        )
        ctx["findings"] = rows
        return templates.TemplateResponse(request, "findings.html", ctx)

    @app.post("/findings/{finding_id}/state")
    def finding_state(finding_id: int, value: str, request: Request):
        database = db()
        if not queueing.set_finding_state(database, finding_id, value):
            raise HTTPException(status_code=400, detail="invalid state")
        return RedirectResponse(url=request.headers.get("referer") or "/findings", status_code=303)

    @app.get("/jobs", response_class=HTMLResponse)
    def jobs_page(request: Request):
        ctx, database, _ = context(request)
        rows = database.q(
            "SELECT j.*, a.name AS account, r.slug FROM jobs j JOIN accounts a ON a.id = j.account_id "
            "JOIN repos r ON r.id = j.repo_id ORDER BY j.id DESC LIMIT 200"
        )
        ctx["jobs"] = rows
        return templates.TemplateResponse(request, "jobs.html", ctx)

    @app.get("/jobs/{job_id}", response_class=HTMLResponse)
    def job_page(job_id: int, request: Request):
        ctx, database, _ = context(request)
        job = database.one(
            "SELECT j.*, a.name AS account, r.slug FROM jobs j JOIN accounts a ON a.id = j.account_id "
            "JOIN repos r ON r.id = j.repo_id WHERE j.id = ?",
            (job_id,),
        )
        if not job:
            raise HTTPException(status_code=404, detail="job not found")
        findings = database.q("SELECT * FROM findings WHERE job_id = ? ORDER BY id", (job_id,))
        artifacts = database.q("SELECT * FROM artifacts WHERE job_id = ? ORDER BY id", (job_id,))
        reservations = database.q(
            "SELECT r.*, w.kind FROM reservations r JOIN windows w ON w.id = r.window_id WHERE r.job_id = ?",
            (job_id,),
        )
        diff = ""
        checks = []
        for artifact in artifacts:
            path = settings.data_dir / artifact["path"]
            if artifact["kind"] == "diff.patch" and path.exists():
                diff = path.read_text(encoding="utf-8", errors="replace")
            if artifact["kind"] == "checks.json" and path.exists():
                checks = json.loads(path.read_text(encoding="utf-8"))
        ctx.update(
            {
                "job": job,
                "findings": findings,
                "artifacts": artifacts,
                "reservations": reservations,
                "diff": diff,
                "checks": checks,
            }
        )
        return templates.TemplateResponse(request, "job.html", ctx)

    @app.post("/jobs/{job_id}/{action}")
    def job_action(job_id: int, action: str):
        database = db()
        scheduler = Scheduler(database, settings)
        methods = {
            "cancel": scheduler.cancel_job,
            "release": scheduler.release_job,
            "resume": scheduler.resume_job,
        }
        if action not in methods:
            raise HTTPException(status_code=404, detail="unknown action")
        ok, _ = methods[action](job_id)
        if not ok:
            raise HTTPException(status_code=409, detail="action refused")
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

    @app.post("/controls/pause")
    def pause_global():
        scheduler = Scheduler(db(), settings)
        scheduler.set_paused(True)
        return RedirectResponse(url="/", status_code=303)

    @app.post("/controls/resume")
    def resume_global():
        scheduler = Scheduler(db(), settings)
        scheduler.set_paused(False)
        return RedirectResponse(url="/", status_code=303)

    @app.post("/controls/dry-run")
    def dry_run(value: str):
        Scheduler(db(), settings).set_dry_run(value == "on")
        return RedirectResponse(url="/", status_code=303)

    @app.get("/accounts/{account_id}", response_class=HTMLResponse)
    def account_page(account_id: int, request: Request):
        ctx, database, scheduler = context(request)
        account = database.one(
            "SELECT a.*, p.name AS pool_name FROM accounts a JOIN pools p ON p.id = a.pool_id WHERE a.id = ?",
            (account_id,),
        )
        if not account:
            raise HTTPException(status_code=404, detail="account not found")
        windows = []
        for window in database.q("SELECT * FROM windows WHERE pool_id = ? ORDER BY id", (int(account["pool_id"]),)):
            history = database.q(
                "SELECT ts, remaining, used, limit_amount, source FROM usage_snapshots "
                "WHERE window_id = ? ORDER BY id DESC LIMIT 100",
                (int(window["id"]),),
            )
            windows.append({"window": window, "history": list(reversed(history))})
        ctx.update({"account": account, "windows": windows})
        return templates.TemplateResponse(request, "account.html", ctx)

    @app.get("/providers", response_class=HTMLResponse)
    def providers_page(request: Request):
        ctx, _, _ = context(request)
        ctx["matrix"] = MATRIX
        return templates.TemplateResponse(request, "providers.html", ctx)

    return app
