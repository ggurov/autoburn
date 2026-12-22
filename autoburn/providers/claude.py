"""Claude Code: status-line readings and ``claude -p`` execution.

Claude's rate-limit fields are only present after an API response in a session
and only for claude.ai Pro/Max/Ultra. autoburn therefore installs a status-line
collector into the account home and reads what normal sessions record; it never
sends a prompt just to poll usage.
"""

from __future__ import annotations

import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path

from ..config import Settings
from ..db import DB
from ..util import iso, parse_iso
from .base import HarnessSpec, Provider, UsageMeter, account_get, base_env

SCRIPT = """#!/usr/bin/env python3
import json, os, sys, time
payload = sys.stdin.read()
target = os.path.join(os.path.expanduser("~"), ".autoburn", "claude-rate-limits.jsonl")
os.makedirs(os.path.dirname(target), exist_ok=True)
try:
    data = json.loads(payload)
except Exception:
    data = {}
line = {"recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "payload": data}
with open(target, "a", encoding="utf-8") as handle:
    handle.write(json.dumps(line, separators=(",", ":")) + "\\n")
rates = data.get("rate_limits") or {}
parts = []
five = rates.get("five_hour") or {}
week = rates.get("seven_day") or {}
if five.get("used_percentage") is not None:
    parts.append("5h %.0f%%" % five["used_percentage"])
if week.get("used_percentage") is not None:
    parts.append("7d %.0f%%" % week["used_percentage"])
print("autoburn " + (" · ".join(parts) if parts else "usage not reported"))
"""


def install_collector(settings: Settings, account) -> Path:
    home = Path(account_get(account, "home_dir") or settings.account_home(account_get(account, "name")))
    script = home / ".autoburn" / "claude-statusline.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(SCRIPT, encoding="utf-8")
    os.chmod(script, 0o700)

    claude_dir = home / ".claude"
    claude_dir.mkdir(parents=True, exist_ok=True)
    settings_path = claude_dir / "settings.json"
    current = {}
    if settings_path.exists():
        try:
            current = json.loads(settings_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            current = {}
    current.setdefault("statusLine", {"type": "command", "command": str(script)})
    tmp = settings_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, settings_path)
    return script


class ClaudeProvider(Provider):
    name = "claude"
    display = "Claude Code"
    supports_usage = True
    supports_execution = True
    needs_fallback_confirmation = False
    usage_note = "status-line collector in the account home (claude.ai Pro/Max/Ultra only)"

    def login_argv(self, account, settings):
        install_collector(settings, account)
        return ["claude"]

    def login_hint(self, account, settings):
        return (
            "`autoburn account login claude-1` starts Claude Code with the account home; "
            "complete /login there. The status-line collector is installed automatically."
        )

    def read_usage(self, db, account, pool, windows, now, settings):
        home = Path(account_get(account, "home_dir") or settings.account_home(account_get(account, "name")))
        path = home / ".autoburn" / "claude-rate-limits.jsonl"
        if not path.exists():
            return []
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
        latest: dict[str, tuple[datetime, dict]] = {}
        for line in lines:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            stamp = parse_iso(record.get("recorded_at"))
            rates = (record.get("payload") or {}).get("rate_limits") or {}
            for key, kind in (("five_hour", "5h"), ("seven_day", "weekly")):
                value = rates.get(key)
                if not isinstance(value, dict) or value.get("used_percentage") is None:
                    continue
                if stamp and (kind not in latest or stamp > latest[kind][0]):
                    latest[kind] = (stamp, value)
        meters = []
        for kind, (stamp, value) in latest.items():
            used = float(value["used_percentage"])
            reset_at = None
            if value.get("resets_at") is not None:
                reset_at = datetime.fromtimestamp(int(value["resets_at"]), tz=timezone.utc)
            meters.append(
                UsageMeter(
                    kind=kind,
                    unit="percent",
                    used=used,
                    remaining=max(0.0, 100.0 - used),
                    limit=100.0,
                    reset_at=reset_at,
                    precision="percentage",
                    raw={"recorded_at": iso(stamp), "source": "statusline"},
                )
            )
        return meters

    def build_harness(self, account, prompt, workspace, settings):
        home = Path(account_get(account, "home_dir") or settings.account_home(account_get(account, "name")))
        argv = [
            "claude",
            "-p",
            prompt,
            "--output-format",
            "json",
            "--max-turns",
            str(settings.max_turns),
        ]
        model = account_get(account, "model")
        if model:
            argv += ["--model", model]
        return HarnessSpec(
            argv=argv,
            env_extra={"CLAUDE_CONFIG_DIR": str(home / ".claude")},
            note="claude.ai subscription login in the account home",
        )


def capture_command(account, settings: Settings) -> str:
    """Shell snippet users can paste into their own status line if desired."""
    home = Path(account_get(account, "home_dir") or settings.account_home(account_get(account, "name")))
    return f"python3 {home}/.autoburn/claude-statusline.py"
