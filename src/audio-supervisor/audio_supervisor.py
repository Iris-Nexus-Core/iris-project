#!/usr/bin/env python3
"""Audio supervisor for Iris's live audio jobs (box side).

Built 2026-11-27, from about 9:58 PM MST (America/Phoenix), at Drayden's direction on voice call 488d4e67.

What it watches (every active_poll_s while a call is live; every idle_poll_s otherwise):
  pull_mic       pc_hosted_pull.py run (profile main)    -> /dev/shm/iris-audio/pc_hosted_pull_status.json (t, frames)
  pull_speaker   pc_hosted_pull.py run (profile speaker) -> pc_hosted_pull_speaker_status.json
  asr_mic        stream_box.py --live-pcm --fan-port 18800 -> words.jsonl (empty finals arrive even in silence)
  asr_speaker    stream_box.py --live-pcm --fan-port 18801 -> words_iris.jsonl
  beats          beats_from_fan.py run                     -> beats.json (written)
  watchdog       pipe_watchdog.py run (the existing red-flag alert path)
  pc_mic/pc_speaker  PC side, read from outside only: pull 'connected' + frames advancing, tunnel /healthz.

What it restarts (box only): a dead job, or a live job whose own heartbeat has stopped (hung). Before every start it
re-scans /proc and refuses if a copy is alive, holds a per-job flock during the start, and after the start verifies that
exactly one copy runs (if a racing starter made two, the copy this supervisor started is stopped). Backoff per job
(0, 5, 10, 20, 40, 80, 120 s) and at most max_restarts_per_10min; past that it stops restarting and keeps the RED open.
beats is started through box-keepalive (ensure_daemons.py ensure), the watchdog through start_pipe_watchdog.sh; both
respect their stop files. A Guest pause (GUEST_HERE) suspends all action. Stop files are never removed by this program.

PC side: it never kills or starts anything on the PC. On a PC-side feed drop during a live call it sends the existing
sealed 'start' command (pipe_control.py, ntfy) to the PC helper, with retries, a 60 s minimum gap shared with the
watchdog, an hourly cap, and a check of the box's ntfy message quota. Success is judged by effect (frames resume),
not by a reply, because the PC's own ntfy replies can be blocked by ntfy's daily cap (HTTP 429).

Interpreters (2026-11-28, Drayden 10:39 AM): the pulls, beats and both recognizers run ONLY from non-dot folders
audio-enrich/venv-keep and word-asr-stream-box/venv-keep (a box refresh wipes dot-named caches such as .venv). Before any
start the interpreter is checked by importing the modules the job needs (venv_guard.py); if it is broken the supervisor
raises a RED alert (audio_venv_<key>), rebuilds it from the pinned requirements in a detached venv_guard process, and does
not start the job meanwhile. It never falls back to the system python and never counts this as a restart (no loop).

Alerts: every drop and every restart opens a RED alert /workspace/iris/alerts/active/audio_pipe_sup_<stamp>_<job>.json
(the routine's audio_pipe_*.json glob), a line in alerts.log, and a notice in call_open.txt. It is resolved (moved to
alerts/resolved/) after resolve_after_s of health. One alert per episode, not one per retry.
PC-feed alerts (pc_mic / pc_speaker) also auto-resolve with how='call ended; feed not expected' once no call has been
live for call_end_resolve_grace_s (90 s). A drop during a live call still opens and stays RED until the feed recovers
or that post-hang-up grace has elapsed. The supervisor still does not judge PC flow while idle; it only closes leftover flags.
No audio is read or written by this program. No token, ticket or URL is logged.

  python3 audio_supervisor.py run [--stop-file F]
  python3 audio_supervisor.py once      (one tick, prints JSON)
  python3 audio_supervisor.py status
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
JOBS = HERE.parent
ENRICH = JOBS / "audio-enrich"
CORTEX = JOBS / "audio-cortex"
ASR_DIR = ENRICH / "word-asr-stream-box"
VENV_PY = ENRICH / "venv-keep" / "bin" / "python"          # 2026-11-28: non-dot folder, survives box refreshes
ASR_PY = ASR_DIR / "venv-keep" / "bin" / "python"
JOB_VENV = {"pull_mic": "enrich", "pull_speaker": "enrich", "beats": "enrich", "asr_mic": "asr", "asr_speaker": "asr"}
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import venv_guard  # noqa: E402
TZ = ZoneInfo("America/Phoenix")
CONFIG_PATH = Path(os.environ.get("AUDIO_SUPERVISOR_CONFIG", "/workspace/iris/config/audio_supervisor.json"))
STATE_DIR = Path(os.environ.get("AUDIO_SUPERVISOR_STATE", HERE / "state"))
LOG_DIR = Path(os.environ.get("AUDIO_SUPERVISOR_LOGS", HERE / "logs"))
STOP_FILE = STATE_DIR / "SUPERVISOR_STOP"

DEFAULTS = {
    "enabled": True, "active_poll_s": 0.25, "idle_poll_s": 30.0, "pull_status_stale_s": 10.0, "words_stall_s": 30.0,
    "beats_stale_s": 10.0, "pc_stall_s": 0.2, "pc_stall_s_by_feed": {"pc_mic": 3.0, "pc_speaker": 0.2}, "pull_recycle_start_grace_s": 5.0, "call_start_grace_s": 45.0, "asr_startup_grace_s": 90.0,
    "pull_startup_grace_s": 20.0, "resolve_after_s": 15.0, "call_end_resolve_grace_s": 90.0, "backoff_s": [0, 5, 10, 20, 40, 80, 120],
    "backoff_reset_after_s": 120.0, "max_restarts_per_10min": 6, "kill_grace_s": 5.0, "tunnel_probe_every_s": 20.0,
    "pc_request_min_interval_s": 60.0, "pc_request_max_per_hour": 10, "pc_request_retries": 3, "ntfy_quota_reserve": 20,
    "restart_idle_jobs": True, "alerts_dir": "/workspace/iris/alerts", "shm": "/dev/shm/iris-audio",
    "token_path": str(ENRICH / "secrets" / "features_token.txt"),
    "gave_up_retry_s": 600.0, "venv_recheck_s": 300.0, "venv_rebuild_retry_s": 600.0, "alert_rewrite_min_s": 30.0,
}
GUEST_FILES = [ENRICH / "GUEST_HERE", ENRICH / "state" / "GUEST_HERE", ENRICH / "pc" / "GUEST_HERE",
              Path("/workspace/iris/jobs/audio-features/GUEST_HERE"), Path("/dev/shm/iris-audio/GUEST_HERE")]


# ---------------------------------------------------------------- small helpers
def iso(ts=None):
    return datetime.fromtimestamp(ts if ts is not None else time.time(), TZ).strftime("%Y-%m-%d %H:%M:%S MST")


def slug(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%Y%m%d-%H%M%S")


def load_config(path=None):
    cfg = dict(DEFAULTS)
    try:
        cfg.update({k: v for k, v in json.loads(Path(path or CONFIG_PATH).read_text()).items() if not k.startswith("_")})
    except (OSError, ValueError):
        pass
    return cfg



def pc_stall_limit(cfg, feed):
    """Per-feed connected-but-silent timeout, in seconds.

    Mic is 3.0 s (2026-11-28 10:05 AM MST: above the 1.26 s mic-tunnel spikes, with margin).
    Speaker stays at pc_stall_s (0.2 s). Unknown feeds fall back to pc_stall_s.
    """
    per = cfg.get("pc_stall_s_by_feed") or {}
    if feed in per:
        return float(per[feed])
    short = "mic" if feed == "pc_mic" else "speaker" if feed == "pc_speaker" else feed
    if short in per:
        return float(per[short])
    alt = cfg.get(f"pc_stall_s_{short}")
    if alt is not None:
        return float(alt)
    return float(cfg.get("pc_stall_s") or 0.2)


def read_json(p):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return None


def atomic_write(p, obj):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".tmp{os.getpid()}")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False))
    os.replace(tmp, p)


def log(msg, now=None):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    with open(LOG_DIR / "supervisor.log", "a", encoding="utf-8") as f:
        f.write(f"{iso(now)} | {msg}\n")


def mtime_age(p, now):
    try:
        return now - Path(p).stat().st_mtime
    except OSError:
        return None


# ---------------------------------------------------------------- processes
def scan_procs():
    """[{pid, args, profile}] for python processes; profile = IRIS_PULL_PROFILE only (no other env is read)."""
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            raw = open(f"/proc/{d}/cmdline", "rb").read()
        except OSError:
            continue
        if not raw or b"python" not in raw:
            continue
        args = raw.replace(b"\0", b" ").decode("utf-8", "replace").strip()
        prof = None
        if "pc_hosted_pull.py" in args:
            try:
                for kv in open(f"/proc/{d}/environ", "rb").read().split(b"\0"):
                    if kv.startswith(b"IRIS_PULL_PROFILE="):
                        prof = kv.split(b"=", 1)[1].decode() or None
            except OSError:
                pass
        try:
            st = open(f"/proc/{d}/stat").read()
            if st.rsplit(")", 1)[1].split()[0] == "Z":
                continue   # zombie: not a live copy
        except (OSError, IndexError):
            pass
        out.append({"pid": int(d), "args": args, "profile": prof})
    return out


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError, TypeError):
        return False
    try:
        st = open(f"/proc/{int(pid)}/stat").read()
        return st.rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def stop_pid(pid, grace=5.0):
    """SIGTERM, wait, SIGKILL. True when the process is gone."""
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return not pid_alive(pid)
    end = time.time() + grace
    while time.time() < end:
        if not pid_alive(pid):
            return True
        time.sleep(0.2)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    time.sleep(0.5)
    return not pid_alive(pid)


def _popen(argv, cwd, logf, env_extra=None):
    env = dict(os.environ)
    env.pop("IRIS_PULL_PROFILE", None)
    env.pop("IRIS_PULL_LOG", None)
    env.pop("IRIS_PULL_STATUS", None)
    env.update(env_extra or {})
    Path(logf).parent.mkdir(parents=True, exist_ok=True)
    out = open(logf, "a", encoding="utf-8")
    p = subprocess.Popen(argv, cwd=str(cwd), stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True, env=env)
    out.close()
    return p.pid


# ---------------------------------------------------------------- job specs
def job_specs(cfg):
    shm = Path(cfg["shm"])
    py = str(VENV_PY)            # never falls back to the system python; Supervisor.venv_gate() blocks a broken one
    asr_py = str(ASR_PY)

    def asr(port, words, logname):
        return {"argv": [asr_py, "-u", "stream_box.py", "--live-pcm", "--fan-host", "127.0.0.1", "--fan-port", str(port),
                         "--cpu-threads", "2", "--words-jsonl", str(words)],
                "cwd": ASR_DIR, "log": CORTEX / "logs" / logname}

    return {
        "pull_mic": {
            "match": lambda p: "pc_hosted_pull.py run" in p["args"] and (p["profile"] in (None, "main")),
            "start": {"argv": [py, "-B", "pc_hosted_pull.py", "run"], "cwd": CORTEX,
                      "log": CORTEX / "logs" / "pc_hosted_pull_stdout.log"},
            "status": shm / "pc_hosted_pull_status.json", "grace": cfg["pull_startup_grace_s"], "feeds": "pc_mic"},
        "pull_speaker": {
            "match": lambda p: "pc_hosted_pull.py run" in p["args"] and p["profile"] == "speaker",
            "start": {"argv": [py, "-B", "pc_hosted_pull.py", "run"], "cwd": CORTEX,
                      "log": CORTEX / "logs" / "pc_hosted_pull_speaker_stdout.log",
                      "env": {"IRIS_PULL_PROFILE": "speaker",
                              "IRIS_PULL_LOG": str(CORTEX / "logs" / "pc_hosted_pull_speaker.log"),
                              "IRIS_PULL_STATUS": str(shm / "pc_hosted_pull_speaker_status.json")}},
            "status": shm / "pc_hosted_pull_speaker_status.json", "grace": cfg["pull_startup_grace_s"], "feeds": "pc_speaker"},
        "asr_mic": {
            "match": lambda p: "stream_box.py" in p["args"] and "--live-pcm" in p["args"] and "--fan-port 18800" in p["args"],
            "start": asr(18800, shm / "words.jsonl", "stream_box_pulled_stdout.log"),
            "words": shm / "words.jsonl", "upstream": "pull_mic", "grace": cfg["asr_startup_grace_s"]},
        "asr_speaker": {
            "match": lambda p: "stream_box.py" in p["args"] and "--live-pcm" in p["args"] and "--fan-port 18801" in p["args"],
            "start": asr(18801, shm / "words_iris.jsonl", "stream_box_iris_stdout.log"),
            "words": shm / "words_iris.jsonl", "upstream": "pull_speaker", "grace": cfg["asr_startup_grace_s"]},
        "beats": {
            "match": lambda p: "beats_from_fan.py run" in p["args"],
            "start": {"via": "keepalive"}, "stop_files": [ENRICH / "state" / "BEATS_STOP", *GUEST_FILES],
            "beats": shm / "beats.json", "upstream": "pull_mic", "grace": 20.0},
        "watchdog": {
            "match": lambda p: "pipe_watchdog.py run" in p["args"],
            "start": {"via": "watchdog_script"}, "stop_files": [ENRICH / "state" / "WATCHDOG_STOP"], "grace": 10.0},
    }


# ---------------------------------------------------------------- the supervisor
class Supervisor:
    def __init__(self, cfg=None, procs_fn=None, starter=None, stopper=None, publisher=None, call_fn=None,
                 probe_fn=None, quota_fn=None, clock=None, sleep=None, venv_check_fn=None, venv_rebuild_fn=None):
        self.cfg = cfg or load_config()
        self.specs = job_specs(self.cfg)
        self.procs_fn = procs_fn or scan_procs
        self.starter = starter or self._start_real
        self.stopper = stopper or (lambda pid: stop_pid(pid, float(self.cfg["kill_grace_s"])))
        self.publisher = publisher            # None = real ntfy publish
        self.call_fn = call_fn or self._call_live_real
        self.probe_fn = probe_fn or self._probe_tunnel
        self.quota_fn = quota_fn or self._ntfy_quota
        self.clock = clock or time.time
        self.sleep = sleep or time.sleep
        self.state_path = STATE_DIR / "supervisor_state.json"
        self.st = read_json(self.state_path) or {}
        self.st.setdefault("jobs", {})
        self.st.setdefault("pc", {})
        self.st.setdefault("pc_requests", [])
        self.frames = {}                       # feed -> (frames, ts of last change)
        self.flow_ok_t = {}                    # feed -> last time frames were REALLY seen moving (not just first observed)
        self.venv_check_fn = venv_check_fn or venv_guard.check
        self.venv_rebuild_fn = venv_rebuild_fn or self._venv_rebuild_real
        self.venv = {}                         # key -> {ok, detail, at, building_since, rebuild_at, handle}
        self.call_since = None
        self._wd_cfg = None

    # ---- environment
    def guest_paused(self):
        return any(p.exists() for p in GUEST_FILES)

    def _call_live_real(self, now):
        # Cheap path: the watchdog evaluates call liveness every 2 s and writes it to alerts/status.json. The full
        # detect_live_call costs ~80 ms CPU (measured 10:13 PM), so it runs here only when that file is stale,
        # and then at most every 15 s.
        s = read_json(Path(self.cfg["alerts_dir"]) / "status.json") or {}
        if now - float(s.get("updated_unix") or 0) < 10 and "call_live" in s:
            return bool(s.get("call_live")), f"watchdog: {s.get('call_evidence') or ''}"
        cache = getattr(self, "_call_cache", None)
        if cache and now - cache[0] < 15:
            return cache[1]
        r = self._detect_call(now)
        self._call_cache = (now, r)
        return r

    def _detect_call(self, now):
        try:
            if str(ENRICH) not in sys.path:
                sys.path[:0] = [str(ENRICH), str(ENRICH / "pc")]
            import pipe_watchdog as W  # noqa: E402
            if self._wd_cfg is None:
                self._wd_cfg = W.load_config()
            c = W.detect_live_call(self._wd_cfg, now)
            return bool(c.get("live")), c.get("summary") or ""
        except Exception as e:
            return False, f"call detection failed ({type(e).__name__})"

    def _probe_tunnel(self, feed):
        f = Path(self.cfg["shm"]) / ("pull_address.txt" if feed == "pc_mic" else "pull_address_speaker.txt")
        try:
            base = f.read_text().strip().rstrip("/")
        except OSError:
            return {"ok": None, "code": None, "note": "no cached address"}
        if not base.startswith("https://"):
            return {"ok": None, "code": None, "note": "address not a URL"}
        try:
            with urllib.request.urlopen(urllib.request.Request(base + "/healthz", headers={"Cache-Control": "no-store"}),
                                        timeout=6) as r:
                return {"ok": r.status == 200, "code": r.status}
        except urllib.error.HTTPError as e:
            return {"ok": False, "code": e.code}     # 530/1033 = tunnel gone; 502 = host down behind a live tunnel
        except Exception as e:
            return {"ok": False, "code": None, "note": type(e).__name__}

    def _ntfy_quota(self):
        try:
            with urllib.request.urlopen("https://ntfy.sh/v1/account", timeout=8) as r:
                s = json.loads(r.read()).get("stats") or {}
            return int(s.get("messages_remaining")), s.get("reset_at")
        except Exception:
            return None, None

    # ---- process view
    def copies(self, name, procs):
        return [p["pid"] for p in procs if self.specs[name]["match"](p)]

    # ---- health per job: (ok, reason) ; ok None = not judged (grace / upstream down)
    def health(self, name, procs, now):
        spec = self.specs[name]
        js = self.st["jobs"].setdefault(name, {})
        pids = self.copies(name, procs)
        if not pids:
            return False, "process not running", pids
        if len(pids) > 1 and name != "watchdog":
            return True, f"WARNING {len(pids)} copies running", pids   # never kill a running copy on count alone
        started = float(js.get("started_at") or 0)
        in_grace = now - started < float(spec.get("grace") or 0)
        if "status" in spec:
            s = read_json(spec["status"]) or {}
            age = now - float(s.get("t") or 0) if s.get("t") else mtime_age(spec["status"], now)
            # connected: the accept loop rewrites the file every 1 s. Disconnected: it is written once per reconnect
            # attempt, and the pull's own backoff reaches 30 s, so a quiet file is normal there (no restart).
            limit = float(self.cfg["pull_status_stale_s"]) if s.get("connected") else float(self.cfg.get("pull_disconnected_stale_s", 90.0))
            if age is None or age > limit:
                if in_grace:
                    return None, "starting", pids
                return False, f"hung: status file not updated for {age:.0f}s" if age else "hung: no status file", pids
            return True, "ok", pids
        if "words" in spec:
            flowing = self.upstream_flowing(spec["upstream"], now)
            if not flowing or in_grace:
                return None, "upstream not flowing" if not flowing else "starting", pids
            age = mtime_age(spec["words"], now)
            if age is not None and age > float(self.cfg["words_stall_s"]):
                # stall must outlast the moment frames started flowing again
                since_flow = now - float(self.st.get("flow_since", {}).get(spec["upstream"], now))
                if since_flow > float(self.cfg["words_stall_s"]):
                    return False, f"hung: {Path(spec['words']).name} not written for {age:.0f}s while audio frames flow", pids
            if age is None or age > float(self.cfg["words_stall_s"]):
                return None, "awaiting words", pids       # frames flow but no fresh words yet: not judged, never "healthy"
            return True, "ok", pids
        if "beats" in spec:
            if not self.upstream_flowing("pull_mic", now) or in_grace:
                return None, "upstream not flowing", pids
            b = read_json(spec["beats"]) or {}
            age = now - float(b.get("written") or 0)
            if age > float(self.cfg["beats_stale_s"]):
                since_flow = now - float(self.st.get("flow_since", {}).get("pull_mic", now))
                if since_flow > float(self.cfg["beats_stale_s"]) and not b.get("paused"):
                    return False, f"hung: beats.json not written for {age:.0f}s while audio frames flow", pids
                if not b.get("paused"):
                    return None, "awaiting beats", pids
            return True, "ok", pids
        return True, "ok", pids

    def upstream_flowing(self, pull_name, now):
        """True only if frames were really seen moving in the last 8 s (see feed_state)."""
        feed = self.specs[pull_name]["feeds"]
        return now - self.flow_ok_t.get(feed, -1e9) < 8.0

    def resolve_evidence(self, name, now):
        """Real evidence that a job works, required before an alert about it may be resolved."""
        spec = self.specs[name]
        if "status" in spec:                                  # pulls: connected with a fresh status file
            s = read_json(spec["status"]) or {}
            age = now - float(s.get("t") or 0) if s.get("t") else None
            return bool(s.get("connected")) and age is not None and age <= float(self.cfg["pull_status_stale_s"])
        if "words" in spec:                                   # recognizers: frames moving AND fresh words
            age = mtime_age(spec["words"], now)
            return self.upstream_flowing(spec["upstream"], now) and age is not None and age <= float(self.cfg["words_stall_s"])
        if "beats" in spec:
            b = read_json(spec["beats"]) or {}
            return self.upstream_flowing("pull_mic", now) and (now - float(b.get("written") or 0)) <= float(self.cfg["beats_stale_s"])
        return True                                           # watchdog: process present is the evidence

    # ---- PC feed view (read from outside)
    def feed_state(self, feed, now):
        name = "pull_mic" if feed == "pc_mic" else "pull_speaker"
        s = read_json(self.specs[name]["status"]) or {}
        fr = int(s.get("frames") or 0)
        prev = self.frames.get(feed)
        fs = self.st.setdefault("flow_since", {})
        last_frame_t = s.get("last_frame_t")
        try:
            last_frame_t = float(last_frame_t) if last_frame_t else None
        except (TypeError, ValueError):
            last_frame_t = None
        changed = prev is not None and fr != prev[0]
        if prev is None or fr != prev[0]:
            if prev is None or now - prev[1] >= 8.0:
                fs[name] = now                      # flow (re)started now
            self.frames[feed] = (fr, now)
        # Real flow evidence (2026-11-28, alert hygiene): frames were seen to MOVE, or the pull reports a fresh
        # last_frame_t with frames > 0. The first observation after a supervisor restart is NOT evidence; it used to
        # look like "flowing" and auto-resolved the 00:51 ASR REDs at 10:06 with 0 frames.
        if changed or (last_frame_t and fr > 0 and now - last_frame_t < 2.0):
            self.flow_ok_t[feed] = now
        # Prefer last_frame_t (flushed every 0.1 s). Frame-count only updates visibly on each status
        # write; without last_frame_t a 0.2 s stall would false-trigger on the old 1 s write cadence,
        # so the limit then falls back to at least 8 s.
        if last_frame_t:
            stalled = now - last_frame_t
            fine = True
        else:
            stalled = now - self.frames[feed][1]
            fine = False
        paused = str(s.get("reason") or "").startswith("paused") or bool((s.get("fanout") or {}).get("paused"))
        return {"connected": bool(s.get("connected")), "frames": fr, "stalled_s": round(stalled, 3),
                "flow_age": round(now - self.flow_ok_t.get(feed, -1e9), 3),
                "host_state": s.get("host_state"), "reason": s.get("reason"), "paused": paused,
                "last_frame_t": last_frame_t, "fine_timestamp": fine}

    # ---- interpreters (venv-keep): check, alert, rebuild; never fall back to system python
    def _venv_rebuild_real(self, key):
        """Detached rebuild (pip can take minutes; the supervisor loop must not block). Returns a handle with poll()."""
        logf = open(LOG_DIR / f"venv_rebuild_{key}.log", "a", encoding="utf-8")
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        h = subprocess.Popen(["/usr/bin/python3", "-B", str(HERE / "venv_guard.py"), "ensure", key], cwd=str(HERE),
                             stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        logf.close()
        return h

    def venv_status(self, key, now, force=False):
        """Cached interpreter check. Returns the state dict (ok, detail, building)."""
        v = self.venv.setdefault(key, {"ok": None, "detail": "unchecked", "at": 0.0})
        h = v.get("handle")
        if h is not None:
            if h.poll() is None:
                v["building"] = True
                return v
            v["handle"] = None
            v["building"] = False
            force = True                       # builder exited: look at the result
        stale = now - float(v.get("at") or 0) >= float(self.cfg["venv_recheck_s"])
        if v["ok"] is False and not v.get("building"):
            stale = True                       # a broken interpreter is re-checked on every ask (cheap: file missing)
        if force or stale or v["ok"] is None:
            ok, detail = self.venv_check_fn(key)
            v.update(ok=bool(ok), detail=detail, at=now)
            ep = self.st.get("episodes", {}).get(f"venv_{key}")
            if ok:
                v["alerted"] = False
                if ep:
                    self._resolve(f"venv_{key}", now, "interpreter imports its modules again (real import check)")
        return v

    def venv_gate(self, name, now):
        """None when the job's interpreter is fine; otherwise an action dict and the job is NOT started.
        Not counted as a restart, so there is no start loop; one RED alert and one log line per episode."""
        key = JOB_VENV.get(name)
        if not key:
            return None
        v = self.venv_status(key, now)
        if v["ok"]:
            return None
        if v.get("building"):
            return {"job": name, "action": "venv_rebuilding", "venv": key, "quiet": True}
        last = float(v.get("rebuild_at") or 0)
        retry = float(self.cfg["venv_rebuild_retry_s"])
        py = venv_guard.py_path(key)
        if not v.get("alerted"):
            self.open_alert(f"venv_{key}", "audio_venv_broken",
                            f"{key} interpreter {py} is broken ({v['detail']}); rebuilding from pinned requirements; "
                            f"jobs that need it are not started and the system python is never used instead", now,
                            {"call_live": bool(self.call_since)})
            v["alerted"] = True
            log(f"venv {key} broken ({v['detail']}); alert raised", now)
        if not self.cfg.get("enabled", True):
            return {"job": name, "action": "venv_broken_observe_only", "venv": key, "quiet": True}
        if now - last >= retry:
            v["rebuild_at"] = now
            try:
                v["handle"] = self.venv_rebuild_fn(key)
                v["building"] = True
                log(f"venv {key}: rebuild started (venv_guard ensure {key})", now)
            except Exception as e:          # noqa: BLE001 - report, never loop
                log(f"venv {key}: could not start rebuild: {type(e).__name__}: {e}", now)
        return {"job": name, "action": "venv_unavailable", "venv": key, "detail": v["detail"], "quiet": True}

    def venv_maintenance(self, now, force=False):
        """Startup and periodic (idle only) interpreter check, so a wiped venv is rebuilt before a job needs it."""
        last = float(self.st.get("venv_checked_at") or 0)
        if not force and now - last < float(self.cfg["venv_recheck_s"]):
            return
        self.st["venv_checked_at"] = now
        for key in venv_guard.SPECS:
            v = self.venv_status(key, now, force=True)
            if not v["ok"] and not v.get("building"):
                self.venv_gate(next(n for n, k in JOB_VENV.items() if k == key), now)

    # ---- starting jobs
    def _start_real(self, name):
        spec = self.specs[name]["start"]
        if spec.get("via") == "keepalive":
            env = dict(os.environ, BOX_KEEPALIVE_SOURCE="audio-supervisor")
            subprocess.run([sys.executable, "-B", str(JOBS / "box-keepalive" / "ensure_daemons.py"), "ensure"], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=40)
            return None
        if spec.get("via") == "watchdog_script":
            subprocess.run(["bash", str(ENRICH / "start_pipe_watchdog.sh")], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=20)
            return None
        return _popen(spec["argv"], spec["cwd"], spec["log"], spec.get("env"))

    def restart(self, name, reason, procs, now, kill_pids=()):
        """Duplicate-guarded restart. Returns a dict describing what happened."""
        js = self.st["jobs"].setdefault(name, {})
        for f in self.specs[name].get("stop_files", []):
            if Path(f).exists():
                return {"action": "held_by_stop_file", "file": str(f)}
        gate = self.venv_gate(name, now)
        if gate:
            return gate
        retry_attempt = False
        if js.get("gave_up"):
            wait = float(self.cfg["gave_up_retry_s"])
            since = now - float(js.get("gave_up_at") or 0)
            if since < wait:                      # quiet: one log line was written when it gave up
                return {"action": "gave_up_wait", "retry_in_s": round(wait - since, 1), "quiet": True}
            js["restarts"], js["backoff_step"] = [], 0       # 10 min passed: exactly one more attempt
            retry_attempt = True
            log(f"{name}: gave-up retry (every {wait:.0f}s)", now)
        hist = [t for t in js.get("restarts", []) if now - t < 600]
        js["restarts"] = hist
        if len(hist) >= int(self.cfg["max_restarts_per_10min"]):
            js["gave_up"], js["gave_up_at"] = True, now
            return {"action": "gave_up", "restarts_10min": len(hist)}
        backoff = list(self.cfg["backoff_s"])
        step = int(js.get("backoff_step") or 0)
        wait = float(backoff[min(step, len(backoff) - 1)])
        if now - float(js.get("last_attempt") or 0) < wait:
            return {"action": "backoff", "wait_s": round(wait - (now - float(js.get("last_attempt") or 0)), 1)}
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        lockf = open(STATE_DIR / f"start_{name}.lock", "w")
        try:
            try:
                fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return {"action": "locked_elsewhere"}
            for pid in kill_pids:                       # hung copy: stop it and confirm it is gone
                if not self.stopper(pid):
                    return {"action": "kill_failed", "pid": pid}
            live = self.copies(name, self.procs_fn())   # fresh scan: never start a second copy
            if live:
                return {"action": "already_running", "pids": live}
            js["last_attempt"] = now
            js["backoff_step"] = step + 1
            js["restarts"] = hist + [now]
            js["started_at"] = now
            new_pid = self.starter(name)
            self.sleep(2.0 if self.specs[name]["start"].get("argv") else 0.5)
            after = self.copies(name, self.procs_fn())
            if len(after) > 1 and new_pid in after:     # a racing starter won; remove ours
                self.stopper(new_pid)
                after = [p for p in after if p != new_pid]
                return {"action": "duplicate_removed", "pids": after}
            if retry_attempt:
                js["gave_up_at"] = now               # still unhealthy -> next try in gave_up_retry_s; healthy clears gave_up
            return {"action": "started" if after else "start_failed", "pids": after, "reason": reason}
        finally:
            try:
                fcntl.flock(lockf, fcntl.LOCK_UN)
            finally:
                lockf.close()

    # ---- PC requests
    def pc_request(self, feed, why, now):
        reqs = [t for t in self.st["pc_requests"] if now - t < 3600]
        self.st["pc_requests"] = reqs
        wd = read_json(ENRICH / "state" / "pipe_watchdog.json") or {}
        last = max([float(wd.get("start_sent_at") or 0)] + reqs) if reqs or wd.get("start_sent_at") else 0
        if now - last < float(self.cfg["pc_request_min_interval_s"]):
            return {"sent": False, "skipped": "min_interval", "last_age_s": round(now - last, 1)}
        if len(reqs) >= int(self.cfg["pc_request_max_per_hour"]):
            return {"sent": False, "skipped": "hourly_cap"}
        if not self.cfg.get("enabled", True):
            return {"sent": False, "skipped": "observe_only"}
        if self.publisher is None:
            q = self.st.get("quota") or {}
            if now - float(q.get("at") or 0) > 600:
                rem, reset = self.quota_fn()
                q = self.st["quota"] = {"at": now, "remaining": rem, "reset_at": reset}
            if q.get("remaining") is not None and q["remaining"] < int(self.cfg["ntfy_quota_reserve"]):
                return {"sent": False, "skipped": f"box ntfy quota low ({q['remaining']} left)"}
        if str(ENRICH) not in sys.path:
            sys.path[:0] = [str(ENRICH), str(ENRICH / "pc")]
        import pipe_control  # noqa: E402
        payload = pipe_control.cmd_payload("start", src="box-audio-supervisor")
        err = None
        for i in range(int(self.cfg["pc_request_retries"])):
            try:
                if self.publisher is not None:
                    self.publisher(payload)
                else:
                    tok = Path(self.cfg["token_path"]).read_text().strip()
                    pipe_control.publish(tok, payload, timeout=8)
                err = None
                break
            except Exception as e:
                err = type(e).__name__ + (f" {getattr(e, 'code', '')}" if getattr(e, "code", None) else "")
                if getattr(e, "code", None) == 429:
                    break
                self.sleep(2.0 * (2 ** i))
        if err:
            return {"sent": False, "error": err}
        self.st["pc_requests"] = reqs + [now]
        if isinstance(self.st.get("quota"), dict) and self.st["quota"].get("remaining") is not None:
            self.st["quota"]["remaining"] -= 1
        log(f"sent sealed start to the PC helper for {feed} ({why}); nonce {payload['nonce'][:8]}", now)
        return {"sent": True, "nonce": payload["nonce"][:8], "attempts": i + 1}

    # ---- alerts
    def _paths(self):
        root = Path(self.cfg["alerts_dir"])
        return root / "active", root / "resolved", root / "alerts.log", root / "call_open.txt"

    def open_alert(self, key, kind, reason, now, extra=None):
        ep = self.st.setdefault("episodes", {})
        if key in ep:
            e = ep[key]
            if (e.get("last_reason") == reason and now - float(e.get("last_write") or 0) < float(self.cfg["alert_rewrite_min_s"])):
                e["healthy_since"] = None
                return e["path"]                   # same reason, written moments ago: no per-tick rewrite (gave_up spam)
            e["last_reason"], e["last_write"] = reason, now
            a = read_json(ep[key]["path"]) or {}
            a.update({"last_update": iso(now), "reason": reason, **(extra or {})})
            a["events"] = (a.get("events") or [])[-20:] + [{"at": iso(now), "note": reason}]
            atomic_write(ep[key]["path"], a)
            ep[key]["healthy_since"] = None
            return ep[key]["path"]
        active, _, alog, notice = self._paths()
        path = active / f"audio_pipe_sup_{slug(now)}_{key}.json"
        a = {"id": path.stem, "severity": "RED", "kind": kind, "flag": "red-flag-failure", "active": True,
             "source": "audio_supervisor", "component": key, "opened_at": iso(now), "opened_unix": now,
             "reason": reason, "events": [{"at": iso(now), "note": reason}], "resolved_at": None, "duration_s": None,
             **(extra or {})}
        atomic_write(path, a)
        alog.parent.mkdir(parents=True, exist_ok=True)
        with open(alog, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": iso(now), "event": "RED", "id": a["id"], "path": str(path), "reason": reason}) + "\n")
        with open(notice, "a", encoding="utf-8") as f:
            f.write(f"RED FLAG (audio supervisor) {iso(now)}: {key}: {reason}\nActive alert: {path}\n")
        ep[key] = {"path": str(path), "opened": now, "healthy_since": None, "last_reason": reason, "last_write": now}
        log(f"RED {a['id']}: {reason}", now)
        return str(path)

    def healthy(self, key, now, how):
        ep = self.st.setdefault("episodes", {})
        e = ep.get(key)
        if not e:
            return None
        if e.get("healthy_since") is None:
            e["healthy_since"] = now
            return None
        if now - e["healthy_since"] < float(self.cfg["resolve_after_s"]):
            return None
        return self._resolve(key, now, how)

    def _resolve(self, key, now, how):
        ep = self.st.setdefault("episodes", {})
        e = ep.get(key)
        if not e:
            return None
        if e.get("healthy_since") is None:
            e["healthy_since"] = now
        _, resolved, alog, _ = self._paths()
        a = read_json(e["path"]) or {}
        a.update({"active": False, "resolved_at": iso(now), "resolved_unix": now,
                  "duration_s": round(e["healthy_since"] - e["opened"], 1), "resolved_how": how})
        dest = resolved / Path(e["path"]).name
        atomic_write(dest, a)
        try:
            Path(e["path"]).unlink()
        except OSError:
            pass
        with open(alog, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": iso(now), "event": "RESOLVED", "id": a.get("id"), "path": str(dest),
                                "duration_s": a["duration_s"], "how": how}) + "\n")
        log(f"RESOLVED {a.get('id')} after {a['duration_s']}s ({how})", now)
        del ep[key]
        self.st["jobs"].get(key, {}).pop("gave_up", None)
        return str(dest)

    def _maybe_resolve_after_call_end(self, now):
        """Close leftover PC-feed REDs once the call has been over long enough that a feed is not expected.

        These alerts only resolve on 'PC feed flowing again' while a call is live (the PC-side loop is
        skipped when idle), so without this they stay open from hang-up until the next call. A drop
        during a live call is unchanged: the flag stays RED. Job / venv alerts are not touched here
        because they can still resolve on their own evidence while idle.
        """
        ended = float(self.st.get("call_ended_at") or 0)
        grace = float(self.cfg.get("call_end_resolve_grace_s") or 90.0)
        if not ended or now - ended < grace:
            return []
        resolved = []
        ep = self.st.get("episodes") or {}
        for key in ("pc_mic", "pc_speaker"):
            if key in ep:
                dest = self._resolve(key, now, "call ended; feed not expected")
                if dest:
                    resolved.append(dest)
        return resolved

    # ---- one pass
    def tick(self, now=None):
        now = now if now is not None else self.clock()
        live, evidence = self.call_fn(now)
        if live:
            self.st.pop("call_ended_at", None)
            if self.call_since is None:
                self.call_since = now
                log(f"call live ({evidence}); active mode", now)
        else:
            if self.call_since is not None:
                log("call no longer live; idle mode", now)
                self.call_since = None
                self.st["call_ended_at"] = now
            else:
                self.st.setdefault("call_ended_at", now)
            self._maybe_resolve_after_call_end(now)
        out = {"at": iso(now), "call_live": live, "jobs": {}, "pc": {}, "actions": []}
        if self.guest_paused():
            out["paused"] = "GUEST_HERE"
            self._save(out)
            return out
        if not live or not getattr(self, "_venv_started", False):
            self._venv_started = True
            self.venv_maintenance(now)               # startup check, then every venv_recheck_s while idle
        procs = self.procs_fn()
        feeds = {f: self.feed_state(f, now) for f, pull in (("pc_mic", "pull_mic"), ("pc_speaker", "pull_speaker"))
                 if pull in self.specs}
        for name in self.specs:
            ok, reason, pids = self.health(name, procs, now)
            js = self.st["jobs"].setdefault(name, {})
            out["jobs"][name] = {"ok": ok, "reason": reason, "pids": pids}
            if ok:
                if js.get("backoff_step") and now - float(js.get("last_attempt") or 0) > float(self.cfg["backoff_reset_after_s"]):
                    js["backoff_step"] = 0
                if js.get("gave_up") and self.resolve_evidence(name, now):
                    js.pop("gave_up", None)
                    js.pop("gave_up_at", None)
                    js["restarts"], js["backoff_step"] = [], 0
                    log(f"{name}: healthy again; gave-up state cleared", now)
                if self.resolve_evidence(name, now):
                    self.healthy(name, now, "job healthy again")      # an alert may only resolve on real evidence
                else:
                    e = self.st.get("episodes", {}).get(name)
                    if e:
                        e["healthy_since"] = None
                continue
            if ok is None:
                continue
            if not live and not self.cfg.get("restart_idle_jobs", True):
                continue
            hung = reason.startswith("hung")
            if live:
                self.open_alert(name, "audio_job_drop", f"{name} {reason}; supervisor restarting it", now,
                                {"call_live": True, "call_evidence": evidence})
            elif name in self.st.get("episodes", {}):
                pass
            if not self.cfg.get("enabled", True):
                out["actions"].append({"job": name, "action": "observe_only"})
                continue
            up = self.specs[name].get("upstream")
            if js.get("gave_up") and up and self.upstream_flowing(up, now) \
                    and float(self.st.get("flow_since", {}).get(up) or 0) > float(js.get("gave_up_at") or 0):
                js.pop("gave_up", None)              # upstream (re)started flowing after we gave up: try again now
                js.pop("gave_up_at", None)
                js["restarts"], js["backoff_step"] = [], 0
                log(f"{name}: upstream {up} flowing again; gave-up state cleared, restarting", now)
            r = self.restart(name, reason, procs, now, kill_pids=pids if hung else ())
            if not r.get("quiet"):
                out["actions"].append({"job": name, **r})
            else:
                out["actions"].append({"job": name, "action": r["action"], "quiet": True})
            if r["action"] == "gave_up":
                msg = (f"{name} {reason}; supervisor gave up after {r.get('restarts_10min')} restarts in 10 min and will retry "
                       f"every {float(self.cfg['gave_up_retry_s']):.0f}s (cleared automatically when upstream flows or it recovers)")
                log(f"{name}: GAVE UP ({reason}); retry every {float(self.cfg['gave_up_retry_s']):.0f}s", now)
                self.open_alert(name, "audio_job_gave_up", msg, now, {"call_live": bool(live)})
            if r["action"] in ("started", "start_failed", "gave_up", "kill_failed", "duplicate_removed"):
                if r["action"] != "gave_up":
                    log(f"{name}: {reason} -> {r['action']} {r.get('pids', '')}", now)
                if not live and r["action"] == "started":
                    with open(self._paths()[2], "a", encoding="utf-8") as f:
                        f.write(json.dumps({"at": iso(now), "event": "INFO", "id": f"sup_idle_restart_{name}",
                                            "reason": f"{name} {reason}; restarted with no call live"}) + "\n")
                if r["action"] in ("start_failed", "kill_failed") and live:
                    self.open_alert(name, "audio_job_drop", f"{name} {reason}; restart {r['action']}", now)
        # PC side: only during a live call, after the call-start grace or once the feed has flowed this call
        for feed, fs in feeds.items():
            pull = "pull_mic" if feed == "pc_mic" else "pull_speaker"
            pst = self.st["pc"].setdefault(feed, {})
            out["pc"][feed] = fs
            if not live or fs["paused"] or out["jobs"][pull]["ok"] is not True:
                continue
            stall_limit = pc_stall_limit(self.cfg, feed)
            if not fs.get("fine_timestamp"):
                stall_limit = max(stall_limit, 8.0)   # 1 s status cadence: do not use the tight per-feed timeout
            if fs["stalled_s"] < stall_limit:
                # Real evidence only: frames seen moving, not a first observation with 0 frames after a supervisor restart.
                if fs["flow_age"] > max(2.0 if fs.get("fine_timestamp") else 8.0, stall_limit):
                    continue
                pst["flowed_this_call"] = self.call_since
                pst["stall_hits"] = 0
                # Keep recycled_at so a 0.2 s hitch after a successful resume cannot
                # immediately recycle again (00:01:37 / 00:02:20 / 00:02:42 MST, mic death spiral).
                if pst.get("recycled_at"):
                    pst["resumed_after_recycle"] = True
                self.healthy(feed, now, "PC feed flowing again")
                continue
            if pst.get("flowed_this_call") != self.call_since and now - self.call_since < float(self.cfg["call_start_grace_s"]):
                continue
            # Require two consecutive polls over the per-feed stall limit, unless the already-measured
            # stall is well past one poll (tests and true multi-second silences still fire on the first tick).
            # Mic is 3.0 s (10:05 AM 28 Nov: above 1.26 s tunnel spikes); speaker stays at 0.2 s.
            # A single 0.20–0.21 s sample on the mic path false-recycled every ~20 s at 00:01–00:03.
            pst["stall_hits"] = int(pst.get("stall_hits") or 0) + 1
            confirm = pst["stall_hits"] >= 2 or fs["stalled_s"] >= max(1.0, 2 * stall_limit)
            if not confirm:
                continue
            probe_due = now - float(pst.get("probe_at") or 0) >= float(self.cfg["tunnel_probe_every_s"])
            if probe_due or feed not in self.st.get("episodes", {}):
                pst["probe"] = self.probe_fn(feed)
                pst["probe_at"] = now
            pr = pst.get("probe") or {}
            where = ("tunnel unreachable" if pr.get("ok") is False and pr.get("code") in (None, 530, 1033)
                     else "PC host behind the tunnel not answering" if pr.get("ok") is False
                     else "connected but silent; recycling the box pull")
            why = (f"{feed} feed stalled {fs['stalled_s']:.2f}s during a live call "
                   f"(connected={fs['connected']}, host_state={fs['host_state']}, tunnel /healthz={pr.get('code')}: {where})")
            # Open the RED only when we actually recycle or send a start, not on a cooldown skip.
            will_recycle = (not pst.get("recycled_at")) or (now - float(pst.get("recycled_at")) > 60.0)
            will_start = (pst.get("recycled_at") and now - float(pst["recycled_at"]) >= float(self.cfg.get("pull_recycle_start_grace_s") or 5.0)
                          and not pst.get("resumed_after_recycle"))
            if will_recycle or will_start:
                self.open_alert(feed, "pc_feed_drop", why, now, {"call_live": True, "call_evidence": evidence})
            # Recycle the box pull first (GAP 2). A sealed start is only sent if frames do not resume
            # after pull_recycle_start_grace_s, so we do not race the watchdog the way 23:21 did.
            recycled_at = pst.get("recycled_at")
            grace = float(self.cfg.get("pull_recycle_start_grace_s") or 5.0)
            if not recycled_at or now - float(recycled_at) > 60.0:
                r = self.restart(pull, why, procs, now, kill_pids=out["jobs"][pull].get("pids") or ())
                pst["recycled_at"] = now
                pst["resumed_after_recycle"] = False
                out["actions"].append({"job": pull, "recycle_silent": True, **r})
                self.st.setdefault("recycled", {})[pull] = now
                try:
                    atomic_write(Path(self.cfg["shm"]) / "supervisor_recycled.json",
                                 {"at": now, "iso": iso(now), "job": pull, "reason": "connected-but-silent"})
                except OSError:
                    pass
                if r.get("action") in ("started", "already_running", "duplicate_removed", "backoff"):
                    log(f"{pull}: connected-but-silent {fs['stalled_s']:.2f}s -> {r.get('action')} {r.get('pids', '')}", now)
                # do not also send a sealed start in this tick
            elif now - float(recycled_at) >= grace and not pst.get("resumed_after_recycle"):
                req = self.pc_request(feed, why, now)
                out["actions"].append({"pc": feed, **req})
                ep = self.st["episodes"].get(feed)
                if ep is not None:
                    a = read_json(ep["path"]) or {}
                    a.setdefault("pc_requests", []).append({"at": iso(now), **req})
                    atomic_write(ep["path"], a)
        self._save(out)
        return out

    def _save(self, out):
        self.st["last"] = out
        try:
            atomic_write(self.state_path, self.st)
            atomic_write(Path(self.cfg["shm"]) / "audio_supervisor_status.json", out)
        except OSError:
            pass


def run(stop_file=STOP_FILE):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(STATE_DIR / "supervisor.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("audio_supervisor already running; exiting")
        return 0
    (STATE_DIR / "supervisor.pid").write_text(str(os.getpid()))
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
    sup = Supervisor()
    log(f"supervisor start pid {os.getpid()} enabled={sup.cfg.get('enabled')}")
    try:
        return _loop(sup, stop_file)
    finally:
        try:
            if (STATE_DIR / "supervisor.pid").read_text().strip() == str(os.getpid()):
                (STATE_DIR / "supervisor.pid").unlink()
        except OSError:
            pass


def _loop(sup, stop_file):
    while True:
        if Path(stop_file).exists():
            log("stop file seen; exiting")
            return 0
        t0 = time.time()
        try:
            out = sup.tick()
        except Exception as e:
            log(f"tick error: {type(e).__name__}: {e}")
            out = {"call_live": False}
        sup.cfg = load_config()
        period = float(sup.cfg["active_poll_s"] if out.get("call_live") else sup.cfg["idle_poll_s"])
        # wake early if a call starts while idle (cheap file check every 3 s)
        while time.time() - t0 < period:
            if Path(stop_file).exists():
                break
            time.sleep(min(3.0, period))
            if not out.get("call_live") and sup.call_fn(time.time())[0]:
                break


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "once", "status"])
    ap.add_argument("--stop-file", default=str(STOP_FILE))
    a = ap.parse_args(argv)
    if a.cmd == "run":
        return run(a.stop_file)
    if a.cmd == "once":
        print(json.dumps(Supervisor().tick(), indent=2, default=str))
        return 0
    print(json.dumps(read_json(Path(load_config()["shm"]) / "audio_supervisor_status.json") or {"status": "never ran"},
                     indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
