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
        self.venv_bad = {}                 # key -> detail; empty = every interpreter imports its modules
        self.venv_rebuilds = []
        for n in PROCS:
            self.spawn(n)
        cfg = A.load_config()
        cfg.update(alerts_dir=str(self.root / "alerts"), shm=str(self.shm), enabled=True,
                   pc_stall_s=0.2, pc_stall_s_by_feed={"pc_mic": 3.0, "pc_speaker": 0.2})
        A.STATE_DIR = self.root / "state"
        A.GUEST_FILES = [self.root / "GUEST_HERE"]
        self.sup = A.Supervisor(cfg=cfg, procs_fn=lambda: list(self.procs), starter=self.start, stopper=self.stop,
                                publisher=self.publish, call_fn=lambda now: (self.live, "test"),
                                probe_fn=lambda feed: {"ok": True, "code": 200}, clock=lambda: self.now,
                                sleep=lambda s: None,
                                venv_check_fn=lambda key: (key not in self.venv_bad, self.venv_bad.get(key, "ok")),
                                venv_rebuild_fn=lambda key: self.venv_rebuilds.append(key) or None)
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
                                                       "host_state": "ready", "reason": "active",
                                                       "last_frame_t": self.now if feed in flow else self.now - 60}))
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
    for _ in range(4):                       # mic status frozen 12 s while connected; speaker keeps a fresh last_frame_t
        w.now += 3
        w.frames["pc_speaker"] += 150
        (w.shm / "pc_hosted_pull_speaker_status.json").write_text(json.dumps(
            {"t": w.now, "connected": True, "frames": w.frames["pc_speaker"], "host_state": "ready",
             "last_frame_t": w.now}))
        (w.shm / "beats.json").write_text(json.dumps({"written": w.now, "beats": []}))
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


def test_pc_stall_recycles_pull_before_sealed_start():
    w = World("pc_stall")
    run_healthy(w, 20)
    # write_all sets last_frame_t to now-60 when a feed is not flowing, which is past both
    # the 3.0 s mic limit and the first-poll override (2 x limit). Speaker keeps flowing.
    o = w.step(dt=3.0, flow=("pc_speaker",))
    rec = [a for a in o["actions"] if a.get("recycle_silent")]
    assert rec and rec[0]["action"] == "started" and rec[0].get("job") == "pull_mic", o["actions"]
    assert w.started[-1] == "pull_mic" and w.published == [], (w.started, w.published)
    assert any("pc_mic" in a for a in w.active_alerts())
    # within recycle grace (5 s) still no sealed start
    o = w.step(dt=3.0, flow=("pc_speaker",))
    assert w.published == []
    # after grace, one sealed start; min interval then holds
    o = w.step(dt=3.0, flow=("pc_speaker",))
    assert len(w.published) == 1 and w.published[0]["cmd"] == "start", w.published
    for _ in range(10):
        w.step(dt=3.0, flow=("pc_speaker",))
    assert len(w.published) == 1
    # more than 60 s after the first recycle: recycle again (do not send immediately), then start after grace
    w.now += 61
    o = w.step(dt=0, flow=("pc_speaker",))
    assert any(a.get("recycle_silent") for a in o["actions"]) and len(w.published) == 1, o["actions"]
    w.step(dt=3.0, flow=("pc_speaker",))
    w.step(dt=3.0, flow=("pc_speaker",))
    assert len(w.published) == 2
    for _ in range(8):
        w.step()
    assert w.active_alerts() == [] and len(w.resolved_alerts()) == 1
    a = json.loads((w.root / "alerts" / "resolved" / w.resolved_alerts()[0]).read_text())
    assert a["resolved_how"] == "PC feed flowing again"

def test_recycle_cooldown_after_resume():
    """A 0.2 s hitch after a successful recycle must not immediately recycle again."""
    w = World("cooldown")
    run_healthy(w, 20)
    o = w.step(dt=3.0, flow=("pc_speaker",))
    assert any(a.get("recycle_silent") and a.get("job")=="pull_mic" for a in o["actions"]), o["actions"]
    first = list(w.started)
    # resume, then stall again 12 s later (well under the 60 s cooldown)
    w.step()
    for _ in range(4):
        o = w.step(dt=3.0, flow=("pc_speaker",))
    assert w.started == first, (w.started, first)
    # after 60 s the cooldown expires and a still-silent feed may be recycled again
    w.now += 61
    o = w.step(dt=0, flow=("pc_speaker",))
    assert any(a.get("recycle_silent") and a.get("job")=="pull_mic" for a in o["actions"]), o["actions"]


def test_single_subsecond_hitch_does_not_recycle():
    """Speaker stays at 0.2 s: one 0.21 s hitch does not recycle; two consecutive polls do."""
    w = World("hitch")
    run_healthy(w, 8)
    def write(mic_lag, spk_lag):
        w.frames["pc_mic"] += 12
        w.frames["pc_speaker"] += 12
        (w.shm / "pc_hosted_pull_status.json").write_text(json.dumps({
            "t": w.now, "connected": True, "frames": w.frames["pc_mic"], "host_state": "ready",
            "reason": "active", "last_frame_t": w.now - mic_lag}))
        (w.shm / "pc_hosted_pull_speaker_status.json").write_text(json.dumps({
            "t": w.now, "connected": True, "frames": w.frames["pc_speaker"], "host_state": "ready",
            "reason": "active", "last_frame_t": w.now - spk_lag}))
    # one 0.21 s hitch on the speaker path (mic keeps flowing)
    w.now += 0.25
    write(0.0, 0.21)
    o = w.sup.tick(w.now)
    assert o["actions"] == [] and w.started == [], o["actions"]
    # a second consecutive 0.21 s sample does recycle the speaker pull
    w.now += 0.25
    write(0.0, 0.21)
    o = w.sup.tick(w.now)
    assert any(a.get("recycle_silent") and a.get("job") == "pull_speaker" for a in o["actions"]), o["actions"]
    assert not any(a.get("job") == "pull_mic" for a in o["actions"])


def test_mic_stall_threshold_is_three_seconds():
    """Mic stall is 3.0 s. A 2.9 s spike (above the 1.26 s tunnel hitch) must not recycle, even twice."""
    w = World("mic_stall")
    run_healthy(w, 8)

    def write(mic_lag, spk_lag=0.0):
        w.frames["pc_speaker"] += 12
        (w.shm / "pc_hosted_pull_status.json").write_text(json.dumps({
            "t": w.now, "connected": True, "frames": w.frames["pc_mic"], "host_state": "ready",
            "reason": "active", "last_frame_t": w.now - mic_lag}))
        (w.shm / "pc_hosted_pull_speaker_status.json").write_text(json.dumps({
            "t": w.now, "connected": True, "frames": w.frames["pc_speaker"], "host_state": "ready",
            "reason": "active", "last_frame_t": w.now - spk_lag}))

    # two consecutive 2.9 s mic stalls: under the 3.0 s limit
    for _ in range(2):
        w.now += 0.25
        write(2.9)
        o = w.sup.tick(w.now)
        assert o["actions"] == [] and w.started == [], o["actions"]
    # one 3.1 s sample: over the limit but needs two polls (3.1 < 2 x 3.0)
    w.now += 0.25
    write(3.1)
    o = w.sup.tick(w.now)
    assert o["actions"] == [] and w.started == [], o["actions"]
    # second consecutive 3.1 s sample recycles mic only
    w.now += 0.25
    write(3.1)
    o = w.sup.tick(w.now)
    assert any(a.get("recycle_silent") and a.get("job") == "pull_mic" for a in o["actions"]), o["actions"]
    assert not any(a.get("job") == "pull_speaker" for a in o["actions"])


def test_config_mic_stall_is_relaxed():
    cfg = A.load_config()
    assert A.pc_stall_limit(cfg, "pc_mic") == 3.0
    assert A.pc_stall_limit(cfg, "pc_speaker") == 0.2
    assert float(cfg["pc_stall_s"]) == 0.2
    assert cfg["pc_stall_s_by_feed"]["pc_mic"] == 3.0
    assert cfg["pc_stall_s_by_feed"]["pc_speaker"] == 0.2
    # fallback when a feed is omitted
    assert A.pc_stall_limit({"pc_stall_s": 0.2, "pc_stall_s_by_feed": {"pc_mic": 3.0}}, "pc_speaker") == 0.2

def test_legacy_status_without_last_frame_t_does_not_false_recycle():
    w = World("legacy")
    run_healthy(w)
    # rewrite status without last_frame_t; frames still increment
    for _ in range(10):
        w.now += 3.0
        w.frames["pc_mic"] += 150
        w.frames["pc_speaker"] += 150
        for feed, fn in (("pc_mic", "pc_hosted_pull_status.json"), ("pc_speaker", "pc_hosted_pull_speaker_status.json")):
            (w.shm / fn).write_text(json.dumps({"t": w.now, "connected": True, "frames": w.frames[feed],
                                                "host_state": "ready", "reason": "active"}))
        (w.shm / "beats.json").write_text(json.dumps({"written": w.now, "beats": []}))
        for fn in ("words.jsonl", "words_iris.jsonl"):
            path = w.shm / fn
            path.write_text("{}" + chr(10))
            import os as _os
            _os.utime(path, (w.now, w.now))
        o = w.sup.tick(w.now)
        assert o["actions"] == [], o["actions"]


def test_jobs_use_venv_keep_never_system_python():
    specs = A.job_specs(A.load_config())
    for name in ("pull_mic", "pull_speaker"):
        assert specs[name]["start"]["argv"][0].endswith("/audio-enrich/venv-keep/bin/python"), specs[name]["start"]["argv"]
    for name in ("asr_mic", "asr_speaker"):
        assert specs[name]["start"]["argv"][0].endswith("/word-asr-stream-box/venv-keep/bin/python"), specs[name]["start"]["argv"]
    for sp in specs.values():
        argv = sp["start"].get("argv") or []
        assert not argv or argv[0] != sys.executable and "/usr/bin/python" not in argv[0] and ".venv" not in argv[0]


def test_broken_venv_blocks_start_alerts_once_rebuilds_once_no_loop():
    w = World("venv_broken")
    run_healthy(w)
    w.venv_bad["enrich"] = "import failed: websockets:ModuleNotFoundError"
    w.kill("pull_mic")
    w.sup.venv["enrich"]["at"] = 0.0
    lines0 = len(Path(A.LOG_DIR / "supervisor.log").read_text().splitlines()) if (A.LOG_DIR / "supervisor.log").exists() else 0
    for _ in range(60):                      # 3 minutes of ticks while the interpreter is broken
        o = w.step()
    assert w.started == [], w.started                       # NEVER started on a broken interpreter / system python
    assert w.venv_rebuilds == ["enrich"], w.venv_rebuilds   # one rebuild, not one per tick
    assert [a for a in w.active_alerts() if "venv_enrich" in a], w.active_alerts()
    assert sum(1 for a in w.active_alerts() if "venv_enrich" in a) == 1
    assert w.sup.st["jobs"]["pull_mic"].get("restarts", []) == [] and not w.sup.st["jobs"]["pull_mic"].get("gave_up")
    log_lines = Path(A.LOG_DIR / "supervisor.log").read_text().splitlines()[lines0:]
    assert len([l for l in log_lines if "venv enrich" in l]) <= 2, log_lines     # alert + rebuild start, not per tick
    # rebuild finishes: interpreter healthy again -> alert resolved on the real check, job started
    w.venv_bad.clear()
    w.sup.venv["enrich"]["at"] = 0.0
    for _ in range(10):
        w.step()
    assert w.started and w.started[0] == "pull_mic", w.started
    assert not [a for a in w.active_alerts() if "venv_enrich" in a], w.active_alerts()


def test_startup_venv_check_raises_alert_for_broken_interpreter_before_any_job_needs_it():
    w = World("venv_startup")
    w.venv_bad["asr"] = "/x/venv-keep/bin/python missing"
    w.step()
    assert w.venv_rebuilds == ["asr"] and any("venv_asr" in a for a in w.active_alerts()), (w.venv_rebuilds, w.active_alerts())


def test_gave_up_logs_once_backs_off_and_retries_every_10_minutes():
    w = World("gave_up_quiet")
    run_healthy(w)
    w.sup.starter = lambda name: (w.started.append(name), None)[1]    # start never stays up
    w.kill("pull_mic")
    for _ in range(80):                                              # ~4 min: all 6 restarts used, then gave up
        w.step()
    n_start = w.started.count("pull_mic")
    assert n_start == 6 and w.sup.st["jobs"]["pull_mic"].get("gave_up"), n_start
    lines0 = len((A.LOG_DIR / "supervisor.log").read_text().splitlines())
    acts = []
    for _ in range(600):                                             # 600 ticks x 0.25 s... use 3 s steps = 30 min of ticks
        o = w.step()
        acts += [a["action"] for a in o["actions"] if a.get("job") == "pull_mic"]
    new = (A.LOG_DIR / "supervisor.log").read_text().splitlines()[lines0:]
    gave_lines = [l for l in new if "pull_mic" in l]
    # 30 min = ~3 retry windows; each retry is 1 start + 1 gave-up retry line, never one line per tick
    assert len(gave_lines) <= 10, (len(gave_lines), gave_lines[:6])
    assert 2 <= w.started.count("pull_mic") - n_start <= 4, w.started.count("pull_mic") - n_start
    assert "gave_up" not in acts or acts.count("gave_up") <= 0, acts.count("gave_up")
    assert sum(1 for a in w.active_alerts() if "pull_mic" in a) == 1


def test_gave_up_cleared_when_job_healthy_again():
    w = World("gave_up_clear")
    run_healthy(w)
    w.sup.starter = lambda name: (w.started.append(name), None)[1]
    w.kill("pull_mic")
    for _ in range(80):
        w.step()
    assert w.sup.st["jobs"]["pull_mic"].get("gave_up")
    w.spawn("pull_mic")                         # someone brought it back
    for _ in range(12):
        w.step()
    assert not w.sup.st["jobs"]["pull_mic"].get("gave_up"), w.sup.st["jobs"]["pull_mic"]


def test_gave_up_asr_cleared_when_upstream_starts_flowing():
    w = World("gave_up_up")
    run_healthy(w)
    w.sup.starter = lambda name: (w.started.append(name), None)[1]
    w.kill("asr_mic")
    for _ in range(80):
        w.step()
    js = w.sup.st["jobs"]["asr_mic"]
    assert js.get("gave_up"), js
    # upstream stops, then starts flowing again after we gave up
    for _ in range(5):
        w.step(flow=())
    for _ in range(4):
        w.step()
    assert not w.sup.st["jobs"]["asr_mic"].get("gave_up") or w.started.count("asr_mic") > 6, w.sup.st["jobs"]["asr_mic"]


def test_supervisor_restart_does_not_resolve_alerts_without_real_evidence():
    w = World("restart_hygiene")
    run_healthy(w)
    w.kill("asr_mic")
    w.step()                                       # RED for asr_mic opened, job restarted
    assert len(w.active_alerts()) == 1
    # simulate a supervisor restart: in-memory flow history gone, nothing flowing (no call audio), 0 frames
    w.sup.frames.clear()
    w.sup.flow_ok_t.clear()
    w.frames["pc_mic"] = w.frames["pc_speaker"] = 0
    w.live = False                                 # no call: pulls connected, ASR alive, but NO frames and no words
    for _ in range(40):                            # 2 min
        w.step(flow=(), words=False)
    assert len(w.active_alerts()) == 1 and w.resolved_alerts() == [], (w.active_alerts(), w.resolved_alerts())
    # real evidence: frames move and fresh words arrive -> resolves after resolve_after_s of it
    w.live = True
    for _ in range(12):
        w.step()
    assert w.active_alerts() == [] and len(w.resolved_alerts()) == 1, (w.active_alerts(), w.resolved_alerts())


def test_pc_feed_alert_not_resolved_by_first_observation_with_zero_frames():
    w = World("pc_hygiene")
    run_healthy(w, 20)
    w.step(dt=3.0, flow=("pc_speaker",))          # mic stall -> RED
    assert any("pc_mic" in a for a in w.active_alerts()), w.active_alerts()
    w.sup.frames.clear()
    w.sup.flow_ok_t.clear()
    w.frames["pc_mic"] = 0
    for _ in range(8):                              # restart: mic reports connected, frames 0, no last_frame_t freshness
        w.now += 3.0
        w.frames["pc_speaker"] += 150
        (w.shm / "pc_hosted_pull_status.json").write_text(json.dumps({"t": w.now, "connected": True, "frames": 0,
                                                                      "host_state": "ready", "reason": "active", "last_frame_t": None}))
        (w.shm / "pc_hosted_pull_speaker_status.json").write_text(json.dumps({"t": w.now, "connected": True, "frames": w.frames["pc_speaker"],
                                                                              "host_state": "ready", "reason": "active", "last_frame_t": w.now}))
        for fn in ("words.jsonl", "words_iris.jsonl"):
            (w.shm / fn).write_text("{}\n")
        (w.shm / "beats.json").write_text(json.dumps({"written": w.now, "beats": []}))
        w.sup.tick(w.now)
    assert any("pc_mic" in a for a in w.active_alerts()), "resolved without real frames"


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


def _resolved_how(w):
    return [json.loads((w.root / "alerts" / "resolved" / n).read_text())["resolved_how"] for n in w.resolved_alerts()]


def test_hangup_pc_flags_resolve_after_call_end_grace():
    """Flags opened as the call ends stay RED during the grace window, then auto-resolve."""
    w = World("hangup_resolve")
    w.sup.cfg["call_end_resolve_grace_s"] = 90.0
    run_healthy(w, 20)
    o = w.step(dt=3.0, flow=("pc_speaker",))
    assert any("pc_mic" in a for a in w.active_alerts()), o
    w.live = False
    w.step(dt=1.0, flow=())
    assert w.active_alerts(), "flag must stay open at hang-up"
    w.step(dt=89.0, flow=())
    assert w.active_alerts(), "flag must stay open during the 90 s grace"
    w.step(dt=1.0, flow=())
    assert w.active_alerts() == [], w.active_alerts()
    assert _resolved_how(w) == ["call ended; feed not expected"]
    log = (w.root / "alerts" / "alerts.log").read_text()
    evs = [json.loads(line) for line in log.splitlines() if line.strip()]
    resolved = [e for e in evs if e.get("event") == "RESOLVED"]
    assert resolved and resolved[-1]["how"] == "call ended; feed not expected", resolved


def test_live_call_drop_does_not_auto_resolve_after_grace():
    """A real drop during a live call stays RED past the hang-up grace; it still resolves on feed resume."""
    w = World("live_drop_stays")
    w.sup.cfg["call_end_resolve_grace_s"] = 90.0
    run_healthy(w, 20)
    w.step(dt=3.0, flow=("pc_speaker",))
    assert any("pc_mic" in a for a in w.active_alerts())
    for _ in range(4):
        w.step(dt=30.0, flow=("pc_speaker",))   # 120 s still live, feed still down
    assert any("pc_mic" in a for a in w.active_alerts()), "live-call drop must stay RED"
    assert "call ended; feed not expected" not in _resolved_how(w)
    for _ in range(8):
        w.step()                                 # feed flowing; resolve_after_s = 15 s
    assert w.active_alerts() == []
    assert "PC feed flowing again" in _resolved_how(w)


def test_new_call_during_grace_cancels_auto_resolve():
    """If a call comes back during the grace window, hang-up auto-resolve does not fire."""
    w = World("grace_cancel")
    w.sup.cfg["call_end_resolve_grace_s"] = 90.0
    run_healthy(w, 20)
    w.step(dt=3.0, flow=("pc_speaker",))
    assert w.active_alerts()
    w.live = False
    w.step(dt=60.0, flow=())
    assert w.active_alerts()
    w.live = True
    w.step(dt=40.0, flow=("pc_speaker",))        # would be past 90 s from hang-up, but a call is live
    assert "call ended; feed not expected" not in _resolved_how(w)
    # still a live call: the leftover flag may resolve on flowing evidence, never on 'call ended'
    for _ in range(8):
        w.step()
    assert "call ended; feed not expected" not in _resolved_how(w)


def test_idle_start_resolves_leftover_pc_flags_after_grace():
    """A supervisor that comes up already idle still closes leftover hang-up flags after the grace."""
    w = World("idle_leftover")
    w.live = False
    w.sup.cfg["call_end_resolve_grace_s"] = 90.0
    w.sup.open_alert("pc_mic", "pc_feed_drop", "leftover hang-up flag", w.now, {"call_live": True})
    w.sup.open_alert("pc_speaker", "pc_feed_drop", "leftover hang-up flag", w.now, {"call_live": True})
    assert len(w.active_alerts()) == 2
    w.step(dt=0.0, flow=())          # first idle tick starts the call-ended timer
    w.step(dt=89.0, flow=())
    assert len(w.active_alerts()) == 2
    w.step(dt=2.0, flow=())
    assert w.active_alerts() == []
    assert _resolved_how(w) == ["call ended; feed not expected", "call ended; feed not expected"]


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
