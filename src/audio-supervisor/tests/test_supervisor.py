"""Unit tests for audio_supervisor.py: fakes only (no real processes, no network, no audio)."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="supt-"))
os.environ["AUDIO_SUPERVISOR_STATE"] = str(TMP / "state")
os.environ["AUDIO_SUPERVISOR_LOGS"] = str(TMP / "logs")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audio_supervisor as A  # noqa: E402

PROCS = {
    "pull_mic": {"args": "python -B pc_hosted_pull.py run", "profile": None},
    "pull_speaker": {"args": "python -B pc_hosted_pull.py run", "profile": "speaker"},
    "asr_mic": {"args": "python -u stream_box.py --live-pcm --fan-host 127.0.0.1 --fan-port 18800", "profile": None},
    "asr_speaker": {"args": "python -u stream_box.py --live-pcm --fan-host 127.0.0.1 --fan-port 18801", "profile": None},
    "beats": {"args": "python -B beats_from_fan.py run --stop-file x", "profile": None},
    "watchdog": {"args": "python3 -B pipe_watchdog.py run --stop-file y", "profile": None},
}


class World:
    def __init__(self, name):
        self.root = TMP / name
        self.shm = self.root / "shm"
        self.shm.mkdir(parents=True)
        (self.root / "alerts").mkdir()
        self.now = 1_800_000_000.0
        self.next_pid = 1000
        self.procs = []
        self.started, self.stopped, self.published = [], [], []
        self.live = True
        self.frames = {"pc_mic": 0, "pc_speaker": 0}
        self.publish_fail = []
        for n in PROCS:
            self.spawn(n)
        cfg = A.load_config()
        cfg.update(alerts_dir=str(self.root / "alerts"), shm=str(self.shm), enabled=True)
        A.STATE_DIR = self.root / "state"
        A.GUEST_FILES = [self.root / "GUEST_HERE"]
        self.sup = A.Supervisor(cfg=cfg, procs_fn=lambda: list(self.procs), starter=self.start, stopper=self.stop,
                                publisher=self.publish, call_fn=lambda now: (self.live, "test"),
                                probe_fn=lambda feed: {"ok": True, "code": 200}, clock=lambda: self.now,
                                sleep=lambda s: None)
        self.sup.specs["beats"]["stop_files"] = [self.root / "BEATS_STOP"]
        self.sup.specs["watchdog"]["stop_files"] = [self.root / "WATCHDOG_STOP"]
        self.write_all()

    def spawn(self, name):
        self.next_pid += 1
        self.procs.append({"pid": self.next_pid, **PROCS[name], "_n": name})
        return self.next_pid

    def start(self, name):
        self.started.append(name)
        return self.spawn(name)

    def stop(self, pid):
        self.stopped.append(pid)
        self.procs = [p for p in self.procs if p["pid"] != pid]
        return True

    def kill(self, name):
        self.procs = [p for p in self.procs if p["_n"] != name]

    def publish(self, payload):
        if self.publish_fail:
            raise self.publish_fail.pop(0)
        self.published.append(payload)

    def write_all(self, flow=("pc_mic", "pc_speaker"), connected=True, words=True, beats=True, pull_t=True):
        for feed, fn in (("pc_mic", "pc_hosted_pull_status.json"), ("pc_speaker", "pc_hosted_pull_speaker_status.json")):
            if feed in flow:
                self.frames[feed] += 150
            if pull_t:
                (self.shm / fn).write_text(json.dumps({"t": self.now, "connected": connected, "frames": self.frames[feed],
                                                       "host_state": "ready", "reason": "active"}))
        for fn in ("words.jsonl", "words_iris.jsonl"):
            if words:
                p = self.shm / fn
                p.write_text("{}\n")
                os.utime(p, (self.now, self.now))
        if beats:
            (self.shm / "beats.json").write_text(json.dumps({"written": self.now, "beats": []}))

    def step(self, dt=3.0, **kw):
        self.now += dt
        self.write_all(**kw)
        return self.sup.tick(self.now)

    def active_alerts(self):
        return sorted(p.name for p in (self.root / "alerts" / "active").glob("audio_pipe_sup_*.json"))

    def resolved_alerts(self):
        d = self.root / "alerts" / "resolved"
        return sorted(p.name for p in d.glob("*.json")) if d.exists() else []


def run_healthy(w, n=4):
    for _ in range(n):
        w.step()


def test_healthy_no_action():
    w = World("healthy")
    for _ in range(20):
        o = w.step()
        assert o["actions"] == [], o["actions"]
    assert w.active_alerts() == [] and w.started == [] and w.published == []


def test_dead_asr_restarted_alert_then_resolved():
    w = World("dead_asr")
    run_healthy(w)
    w.kill("asr_mic")
    o = w.step()
    acts = [a for a in o["actions"] if a.get("job") == "asr_mic"]
    assert acts and acts[0]["action"] == "started", o
    assert w.started == ["asr_mic"]
    assert len(w.active_alerts()) == 1 and "asr_mic" in w.active_alerts()[0]
    for _ in range(40):          # grace 90 s then healthy 15 s
        w.step()
    assert w.active_alerts() == [] and len(w.resolved_alerts()) == 1
    assert w.started == ["asr_mic"]          # restarted exactly once


def test_duplicate_guard_fresh_scan():
    w = World("dup_guard")
    run_healthy(w)
    w.kill("pull_speaker")
    first = True
    real = w.sup.procs_fn

    def scan():           # the job is missing on the first scan, back (someone else started it) on the fresh scan
        nonlocal first
        if first:
            first = False
            return real()
        if not any(p["_n"] == "pull_speaker" for p in w.procs):
            w.spawn("pull_speaker")
        return real()
    w.sup.procs_fn = scan
    o = w.step()
    a = [x for x in o["actions"] if x.get("job") == "pull_speaker"][0]
    assert a["action"] == "already_running" and w.started == [], a


def test_racing_starter_duplicate_removed():
    w = World("race")
    run_healthy(w)
    w.kill("asr_speaker")
    orig = w.start

    def start_twice(name):
        w.spawn(name)              # a racer starts one too
        return orig(name)
    w.sup.starter = start_twice
    o = w.step()
    a = [x for x in o["actions"] if x.get("job") == "asr_speaker"][0]
    assert a["action"] == "duplicate_removed" and len(a["pids"]) == 1, a
    assert sum(1 for p in w.procs if p["_n"] == "asr_speaker") == 1


def test_backoff_and_give_up():
    w = World("backoff")
    run_healthy(w)
    w.sup.starter = lambda name: (w.started.append(name), None)[1]    # start never stays up
    w.kill("pull_mic")
    actions = []
    for _ in range(120):     # 6 minutes
        o = w.step(flow=())
        actions += [x["action"] for x in o["actions"] if x.get("job") == "pull_mic"]
    starts = w.started.count("pull_mic")
    assert starts == 6, (starts, actions[:20])          # 0,5,10,20,40,80 s then cap 6 per 10 min
    assert "gave_up" in actions and "backoff" in actions
    assert any("pull_mic" in a for a in w.active_alerts())


def test_hung_pull_killed_then_restarted():
    w = World("hung_pull")
    run_healthy(w)
    old = [p["pid"] for p in w.procs if p["_n"] == "pull_mic"]
    for _ in range(4):                       # mic status frozen 12 s while connected
        w.now += 3
        (w.shm / "pc_hosted_pull_speaker_status.json").write_text(json.dumps(
            {"t": w.now, "connected": True, "frames": w.frames["pc_speaker"] + 1, "host_state": "ready"}))
        o = w.sup.tick(w.now)
    assert w.stopped == old and w.started == ["pull_mic"], (w.stopped, w.started)


def test_disconnected_quiet_pull_not_killed():
    w = World("disc_pull")
    run_healthy(w)
    (w.shm / "pc_hosted_pull_status.json").write_text(json.dumps({"t": w.now, "connected": False, "frames": 5}))
    w.live = False
    for _ in range(15):                      # 45 s of a quiet mic file while the mic pull backs off
        w.now += 3
        (w.shm / "pc_hosted_pull_speaker_status.json").write_text(json.dumps({"t": w.now, "connected": True, "frames": 1}))
        w.sup.tick(w.now)
    assert w.stopped == [] and w.started == []


def test_asr_stall_detected_only_while_frames_flow():
    w = World("asr_stall")
    run_healthy(w)
    for _ in range(12):     # silence on the line: frames flow, words keep coming (empty finals) -> nothing
        w.step()
    assert w.started == []
    for _ in range(12):     # no frames at all (PC side down): words stop; must not blame the recognizer
        w.step(flow=(), words=False)
    assert "asr_mic" not in w.started and "asr_speaker" not in w.started
    for _ in range(15):     # frames back, recognizer frozen -> hung after words_stall_s
        w.step(words=False)
    assert "asr_mic" in w.started and "asr_speaker" in w.started, w.started


def test_pc_stall_request_rate_limited_and_resolved():
    w = World("pc_stall")
    run_healthy(w, 20)
    for _ in range(5):             # 15 s with no mic frames, pull alive and connected
        o = w.step(flow=("pc_speaker",))
    assert len(w.published) == 1 and w.published[0]["cmd"] == "start", w.published
    assert any("pc_mic" in a for a in w.active_alerts())
    for _ in range(10):            # 30 s more: min interval 60 s holds further sends
        w.step(flow=("pc_speaker",))
    assert len(w.published) == 1
    for _ in range(10):            # 30 s more (60 s since first send) -> one more
        w.step(flow=("pc_speaker",))
    assert len(w.published) == 2
    for _ in range(8):
        w.step()
    assert w.active_alerts() == [] and len(w.resolved_alerts()) == 1
    a = json.loads((w.root / "alerts" / "resolved" / w.resolved_alerts()[0]).read_text())
    assert len(a["pc_requests"]) >= 2 and a["resolved_how"] == "PC feed flowing again"


def test_call_start_grace():
    w = World("grace")
    w.live = False
    run_healthy(w)
    for _ in range(10):            # idle, PC not streaming (helper waiting for call start)
        w.step(flow=())
    w.live = True
    for _ in range(10):            # 30 s into a call, PC not streaming yet: call-start path owns this window
        w.step(flow=())
    assert w.published == [] and w.active_alerts() == []
    for _ in range(8):
        w.step(flow=())
    assert len(w.published) == 1


def test_guest_pause_suspends():
    w = World("guest")
    (w.root / "GUEST_HERE").write_text("")
    w.kill("asr_mic")
    for _ in range(10):
        o = w.step(flow=())
    assert o.get("paused") == "GUEST_HERE" and w.started == [] and w.published == [] and w.active_alerts() == []


def test_idle_restart_no_red():
    w = World("idle")
    w.live = False
    run_healthy(w)
    w.kill("asr_speaker")
    w.step()
    assert w.started == ["asr_speaker"] and w.active_alerts() == []
    log = (w.root / "alerts" / "alerts.log").read_text()
    assert "INFO" in log


def test_publish_retry_and_429():
    w = World("retry")
    run_healthy(w, 20)

    class E(Exception):
        pass
    w.publish_fail = [TimeoutError(), E()]
    r = w.sup.pc_request("pc_mic", "test", w.now)
    assert r["sent"] and r["attempts"] == 3, r
    w.now += 61
    e429 = E()
    e429.code = 429
    w.publish_fail = [e429, E()]
    r = w.sup.pc_request("pc_mic", "test", w.now)
    assert not r["sent"] and "429" in r["error"] and len(w.publish_fail) == 1, r


def test_stop_file_respected():
    w = World("stopfile")
    run_healthy(w)
    (w.root / "BEATS_STOP").write_text("")
    w.kill("beats")
    o = w.step()
    a = [x for x in o["actions"] if x.get("job") == "beats"][0]
    assert a["action"] == "held_by_stop_file" and w.started == []


def test_observe_only():
    w = World("observe")
    run_healthy(w)
    w.sup.cfg["enabled"] = False
    w.kill("asr_mic")
    w.step()
    assert w.started == [] and len(w.active_alerts()) == 1


if __name__ == "__main__":
    fails = 0
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            t = time.time()
            try:
                f()
                print(f"PASS {k} ({(time.time()-t)*1000:.0f} ms)")
            except AssertionError as e:
                fails += 1
                print(f"FAIL {k}: {e}")
    print("failures:", fails)
    sys.exit(1 if fails else 0)
