#!/usr/bin/env python3
"""callctl: one small start-and-stop controller for the Iris voice call (2026-12-01, Drayden, lighter option of
Launcher_Architecture_Assessment_2026-12-01.md). Stdlib only. The SAME file runs on the PC and on the box
(PC copy: GrokBot-CallCapture\\audio-features\\callctl.py, next to launch_seal.py / features_token.txt).

  PC   callctl start | stop | status     <- iris_box_call.cmd / .py call this (Drayden's shortcut)
  BOX  callctl start | stop | status     (box half only; the PC half must be up)
       callctl box-start|box-stop --call-id ID [--notify]   (what the box listener runs for a PC request)

One call id, one state file per side (shared schema, same call_id on both):
  box  launcher/call_state.json          pc  audio-features/callctl_state.json
Fields: call_id, want (running|stopped), phase (stopped|starting|ready|stopping|failed), steps{name:{ok,at,detail}},
driver_pid, loop_pids, started_at/ready_at/stopped_at, error, peer (last box status seen by the PC),
controls{mute,hangup} and meter{...}: HOOKS for the planned call bar (IRI-127, not built): the bar reads meter paths,
sets controls.mute (not wired to the capture app yet) and calls `callctl hangup` (= stop).

START order, each step verified ready before the next (fail = stop everything, exit 2):
  PC : helper alive -> hosts+tunnels (8790 mic, 8791 speaker) -> tell the box -> IrisCapture armed (CALL_OPEN) -> mic frames
       flowing -> box says ready.
  BOX: listener -> audio supervisor + ASR jobs -> pulls connected -> shadow watcher live -> mic frames reach ASR -> Grok Bot
       window -> LOOP_STOP removed, voice_loop started with the FULL-PATH command -> exactly one loop + watcher sees it.
STOP (one command): PC writes CORTEX_DUTIES_OFF, removes CALL_OPEN, kills IrisCapture + both hosts + both tunnels, posts a
sealed durable call-stop (valid 12 h; the box listener applies it when it wakes) and waits briefly for the box's ack.
Box: writes LOOP_STOP first, ends every voice_loop, verifies none left.
Log: callctl.log (PC beside this file; box launcher/logs/callctl.log)."""
from __future__ import annotations

import json, os, re, secrets, signal, subprocess, sys, time, urllib.request
from pathlib import Path

IS_WIN = os.name == "nt"
SIDE = "pc" if IS_WIN else "box"
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import launch_seal as LS  # noqa: E402

NO_WINDOW = 0x08000000
DETACHED = 0x00000008
RUN_MAX_AGE_S = 120            # a call-start older than this is stale and never starts a call
STOP_MAX_AGE_S = 12 * 3600     # a call-stop stays valid this long (box paused / listener asleep)

if IS_WIN:
    BASE = HERE.parent                                     # C:\Users\<PC_USER>\GrokBot-CallCapture
    TOKEN_FILE = HERE / "features_token.txt"
    STATE = HERE / "callctl_state.json"
    LOGF = HERE / "callctl.log"
    CORTEX = BASE / "audio-cortex-host"
    HOST_STATUS = {"mic": CORTEX / "state" / "host_status.json", "speaker": CORTEX / "speaker" / "state" / "host_status.json"}
    TUNNEL_LOG = {"mic": CORTEX / "logs" / "tunnel.log", "speaker": CORTEX / "speaker" / "logs" / "tunnel.log"}
    IC_DIR = BASE / "iris-capture"
    DUTIES_OFF = HERE / "CORTEX_DUTIES_OFF"
    HELPER_STOP = HERE / "HELPER_STOP"
    CMD_FILE = HERE / "CORTEX_CMD"
    PY_W = HERE / ".venv" / "Scripts" / "pythonw.exe"
    PATTERNS = {"capture": r"iris_capture_app\.py run", "host8790": r"pc_host\.py run --port 8790",
                "host8791": r"pc_host\.py run --port 8791", "tunnel8790": r"cloudflared.*--url http://localhost:8790",
                "tunnel8791": r"cloudflared.*--url http://localhost:8791", "helper": r"pipe_helper\.py"}
else:
    LAUNCHER = HERE
    VO = HERE.parent
    ROOT = VO.parents[1]                                   # /workspace/iris
    TOKEN_FILE = ROOT / "jobs" / "audio-enrich" / "secrets" / "features_token.txt"
    STATE = LAUNCHER / "call_state.json"
    LOGF = LAUNCHER / "logs" / "callctl.log"
    LOOP_STOP = LAUNCHER / "LOOP_STOP"
    LOOP_PY = "/workspace/iris/jobs/voice-ownership/tts/venv-keep/bin/python"
    LOOP_SCRIPT = "/workspace/iris/jobs/voice-ownership/launcher/voice_loop.py"
    SHM = Path("/dev/shm/iris-audio")
    SUP = SHM / "audio_supervisor_status.json"
    PULL = {"mic": SHM / "pc_hosted_pull_status.json", "speaker": SHM / "pc_hosted_pull_speaker_status.json"}
    W_HEALTH = VO / "logs" / "shadow_pipeline" / "health.json"
    W_STOP = VO / "logs" / "shadow_pipeline" / "WATCHER_STOP"
    KEEPALIVE = ROOT / "jobs" / "box-keepalive" / "ensure_daemons.py"
    METER = {"mic_status": str(PULL["mic"]), "speaker_status": str(PULL["speaker"]), "words": str(SHM / "words.jsonl"),
             "played": str(VO / "logs" / "shadow_pipeline" / "played_replies.jsonl")}


# ------------------------------------------------------------------ common
class Fail(Exception):
    pass


class Abort(Exception):
    pass


def stamp(t=None):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


def log(msg):
    line = f"{stamp()} | {SIDE} | {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        LOGF.parent.mkdir(parents=True, exist_ok=True)
        with LOGF.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def jread(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8-sig"))
    except Exception:
        return {} if default is None else default


def load():
    return jread(STATE)


def save(st):
    disk = load()                      # a stop written by another process must survive this process's in-memory saves
    if disk.get("call_id") == st.get("call_id") and disk.get("want") == "stopped" and st.get("want") == "running":
        st["want"] = "stopped"
    st["updated_at"] = round(time.time(), 3)
    st["updated"] = stamp()
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1), encoding="utf-8")
    os.replace(tmp, STATE)


def new_state(call_id, want, phase):
    old = load()
    st = {"schema": 1, "side": SIDE, "call_id": call_id, "want": want, "phase": phase, "steps": {}, "error": None,
          "driver_pid": os.getpid(), "started_at": round(time.time(), 3), "started": stamp(), "ready_at": None,
          "stopped_at": None, "controls": (old.get("controls") or {"mute": False, "hangup": False}),
          "meter": ({"mic_status": None} if IS_WIN else METER),
          "bar_hooks": "IRI-127 call bar: read meter paths; set controls.mute (not wired); hang up = `callctl hangup` (= stop)"}
    if IS_WIN:
        st["peer"] = {}
        st["meter"] = {"mic_host_status": str(HOST_STATUS["mic"]), "speaker_host_status": str(HOST_STATUS["speaker"])}
    return st


def set_step(st, name, ok, detail):
    st["steps"][name] = {"ok": bool(ok), "at": stamp(), "detail": str(detail)[:300]}
    save(st)
    log(f"step {name}: {'ok' if ok else 'FAILED'} - {str(detail)[:200]}")


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def want_still(call_id):
    s = load()
    if s.get("call_id") == call_id and s.get("want") != "running":
        raise Abort("stop requested while starting")


def wait_for(fn, timeout, every=1.5, call_id=None):
    """fn() -> (ok, detail). Repeat until ok or timeout. Returns the last (ok, detail)."""
    t0 = time.time()
    ok, detail = fn()
    while not ok and time.time() - t0 < timeout:
        if call_id:
            want_still(call_id)
        time.sleep(every)
        ok, detail = fn()
    return ok, detail


def token():
    return TOKEN_FILE.read_text(encoding="utf-8").strip()


def peer_msgs(kind, call_id=None, since="30m"):
    """Sealed messages on the box-launch topic of type `kind` (newest last). Poll only, never raises."""
    out = []
    try:
        tok = token()
        with urllib.request.urlopen(f"{LS.NTFY_BASE}/{LS.topic(tok)}/json?poll=1&since={since}", timeout=15) as r:
            for line in r:
                try:
                    m = json.loads(line.decode("utf-8", "ignore") or "{}")
                except ValueError:
                    continue
                obj = LS.unseal(tok, m.get("message", ""), max_age=3 * 3600) if m.get("event") == "message" else None
                if obj and obj.get("type") == kind and (call_id is None or obj.get("call_id") == call_id):
                    out.append(obj)
    except Exception as e:
        log(f"ntfy poll error {type(e).__name__}")
    return sorted(out, key=lambda o: o.get("t", 0))


def publish(obj):
    try:
        ok = LS.publish(token(), obj)
        log(f"sealed {obj.get('type')}/{obj.get('op') or obj.get('phase')} posted: {ok}")
        return ok
    except Exception as e:
        log(f"sealed post FAILED {type(e).__name__}: {str(e)[:100]}")
        return False


def new_call_id():
    return time.strftime("c%Y%m%d-%H%M%S-", time.localtime()) + secrets.token_hex(2)


# ------------------------------------------------------------------ BOX
def procs():
    """[(pid, argv list)] for every readable process (box)."""
    out = []
    for d in os.listdir("/proc"):
        if d.isdigit() and int(d) != os.getpid():
            try:
                a = Path(f"/proc/{d}/cmdline").read_bytes().split(b"\0")
            except OSError:
                continue
            out.append((int(d), [x.decode("utf-8", "ignore") for x in a if x]))
    return out


def find(script, arg=None):
    r = []
    for pid, a in procs():
        for i, x in enumerate(a):
            if (x == script or x.endswith("/" + script)) and a and "python" in os.path.basename(a[0]) and (arg is None or arg in a[i + 1:i + 3]):
                r.append((pid, a))
                break
    return r


def loops():
    """voice_loop run processes: [(pid, full_path_bool)]. A relative-path start does not match the watcher's needle."""
    return [(pid, LOOP_SCRIPT in a) for pid, a in find("voice_loop.py", "run")]


def listener_pid():
    r = find("box_launch_listener.py", "run")
    return r[0][0] if r else None


def b_listener(call_id):
    if os.environ.get("CALLCTL_DRIVER") == "listener" or listener_pid():
        return True, f"listener pid {listener_pid() or os.getppid()}"
    if (LAUNCHER / "LISTENER_STOP").exists():
        return False, "LISTENER_STOP present"
    subprocess.Popen([sys.executable, "-B", str(LAUNCHER / "box_launch_listener.py"), "run"], cwd=str(LAUNCHER),
                     stdout=open(LAUNCHER / "logs" / "launch_listener.out", "a"), stderr=subprocess.STDOUT,
                     stdin=subprocess.DEVNULL, start_new_session=True)
    return wait_for(lambda: (bool(listener_pid()), f"listener pid {listener_pid()}"), 15, call_id=call_id)


def sup_state():
    s = jread(SUP)
    jobs = s.get("jobs") or {}
    bad = [k for k in ("pull_mic", "pull_speaker", "asr_mic", "asr_speaker") if not (jobs.get(k) or {}).get("ok")]
    try:
        age = time.time() - SUP.stat().st_mtime
    except OSError:
        age = 9999
    alive = bool(find("audio_supervisor.py", "run"))
    return (alive and age < 60 and not bad), f"supervisor alive={alive} status_age={age:.0f}s not_ok={bad}"


def b_daemons(call_id):
    ok, d = sup_state()
    if not ok:
        log("audio jobs not all up; one keepalive ensure pass")
        try:
            r = subprocess.run([sys.executable, "-B", str(KEEPALIVE), "ensure"], capture_output=True, text=True, timeout=90)
            if "KEEPALIVE_STOP" in (r.stdout or ""):
                return False, "KEEPALIVE_STOP present (Iris daemons held down)"
        except Exception as e:
            log(f"keepalive ensure error {type(e).__name__}")
        ok, d = wait_for(sup_state, 75, every=3, call_id=call_id)
    return ok, d


def pulls_state():
    bits, ok = [], True
    for nm, p in PULL.items():
        s = jread(p)
        fresh = time.time() - float(s.get("t") or 0) < 8
        good = bool(s.get("connected")) and fresh
        ok = ok and good
        bits.append(f"{nm}:{'connected' if good else 'NOT connected'}")
    return ok, " ".join(bits)


def watcher_state():
    h = jread(W_HEALTH)
    age = time.time() - float(h.get("at_unix") or 0)
    pid = h.get("pid")
    ok = bool(pid) and pid_alive(pid) and age < 15
    return ok, f"watcher pid {pid} state {h.get('state')} health_age {age:.0f}s"


def b_watcher(call_id):
    ok, d = watcher_state()
    if not ok:
        if W_STOP.exists():
            return False, "WATCHER_STOP present"
        subprocess.run([sys.executable, "-B", str(VO / "shadow_pipeline" / "shadow_watcher.py"), "start"], cwd=str(VO),
                       capture_output=True, text=True, timeout=30)
        ok, d = wait_for(watcher_state, 40, call_id=call_id)
    return ok, d


def b_mic(call_id):
    import pipe_check as PCK
    t0 = time.time()
    ok, d = PCK.flowing()
    while not ok and time.time() - t0 < 75:
        want_still(call_id)
        time.sleep(2)
        ok, d = PCK.flowing()
    if not ok:
        log("mic frames not reaching the ASR after 75 s; one heal pass")
        ok, d = PCK.heal(log)
    return ok, f"frames_delta={d.get('frames_delta')} asr_clients={d.get('asr_clients')} asr_sent_delta={d.get('asr_sent_delta')} err={d.get('last_error')}"


def b_app(call_id):
    import grokbot_window as G
    w = G.focus()
    return bool(w), f"Grok Bot window {w}"


def kill_pids(pids, grace=6):
    for p in pids:
        try:
            os.kill(p, signal.SIGTERM)
        except OSError:
            pass
    t0 = time.time()
    while time.time() - t0 < grace and any(pid_alive(p) for p in pids):
        time.sleep(0.4)
    for p in pids:
        if pid_alive(p):
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass


def b_loop(call_id, st):
    cur = loops()
    if cur and LOOP_STOP.exists():                       # an old loop is still ending: let it, else kill it
        t0 = time.time()
        while time.time() - t0 < 10 and loops():
            time.sleep(0.5)
        kill_pids([p for p, _ in loops()])
        cur = loops()
    if cur and not (len(cur) == 1 and cur[0][1]):        # duplicates or a relative-path stray: clear them all
        log(f"clearing {len(cur)} unexpected voice_loop process(es): {cur}")
        LOOP_STOP.write_text(f"{stamp()} callctl clearing duplicate loops\n")
        kill_pids([p for p, _ in cur])
        cur = loops()
    if cur:
        pid = cur[0][0]
        LOOP_STOP.unlink(missing_ok=True)
        detail = f"already running pid {pid} (full path)"
    else:
        want_still(call_id)
        LOOP_STOP.unlink(missing_ok=True)                # removed first, immediately before the start
        (LAUNCHER / "logs").mkdir(exist_ok=True)
        proc = subprocess.Popen([LOOP_PY, "-B", LOOP_SCRIPT, "run"], cwd=str(LAUNCHER),
                                stdout=open(LAUNCHER / "logs" / "voice_loop.out", "a"), stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)
        pid = proc.pid
        detail = f"started pid {pid}"
        time.sleep(6)
    cur = loops()
    st["loop_pids"] = [p for p, _ in cur]
    save(st)
    if len(cur) != 1 or not cur[0][1] or not pid_alive(cur[0][0]):
        return False, f"expected exactly one full-path loop, found {cur}"
    return True, detail + "; exactly one full-path voice_loop"


def b_verify(call_id):
    def f():
        h = jread(W_HEALTH)
        age = time.time() - float(h.get("at_unix") or 0)
        ok = (age < 10 and h.get("state") == "live" and h.get("call_live") and "box loop running" in str(h.get("live_reason")))
        return bool(ok), f"watcher state={h.get('state')} call_live={h.get('call_live')} reason={h.get('live_reason')!r} age={age:.0f}s"
    return wait_for(f, 40, call_id=call_id)


def box_start(call_id, notify=False):
    st0 = load()
    if st0.get("phase") == "starting" and st0.get("driver_pid") not in (None, os.getpid()) and pid_alive(st0.get("driver_pid")):
        log(f"a start is already in progress (driver {st0.get('driver_pid')}); not starting a second one")
        return 0
    st = new_state(call_id, "running", "starting")
    save(st)
    log(f"BOX START {call_id}")
    try:
        for name, fn in (("listener", lambda: b_listener(call_id)), ("audio_jobs", lambda: b_daemons(call_id)),
                         ("pulls", lambda: wait_for(pulls_state, 100, every=3, call_id=call_id)),
                         ("watcher", lambda: b_watcher(call_id)), ("mic_flow", lambda: b_mic(call_id)),
                         ("app_window", lambda: b_app(call_id)), ("loop", lambda: b_loop(call_id, st)),
                         ("watcher_sees_loop", lambda: b_verify(call_id))):
            want_still(call_id)
            ok, detail = fn()
            set_step(st, name, ok, detail)
            if not ok:
                raise Fail(f"{name}: {detail}")
        st.update(phase="ready", ready_at=round(time.time(), 3), ready=stamp(), error=None)
        save(st)
        log("BOX READY")
        if notify:
            publish({"type": "box-status", "call_id": call_id, "phase": "ready", "detail": "loop + watcher live"})
        return 0
    except Abort as e:
        log(f"box start aborted: {e}")
        return 3
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        log(f"BOX START FAILED - {err}; cleaning up")
        st.update(phase="failed", error=err)
        save(st)
        box_stop(call_id, "start failed", notify=False, keep_phase="failed")
        if notify:
            publish({"type": "box-status", "call_id": call_id, "phase": "failed", "detail": err[:200]})
        return 2


def box_stop(call_id, reason="stop", notify=False, keep_phase=None):
    st = load()
    st.setdefault("steps", {})
    st.update(call_id=call_id or st.get("call_id"), want="stopped", phase="stopping")
    drv = st.get("driver_pid")
    save(st)
    LOOP_STOP.write_text(f"{stamp()} callctl stop: {reason}\n")      # first, so a loop that is mid-turn also sees it
    log(f"BOX STOP ({reason}): LOOP_STOP written")
    if drv and drv != os.getpid() and pid_alive(drv):                 # a start still running: let it see want=stopped
        t0 = time.time()
        while time.time() - t0 < 30 and pid_alive(drv):
            time.sleep(0.5)
    t0 = time.time()
    while time.time() - t0 < 10 and loops():                          # loops exit on their own at the next check
        time.sleep(0.5)
    left = [p for p, _ in loops()]
    if left:
        log(f"voice_loop still up after 10 s: {left}; terminating")
        kill_pids(left)
    LOOP_STOP.write_text(f"{stamp()} callctl stop: {reason}\n")
    left = [p for p, _ in loops()]
    st.update(phase=keep_phase or "stopped", stopped_at=round(time.time(), 3), stopped=stamp(), loop_pids=left)
    if left:
        st["error"] = f"voice_loop still running: {left}"
    save(st)
    log(f"BOX STOPPED; voice_loop processes left: {left}; LOOP_STOP in place: {LOOP_STOP.exists()}")
    if notify:
        publish({"type": "box-status", "call_id": st.get("call_id"), "phase": "stopped", "detail": f"loops left {left}"})
    return 0 if not left else 2


def box_status():
    st = load()
    ok_p, d_p = pulls_state()
    ok_w, d_w = watcher_state()
    ok_s, d_s = sup_state()
    st["live_check"] = {"loops": loops(), "LOOP_STOP": LOOP_STOP.exists(), "listener_pid": listener_pid(),
                        "pulls": d_p, "watcher": d_w, "supervisor": d_s}
    return st


# ------------------------------------------------------------------ PC
def _ps(script, timeout=40):
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True,
                          timeout=timeout, creationflags=NO_WINDOW)


def pc_procs():
    """{name: [pids]} of the call processes (and the helper)."""
    r = _ps("Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine } | "
            "ForEach-Object { '{0}|{1}' -f $_.ProcessId, $_.CommandLine }")
    out = {k: [] for k in PATTERNS}
    for line in (r.stdout or "").splitlines():
        pid, _, cmd = line.partition("|")
        if not pid.strip().isdigit() or "callctl" in cmd:
            continue
        for k, pat in PATTERNS.items():
            if re.search(pat, cmd):
                out[k].append(int(pid))
    return out


def pc_kill(names):
    ids = [p for k, v in pc_procs().items() if k in names for p in v]
    if ids:
        _ps("Stop-Process -Id " + ",".join(map(str, ids)) + " -Force -ErrorAction SilentlyContinue")
    return ids


def host_fresh(which):
    s = jread(HOST_STATUS[which])
    return (time.time() - float(s.get("t") or 0) < 6), s


def tunnel_ready(which, since):
    """The log accumulates old addresses: only an address printed AFTER the newest 'Requesting new quick Tunnel' counts."""
    p = TUNNEL_LOG[which]
    try:
        if since and p.stat().st_mtime < since - 2:
            return False
        txt = p.read_text(errors="ignore")
        return bool(re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", txt[max(0, txt.rfind("Requesting new quick Tunnel")):]))
    except OSError:
        return False


CLOUDFLARED = BASE / "audio-pipe" / "cloudflared.exe" if IS_WIN else None


def respawn_tunnel(which, port):
    """The quick-tunnel API sometimes hangs ~60 s and the process exits silently (seen 2026-12-01 10:17-10:19 PM). Retry
    sooner than the helper's once-a-minute check: same command line the helper uses, so it is not started twice."""
    pc_kill((f"tunnel{port}",))
    time.sleep(1)
    TUNNEL_LOG[which].parent.mkdir(parents=True, exist_ok=True)
    subprocess.Popen([str(CLOUDFLARED), "tunnel", "--no-autoupdate", "--logfile", str(TUNNEL_LOG[which]), "--url", f"http://localhost:{port}"],
                     cwd=str(CORTEX), creationflags=NO_WINDOW | DETACHED, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True)
    log(f"{which} tunnel had no address after 25 s; restarted it")


def mic_flowing(wait_s=2.0):
    a = jread(HOST_STATUS["mic"])
    time.sleep(wait_s)
    b = jread(HOST_STATUS["mic"])
    ok = (time.time() - float(b.get("t") or 0) < 6 and b.get("capturing") and b.get("client_connected")
          and int(b.get("frames") or 0) > int(a.get("frames") or 0))
    return bool(ok), f"capturing={b.get('capturing')} linked={b.get('client_connected')} frames={b.get('frames')}"


def p_helper():
    if HELPER_STOP.exists():
        return False, "HELPER_STOP present (the helper was stopped on purpose)"
    DUTIES_OFF.unlink(missing_ok=True)
    if not pc_procs()["helper"]:
        log("helper not running; starting it")
        subprocess.Popen([str(PY_W), "-B", str(HERE / "pipe_helper.py")], cwd=str(HERE), creationflags=NO_WINDOW | DETACHED,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    return wait_for(lambda: (bool(pc_procs()["helper"]), "pipe_helper running"), 20)


def p_hosts(t_start, pre):
    since_no_url = {}

    def f():
        procs_ = pc_procs()
        bits, ok = [], True
        for w, port in (("mic", 8790), ("speaker", 8791)):
            fresh, _ = host_fresh(w)
            survivor = bool(set(procs_[f"tunnel{port}"]) & set(pre.get(f"tunnel{port}", [])))     # tunnel already up before this start
            tun = bool(procs_[f"tunnel{port}"]) and (tunnel_ready(w, t_start) or (survivor and tunnel_ready(w, 0)))
            if procs_[f"tunnel{port}"] and not tun:           # tunnel process up but no address yet
                t0 = since_no_url.setdefault(port, time.time())
                if time.time() - t0 > 25:
                    respawn_tunnel(w, port)
                    since_no_url[port] = time.time()
            else:
                since_no_url.pop(port, None)
            good = fresh and bool(procs_[f"host{port}"]) and tun
            ok = ok and good
            bits.append(f"{w}: host_fresh={fresh} tunnel={tun}")
        return ok, "; ".join(bits)
    return wait_for(f, 240, every=3)


def helper_cmd(word, wait=15):
    """Hand the helper a one-word command (CORTEX_CMD) and wait until it has consumed it."""
    CMD_FILE.write_text(word, encoding="utf-8")
    t0 = time.time()
    while time.time() - t0 < wait and CMD_FILE.exists():
        time.sleep(1)
    return not CMD_FILE.exists()


def p_capture(call_id):
    consumed = helper_cmd("start")
    co = False
    for _ in range(10):
        co = (IC_DIR / "CALL_OPEN").exists()
        if co:
            break
        time.sleep(1)
    if not co:       # the helper still believed a call was open (it only arms IrisCapture on a fresh start): end it, start again
        log("CALL_OPEN not written; telling the helper call_end, then start again")
        helper_cmd("call_end", 8)
        consumed = helper_cmd("start")

    def f():
        co = (IC_DIR / "CALL_OPEN").exists()
        cap = bool(pc_procs()["capture"])
        return (consumed and co and cap), f"helper took start={consumed} CALL_OPEN={co} IrisCapture running={cap}"
    return wait_for(f, 30)


def pc_start():
    call_id = new_call_id()
    st = new_state(call_id, "running", "starting")
    save(st)
    t_start = time.time()
    pre = pc_procs()
    log(f"PC START {call_id}")
    try:
        def run(name, fn):
            ok, detail = fn()
            set_step(st, name, ok, detail)
            if not ok:
                raise Fail(f"{name}: {detail}")
        run("helper", p_helper)
        run("hosts_tunnels", lambda: p_hosts(t_start, pre))
        if not publish({"type": "box-launch", "op": "call-start", "call_id": call_id}):
            raise Fail("box_notify: sealed start was refused by ntfy (box not told)")
        set_step(st, "box_told", True, "sealed call-start posted; box starts its own ordered sequence")
        run("iris_capture", lambda: p_capture(call_id))
        run("mic_flow", lambda: wait_for(mic_flowing, 150, every=1))

        def box_ready():
            ms = peer_msgs("box-status", call_id, since="10m")
            last = ms[-1] if ms else {}
            st["peer"] = {"phase": last.get("phase"), "detail": last.get("detail"), "t": last.get("t")}
            if last.get("phase") == "failed":
                raise Fail(f"box_ready: box failed: {last.get('detail')}")
            return last.get("phase") == "ready", f"box phase {last.get('phase')} {last.get('detail') or ''}"
        t0 = time.time()
        ok, detail = box_ready()
        while not ok and time.time() - t0 < 240:
            time.sleep(5)
            ok, detail = box_ready()
        set_step(st, "box_ready", ok, detail if ok else detail + " (no ready from the box: paused or listener down?)")
        if not ok:
            raise Fail("box_ready: " + detail)
        st.update(phase="ready", ready_at=round(time.time(), 3), ready=stamp(), error=None)
        save(st)
        log("PC READY - call is live")
        print("READY: call is live (%s)" % call_id)
        return 0
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        log(f"PC START FAILED - {err}; stopping everything")
        st.update(phase="failed", error=err)
        save(st)
        print("ERROR: the call did not start: " + err)
        pc_stop("start failed", keep_phase="failed")
        return 2


def pc_stop(reason="stop", keep_phase=None):
    st = load()
    call_id = st.get("call_id") or new_call_id()
    st.update(call_id=call_id, want="stopped", phase="stopping", side="pc")
    st.setdefault("steps", {})
    save(st)
    log(f"PC STOP ({reason})")
    DUTIES_OFF.write_text(f"{stamp()} callctl stop {call_id}\n", encoding="utf-8")     # the helper stops respawning anything
    if pc_procs()["helper"]:
        helper_cmd("call_end", 8)                        # the helper forgets the call too (its next start is then a fresh one)
    CMD_FILE.unlink(missing_ok=True)
    (IC_DIR / "CALL_OPEN").unlink(missing_ok=True)
    t_post = time.time()
    posted = publish({"type": "box-launch", "op": "call-stop", "call_id": call_id, "reason": reason})
    for _ in range(4):                                       # kill, re-check, kill again (a respawn race)
        pc_kill(("capture", "host8790", "host8791", "tunnel8790", "tunnel8791"))
        time.sleep(2)
        left = pc_procs()
        if not any(left[k] for k in ("capture", "host8790", "host8791", "tunnel8790", "tunnel8791")):
            break
    left = {k: v for k, v in pc_procs().items() if v and k != "helper"}
    acked = False
    if posted:
        t0 = time.time()
        while time.time() - t0 < 25 and not acked:
            ms = [m for m in peer_msgs("box-status", call_id, since="10m") if m.get("phase") in ("stopped", "failed") and m.get("t", 0) >= t_post - 2]
            acked = bool(ms)
            if not acked:
                time.sleep(4)
    st.update(phase=keep_phase or "stopped", stopped_at=round(time.time(), 3), stopped=stamp(), pc_left=left,
              box_stop_posted=posted, box_stop_acked=acked, error=(f"PC processes still up: {left}" if left else st.get("error")))
    if posted and not acked:
        st["box_stop_pending"] = "stop is posted (valid 12 h); the box applies it when its listener next runs"
    save(st)
    msg = ("STOPPED: PC call processes left: %s; box stop %s" % (left or "none", "confirmed" if acked else ("posted, not yet confirmed (box asleep? it will apply on wake)" if posted else "NOT posted (ntfy refused)")))
    log(msg)
    print(msg)
    return 0 if not left else 2


def pc_status():
    st = load()
    st["live_check"] = {"processes": pc_procs(), "CALL_OPEN": (IC_DIR / "CALL_OPEN").exists(), "DUTIES_OFF": DUTIES_OFF.exists(),
                        "mic_host": host_fresh("mic")[0], "speaker_host": host_fresh("speaker")[0]}
    ms = peer_msgs("box-status", st.get("call_id"), since="30m") if st.get("call_id") else []
    st["peer_latest"] = ({"phase": ms[-1].get("phase"), "detail": ms[-1].get("detail"), "at": stamp(ms[-1].get("t"))} if ms else None)
    return st


# ------------------------------------------------------------------ CLI
def main(argv):
    cmd = argv[0] if argv else "status"
    cid = argv[argv.index("--call-id") + 1] if "--call-id" in argv else None
    notify = "--notify" in argv
    if cmd == "start":
        return pc_start() if IS_WIN else box_start(cid or new_call_id(), notify)
    if cmd in ("stop", "hangup"):
        return pc_stop(cmd) if IS_WIN else box_stop(cid or load().get("call_id"), cmd, notify)
    if cmd == "box-start" and not IS_WIN:
        return box_start(cid or new_call_id(), notify)
    if cmd == "box-stop" and not IS_WIN:
        return box_stop(cid or load().get("call_id"), "box-stop", notify)
    if cmd == "mute":
        st = load()
        st.setdefault("controls", {})["mute"] = (argv[1:2] == ["on"])
        save(st)
        print("controls.mute =", st["controls"]["mute"], "(hook only: not wired to the capture app yet)")
        return 0
    if cmd == "status":
        print(json.dumps(pc_status() if IS_WIN else box_status(), indent=1, default=str))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
