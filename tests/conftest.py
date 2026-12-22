from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from autoburn import bootstrap  # noqa: E402
from autoburn.config import Settings  # noqa: E402
from autoburn.db import DB  # noqa: E402
from autoburn.clock import Clock  # noqa: E402


@pytest.fixture()
def settings(tmp_path):
    s = Settings(data_dir=tmp_path / "data", config_dir=tmp_path / "config")
    s.ensure_dirs()
    bootstrap.init_install(s, quiet=True)
    return s


@pytest.fixture()
def db(settings):
    return DB(settings.db_path)


@pytest.fixture()
def fixed_clock(db):
    clock = Clock(db, 1.0)
    from datetime import datetime, timezone

    clock.set(datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc))
    return clock
