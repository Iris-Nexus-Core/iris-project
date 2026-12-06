"""Applies the anti-interruption scaffold gates. Each edit is an exact, single-occurrence insert."""
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT
from pathlib import Path

def edit(path, pairs):
    p = Path(path); s = p.read_text(encoding="utf-8")
    for old, new in pairs:
        n = s.count(old)
        assert n == 1, f"{path}: expected 1 match, got {n}: {old[:70]!r}"
        s = s.replace(old, new)
    p.write_text(s, encoding="utf-8"); print("edited", path)

LOCAL_IMPORT = '''
# Anti-interruption scaffold master switch (anti_interruption_scaffold.enabled).
try:
    import scaffold_toggle  # noqa: E402
except ImportError:  # run from another folder
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import scaffold_toggle  # noqa: E402
'''

# 1. voice-agent triage queue
edit("/workspace/voice-agent/src/voice_agent/triage/queue.py", [
 ("from voice_agent.triage.scoring import (", "from voice_agent import scaffold_toggle\nfrom voice_agent.triage.scoring import ("),
 ("""        if self.held:
            return None
        is_open, _ = self.gate(t)""",
  """        if self.held:
            return None
        if not scaffold_toggle.enabled():
            return self._poll_scaffold_off(t)
        is_open, _ = self.gate(t)"""),
 ("""    # Cues. These always win.
""", """    def _poll_scaffold_off(self, t: float) -> Release | None:
        \"\"\"anti_interruption_scaffold.enabled = false: skip the start-up grace, tool tails,
        one-per-opening limit and the learned scorer's deferral; release the next item in
        tier order. Kept on: never while the owner or the agent is speaking, and only after
        the owner has paused (the never-talk-over-him core).\"\"\"
        if self.connected_at is None or self.agent_speaking or self.owner_speaking:
            return None
        if self.silence(t) < OWNER_SILENCE_S:
            return None
        items = self._ordered()
        if not items:
            return None
        item = items[0]
        feats = self.features(item, t)
        self._queue.remove(item)
        release = Release(item=item, via="gate", decision=Decision.RELEASE, score=None,
                          basis="scaffold_off", features=feats)
        self._pending = _Pending(release=release, started=t)
        self.last_break_in = t
        self._last_mentioned = item.id
        return release

    # Cues. These always win.
"""),
])

# 2. pinned layer
edit(f"{PROJECT_ROOT}/jobs/base-agent/pinned_layer.py", [
 ("from zoneinfo import ZoneInfo\n", "from zoneinfo import ZoneInfo\n" + LOCAL_IMPORT),
 ("""    a = build_parser().parse_args(argv)
    return {"candidates": cmd_candidates,""",
  """    a = build_parser().parse_args(argv)
    if a.cmd in ("candidates", "pin") and not scaffold_toggle.enabled():
        print(f"{scaffold_toggle.DISABLED_MESSAGE}; '{a.cmd}' skipped (show, status and clear still work)")
        return 0
    return {"candidates": cmd_candidates,"""),
])

# 3. interruption pass
edit(f"{PROJECT_ROOT}/jobs/base-agent/interruption_pass.py", [
 ("from zoneinfo import ZoneInfo\n", "from zoneinfo import ZoneInfo\n" + LOCAL_IMPORT),
 ("""    args = ap.parse_args(argv)
    if args.cmd == "record":""",
  """    args = ap.parse_args(argv)
    if args.cmd in ("record", "confirm", "miss", "seed") and not scaffold_toggle.enabled():
        print(f"{scaffold_toggle.DISABLED_MESSAGE}; '{args.cmd}' skipped (status still works)")
        return 0
    if args.cmd == "record":"""),
])

# 4/5. stall rule (box copy and the PC-staged copy)
for path in (f"{PROJECT_ROOT}/jobs/base-agent/stall_rule.py",
             f"{PROJECT_ROOT}/jobs/base-agent/staged-stall-rule/stall_rule.py"):
    edit(path, [
     ("from typing import Any, Callable, Iterable\n", "from typing import Any, Callable, Iterable\n" + LOCAL_IMPORT),
     ("""    if events is None:
        events = _raw_events(holds)
    for ev in events:
        det.feed(ev)
    return det.finish()""",
      """    if not scaffold_toggle.enabled():
        return det.finish()  # scaffold off: nothing is fed, nothing fires or is written
    if events is None:
        events = _raw_events(holds)
    for ev in events:
        det.feed(ev)
    return det.finish()"""),
     ("""                        "live", emit, close)
    tail = Tail(holds)""",
      """                        "live", emit, close)
    if not scaffold_toggle.enabled():
        return det  # scaffold off: no tailing, no stall statements, no ledger rows
    tail = Tail(holds)"""),
     ("""    a = ap.parse_args(argv)
    if a.cmd in ("scan", "watch"):""",
      """    a = ap.parse_args(argv)
    if a.cmd in ("scan", "watch") and not scaffold_toggle.enabled():
        print(f"{scaffold_toggle.DISABLED_MESSAGE}; '{a.cmd}' skipped (candidates, status and template still work)")
        return 0
    if a.cmd in ("scan", "watch"):"""),
    ])

# 6. PC watcher (staged copy only)
edit(f"{PROJECT_ROOT}/jobs/base-agent/staged-stall-rule/stall_watch_pc.py", [
 ("import stall_rule as sr  # noqa: E402\n", "import stall_rule as sr  # noqa: E402\nimport scaffold_toggle  # noqa: E402\n"),
 ("""    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)""",
  """    a = ap.parse_args()
    if not scaffold_toggle.enabled():
        print(scaffold_toggle.DISABLED_MESSAGE + "; stall watcher not started")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)"""),
])

# 7. silence gate
edit("/workspace/silence-threshold/src/silence_gate.py", [
 ('CONFIG_NAME = "silence_threshold.json"\n', '''CONFIG_NAME = "silence_threshold.json"

# Anti-interruption scaffold master switch. If the helper cannot be loaded the
# gate behaves as before (enabled); this module still never raises into capture.
try:
    import scaffold_toggle as _scaffold_toggle
except Exception:  # noqa: BLE001
    try:
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parent))
        import scaffold_toggle as _scaffold_toggle
    except Exception:  # noqa: BLE001
        _scaffold_toggle = None


def scaffold_enabled():
    try:
        return True if _scaffold_toggle is None else bool(_scaffold_toggle.enabled())
    except Exception:  # noqa: BLE001
        return True
'''),
 ('''    cfg = SilenceConfig()
    path = Path(app_dir) / CONFIG_NAME if app_dir else None''',
  '''    cfg = SilenceConfig()
    if not scaffold_enabled():
        return SilenceConfig(enabled=False, trim_enabled=False), "anti_interruption_scaffold.enabled=false"
    path = Path(app_dir) / CONFIG_NAME if app_dir else None'''),
 ('''    if total == 0 or not cfg.trim_enabled:
        return a, meta''',
  '''    if total == 0 or not cfg.trim_enabled or not scaffold_enabled():
        return a, meta'''),
 ('''    def write(self, rec):
        rec = dict(rec)''',
  '''    def write(self, rec):
        if not scaffold_enabled():
            return  # scaffold off: no hold events are written
        rec = dict(rec)'''),
])

# 8/9. base conduct (beta and the pilot copy). No product name strings here.
for path in (f"{PROJECT_ROOT}/branches/base-agent-beta/base_agent_beta/conduct.py",
             f"{PROJECT_ROOT}/branches/pilot-agent/base/base_agent_beta/conduct.py"):
    edit(path, [
     ("from .logs import ChainLog\n", "from . import scaffold_toggle\nfrom .logs import ChainLog\n"),
     ('''        """Only the allowed priorities, and only at a natural seam."""
        design = self.is_design_mode(recent_user_text)''',
      '''        """Only the allowed priorities, and only at a natural seam."""
        if not scaffold_toggle.enabled():
            # Scaffold off: plain seam only (turn complete + base pause); no design-mode
            # pause and no on-request parking. Mid-turn silence is enforced by the caller.
            if not self.is_seam(pause_s, user_turn_complete, False):
                return []
            out = list(self._items)
            self._items.clear()
            return out
        design = self.is_design_mode(recent_user_text)'''),
     ('''        sent and the actual state has not changed (no looping)."""
        st = self._stalls.setdefault''',
      '''        sent and the actual state has not changed (no looping)."""
        if not scaffold_toggle.enabled():
            return None  # scaffold off: the stall rule composes nothing
        st = self._stalls.setdefault'''),
     ('''        design = self.updates.is_design_mode(self.last_user_text if recent_user_text is None else recent_user_text)
        return self.updates.is_seam(pause_s, user_turn_complete, design)''',
      '''        design = scaffold_toggle.enabled() and self.updates.is_design_mode(
            self.last_user_text if recent_user_text is None else recent_user_text)
        return self.updates.is_seam(pause_s, user_turn_complete, design)'''),
     ('''              cause: str | None = None, evidence: str | None = None) -> str | None:
        try:
            msg = self.stalls.compose(''',
      '''              cause: str | None = None, evidence: str | None = None) -> str | None:
        if not scaffold_toggle.enabled():
            self.log.append("stall_rule_disabled", "anti-interruption scaffold off; no stall statement",
                            stall_id=stall_id)
            return None
        try:
            msg = self.stalls.compose('''),
     ('''        """Place a held item in a non-intrusive slot. Never speaks it."""
        item = self.delivery.place(''',
      '''        """Place a held item in a non-intrusive slot. Never speaks it."""
        if not scaffold_toggle.enabled():
            # Scaffold off: no slot routing; the item is held for the next seam instead.
            u = self.hold(text, REQUESTED_RESULT, source=source or slot)
            self.log.append("route_bypassed", "anti-interruption scaffold off; held for the next seam "
                            "instead of a slot", update_id=u.update_id, slot=slot, source=source)
            return u
        item = self.delivery.place('''),
    ])

# 10. integration hold (I1 gated; I2 repair lock kept with the cut-off/restate rule)
edit(f"{PROJECT_ROOT}/jobs/iris-integration/iris_integration/hold.py", [
 ("from ._base import base_conduct\n", "from ._base import base_conduct\nfrom base_agent_beta import scaffold_toggle\n"),
 ('''        elif self.recent_user and setup_incomplete(self.recent_user[-1]):''',
  '''        elif scaffold_toggle.enabled() and self.recent_user and setup_incomplete(self.recent_user[-1]):'''),
])

# 11. integration stall (arrival window); statement() is gated through the base StallRule
edit(f"{PROJECT_ROOT}/jobs/iris-integration/iris_integration/stall.py", [
 ("from ._base import base_conduct\n", "from ._base import base_conduct\nfrom base_agent_beta import scaffold_toggle\n"),
 ('''        """One window per job per state. Refuses without an estimate and a basis."""
''', '''        """One window per job per state. Refuses without an estimate and a basis."""
        if not scaffold_toggle.enabled():
            return None  # anti-interruption scaffold off
'''),
])
