"""Runtime settings: environment, TOML, paths."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .util import ensure_dir


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ[name])
    except (KeyError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        return default


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("AUTOBURN_DATA", "/data")))
    config_dir: Path = field(default_factory=lambda: Path(os.environ.get("AUTOBURN_CONFIG", "/config")))
    omp_agent_dir: Path = field(
        default_factory=lambda: Path(
            os.environ.get("AUTOBURN_OMP_AGENT_DIR")
            or os.environ.get("PI_CODING_AGENT_DIR")
            or (Path.home() / ".omp" / "agent")
        )
    )
    host: str = "127.0.0.1"
    port: int = 8765
    reserve_percent: float = 0.05
    stale_after_minutes: float = 120.0
    stop_before_reset_minutes: float = 5.0
    lookback_days: float = 14.0
    cold_start_fraction: float = 0.35
    margin_minutes: float = 10.0
    failure_cooldown_minutes: float = 30.0
    default_duration_minutes: float = 15.0
    poll_seconds: float = 300.0
    jitter_seconds: float = 30.0
    max_concurrent_per_pool: int = 1
    job_timeout_minutes: float = 45.0
    max_turns: int = 24
    clock_scale: float = 1.0
    dry_run: bool = False
    keep_workspaces: bool = False
    toml: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls) -> "Settings":
        settings = cls()
        settings.apply_toml(settings.config_dir / "autoburn.toml")
        settings.host = os.environ.get("AUTOBURN_HOST", settings.host)
        settings.port = _env_int("AUTOBURN_PORT", settings.port)
        return settings

    def apply_toml(self, path: Path) -> None:
        if not path.exists():
            return
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
        self.toml = data
        server = data.get("server", {})
        accounting = data.get("accounting", {})
        demo = data.get("demo", {})
        self.host = str(server.get("host", self.host))
        self.port = int(server.get("port", self.port))
        self.reserve_percent = float(accounting.get("reserve_percent", self.reserve_percent))
        self.stale_after_minutes = float(accounting.get("stale_after_minutes", self.stale_after_minutes))
        self.stop_before_reset_minutes = float(
            accounting.get("stop_before_reset_minutes", self.stop_before_reset_minutes)
        )
        self.lookback_days = float(accounting.get("lookback_days", self.lookback_days))
        self.cold_start_fraction = float(accounting.get("cold_start_fraction", self.cold_start_fraction))
        self.margin_minutes = float(accounting.get("margin_minutes", self.margin_minutes))
        self.failure_cooldown_minutes = float(
            accounting.get("failure_cooldown_minutes", self.failure_cooldown_minutes)
        )
        self.default_duration_minutes = float(
            accounting.get("default_duration_minutes", self.default_duration_minutes)
        )
        self.poll_seconds = float(accounting.get("poll_seconds", self.poll_seconds))
        self.jitter_seconds = float(accounting.get("jitter_seconds", self.jitter_seconds))
        self.max_concurrent_per_pool = int(
            accounting.get("max_concurrent_per_pool", self.max_concurrent_per_pool)
        )
        self.job_timeout_minutes = float(accounting.get("job_timeout_minutes", self.job_timeout_minutes))
        self.max_turns = int(accounting.get("max_turns", self.max_turns))
        self.clock_scale = float(demo.get("clock_scale", self.clock_scale))

    # Paths -----------------------------------------------------------------
    @property
    def db_path(self) -> Path:
        return self.data_dir / "state.db"

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def workspaces_dir(self) -> Path:
        return self.data_dir / "workspaces"

    @property
    def accounts_dir(self) -> Path:
        return self.data_dir / "accounts"

    @property
    def secrets_dir(self) -> Path:
        return self.data_dir / "secrets"

    @property
    def prompts_dir(self) -> Path:
        return self.config_dir / "prompts"

    @property
    def config_path(self) -> Path:
        return self.config_dir / "autoburn.toml"

    @property
    def bundled_prompts(self) -> Path | None:
        env = os.environ.get("AUTOBURN_BUNDLED_PROMPTS")
        candidates = [Path(env)] if env else []
        candidates.append(Path(__file__).resolve().parent.parent / "config" / "prompts")
        for candidate in candidates:
            if candidate.is_dir():
                return candidate
        return None

    @property
    def example_config(self) -> Path | None:
        env = os.environ.get("AUTOBURN_EXAMPLE_CONFIG")
        candidates = [Path(env)] if env else []
        candidates.append(Path(__file__).resolve().parent.parent / "config" / "autoburn.example.toml")
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        return None

    def ensure_dirs(self) -> None:
        ensure_dir(self.data_dir, 0o700)
        ensure_dir(self.artifacts_dir, 0o700)
        ensure_dir(self.workspaces_dir, 0o700)
        ensure_dir(self.accounts_dir, 0o700)
        ensure_dir(self.secrets_dir, 0o700)
        ensure_dir(self.config_dir, 0o755)
        ensure_dir(self.prompts_dir, 0o755)

    def account_home(self, name: str) -> Path:
        return self.accounts_dir / name / "home"
