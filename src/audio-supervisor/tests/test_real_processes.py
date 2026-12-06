"""Real-process kill tests with decoy jobs (real Popen, /proc scan, SIGTERM/SIGKILL, flock). Live audio jobs untouched."""
import json, os, sys, tempfile, time, subprocess
from pathlib import Path
TMP = Path(tempfile.mkdtemp(prefix="supreal-"))
os.environ["AUDIO_SUPERVISOR_STATE"] = str(TMP / "state")
os.environ["AUDIO_SUPERVISOR_LOGS"] = str(TMP / "logs")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import audio_supervisor as A

MARK = f"decoy-{os.getpid()}"
shm = TMP / "shm"; shm.mkdir()
cfg = A.load_config(); cfg.update(alerts_dir=str(TMP / "alerts"), shm=str(shm), enabled=True)
A.GUEST_FILES = [TMP / "GUEST_HERE"]
live = {"v": True}
sup = A.Supervisor(cfg=cfg, call_fn=lambda now: (live["v"], "decoy test"), probe_fn=lambda f: {"ok": True, "code": 200},
                   publisher=lambda p: None)
def spec(name, mode):
    st = shm / f"{name}.json"
    return {"match": lambda p, n=name: MARK in p["args"] and f" {n} " in p["args"] + " ",
            "start": {"argv": [sys.executable, str(HERE / "decoy_job.py"), f"{MARK}", str(st), mode, name], "cwd": TMP,
                      "log": TMP / f"{name}.log"},
            "status": st, "grace": 3.0, "feeds": "pc_mic"}
# decoy argv: marker status mode name -> match on " name "
sup.specs = {"jobA": spec("jobA", "ok"), "jobB": spec("jobB", "hang")}
for n in sup.specs:
    s = sup.specs[n]["start"]
    A._popen(s["argv"], s["cwd"], s["log"])
time.sleep(1.5)
def pids(n): return sup.copies(n, A.scan_procs())
res = {}
assert len(pids("jobA")) == 1 and len(pids("jobB")) == 1, (pids("jobA"), pids("jobB"))
o = sup.tick(); print("t0", {k: v["reason"] for k, v in o["jobs"].items()})
# 1) SIGKILL jobA, measure detect+restart
victim = pids("jobA")[0]; os.kill(victim, 9); t_kill = time.time()
while True:
    o = sup.tick()
    if pids("jobA") and pids("jobA")[0] != victim: break
    time.sleep(1.0)
res["kill_to_restart_s"] = round(time.time() - t_kill, 2)
res["jobA_copies_after"] = len(pids("jobA"))
# 2) jobB hangs after ~4 s (alive, heartbeat stops): detect hung, SIGTERM, restart
old_b = pids("jobB")[0]; t0 = time.time()
while time.time() - t0 < 40:
    o = sup.tick()
    b = pids("jobB")
    if b and b[0] != old_b: break
    time.sleep(1.0)
res["hang_detect_restart_s_from_last_heartbeat"] = round(time.time() - t0 - 4, 1)
res["jobB_old_gone"] = not A.pid_alive(old_b); res["jobB_copies_after"] = len(pids("jobB"))
# 3) duplicate guard: two supervisors race to start jobA after a kill
sup2 = A.Supervisor(cfg=cfg, call_fn=lambda now: (True, "x"), probe_fn=lambda f: {"ok": True}, publisher=lambda p: None)
sup2.specs = sup.specs
v = pids("jobA")[0]; os.kill(v, 9); time.sleep(0.3)
for s in (sup, sup2):
    s.st["jobs"]["jobA"]["last_attempt"] = 0; s.st["jobs"]["jobA"]["backoff_step"] = 0; s.st["jobs"]["jobA"]["restarts"] = []
import threading
th = [threading.Thread(target=s.tick) for s in (sup, sup2)]
[t.start() for t in th]; [t.join() for t in th]
time.sleep(1.0)
res["race_copies_after"] = len(pids("jobA"))
alerts = sorted(p.name for p in (TMP / "alerts" / "active").glob("*.json"))
res["alerts_opened"] = len(alerts) + len(list((TMP / "alerts" / "resolved").glob("*.json"))) if (TMP / "alerts").exists() else 0
print(json.dumps(res, indent=1))
for n in sup.specs:
    for p in pids(n): os.kill(p, 9)
ok = res["jobA_copies_after"] == 1 and res["jobB_copies_after"] == 1 and res["jobB_old_gone"] and res["race_copies_after"] == 1
print("REAL PROCESS TESTS:", "PASS" if ok else "FAIL"); sys.exit(0 if ok else 1)
