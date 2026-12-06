"""Time source. Every log line carries an explicit UTC offset."""
from datetime import datetime
from zoneinfo import ZoneInfo


class Clock:
    def __init__(self, tz_name: str = "UTC"):
        self.tz = ZoneInfo(tz_name)

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def iso(self) -> str:
        return self.now().isoformat(timespec="seconds")


class FixedClock(Clock):
    """Deterministic clock for tests; advances one second per call."""

    def __init__(self, start: datetime):
        self._t = start
        self.tz = start.tzinfo

    def now(self) -> datetime:
        from datetime import timedelta
        t = self._t
        self._t = t + timedelta(seconds=1)
        return t
