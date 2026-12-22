from __future__ import annotations

from fastapi.testclient import TestClient

from autoburn import demo
from autoburn.db import DB
from autoburn.web.app import create_app


def test_dashboard_pages_and_actions(settings):
    demo.setup(settings)
    app = create_app(settings)
    client = TestClient(app)

    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert "demo-1" in dashboard.text
    assert "subscriptions" in dashboard.text

    providers = client.get("/providers")
    assert providers.status_code == 200
    assert "OpenCode Go" in providers.text

    findings = client.get("/findings")
    assert findings.status_code == 200

    # Run one job through the scheduler, then inspect findings and the job page.
    from autoburn.scheduler import Scheduler

    db = DB(settings.db_path)
    Scheduler(db, settings).run_once()
    findings = client.get("/findings")
    assert findings.status_code == 200
    assert "accept" in findings.text

    jobs = client.get("/jobs")
    assert jobs.status_code == 200

    account = client.get("/accounts/1")
    assert account.status_code == 200
    assert "demo-1" in account.text

    job = db.one("SELECT id FROM jobs ORDER BY id LIMIT 1")
    assert job
    job_page = client.get(f"/jobs/{int(job['id'])}")
    assert job_page.status_code == 200
    assert "port out of range" in job_page.text

    finding = db.one("SELECT id FROM findings ORDER BY id LIMIT 1")
    assert finding
    response = client.post(f"/findings/{int(finding['id'])}/state?value=accepted", follow_redirects=False)
    assert response.status_code == 303
    assert db.one("SELECT state FROM findings WHERE id=?", (int(finding["id"]),))["state"] == "accepted"

    assert client.post("/controls/pause", follow_redirects=False).status_code == 303
    assert client.get("/healthz").json()["paused"] is True
    assert client.post("/controls/resume", follow_redirects=False).status_code == 303
    assert client.get("/healthz").json()["paused"] is False


def test_no_secrets_in_rendered_pages(settings):
    demo.setup(settings)
    db = DB(settings.db_path)
    secret = "ghp_" + "A" * 30
    from autoburn.util import write_private

    write_private(settings.secrets_dir / "github.json", '{"token": "%s"}' % secret)
    client = TestClient(create_app(settings))
    for path in ("/", "/providers", "/jobs", "/findings", "/accounts/1"):
        response = client.get(path)
        assert secret not in response.text
        import re

        assert not re.search(r"oc_sk_[A-Za-z0-9_-]{8,}", response.text)
