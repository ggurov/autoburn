from __future__ import annotations

from fastapi.testclient import TestClient

from autoburn import github
from autoburn.db import DB
from autoburn.util import iso, utc_now, write_private
from autoburn.web.app import create_app


REPOS = [
    {
        "full_name": "ggurov/autoburn",
        "private": False,
        "fork": False,
        "archived": False,
        "default_branch": "main",
        "html_url": "https://github.com/ggurov/autoburn",
        "updated_at": "2026-12-22T00:00:00Z",
        "push_access": True,
    },
    {
        "full_name": "ggurov/private-repo",
        "private": True,
        "fork": False,
        "archived": False,
        "default_branch": "trunk",
        "html_url": "https://github.com/ggurov/private-repo",
        "updated_at": "2026-12-21T00:00:00Z",
        "push_access": False,
    },
]


def _account(settings):
    db = DB(settings.db_path)
    pool_id = db.save(
        "INSERT INTO pools(name, provider, created_at) VALUES ('zai', 'omp', ?)", (iso(utc_now()),)
    )
    return db.save(
        "INSERT INTO accounts(name, provider, harness, model, pool_id, enabled, opt_in, "
        "paid_fallback_disabled, home_dir, models_json, created_at) VALUES "
        "('omp-zai', 'omp', 'omp', 'zai/glm-5.3-flash', ?, 1, 1, 1, '/tmp', "
        "'[\"zai/glm-5.3-flash\"]', ?)",
        (pool_id, iso(utc_now())),
    )


def test_repos_page_requires_github_login(settings):
    client = TestClient(create_app(settings))
    response = client.get("/repos")
    assert response.status_code == 200
    assert "GitHub is not connected" in response.text


def test_repo_picker_saves_and_disables(settings, monkeypatch):
    _account(settings)
    write_private(
        settings.secrets_dir / "github.json",
        '{"token": "ghp_testtoken123", "login": "ggurov", "scopes": "", "warnings": []}',
    )
    monkeypatch.setattr(github, "list_repositories", lambda settings, **kwargs: REPOS)
    client = TestClient(create_app(settings))

    page = client.get("/repos")
    assert page.status_code == 200
    assert "ggurov/autoburn" in page.text
    assert "private-repo" in page.text

    response = client.post(
        "/repos/select",
        data={
            "repos": "ggurov/autoburn",
            "accounts:ggurov/autoburn": "omp-zai",
            "ref:ggurov/autoburn": "main",
            "replace": "on",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    db = DB(settings.db_path)
    repo = db.one("SELECT * FROM repos WHERE slug = 'ggurov/autoburn'")
    assert repo and repo["default_ref"] == "main"
    mapping = db.q("SELECT * FROM repo_accounts WHERE repo_id = ?", (int(repo["id"]),))
    assert len(mapping) == 1

    page = client.get("/repos")
    assert "scheduled" in page.text

    response = client.post(f"/repos/{int(repo['id'])}/disable", follow_redirects=False)
    assert response.status_code == 303
    assert db.one("SELECT COUNT(*) AS n FROM repo_accounts WHERE repo_id = ?", (int(repo["id"]),))["n"] == 0


def test_repo_picker_rejects_empty_selection(settings):
    client = TestClient(create_app(settings))
    response = client.post("/repos/select", data={}, follow_redirects=False)
    assert response.status_code == 303
    assert "error=" in response.headers["location"]
