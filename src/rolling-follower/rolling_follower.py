#!/usr/bin/env python3
"""Mid-call rolling-summary follower.

Tails the same voice-monitor live-capture the epicenter daemon reads
(/workspace/voice-monitor/live-capture/day-YYYY-MM-DD.jsonl, read-only).
Does NOT edit the epicenter daemon or core/epicenter.py. Every ~10 spoken
items (relay or reply) it writes a turns file and runs
`ai-memory/rolling_layers.py update --turns-file` under the shared
warm/rolling/.layers.lock so this never writes hot/ at the same time as
close-out (build_digest.py). At call end it stops writing and leaves the
final official update to close-out.

No model, no API, no network. Logs ids and counts only — never request or
reply text, passes, or tokens.

Usage: rolling_follower.py run | start | stop | status | once | replay
  replay --capture FILE --call <call8> --state-dir D --out-dir O
         [--from-time '2026-11-27 20:09:00'] [--every 10]
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = next(d for d in HERE.parents if (d / "paths.py").is_file() and (d / "ai-memory").is_dir())
TZ = ZoneInfo("America/Phoenix")
AGENT = "4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82"
EPIC_STATE = ROOT / "jobs" / "epicenter-daemon" / "state"
LAYERS = ROOT / "ai-memory" / "rolling_layers.py"
HOT = ROOT / "ai-memory" / "hot"
CFG = ROOT / "config" / "perception_window.json"


def cfg():
    every = 10
    if CFG.exists():
        try:
            every = int(json.loads(CFG.read_text()).get("exchange_every", 10))
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            pass
    voice = os.environ.get("RFOLLOW_VOICE_DIRS") or ":".join([
        f"/home/box/agent-data/agents/{AGENT}/voice-calls",
        f"/home/box/sand-data/agents/{AGENT}/voice-calls"])
    return {
        "capture": Path(os.environ.get("RFOLLOW_CAPTURE_DIR", "/workspace/voice-monitor/live-capture")),
        "state": Path(os.environ.get("RFOLLOW_STATE_DIR", HERE / "state")),
        "logs": Path(os.environ.get("RFOLLOW_LOG_DIR", HERE / "logs")),
        "layers_state": Path(os.environ.get("RFOLLOW_LAYERS_STATE", ROOT / "ai-memory" / "warm" / "rolling")),
        "layers_out": Path(os.environ.get("RFOLLOW_LAYERS_OUT", HOT)),
        "voice": [Path(x) for x in voice.split(":") if x],
        "poll": float(os.environ.get("RFOLLOW_POLL", "2")),
        "every": int(os.environ.get("RFOLLOW_EVERY", str(every))),
        "gap_s": float(os.environ.get("RFOLLOW_GAP_S", str(45 * 60))),
    }


def now_label():
    return datetime.now(TZ).strftime("%Y-%m-%d %-I:%M:%S %p MST")


def parse_time(s):
    try:
        return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ).timestamp()
    except Exception:  # noqa: BLE001
        return None


def stamp_of(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%-I:%M:%S %p")


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


class Follower:
    def __init__(self, c, is_replay=False):
        self.c = c
        self.is_replay = is_replay
        self.dirty = False
        self.st = read_json(c["state"] / "state.json") or {
            "file": None, "offset": 0, "seen": [], "seg": None, "last_closed": None, "updates": []
        }
        self.st.setdefault("seen", [])
        self.log_path = c["logs"] / "follower.log"

    def log(self, msg):
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        line = f"{now_label()} {msg}\n"
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(line)

    def save(self):
        if self.dirty or self.is_replay:
            atomic_json(self.c["state"] / "state.json", self.st)
            self.dirty = False

    def day_names(self):
        return sorted(p.name for p in self.c["capture"].glob("day-*.jsonl"))

    def read_new(self):
        names = self.day_names()
        if not names:
            return [], False
        first = self.st.get("file") is None
        if first:
            self.st["file"], self.st["offset"] = names[-1], 0
            self.dirty = True
        out = []
        while True:
            cur = self.st["file"]
            path = self.c["capture"] / cur
            if not path.is_file():
                later = [n for n in names if n > cur]
                if not later:
                    break
                self.st["file"], self.st["offset"] = later[0], 0
                self.dirty = True
                continue
            with path.open("r", encoding="utf-8") as f:
                f.seek(self.st.get("offset") or 0)
                while True:
                    line = f.readline()
                    if not line:
                        break
                    self.st["offset"] = f.tell()
                    self.dirty = True
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
            later = [n for n in names if n > cur]
            if not later:
                break
            self.st["file"], self.st["offset"] = later[0], 0
            self.dirty = True
        return out, first

    # ----- call id (read-only peers; never writes the daemon's files) -----
    def cid(self):
        seg = self.st.get("seg") or {}
        if seg.get("call8") and re.fullmatch(r"[0-9a-f]{8}", seg["call8"]):
            return seg["call8"]
        return None

    def resolve_call8(self, seg):
        """Prefer the daemon's published id, then a matching voice-calls file, then a reconciled row."""
        if seg.get("call8"):
            return seg["call8"]
        o = read_json(EPIC_STATE / "call_id.json") or {}
        c8 = str(o.get("call8") or "")
        if re.fullmatch(r"[0-9a-f]{8}", c8):
            return c8
        ds = read_json(EPIC_STATE / "state.json") or {}
        dseg = ds.get("seg") or {}
        if dseg.get("call8") and re.fullmatch(r"[0-9a-f]{8}", str(dseg["call8"])):
            return dseg["call8"]
        try:
            head = (HOT / "epicenter.md").read_text(encoding="utf-8", errors="replace").splitlines()[:3]
            for ln in head:
                m = re.search(r"\bcall ([0-9a-f]{8})\b", ln)
                st = "live" in ln or "open" in ln
                if m and st:
                    return m.group(1)
        except OSError:
            pass
        return self.lookup_call8(seg)

    def lookup_call8(self, seg, need_ended=False):
        first = seg.get("first_ts") or 0
        last = seg.get("end_ts") or seg.get("last_ts") or time.time()
        best = None
        for d in self.c["voice"]:
            if not d.is_dir():
                continue
            for p in d.glob("call-*.json"):
                try:
                    j = read_json(p) or {}
                    s = float(j.get("startedAtMs") or 0) / 1000
                    e = float(j.get("endedAtMs") or 0) / 1000
                except (TypeError, ValueError):
                    continue
                if s and abs(s - first) > 180 and not (s <= first + 120 and (not e or e >= first)):
                    continue
                if need_ended and not e:
                    continue
                if e and abs(e - last) > 180 and need_ended:
                    continue
                cid = str(j.get("callId") or p.name)
                cid = cid[5:] if cid.startswith("call-") else cid
                if re.fullmatch(r"[0-9a-f]{8}", cid[:8]):
                    score = abs((e or last) - last) + abs(s - first)
                    if best is None or score < best[0]:
                        best = (score, cid[:8])
        return best[1] if best else None

    def adopt_reconciled(self, row):
        cid = str(row.get("call_id") or "")
        cid = cid[5:] if cid.startswith("call-") else cid
        if re.fullmatch(r"[0-9a-f]{8}", cid[:8]) and self.st.get("seg"):
            if not self.st["seg"].get("call8"):
                self.st["seg"]["call8"] = cid[:8]
                self.dirty = True
                self.log(f"learned call id {cid[:8]} from reconciled row")

    # ----- turns -----
    def turns_path(self, call8):
        return self.c["state"] / f"{call8}.turns.jsonl"

    def append_turn(self, call8, speaker, text, ts, entry_id):
        text = (text or "").strip()
        if "What the user said on the call:" in text:
            text = text.split("What the user said on the call:", 1)[0].strip()
        if not text or text.startswith("["):
            return False
        rec = {"stamp": stamp_of(ts), "speaker": speaker, "text": text, "entry_id": entry_id}
        path = self.turns_path(call8)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True

    def count_turns(self, call8):
        p = self.turns_path(call8)
        if not p.exists():
            return 0
        return sum(1 for line in p.read_text(encoding="utf-8").splitlines() if line.strip())

    def maybe_update(self, reason="checkpoint"):
        """Run a layers update if we have a real call id and enough new spoken items (or force at replay end)."""
        seg = self.st.get("seg") or {}
        call8 = self.cid()
        if not call8:
            self.log("update skipped: no call id yet (holding turns)")
            return None
        n = self.count_turns(call8)
        last = int(seg.get("last_update_n") or 0)
        every = self.c["every"]
        if reason == "checkpoint" and (n - last) < every:
            return None
        if n <= last and reason == "checkpoint":
            return None
        cmd = [sys.executable, "-B", str(LAYERS), "update", "--call", call8,
               "--turns-file", str(self.turns_path(call8)),
               "--state-dir", str(self.c["layers_state"]),
               "--out-dir", str(self.c["layers_out"])]
        try:
            r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=120)
        except Exception as e:  # noqa: BLE001
            self.log(f"update error {type(e).__name__}: {str(e)[:80]}")
            return None
        if r.returncode != 0:
            err = (r.stderr or r.stdout or "").strip().splitlines()
            tail = err[-1][:160] if err else "no output"
            # never log stdout bodies that might include quotes; just the last status line if it looks like a lock/refuse
            self.log(f"update FAILED call={call8} n={n} rc={r.returncode} {tail}")
            return None
        sizes = {}
        try:
            rec = json.loads(r.stdout)
            sizes = rec.get("sizes") or {}
            total = rec.get("total_bytes")
        except json.JSONDecodeError:
            total = None
        seg["last_update_n"] = n
        rec_out = {"at": now_label(), "call": call8, "n": n, "reason": reason, "total_bytes": total, "sizes": sizes}
        self.st.setdefault("updates", []).append({"call": call8, "n": n, "reason": reason, "total_bytes": total})
        self.dirty = True
        self.log(f"update ok call={call8} n={n} reason={reason} bytes={total}")
        return rec_out

    def live_call_open(self, ts):
        """True/id if a voice call is actually in progress (epicenter live, or an un-ended call file).
        Post-call chat on the same capture feed must not start a mid-call segment."""
        ds = read_json(EPIC_STATE / "state.json") or {}
        dseg = ds.get("seg") or {}
        if dseg and not dseg.get("ended"):
            return dseg.get("call8") or True
        try:
            head = (HOT / "epicenter.md").read_text(encoding="utf-8", errors="replace").splitlines()[:3]
            if any("state live" in ln or "state open" in ln for ln in head):
                m = re.search(r"\bcall ([0-9a-f]{8})\b", " ".join(head))
                return m.group(1) if m else True
        except OSError:
            pass
        for d in self.c["voice"]:
            if not d.is_dir():
                continue
            for p in d.glob("call-*.json"):
                j = read_json(p) or {}
                try:
                    started = float(j.get("startedAtMs") or 0) / 1000
                except (TypeError, ValueError):
                    continue
                if started and not j.get("endedAtMs") and abs(started - ts) < 15 * 60:
                    cid = str(j.get("callId") or p.name)
                    cid = cid[5:] if cid.startswith("call-") else cid
                    return cid[:8] if re.fullmatch(r"[0-9a-f]{8}", cid[:8]) else True
        return None

    # ----- segment -----
    def new_seg(self, row):
        ts = parse_time(row.get("time", "")) or time.time()
        self.st["seg"] = {"call8": None, "first_ts": ts, "last_ts": ts, "ended": False,
                          "end_ts": None, "n": 0, "last_update_n": 0, "held": []}
        self.dirty = True
        self.log(f"new call segment at {stamp_of(ts)}")

    def flush_held(self, call8):
        seg = self.st["seg"]
        held = list(seg.get("held") or [])
        seg["held"] = []
        for item in held:
            self.append_turn(call8, item["speaker"], item["text"], item["ts"], item["eid"])
        if held:
            self.log(f"flushed {len(held)} held turns to {call8}")

    def handle_item(self, row):
        k = row.get("kind")
        if row.get("type") == "reconciled":
            self.adopt_reconciled(row)
            if self.cid() and self.st["seg"] and self.st["seg"].get("held"):
                self.flush_held(self.cid())
            return
        if row.get("type") != "item" or k not in ("relay", "reply", "end", "wrapup"):
            return
        eid = row.get("entry_id") or f"{k}-{row.get('time')}"
        if eid in self.st["seen"]:
            return
        self.st["seen"].append(eid)
        if len(self.st["seen"]) > 4000:
            self.st["seen"] = self.st["seen"][-2000:]
        self.dirty = True
        ts = parse_time(row.get("time", "")) or time.time()
        seg = self.st.get("seg")
        if k == "end":
            if seg and not seg.get("ended"):
                seg["ended"] = True
                seg["end_ts"] = ts
                c8 = self.resolve_call8(seg) or self.lookup_call8(seg, need_ended=True)
                if c8:
                    seg["call8"] = c8
                    self.flush_held(c8)
                self.log(f"call end seen at {stamp_of(ts)} for {self.cid() or 'unknown'}; final update left to close-out")
                self.st["last_closed"] = {"call": self.cid(), "end_ts": ts, "n": seg.get("n", 0)}
            return
        if k == "wrapup":
            # last words; keep in the turns file if we already have an id, but do not trigger a write
            if seg and not seg.get("ended"):
                # wrapup can arrive after end; if end already handled, still append if we have an id
                pass
            c8 = self.cid()
            text = row.get("text") or ""
            if c8 and text:
                self.append_turn(c8, "Drayden", text, ts, eid)
            return
        if seg and seg.get("ended"):
            # a new spoken item after a close starts a new segment
            self.st["seg"] = None
            seg = None
        if seg and ts - (seg.get("last_ts") or ts) > self.c["gap_s"]:
            seg["ended"] = True
            self.log(f"idle gap; leaving final update to close-out for {self.cid() or 'unknown'}")
            self.st["last_closed"] = {"call": self.cid(), "end_ts": seg.get("last_ts"), "n": seg.get("n", 0)}
            self.st["seg"] = None
            seg = None
        if not seg:
            if not self.live_call_open(ts) and not self.is_replay:
                # post-call or chat-only traffic: do not open a mid-call segment
                return
            self.new_seg(row)
            seg = self.st["seg"]
        seg["last_ts"] = ts
        seg["n"] = seg.get("n", 0) + 1
        c8 = self.resolve_call8(seg)
        if c8 and not seg.get("call8"):
            seg["call8"] = c8
            self.flush_held(c8)
        speaker = "Drayden" if k == "relay" else "Iris"
        text = row.get("text") or ""
        if seg.get("call8"):
            self.append_turn(seg["call8"], speaker, text, ts, eid)
        else:
            seg.setdefault("held", []).append({"speaker": speaker, "text": text, "ts": ts, "eid": eid})
        rec = self.maybe_update("checkpoint")
        if rec and self.is_replay:
            self.replay_reports.append(rec)

    def tick(self):
        rows, first = self.read_new()
        if first and rows and not self.is_replay:
            # live start: skip already-ended calls; only follow items after the last `end`
            items = [r for r in rows if r.get("type") == "item" and r.get("kind") in ("relay", "reply", "end", "wrapup")]
            cut = 0
            for i, r in enumerate(items):
                if r.get("kind") == "end":
                    cut = i + 1
            # also skip trailing wrapup of the ended call
            while cut < len(items) and items[cut].get("kind") == "wrapup":
                cut += 1
            keep = set(id(r) for r in items[cut:])
            # still advance 'seen' for older items so we don't replay them
            for r in items[:cut]:
                eid = r.get("entry_id") or ""
                if eid and eid not in self.st["seen"]:
                    self.st["seen"].append(eid)
            rows = [r for r in rows if id(r) in keep or (r.get("type") != "item")]
            rows = [r for r in rows if not (r.get("type") == "item" and r.get("kind") in ("relay", "reply", "end", "wrapup") and (r.get("entry_id") in self.st["seen"] and r not in items[cut:]))]
            # simpler rebuild
            live_eids = {r.get("entry_id") for r in items[cut:]}
            rows = [r for r in rows if r.get("type") != "item" or r.get("entry_id") in live_eids]
            self.dirty = True
        for r in rows:
            try:
                self.handle_item(r)
            except Exception as e:  # noqa: BLE001
                self.log(f"item error {type(e).__name__}: {str(e)[:120]}")
        # if a live segment has no id yet, try again
        seg = self.st.get("seg")
        if seg and not seg.get("ended") and not seg.get("call8"):
            c8 = self.resolve_call8(seg)
            if c8:
                seg["call8"] = c8
                self.flush_held(c8)
                self.dirty = True
                self.maybe_update("checkpoint")
        self.save()

    def run(self):
        lockp = self.c["state"] / ".follower.lock"
        lockp.parent.mkdir(parents=True, exist_ok=True)
        lock = open(lockp, "a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("rolling follower already running", file=sys.stderr)
            return 1
        (self.c["state"] / "daemon.pid").write_text(str(os.getpid()))
        stop = {"v": False}
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda *_: stop.__setitem__("v", True))
        self.log(f"follower start pid {os.getpid()} every={self.c['every']}")
        stop_file = self.c["state"] / "DAEMON_STOP"
        while not stop["v"]:
            if stop_file.exists():
                self.log("DAEMON_STOP present; exiting")
                break
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001
                self.log(f"tick error {type(e).__name__}: {str(e)[:120]}")
            atomic_json(self.c["state"] / "heartbeat.json", {
                "t": time.time(), "label": now_label(), "call": self.cid(), "pid": os.getpid()
            })
            time.sleep(self.c["poll"])
        self.log("follower stop")
        return 0

    def replay(self, capture, call8, from_time=None, to_time=None):
        """Replay a capture file into sandbox state/out dirs. Does not touch live hot/ unless those dirs are live."""
        self.is_replay = True
        self.replay_reports = []
        # point capture at the file's parent; start from the beginning of that file only
        cap = Path(capture)
        self.c["capture"] = cap.parent
        self.st = {"file": cap.name, "offset": 0, "seen": [], "seg": None, "last_closed": None, "updates": []}
        # filter by time window in handle? pre-slice after read
        rows, _ = self.read_new()
        t0 = parse_time(from_time) if from_time else None
        t1 = parse_time(to_time) if to_time else None
        kept = 0
        if call8:
            # pre-set so we don't wait for a call-file
            pass
        for r in rows:
            ts = parse_time(r.get("time") or "")
            if t0 is not None and ts is not None and ts < t0:
                continue
            if t1 is not None and ts is not None and ts > t1:
                continue
            if call8 and r.get("type") == "item" and not (self.st.get("seg") or {}).get("call8"):
                if r.get("kind") in ("relay", "reply", "wrapup"):
                    if not self.st.get("seg"):
                        self.new_seg(r)
                    self.st["seg"]["call8"] = call8
            try:
                self.handle_item(r)
                kept += 1
            except Exception as e:  # noqa: BLE001
                self.log(f"item error {type(e).__name__}: {str(e)[:120]}")
        self.save()
        return self.replay_reports, kept


def main(argv=None):
    ap = argparse.ArgumentParser(description="Mid-call rolling-summary follower (stdlib, no API).")
    ap.add_argument("cmd", choices=["run", "start", "stop", "status", "once", "replay"])
    ap.add_argument("--capture")
    ap.add_argument("--call")
    ap.add_argument("--state-dir")
    ap.add_argument("--out-dir")
    ap.add_argument("--follower-state")
    ap.add_argument("--from-time")
    ap.add_argument("--to-time")
    ap.add_argument("--every", type=int)
    a = ap.parse_args(argv)
    c = cfg()
    if a.every:
        c["every"] = a.every
    if a.follower_state:
        c["state"] = Path(a.follower_state)
        c["logs"] = Path(a.follower_state) / "logs"
    if a.state_dir:
        c["layers_state"] = Path(a.state_dir)
    if a.out_dir:
        c["layers_out"] = Path(a.out_dir)
    if a.capture:
        cap = Path(a.capture)
        c["capture"] = cap.parent if cap.is_file() else cap
    pidf = c["state"] / "daemon.pid"
    if a.cmd == "run":
        return Follower(c).run()
    if a.cmd == "once":
        Follower(c).tick()
        return 0
    if a.cmd == "replay":
        if not a.capture or not a.call or not a.state_dir or not a.out_dir:
            raise SystemExit("REFUSED: replay needs --capture --call --state-dir --out-dir")
        if Path(a.out_dir).resolve() == HOT.resolve() or Path(a.state_dir).resolve() == (ROOT / "ai-memory" / "warm" / "rolling").resolve():
            raise SystemExit("REFUSED: replay must not target the live hot/ or warm/rolling state")
        f = Follower(c, is_replay=True)
        reports, kept = f.replay(a.capture, a.call, a.from_time, a.to_time)
        print(json.dumps({"call": a.call, "items": kept, "checkpoints": reports, "turns": f.count_turns(a.call)}, indent=1))
        return 0
    pid = None
    try:
        pid = int(pidf.read_text().strip())
    except Exception:  # noqa: BLE001
        pid = None
    if a.cmd == "start":
        stopf = c["state"] / "DAEMON_STOP"
        if stopf.exists():
            try:
                stopf.unlink()
            except OSError:
                pass
        if pid and pid_alive(pid):
            print(f"already running pid {pid}")
            return 0
        c["state"].mkdir(parents=True, exist_ok=True)
        c["logs"].mkdir(parents=True, exist_ok=True)
        logf = open(c["logs"] / "follower.out", "a", encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, "-B", str(HERE / "rolling_follower.py"), "run"],
            cwd=str(HERE), stdout=logf, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True,
            env=os.environ.copy(),
        )
        time.sleep(0.4)
        print(f"started pid {proc.pid}")
        return 0 if pid_alive(proc.pid) else 1
    if a.cmd == "stop":
        (c["state"] / "DAEMON_STOP").write_text("1")
        if pid and pid_alive(pid):
            os.kill(pid, signal.SIGTERM)
            for _ in range(20):
                if not pid_alive(pid):
                    break
                time.sleep(0.1)
        print("stopped")
        return 0
    if a.cmd == "status":
        hb = read_json(c["state"] / "heartbeat.json") or {}
        st = read_json(c["state"] / "state.json") or {}
        alive = bool(pid and pid_alive(pid))
        print(json.dumps({
            "running": alive, "pid": pid if alive else None,
            "call": (st.get("seg") or {}).get("call8"),
            "heartbeat": hb.get("label"),
            "last_closed": st.get("last_closed"),
            "updates": len(st.get("updates") or []),
        }, indent=1))
        return 0 if alive else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
