"""The master flag gates each anti-interruption scaffold component; the never-talk-over core does not move.

Each check runs in a fresh interpreter with ANTI_INTERRUPTION_SCAFFOLD_ENABLED forced to 1 or 0,
so the master file's current value does not matter. Standard library only. Writes only to temp dirs.
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

from pathlib import Path
import importlib.util as _ilu  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
JOBS = str(PROJECT_ROOT / "jobs")
PATHS = {
    "voice": "/workspace/voice-agent/src",
    "base_agent": f"{JOBS}/base-agent",
    "staged": f"{JOBS}/base-agent/staged-stall-rule",
    "silence": "/workspace/silence-threshold/src",
    "beta": str(PROJECT_ROOT / "branches" / "base-agent-beta"),
    "pilot_base": str(PROJECT_ROOT / "branches" / "pilot-agent" / "base"),
    "integration": f"{JOBS}/iris-integration",
}


def run(path, code, on):
    env = dict(os.environ, ANTI_INTERRUPTION_SCAFFOLD_ENABLED="1" if on else "0", PYTHONDONTWRITEBYTECODE="1")
    with tempfile.TemporaryDirectory() as tmp:
        env["STALL_LEDGER"] = os.path.join(tmp, "stall_ledger.jsonl")
        env["TMPX"] = tmp
        src = "import sys, json, os\nsys.path.insert(0, %r)\n" % path + textwrap.dedent(code)
        r = subprocess.run([sys.executable, "-B", "-c", src], cwd=tmp, env=env, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise AssertionError(r.stderr[-2000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


VOICE = """
from voice_agent.triage.queue import TriageQueue
q = TriageQueue()
q.call_connected(now=0.0)
q.owner_started(now=0.5); q.owner_finished("ok", now=1.0, cues=False)
q.enqueue("build finished", source="build", tier=None, now=1.0)
early = q.poll(now=3.0)                    # inside the 10 s start-up grace
q2 = TriageQueue(); q2.call_connected(now=0.0); q2.enqueue("x", now=0.0)
q2.owner_started(now=20.0)
mid = q2.poll(now=21.0)                    # owner speaking
print(json.dumps({"early": None if early is None else early.basis, "mid_turn": mid is not None}))
"""

CONDUCT = """
from datetime import datetime
from base_agent_beta import conduct as c
from base_agent_beta.clock import FixedClock
q = c.UpdateQueue(c.DEFAULTS)
q.push("parked result", c.ON_REQUEST)
out = q.poll_unprompted(5.0, True, "")
sr = c.StallRule(c.DEFAULTS)
msg = sr.compose("s1", "waiting", ["retry"], "standing by")
from base_agent_beta.no_interrupt import may_emit
print(json.dumps({"unprompted": len(out), "stall": msg is not None,
                  "may_emit_mid_turn": may_emit(True, False), "may_emit_after": may_emit(False, True)}))
"""

HOLD = """
import tempfile
from datetime import datetime
from iris_integration._base import UserStore, FixedClock
from iris_integration.hold import IrisHold
from iris_integration.stall import IrisStall
store = UserStore(os.environ["TMPX"], "u1")
h = IrisHold(store, FixedClock(datetime(2026, 11, 18, 9, 30)))
h.user_turn("so we've got the build and")
h.hold("result ready", "requested_result", source="job")
setup = h.at_seam(5.0, True)
h2 = IrisHold(store, FixedClock(datetime(2026, 11, 18, 9, 30)), log_name="logs/x2.jsonl")
h2.user_turn("stop, you're interrupting")
h2.hold("result ready", "requested_result", source="job")
repair = h2.at_seam(5.0, True)
w = IrisStall().arrival_window("build", "running", 3, 5, "last five runs")
print(json.dumps({"setup_released": len(setup), "repair_released": len(repair), "window": w is not None}))
"""

CLI = """
import io, contextlib, importlib
mod = importlib.import_module(%r)
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    rc = mod.main(%r)
print(json.dumps({"rc": rc, "disabled": "scaffold disabled" in buf.getvalue()}))
"""

STALL_SCAN = """
import stall_rule as sr
from pathlib import Path
p = Path(os.environ["TMPX"]) / "call-x.holds.jsonl"
rows = [{"event": "mutual_silence_start", "t": "2026-11-18T09:00:00.000000-07:00", "awaiting": "bot", "since": "2026-11-18T09:00:00.000000-07:00"},
        {"event": "mutual_silence_end", "t": "2026-11-18T09:01:00.000000-07:00", "duration_s": 60.0, "resumed_by": "Bot"}]
p.write_text("\\n".join(json.dumps(r) for r in rows) + "\\n")
det = sr.scan(p)
fed = len(det.candidates) + len(det.fires) + len(det.skipped) + int(det.malformed)
print(json.dumps({"fed": fed}))
"""

SILENCE = """
import silence_gate as sg
from pathlib import Path
cfg, src = sg.load_config(None)
log = sg.HoldLog(Path(os.environ["TMPX"]) / "h.holds.jsonl")
log.write({"event": "probe", "t": "x"})
try:
    import numpy as np
    a = np.zeros(16000 * 4, dtype="float32"); a[16000:17000] = 0.5
    t, meta = sg.trim_clip(a, 16000, sg.SilenceConfig())
    trimmed = len(t) < len(a)
except ImportError:
    trimmed = None
print(json.dumps({"enabled": cfg.enabled, "trim_enabled": cfg.trim_enabled, "hold_writes": log.count, "trimmed": trimmed}))
"""


class TestMasterToggle(unittest.TestCase):
    def test_helper_reads_env_and_file(self):
        code = """
        import scaffold_toggle as s
        print(json.dumps({"enabled": s.enabled(), "source": s.status()[1]}))
        """
        on = run(PATHS["beta"] + "/base_agent_beta", code, True)
        off = run(PATHS["beta"] + "/base_agent_beta", code, False)
        self.assertTrue(on["enabled"]); self.assertFalse(off["enabled"])
        self.assertIn("ANTI_INTERRUPTION_SCAFFOLD_ENABLED", off["source"])

    def test_missing_file_defaults_on(self):
        code = """
        import shutil
        os.environ.pop("ANTI_INTERRUPTION_SCAFFOLD_ENABLED", None)
        os.environ["ANTI_INTERRUPTION_SCAFFOLD_CONFIG"] = "/nonexistent/x.json"
        shutil.copy(sys.path[0] + "/scaffold_toggle.py", os.environ["TMPX"] + "/scaffold_toggle.py")
        sys.path.insert(0, os.environ["TMPX"])
        import scaffold_toggle as s
        assert s.__file__.startswith(os.environ["TMPX"])
        s.MASTER_PATH = None
        print(json.dumps({"enabled": s.enabled(), "source": s.status()[1]}))
        """
        r = run(PATHS["staged"], code, False)
        self.assertTrue(r["enabled"]); self.assertIn("default", r["source"])

    def test_file_value_off_is_read(self):
        code = """
        os.environ.pop("ANTI_INTERRUPTION_SCAFFOLD_ENABLED", None)
        cfg = os.environ["TMPX"] + "/off.json"
        open(cfg, "w").write(json.dumps({"anti_interruption_scaffold": {"enabled": False}}))
        os.environ["ANTI_INTERRUPTION_SCAFFOLD_CONFIG"] = cfg
        import scaffold_toggle as s
        print(json.dumps({"enabled": s.enabled()}))
        """
        self.assertFalse(run(PATHS["voice"] + "/voice_agent", code, True)["enabled"])


class TestVoiceAgentTriage(unittest.TestCase):
    def test_gate(self):
        on, off = run(PATHS["voice"], VOICE, True), run(PATHS["voice"], VOICE, False)
        self.assertIsNone(on["early"])                 # scaffold: start-up grace holds it
        self.assertEqual(off["early"], "scaffold_off")  # off: plain seam release
        self.assertFalse(on["mid_turn"]); self.assertFalse(off["mid_turn"])  # core kept both ways


class TestConduct(unittest.TestCase):
    def _check(self, path):
        on, off = run(path, CONDUCT, True), run(path, CONDUCT, False)
        self.assertEqual(on["unprompted"], 0); self.assertEqual(off["unprompted"], 1)
        self.assertTrue(on["stall"]); self.assertFalse(off["stall"])
        for r in (on, off):  # BH-20 core is not gated
            self.assertFalse(r["may_emit_mid_turn"]); self.assertTrue(r["may_emit_after"])

    def test_base_beta(self):
        self._check(PATHS["beta"])

    def test_pilot_base(self):
        self._check(PATHS["pilot_base"])


class TestIntegrationHoldAndStall(unittest.TestCase):
    def test_gate(self):
        on, off = run(PATHS["integration"], HOLD, True), run(PATHS["integration"], HOLD, False)
        self.assertEqual(on["setup_released"], 0); self.assertEqual(off["setup_released"], 1)   # I1 gated
        self.assertEqual(on["repair_released"], 0); self.assertEqual(off["repair_released"], 0)  # I2 kept
        self.assertTrue(on["window"]); self.assertFalse(off["window"])


class TestBaseAgentCLIs(unittest.TestCase):
    def test_cli_gates(self):
        cases = [("pinned_layer", ["candidates", "--holds", "missing.holds.jsonl"]),
                 ("interruption_pass", ["seed"]),
                 ("stall_rule", ["scan", "missing.holds.jsonl"])]
        for mod, argv in cases:
            off = run(PATHS["base_agent"], CLI % (mod, argv), False)
            self.assertEqual(off, {"rc": 0, "disabled": True}, mod)

    def test_cli_status_still_works_when_off(self):
        off = run(PATHS["base_agent"], CLI % ("pinned_layer", ["status"]), False)
        self.assertFalse(off["disabled"])

    def test_stall_scan_feeds_only_when_on(self):
        for key in ("base_agent", "staged"):
            on, off = run(PATHS[key], STALL_SCAN, True), run(PATHS[key], STALL_SCAN, False)
            self.assertGreater(on["fed"], 0, key); self.assertEqual(off["fed"], 0, key)

    def test_pc_watcher_exits_when_off(self):
        code = """
        sys.argv = ["stall_watch_pc.py"]
        import io, contextlib, stall_watch_pc as w
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = w.main()
        print(json.dumps({"rc": rc, "disabled": "scaffold disabled" in buf.getvalue()}))
        """
        self.assertEqual(run(PATHS["staged"], code, False), {"rc": 0, "disabled": True})


class TestSilenceGate(unittest.TestCase):
    def test_gate(self):
        on, off = run(PATHS["silence"], SILENCE, True), run(PATHS["silence"], SILENCE, False)
        self.assertTrue(on["enabled"]); self.assertFalse(off["enabled"]); self.assertFalse(off["trim_enabled"])
        self.assertEqual(on["hold_writes"], 1); self.assertEqual(off["hold_writes"], 0)
        if on["trimmed"] is not None:
            self.assertTrue(on["trimmed"]); self.assertFalse(off["trimmed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
