import sys, tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from base_agent.clock import FixedClock  # noqa: E402
from base_agent.config import load_config  # noqa: E402
from base_agent.loop import Agent  # noqa: E402


def make_agent(cfg_path=None, overrides=None, backend=None):
    tmp = tempfile.mkdtemp(prefix="base-agent-test-")
    cfg = load_config(cfg_path, overrides)
    clock = FixedClock(datetime(2026, 11, 16, 14, 0, tzinfo=ZoneInfo("America/Phoenix")))
    return Agent(cfg, backend=backend, log_dir=tmp, clock=clock), Path(tmp)
