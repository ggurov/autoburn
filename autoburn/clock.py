"""Virtual clock: UTC now with an offset and a configurable acceleration."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .db import DB
from .util import iso, parse_iso, utc_now

KEY_VIRTUAL = "clock_virtual_base"
KEY_REAL = "clock_real_base"
KEY_SCALE = "clock_scale"


class Clock:
    def __init__(self, db: DB, default_scale: float = 1.0):
        self.db = db
        self.default_scale = default_scale
        self._ensure(utc_now())

    def _ensure(self, real: datetime) -> None:
        if self.db.setting(KEY_VIRTUAL) is None:
            self.db.set_setting(KEY_REAL, iso(real))
            self.db.set_setting(KEY_VIRTUAL, iso(real))
        if self.db.setting(KEY_SCALE) is None:
            self.db.set_setting(KEY_SCALE, str(self.default_scale))

    @property
    def scale(self) -> float:
        raw = self.db.setting(KEY_SCALE)
        try:
            return max(1.0, float(raw)) if raw else max(1.0, self.default_scale)
        except ValueError:
            return 1.0

    def now(self) -> datetime:
        real_now = utc_now()
        real_base = parse_iso(self.db.setting(KEY_REAL)) or real_now
        virtual_base = parse_iso(self.db.setting(KEY_VIRTUAL)) or real_now
        elapsed = (real_now - real_base).total_seconds() * self.scale
        return (virtual_base + timedelta(seconds=elapsed)).astimezone(timezone.utc)

    def set(self, when: datetime) -> None:
        now = utc_now()
        self.db.set_setting(KEY_REAL, iso(now))
        self.db.set_setting(KEY_VIRTUAL, iso(when))

    def advance(self, seconds: float) -> datetime:
        when = self.now() + timedelta(seconds=seconds)
        self.set(when)
        return when

    def set_scale(self, scale: float) -> None:
        # Preserve the current virtual instant while changing speed.
        current = self.now()
        self.db.set_setting(KEY_SCALE, str(max(1.0, scale)))
        self.set(current)
