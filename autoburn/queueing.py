"""Backlog, prompts, findings and job statistics."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime

from .db import DB
from .util import iso, sha256_text, utc_now


def add_prompt(db: DB, name: str, body: str) -> int:
    row = db.one("SELECT MAX(version) AS v FROM prompts WHERE name = ?", (name,))
    version = int(row["v"] or 0) + 1
    prompt_id = db.save(
        "INSERT INTO prompts(name, version, body, sha256, created_at) VALUES (?, ?, ?, ?, ?)",
        (name, version, body, sha256_text(body), iso(utc_now())),
    )
    return prompt_id


def latest_prompt(db: DB, name: str):
    return db.one("SELECT * FROM prompts WHERE name = ? ORDER BY version DESC LIMIT 1", (name,))


def add_task(
    db: DB,
    repo_id: int,
    *,
    kind: str,
    title: str,
    body: str = "",
    prompt_id: int | None = None,
    priority: int = 5,
    dedupe_key: str | None = None,
    issue_number: int | None = None,
    force: bool = False,
) -> int | None:
    if dedupe_key:
        existing = db.one(
            "SELECT id FROM tasks WHERE repo_id = ? AND dedupe_key = ? AND state != 'skipped'",
            (repo_id, dedupe_key),
        )
        if existing and not force:
            return None
    now = iso(utc_now())
    return db.save(
        "INSERT INTO tasks(repo_id, kind, title, body, prompt_id, priority, state, dedupe_key, "
        "issue_number, force, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?)",
        (
            repo_id,
            kind,
            title[:300],
            body,
            prompt_id,
            priority,
            dedupe_key,
            issue_number,
            1 if force else 0,
            now,
            now,
        ),
    )


def seed_idle_tasks(db: DB, repo, head_sha: str | None) -> int:
    """Create recurring review tasks only when no explicit task is waiting."""
    if head_sha and repo["last_reviewed_sha"] == head_sha:
        return 0
    explicit = db.one(
        "SELECT COUNT(*) AS n FROM tasks WHERE repo_id = ? AND state = 'open' AND kind != 'idle'",
        (int(repo["id"]),),
    )
    if explicit and int(explicit["n"]) > 0:
        return 0
    try:
        names = json.loads(repo["prompts_json"] or "[]")
    except json.JSONDecodeError:
        names = []
    if not isinstance(names, list) or not names:
        return 0
    scope = f"since:{repo['last_reviewed_sha'] or 'root'}"
    created = 0
    for name in names:
        prompt = latest_prompt(db, str(name))
        if not prompt:
            continue
        sha = head_sha or "unknown"
        dedupe = sha256_text(
            f"idle|{repo['id']}|{sha}|{scope}|{prompt['name']}|{prompt['version']}"
        )
        reviewed = db.one(
            "SELECT id FROM commit_reviews WHERE repo_id = ? AND sha = ? AND scope = ? "
            "AND prompt_name = ? AND prompt_version = ?",
            (int(repo["id"]), sha, scope, prompt["name"], int(prompt["version"])),
        )
        if reviewed:
            continue
        task_id = add_task(
            db,
            int(repo["id"]),
            kind="idle",
            title=f"{name.replace('-', ' ')} at {sha[:12]}",
            body="",
            prompt_id=int(prompt["id"]),
            priority=8,
            dedupe_key=dedupe,
        )
        if task_id:
            created += 1
    return created


def finding_dedupe(repo_id: int, finding: dict) -> str:
    title = " ".join(str(finding.get("title") or "").lower().split())
    return hashlib.sha256(
        f"{repo_id}|{finding.get('file')}|{finding.get('line')}|{title}".encode()
    ).hexdigest()


def insert_finding(db: DB, job, finding: dict) -> int | None:
    digest = finding_dedupe(int(job["repo_id"]), finding)
    duplicate = db.one("SELECT id FROM findings WHERE dedupe_hash = ?", (digest,))
    if duplicate:
        return None
    file = str(finding.get("file") or "")
    line = int(finding.get("line") or 0)
    has_evidence = bool(finding.get("evidence") or finding.get("regression_test"))
    state = "open" if file and line > 0 and has_evidence else "needs_evidence"
    return db.save(
        "INSERT INTO findings(job_id, repo_id, file, line, title, impact, evidence, "
        "regression_test, severity, state, dedupe_hash, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            int(job["id"]),
            int(job["repo_id"]),
            file,
            line,
            finding["title"],
            finding.get("impact") or "",
            finding.get("evidence") or "",
            finding.get("regression_test") or "",
            finding.get("severity") or "unknown",
            state,
            digest,
            iso(utc_now()),
        ),
    )


def update_job_stats(db: DB, window_row, job, amount: float, duration_minutes: float, task_kind: str, model: str) -> None:
    scope = f"{task_kind}|{model or '-'}|{int(job['repo_id'])}|{window_row['kind']}"
    row = db.one("SELECT * FROM job_stats WHERE scope_key = ?", (scope,))
    if row:
        samples = int(row["samples"])
        cost = (float(row["cost_mean"]) * samples + amount) / (samples + 1)
        duration = (float(row["duration_mean"]) * samples + duration_minutes) / (samples + 1)
        samples += 1
    else:
        cost = amount
        duration = duration_minutes
        samples = 1
    db.save(
        "INSERT INTO job_stats(scope_key, window_kind, unit, cost_mean, duration_mean, samples, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(scope_key) DO UPDATE SET "
        "cost_mean = excluded.cost_mean, duration_mean = excluded.duration_mean, "
        "samples = excluded.samples, updated_at = excluded.updated_at",
        (scope, window_row["kind"], window_row["unit"], cost, duration, samples, iso(utc_now())),
    )


def set_finding_state(db: DB, finding_id: int, state: str) -> bool:
    if state not in ("open", "accepted", "dismissed", "duplicate", "needs_evidence"):
        return False
    db.save("UPDATE findings SET state = ? WHERE id = ?", (state, finding_id))
    return True


def accepted_by_account(db: DB) -> list:
    return db.q(
        "SELECT a.name AS account, COUNT(*) AS accepted FROM findings f "
        "JOIN jobs j ON j.id = f.job_id JOIN accounts a ON a.id = j.account_id "
        "WHERE f.state = 'accepted' GROUP BY a.name ORDER BY accepted DESC"
    )
