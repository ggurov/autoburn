"""GitHub: secure login, read-only verification, issue import."""

from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path

import httpx

from .config import Settings
from .db import DB
from .util import iso, utc_now, write_private

API = "https://api.github.com"
DEVICE_CODE_URL = "https://github.com/login/device/code"
TOKEN_URL = "https://github.com/login/oauth/access_token"


class GitHubError(RuntimeError):
    pass


def secrets_path(settings: Settings) -> Path:
    return settings.secrets_dir / "github.json"


def load_token(settings: Settings) -> dict | None:
    path = secrets_path(settings)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def token(settings: Settings) -> str | None:
    data = load_token(settings)
    return (data or {}).get("token")


def _api_token(token_value: str) -> str:
    return token_value.strip()


def verify_token(token_value: str) -> dict:
    headers = {
        "Authorization": f"Bearer {_api_token(token_value)}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "autoburn/0.1",
    }
    response = httpx.get(f"{API}/user", headers=headers, timeout=20.0)
    if response.status_code == 401:
        raise GitHubError("GitHub rejected the token")
    response.raise_for_status()
    scopes = response.headers.get("x-oauth-scopes", "")
    warnings = []
    if "repo" in [item.strip() for item in scopes.split(",")]:
        warnings.append(
            "classic token carries the full 'repo' scope (read/write); prefer a fine-grained "
            "read-only token"
        )
    if not scopes:
        warnings.append(
            "fine-grained or GitHub App token: verify it is read-only for contents and issues"
        )
    return {"login": response.json().get("login"), "scopes": scopes, "warnings": warnings}


def store_token(settings: Settings, token_value: str, login: str, scopes: str, warnings: list[str]) -> None:
    write_private(
        secrets_path(settings),
        json.dumps(
            {
                "token": token_value,
                "login": login,
                "scopes": scopes,
                "warnings": warnings,
                "verified_at": iso(utc_now()),
            },
            indent=2,
        )
        + "\n",
    )


def login_with_token(settings: Settings, token_value: str) -> dict:
    info = verify_token(token_value)
    store_token(settings, token_value, info["login"], info["scopes"], info["warnings"])
    return info


def device_login(settings: Settings, client_id: str | None = None) -> dict:
    client_id = client_id or os.environ.get("GITHUB_CLIENT_ID")
    if not client_id:
        raise GitHubError(
            "device login needs an OAuth app client id; set GITHUB_CLIENT_ID or pass --client-id. "
            "A fine-grained read-only token via --token-stdin is simpler and supports private repos."
        )
    response = httpx.post(
        DEVICE_CODE_URL,
        data={"client_id": client_id, "scope": "read:user"},
        headers={"Accept": "application/json"},
        timeout=20.0,
    )
    response.raise_for_status()
    device = response.json()
    print(f"Open {device['verification_uri']} and enter code: {device['user_code']}")
    interval = float(device.get("interval", 5))
    deadline = time.monotonic() + float(device.get("expires_in", 900))
    while time.monotonic() < deadline:
        time.sleep(interval)
        poll = httpx.post(
            TOKEN_URL,
            data={
                "client_id": client_id,
                "device_code": device["device_code"],
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            },
            headers={"Accept": "application/json"},
            timeout=20.0,
        )
        payload = poll.json()
        if payload.get("access_token"):
            return login_with_token(settings, payload["access_token"])
        if payload.get("error") not in ("authorization_pending", "slow_down"):
            raise GitHubError(payload.get("error_description") or payload.get("error") or "device login failed")
    raise GitHubError("device login expired")


def list_issues(settings: Settings, slug: str, label: str = "autoburn") -> list[dict]:
    token_value = token(settings)
    if not token_value:
        raise GitHubError("no GitHub token; run `autoburn github login`")
    headers = {
        "Authorization": f"Bearer {_api_token(token_value)}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "autoburn/0.1",
    }
    response = httpx.get(
        f"{API}/repos/{slug}/issues",
        params={"state": "open", "labels": label, "per_page": 50},
        headers=headers,
        timeout=20.0,
    )
    if response.status_code == 404:
        raise GitHubError(f"repository or label not found: {slug} ({label})")
    response.raise_for_status()
    return [item for item in response.json() if "pull_request" not in item]


def import_issues(db: DB, settings: Settings, repo_row, label: str = "autoburn") -> int:
    issues = list_issues(settings, repo_row["slug"], label)
    created = 0
    now = iso(utc_now())
    for issue in issues:
        dedupe = f"issue:{repo_row['id']}:{issue['number']}"
        existing = db.one(
            "SELECT id FROM tasks WHERE dedupe_key = ? AND state IN ('open', 'done')", (dedupe,)
        )
        if existing:
            continue
        db.save(
            "INSERT INTO tasks(repo_id, kind, title, body, prompt_id, priority, state, dedupe_key, "
            "issue_number, created_at, updated_at) VALUES (?, 'issue', ?, ?, NULL, 3, 'open', ?, ?, ?, ?)",
            (
                repo_row["id"],
                issue["title"][:300],
                issue.get("body") or "",
                dedupe,
                issue["number"],
                now,
                now,
            ),
        )
        created += 1
    return created


def _api_headers(token_value: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {_api_token(token_value)}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "autoburn/0.1",
    }


def list_repositories(settings: Settings, *, per_page: int = 100, max_pages: int = 5) -> list[dict]:
    """List repositories visible to the read-only token.

    Follows the GitHub ``Link`` header for a bounded number of pages. Only the
    fields the repository picker needs are returned; no clone URL or token is
    exposed to the template.
    """
    token_value = token(settings)
    if not token_value:
        raise GitHubError("no GitHub token; run `autoburn github login`")
    headers = _api_headers(token_value)
    url = f"{API}/user/repos"
    params = {
        "affiliation": "owner,collaborator,organization_member",
        "sort": "updated",
        "direction": "desc",
        "per_page": max(1, min(100, per_page)),
    }
    rows: list[dict] = []
    for _page in range(max(1, max_pages)):
        response = httpx.get(url, params=params, headers=headers, timeout=30.0)
        if response.status_code == 401:
            raise GitHubError("GitHub rejected the stored token; run `autoburn github login` again")
        if response.status_code == 403:
            raise GitHubError("GitHub refused the repository list (403); check token scopes")
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise GitHubError("GitHub returned a non-JSON repository list") from exc
        if not isinstance(payload, list):
            raise GitHubError("GitHub returned an unexpected repository payload")
        for item in payload:
            if not isinstance(item, dict) or not item.get("full_name"):
                continue
            permissions = item.get("permissions") if isinstance(item.get("permissions"), dict) else {}
            rows.append(
                {
                    "full_name": str(item["full_name"]),
                    "private": bool(item.get("private")),
                    "fork": bool(item.get("fork")),
                    "archived": bool(item.get("archived")),
                    "default_branch": str(item.get("default_branch") or "main"),
                    "html_url": str(item.get("html_url") or ""),
                    "updated_at": str(item.get("updated_at") or ""),
                    "push_access": bool(permissions.get("push")),
                }
            )
        link = response.headers.get("link") or ""
        if 'rel="next"' not in link or not payload:
            break
        params = None  # the next URL already carries the query
        url = link.split(">", 1)[0].split("<", 1)[-1]
    return rows
