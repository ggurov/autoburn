from __future__ import annotations

import json
from pathlib import Path

from autoburn import demo
from autoburn.cli import main
from autoburn.db import DB


def _run(settings, *args):
    return main(["--data", str(settings.data_dir), "--config", str(settings.config_dir), *args])


def test_cli_quickstart_and_one_job(settings, capsys):
    fixture = demo.make_fixture(settings)
    assert _run(settings, "init", "--quiet") == 0
    assert _run(settings, "account", "add", "simulator", "--name", "sim-1", "--pool", "smoke") == 0
    assert _run(
        settings, "usage", "record", "--account", "sim-1", "--kind", "monthly",
        "--limit", "100", "--remaining", "40", "--unit", "credits",
        "--reset-at", "2027-01-01T00:00:00Z",
    ) == 0
    assert _run(
        settings, "repo", "add", "demo/repo", "--local-path", str(fixture), "--ref", "main"
    ) == 0
    assert _run(
        settings, "prompt", "add", "quality", str(settings.config_dir / "prompts" / "quality.md")
    ) == 0
    assert _run(
        settings, "task", "add", "--repo", "demo/repo", "--title", "find a bug", "--prompt", "quality"
    ) == 0
    assert _run(settings, "enable", "--account", "sim-1", "--yes") == 0
    assert _run(settings, "doctor", "--json") == 0
    assert _run(settings, "plan", "--json") == 0
    assert _run(settings, "run", "--once") == 0
    assert _run(settings, "job", "list") == 0
    assert _run(settings, "findings", "list") == 0
    assert _run(settings, "status") == 0

    db = DB(settings.db_path)
    job = db.one("SELECT * FROM jobs ORDER BY id DESC LIMIT 1")
    assert job is not None and job["state"] == "done", job["error"] if job else "no job"
    total = db.one("SELECT COALESCE(SUM(findings_count), 0) AS n FROM jobs")["n"]
    assert total >= 1
    accepted = db.one("SELECT id FROM findings LIMIT 1")
    assert accepted is not None
    assert _run(settings, "findings", "accept", str(int(accepted["id"]))) == 0
    assert db.one("SELECT state FROM findings WHERE id=?", (int(accepted["id"]),))["state"] == "accepted"
    out = capsys.readouterr().out
    assert "prompt quality" in out or "jobs" in out


def test_config_import_example(settings):
    path = settings.config_dir / "autoburn.example.toml"
    assert path.exists()
    assert main(
        ["--data", str(settings.data_dir), "--config", str(settings.config_dir), "config", "import", str(path)]
    ) == 0
    db = DB(settings.db_path)
    assert db.one("SELECT COUNT(*) AS n FROM accounts")["n"] == 8
    assert db.one("SELECT COUNT(*) AS n FROM repos")["n"] == 1
    accounts = {row["name"] for row in db.q("SELECT name FROM accounts")}
    assert {"command-1", "command-2", "opencode-1", "claude-1", "codex-1", "cursor-1", "zai-1", "gemini-1"} <= accounts
    # Imported accounts stay disabled until an explicit enable.
    assert db.one("SELECT COUNT(*) AS n FROM accounts WHERE enabled=1")["n"] == 0
    assert db.one("SELECT COUNT(*) AS n FROM repo_accounts")["n"] >= 1


def test_inline_secret_rejected(settings):
    config = settings.config_dir / "bad.toml"
    config.write_text(
        '[[account]]\nname = "x"\nprovider = "opencode"\nkey_ref = "oc_sk_plaintext"\n',
        encoding="utf-8",
    )
    code = main(
        ["--data", str(settings.data_dir), "--config", str(settings.config_dir), "config", "import", str(config)]
    )
    assert code == 2
