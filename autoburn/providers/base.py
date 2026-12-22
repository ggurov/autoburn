"""Provider interface: separate usage-reading and execution paths."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..config import Settings
from ..db import DB
from ..util import iso, read_secret_ref


class ProviderUnavailable(Exception):
    """Provider cannot serve this operation; the message is shown to the user."""


@dataclass
class UsageMeter:
    kind: str
    unit: str
    used: float | None
    remaining: float | None
    limit: float | None
    reset_at: datetime | None
    precision: str = "provider"
    raw: dict | None = None


@dataclass
class ExecResult:
    stdout: str
    stderr: str
    exit_code: int
    usage_delta: dict[str, float] | None = None


@dataclass
class HarnessSpec:
    argv: list[str]
    env_extra: dict[str, str] = field(default_factory=dict)
    note: str = ""


def account_get(account, key: str, default=None):
    try:
        return account[key]
    except (KeyError, IndexError):
        return default


def account_models(account) -> list[str]:
    raw = account_get(account, "models_json") or "[]"
    try:
        value = json.loads(raw)
        return [str(item) for item in value] if isinstance(value, list) else []
    except json.JSONDecodeError:
        return []


def account_key(account, *, required: bool = False) -> str | None:
    ref = account_get(account, "key_ref")
    try:
        key = read_secret_ref(ref)
    except PermissionError as exc:
        raise ProviderUnavailable(str(exc)) from exc
    if key is None and required:
        raise ProviderUnavailable(f"no usable secret reference for account {account_get(account, 'name')}")
    return key


def base_env(account, settings: Settings, *, key_env: dict[str, str] | None = None) -> dict[str, str]:
    """Minimal environment. Only this account's home and secrets are visible."""
    home = Path(account_get(account, "home_dir") or settings.account_home(account_get(account, "name")))
    home.mkdir(parents=True, exist_ok=True)
    env = {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TMPDIR": str(home / "tmp"),
        "TERM": "dumb",
        "NO_COLOR": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "CI": "1",
    }
    (home / "tmp").mkdir(parents=True, exist_ok=True)
    env.update(key_env or {})
    return env


class Provider:
    name = "base"
    display = "Base"
    supports_usage = False
    supports_execution = False
    needs_fallback_confirmation = False
    fallback_setting = ""
    usage_note = "not implemented"

    # Auth / setup ----------------------------------------------------------
    def login_argv(self, account, settings: Settings) -> list[str] | None:
        return None

    def login_hint(self, account, settings: Settings) -> str:
        return "use `autoburn shell --account <name>` to run the native login"

    def usage_support_text(self) -> str:
        return self.usage_note

    # Usage -----------------------------------------------------------------
    def read_usage(
        self,
        db: DB,
        account,
        pool,
        windows: list,
        now: datetime,
        settings: Settings,
    ) -> list[UsageMeter]:
        raise ProviderUnavailable(self.usage_note)

    # Execution -------------------------------------------------------------
    def build_harness(self, account, prompt: str, workspace: Path, settings: Settings) -> HarnessSpec:
        raise ProviderUnavailable("headless execution not supported for this provider")

    def run(
        self,
        db: DB,
        account,
        job,
        prompt: str,
        workspace: Path,
        settings: Settings,
    ) -> ExecResult:
        spec = self.build_harness(account, prompt, workspace, settings)
        env = base_env(account, settings, key_env=spec.env_extra)
        timeout = settings.job_timeout_minutes * 60
        try:
            proc = subprocess.run(
                spec.argv,
                cwd=str(workspace),
                env=env,
                text=True,
                capture_output=True,
                timeout=timeout,
            )
            return ExecResult(proc.stdout or "", proc.stderr or "", proc.returncode)
        except FileNotFoundError as exc:
            raise ProviderUnavailable(f"harness binary not found: {spec.argv[0]}") from exc
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            return ExecResult(stdout, stderr + "\n[autoburn] harness timed out", 124)

    def run_after(self, db: DB, account, job, workspace: Path, result: ExecResult, settings: Settings) -> None:
        """Optional provider hook after a successful run (e.g. simulator charges)."""
        return None


def store_key(settings: Settings, account_name: str, key: str) -> Path:
    """Write a key with 0600 and return the reference to store in the account."""
    path = settings.secrets_dir / f"{account_name}.key"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(key.strip() + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return path


def write_private_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def parse_reset(value, now: datetime | None = None) -> datetime | None:
    """Accept epoch seconds/milliseconds or ISO text."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
        if seconds > 10_000_000_000:  # milliseconds
            seconds /= 1000.0
        from datetime import timezone

        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    text = str(value).strip()
    if text.isdigit():
        return parse_reset(int(text), now)
    from ..util import parse_iso

    return parse_iso(text)


def first_of(payload: dict, names: list[str]):
    for name in names:
        if name in payload and payload[name] is not None:
            return payload[name]
    return None


def iso_or_none(value) -> str | None:
    return iso(value) if value is not None else None
