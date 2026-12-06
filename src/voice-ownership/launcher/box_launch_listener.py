#!/usr/bin/env python3
"""Box side of the PC launcher (2026-12-01). Listens on the sealed box-launch ntfy topic; on a valid
{"type": "box-launch", "steps": [...]} it runs, in order: "app" (relaunch/focus the Grok Bot app), "loop" (start
voice_loop.py, which sends the identity opener once and then answers each closed turn), "stop" (LOOP_STOP).
There is no voice call in this design (Drayden t3323u); "call" is gone. Each step obeys the adapter's guards
(live_sends_enabled, call_start_enabled, send_target, forbidden_targets). Writes logs/launch_listener.log and
logs/launch_status.json. Stop: touch launcher/LISTENER_STOP.
Run:  nohup python3 -B box_launch_listener.py run >> logs/launch_listener.out 2>&1 &
Check once without running steps: python3 box_launch_listener.py check"""
import json, os, subprocess, sys, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import launch_seal as LS          # noqa: E402
import grokbot_window as G        # noqa: E402
import callctl as C               # noqa: E402  (2026-12-01: one start/stop controller; the loop is started ONLY by it)

TOKEN = Path("/workspace/iris/jobs/audio-enrich/secrets/features_token.txt")
STOP = HERE / "LISTENER_STOP"
STATUS = HERE / "logs" / "launch_status.json"
PIDF = HERE / "logs" / "launch_listener.pid"


def spawn_callctl(*args):
    """Run callctl as its own detached process (a start takes minutes; the ntfy stream must keep being read)."""
    env = dict(os.environ, CALLCTL_DRIVER="listener")
    p = subprocess.Popen([sys.executable, "-B", str(HERE / "callctl.py"), *args], cwd=str(HERE), env=env,
                         stdout=open(HERE / "logs" / "callctl.out", "a"), stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, start_new_session=True)
    return p.pid


def handle_call_op(obj):
    """2026-12-01 callctl messages. call-start: only if fresh (<=120 s). call-stop: durable (<=12 h), applied when this
    listener next runs, unless it belongs to an older call than the box's current one or is already applied."""
    op, cid, t = obj.get("op"), obj.get("call_id"), float(obj.get("t") or 0)
    age = time.time() - t
    st = C.load()
    if op == "call-start":
        if age > C.RUN_MAX_AGE_S:
            return f"ignored: stale call-start ({age:.0f}s old)"
        return f"box-start spawned pid {spawn_callctl('box-start', '--call-id', cid, '--notify')}"
    if op == "call-stop":
        if age > C.STOP_MAX_AGE_S:
            return f"ignored: call-stop too old ({age/3600:.1f}h)"
        if st.get("phase") in ("stopped", "failed") and float(st.get("stopped_at") or 0) >= t:
            return "ignored: a later stop was already applied"
        if st.get("phase") in ("starting", "ready") and cid != st.get("call_id") and t <= float(st.get("started_at") or 0):
            return "ignored: call-stop is older than the box's current call"
        return f"box-stop spawned pid {spawn_callctl('box-stop', '--call-id', cid, '--notify')}"
    return f"ignored: unknown op {op!r}"


def run_steps(steps):
    res = {}
    for s in steps:
        try:
            if s == "app":
                res[s] = bool(G.focus())
            elif s == "opener":
                if not G.CFG.get("send_target") or not G.open_target(G.CFG["send_target"]):
                    raise RuntimeError("could not open send_target")
                before = G.read_chat()
                G.paste_send(G.opener_text())
                res[s] = G.read_new(before, G.opener_text())[:400]
            elif s == "loop":                  # 2026-12-01: legacy step now = the ordered callctl box start (one code path)
                res[s] = f"box-start spawned pid {spawn_callctl('box-start', '--call-id', C.new_call_id(), '--notify')}"
            elif s == "stop":                  # legacy step now = callctl box-stop
                res[s] = f"box-stop spawned pid {spawn_callctl('box-stop', '--notify')}"
        except Exception as e:          # a failed step stops the sequence; later steps would act on a wrong state
            res[s] = f"error: {e}"
            break
    G.log(f"launch steps {steps} -> {res}")
    return res


def run():
    token = TOKEN.read_text().strip()
    seen = set()
    url = f"{LS.NTFY_BASE}/{LS.topic(token)}/json?since=12h"      # 2026-12-01: replay window so a stop sent while this box was paused is not lost (age rules below)
    PIDF.write_text(str(os.getpid()))
    while not STOP.exists():
        try:
            with urllib.request.urlopen(url, timeout=30) as r:        # short: a stream that died in a box pause is dropped fast
                for line in r:
                    if STOP.exists():
                        break
                    m = json.loads(line.decode("utf-8", "ignore") or "{}")
                    obj = LS.unseal(token, m.get("message", ""), max_age=C.STOP_MAX_AGE_S) if m.get("event") == "message" else None
                    if not obj or obj.get("type") != "box-launch" or obj.get("id") in seen:
                        continue
                    seen.add(obj.get("id"))
                    if obj.get("op"):
                        res = handle_call_op(obj)
                        G.log(f"launch op {obj.get('op')} call {obj.get('call_id')} -> {res}")
                        if str(res).startswith("ignored"):
                            continue
                        STATUS.write_text(json.dumps({"at": time.strftime("%Y-%m-%d %I:%M:%S %p MST"), "request": obj, "result": res}, indent=1))
                        continue
                    if time.time() - float(obj.get("t") or 0) > LS.MAX_AGE_S:       # legacy steps keep the 120 s rule
                        continue
                    res = run_steps(obj.get("steps") or ["app", "loop"])
                    STATUS.write_text(json.dumps({"at": time.strftime("%Y-%m-%d %I:%M:%S %p MST"), "request": obj, "result": res}, indent=1))
        except Exception as e:
            G.log(f"listener error {e!r}; retry in 10 s")
            time.sleep(10)


if __name__ == "__main__":
    if sys.argv[1:] == ["check"]:
        tok = TOKEN.read_text().strip()
        obj = {"type": "box-launch", "steps": ["app"], "t": time.time(), "id": "x"}
        print("seal roundtrip ok:", LS.unseal(tok, LS.seal(tok, obj)) == obj, "topic", LS.topic(tok)[:14] + "...")
    elif sys.argv[1:] == ["run"]:
        run()
    else:
        print(__doc__)
