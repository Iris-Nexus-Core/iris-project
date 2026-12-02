#!/usr/bin/env python3
"""Box side of the PC launcher (2026-12-01). Listens on the sealed box-launch ntfy topic; on a valid
{"type": "box-launch", "steps": [...]} it runs, in order: "app" (relaunch/focus the Grok Bot app), "loop" (start
voice_loop.py, which sends the identity opener once and then answers each closed turn), "stop" (LOOP_STOP).
There is no voice call in this design (Drayden t3323u); "call" is gone. Each step obeys the adapter's guards
(live_sends_enabled, call_start_enabled, send_target, forbidden_targets). Writes logs/launch_listener.log and
logs/launch_status.json. Stop: touch launcher/LISTENER_STOP.
Run:  nohup python3 -B box_launch_listener.py run >> logs/launch_listener.out 2>&1 &
Check once without running steps: python3 box_launch_listener.py check"""
import json, sys, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import launch_seal as LS          # noqa: E402
import grokbot_window as G        # noqa: E402

TOKEN = Path("/workspace/iris/jobs/audio-enrich/secrets/features_token.txt")
STOP = HERE / "LISTENER_STOP"
STATUS = HERE / "logs" / "launch_status.json"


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
            elif s == "loop":                  # 2026-12-01: start the voice loop (it sends the opener once itself)
                import subprocess
                if subprocess.run(["pgrep", "-f", "voice_loop.py run"], capture_output=True).returncode == 0:
                    res[s] = "already running"
                else:
                    import pipe_check as PCK       # quick check: mic frames really reach the box ASR; heal once; else no loop
                    ok, detail = PCK.ensure(G.log)
                    if not ok:
                        G.log(f"ERROR: mic pipe not flowing after restart; voice loop NOT started. {detail}")
                        raise RuntimeError(f"mic pipe not flowing (voice loop not started): {detail}")
                    (HERE / "LOOP_STOP").unlink(missing_ok=True)
                    py = str(HERE.parent / "tts" / "venv-keep" / "bin" / "python")
                    subprocess.Popen([py, "-B", str(HERE / "voice_loop.py"), "run"], cwd=str(HERE),
                                     stdout=open(HERE / "logs" / "voice_loop.out", "a"), stderr=subprocess.STDOUT,
                                     start_new_session=True)
                    res[s] = "started"
            elif s == "stop":
                (HERE / "LOOP_STOP").write_text(time.strftime("%Y-%m-%d %I:%M:%S %p MST") + " stop from PC launcher\n")
                res[s] = "LOOP_STOP written"
        except Exception as e:          # a failed step stops the sequence; later steps would act on a wrong state
            res[s] = f"error: {e}"
            break
    G.log(f"launch steps {steps} -> {res}")
    return res


def run():
    token = TOKEN.read_text().strip()
    seen = set()
    url = f"{LS.NTFY_BASE}/{LS.topic(token)}/json?since=30s"
    while not STOP.exists():
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
                for line in r:
                    if STOP.exists():
                        break
                    m = json.loads(line.decode("utf-8", "ignore") or "{}")
                    obj = LS.unseal(token, m.get("message", "")) if m.get("event") == "message" else None
                    if not obj or obj.get("type") != "box-launch" or obj.get("id") in seen:
                        continue
                    seen.add(obj.get("id"))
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
