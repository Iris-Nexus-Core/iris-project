"""Reads the master file with NO env override and shows each gated component's live state."""
import json, os, subprocess, sys, tempfile, textwrap
os.environ.pop("ANTI_INTERRUPTION_SCAFFOLD_ENABLED", None); os.environ.pop("ANTI_INTERRUPTION_SCAFFOLD_CONFIG", None)
J = "/workspace/iris/jobs"
def run(path, code):
    with tempfile.TemporaryDirectory() as t:
        env = dict(os.environ, TMPX=t, PYTHONDONTWRITEBYTECODE="1", STALL_LEDGER=t + "/l.jsonl")
        r = subprocess.run([sys.executable, "-B", "-c", f"import sys,json,os\nsys.path.insert(0,{path!r})\n" + textwrap.dedent(code)],
                           cwd=t, env=env, capture_output=True, text=True)
    return r.stdout.strip().splitlines()[-1] if r.returncode == 0 else "ERROR " + r.stderr[-300:]
checks = [
 ("master helper (opentrain)", J + "/base-agent", "import scaffold_toggle as s; print(s.status())"),
 ("voice-agent triage queue.py", "/workspace/voice-agent/src", """
from voice_agent import scaffold_toggle as s
from voice_agent.triage.queue import TriageQueue
q=TriageQueue(); q.call_connected(now=0.0); q.owner_started(now=0.5); q.owner_finished("ok",now=1.0,cues=False)
q.enqueue("x",source="build",now=1.0); r=q.poll(now=3.0)
print(f"enabled={s.enabled()} poll@3s basis={getattr(r,'basis',None)} (scaffold path would hold for the 10 s grace)")"""),
 ("base-agent pinned_layer.py", J + "/base-agent", "import io,contextlib,pinned_layer as m\nb=io.StringIO()\nwith contextlib.redirect_stdout(b): rc=m.main(['candidates','--holds','x'])\nprint(b.getvalue().strip())"),
 ("base-agent interruption_pass.py", J + "/base-agent", "import io,contextlib,interruption_pass as m\nb=io.StringIO()\nwith contextlib.redirect_stdout(b): rc=m.main(['seed'])\nprint(b.getvalue().strip())"),
 ("base-agent stall_rule.py", J + "/base-agent", "import io,contextlib,stall_rule as m\nb=io.StringIO()\nwith contextlib.redirect_stdout(b): rc=m.main(['scan','x.holds.jsonl'])\nprint(b.getvalue().strip())"),
 ("staged stall_rule.py (PC pending)", J + "/base-agent/staged-stall-rule", "import io,contextlib,stall_rule as m\nb=io.StringIO()\nwith contextlib.redirect_stdout(b): rc=m.main(['watch','x.holds.jsonl'])\nprint(b.getvalue().strip())"),
 ("staged stall_watch_pc.py (PC pending)", J + "/base-agent/staged-stall-rule", "sys.argv=['w']\nimport io,contextlib,stall_watch_pc as m\nb=io.StringIO()\nwith contextlib.redirect_stdout(b): rc=m.main()\nprint(b.getvalue().strip())"),
 ("silence_gate.py (box copy; PC pending)", "/workspace/silence-threshold/src", "import silence_gate as g\nc,src=g.load_config('/workspace/silence-threshold/src')\nprint(f'scaffold_enabled={g.scaffold_enabled()} config.enabled={c.enabled} trim_enabled={c.trim_enabled} source={src}')"),
 ("base-agent-beta conduct.py", J + "/base-agent-beta", """
from base_agent_beta import conduct as c, scaffold_toggle as s
q=c.UpdateQueue(c.DEFAULTS); q.push('x',c.ON_REQUEST)
print(f"enabled={s.enabled()} on_request_released_at_seam={len(q.poll_unprompted(5.0,True,''))} stall_compose={c.StallRule(c.DEFAULTS).compose('s','slow',['r'],'sb')!r}")"""),
 ("pilot-agent/base conduct.py", J + "/pilot-agent/base", """
from base_agent_beta import conduct as c, scaffold_toggle as s
q=c.UpdateQueue(c.DEFAULTS); q.push('x',c.ON_REQUEST)
print(f"enabled={s.enabled()} on_request_released_at_seam={len(q.poll_unprompted(5.0,True,''))} stall_compose={c.StallRule(c.DEFAULTS).compose('s','slow',['r'],'sb')!r}")"""),
 ("integration hold.py I1 + stall.py", J + "/iris-integration", """
from datetime import datetime
from iris_integration._base import UserStore, FixedClock
from iris_integration.hold import IrisHold
from iris_integration.stall import IrisStall
h=IrisHold(UserStore(os.environ['TMPX'],'u'),FixedClock(datetime(2026,11,18,9,36))); h.user_turn("so we've got the build and"); h.hold('r','requested_result')
print(f"I1_setup_hold_released={len(h.at_seam(5.0,True))} arrival_window={IrisStall().arrival_window('b','run',3,5,'history')!r}")"""),
 ("BH-20 core (not gated) no_interrupt.may_emit", J + "/base-agent-beta", "from base_agent_beta.no_interrupt import may_emit\nprint(f'mid_turn={may_emit(True,False)} after_turn={may_emit(False,True)}')"),
]
for name, path, code in checks:
    print(f"{name}: {run(path, code)}")
