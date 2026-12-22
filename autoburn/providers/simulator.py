"""Deterministic simulator: meters, reset, interactive burn and review output.

Used by the demo and tests; no network, no credentials, no real allowance.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from ..config import Settings
from ..db import DB
from ..util import iso, parse_iso
from .base import ExecResult, Provider, UsageMeter


class SimulatorProvider(Provider):
    name = "simulator"
    display = "Simulator"
    supports_usage = True
    supports_execution = True
    usage_note = "deterministic local meters"

    def read_usage(self, db, account, pool, windows, now, settings):
        meters = []
        for window in windows:
            state = db.one("SELECT * FROM sim_state WHERE window_id = ?", (int(window["id"]),))
            limit = float(window["limit_amount"] or 100.0)
            interval = int(window["reset_interval_seconds"] or 0)
            reset_at = parse_iso(window["reset_at"]) or now + timedelta(seconds=interval or 86400)
            if state is None:
                db.save(
                    "INSERT INTO sim_state(window_id, used, limit_amount, reset_at, last_ts, "
                    "interactive_per_hour) VALUES (?, ?, ?, ?, ?, 0)",
                    (int(window["id"]), 0.0, limit, iso(reset_at), iso(now)),
                )
                state = db.one("SELECT * FROM sim_state WHERE window_id = ?", (int(window["id"]),))
            used = float(state["used"] or 0.0)
            rate = float(state["interactive_per_hour"] or 0.0)
            last_ts = parse_iso(state["last_ts"]) or now
            reset_at = parse_iso(state["reset_at"]) or reset_at
            limit = float(state["limit_amount"] or limit)

            if now > last_ts:
                elapsed_h = (now - last_ts).total_seconds() / 3600
                used += rate * elapsed_h

            if interval and now >= reset_at:
                while now >= reset_at:
                    reset_at += timedelta(seconds=interval)
                used = 0.0

            used = min(limit, max(0.0, used))
            db.save(
                "UPDATE sim_state SET used = ?, limit_amount = ?, reset_at = ?, last_ts = ? "
                "WHERE window_id = ?",
                (used, limit, iso(reset_at), iso(now), int(window["id"])),
            )
            meters.append(
                UsageMeter(
                    kind=window["kind"],
                    unit=window["unit"],
                    used=used,
                    remaining=max(0.0, limit - used),
                    limit=limit,
                    reset_at=reset_at,
                    precision="simulated",
                    raw={"simulator": True},
                )
            )
        return meters

    def build_harness(self, account, prompt, workspace, settings):
        return None  # run() is fully local

    def run(self, db, account, job, prompt, workspace, settings):
        # Produce a reviewable result: a fix plus a regression test in the
        # pinned workspace, and a findings file.
        marker = re.compile(r"#\s*AUTOBURN-FIXTURE-BUG:\s*(.+)")
        target_file = None
        marker_line = 0
        title = "simulated finding"
        for path in sorted(workspace.rglob("*.py")):
            if ".git" in path.parts:
                continue
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for lineno, line in enumerate(lines, start=1):
                match = marker.search(line)
                if match:
                    target_file = path.relative_to(workspace)
                    marker_line = lineno
                    title = match.group(1).strip()
                    break
            if target_file:
                break

        findings = []
        if target_file:
            rel = str(target_file)
            fix_applied = False
            text = (workspace / target_file).read_text(encoding="utf-8")
            if "def parse_port" in text and "not (1 <= port <= 65535)" not in text:
                text = text.replace(
                    "    port = int(text)\n",
                    "    port = int(text)\n"
                    "    if not (1 <= port <= 65535):\n"
                    "        raise ValueError(\"port out of range\")\n",
                    1,
                )
                (workspace / target_file).write_text(text, encoding="utf-8")
                fix_applied = True
            tests_dir = workspace / "tests"
            tests_dir.mkdir(exist_ok=True)
            regression = (
                "import unittest\n"
                "from parser import parse_port\n\n\n"
                "class AutoburnRegressionTest(unittest.TestCase):\n"
                "    def test_rejects_zero_port(self):\n"
                "        with self.assertRaises(ValueError):\n"
                "            parse_port(\"0\")\n"
            )
            (tests_dir / "test_autoburn_regression.py").write_text(regression, encoding="utf-8")
            findings.append(
                {
                    "title": title,
                    "file": rel,
                    "line": marker_line,
                    "impact": "invalid input is accepted instead of rejected",
                    "evidence": (
                        f"{rel}:{marker_line} parses the value without a range check; "
                        "input 0 or 70000 is accepted"
                    ),
                    "regression_test": "tests/test_autoburn_regression.py::"
                    "AutoburnRegressionTest::test_rejects_zero_port",
                    "severity": "medium",
                    "simulated_fix": fix_applied,
                }
            )
        else:
            findings.append(
                {
                    "title": "simulated review produced no code change",
                    "file": "README.md",
                    "line": 1,
                    "impact": "none; no fixture marker found",
                    "evidence": "simulator looked for # AUTOBURN-FIXTURE-BUG and found none",
                    "regression_test": "",
                    "severity": "info",
                }
            )

        autoburn_dir = workspace / ".autoburn"
        autoburn_dir.mkdir(exist_ok=True)
        (autoburn_dir / "findings.json").write_text(
            json.dumps({"findings": findings}, indent=2), encoding="utf-8"
        )
        report = (
            "Simulated autoburn review\n"
            f"job={job['id']} repo={job['repo_id']} sha={job['sha']}\n"
            f"findings={len(findings)}\n"
        )
        (autoburn_dir / "report.md").write_text(report, encoding="utf-8")

        # Charge the pool exactly what the scheduler reserved, per window kind.
        delta = {}
        try:
            estimates = json.loads(job["estimated_cost_json"] or "{}")
        except json.JSONDecodeError:
            estimates = {}
        for window in db.q(
            "SELECT w.* FROM windows w JOIN pools p ON p.id = w.pool_id WHERE p.id = ?",
            (int(job["pool_id"]),),
        ):
            amount = float(estimates.get(window["kind"], 0.0))
            if amount <= 0:
                continue
            state = db.one("SELECT * FROM sim_state WHERE window_id = ?", (int(window["id"]),))
            if state:
                used = min(
                    float(state["limit_amount"] or amount),
                    float(state["used"] or 0.0) + amount,
                )
                db.save("UPDATE sim_state SET used = ? WHERE window_id = ?", (used, int(window["id"])))
            delta[window["kind"]] = amount
        return ExecResult(stdout=report, stderr="", exit_code=0, usage_delta=delta)
