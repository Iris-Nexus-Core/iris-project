import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from _foundation import pv  # noqa: E402
from instances import Hub  # noqa: E402

MST = timezone(timedelta(hours=-7))


class Clock:
    """Fake clock that only moves forward when told to (test data only)."""
    def __init__(self):
        self.t = datetime(2026, 11, 18, 11, 0, 0, tzinfo=MST)
    def __call__(self):
        return self.t
    def tick(self, s=60):
        self.t += timedelta(seconds=s)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.clock = Clock()
        self.hub = Hub(self.tmp / "hub", clock=self.clock)

    def iris(self, device="pc-voice-capture", richness="text+waveform", wid=None, **kw):
        return self.hub.launch(launcher_kind="iris-launcher", instance_class="iris",
                               device=device, context=kw.pop("context", "home office"),
                               window_id=wid or f"EXAMPLE-{device}-win", richness=richness,
                               feel="test window", **kw)

    def other(self, cls="seeded", device="box-offline"):
        kind = {"seeded": "seeding-script", "shell": "shell-harness", "test": "test-harness"}[cls]
        return self.hub.launch(launcher_kind=kind, instance_class=cls, device=device,
                               context="the box", window_id=f"EXAMPLE-{cls}-win",
                               richness="text", feel="no live input")
