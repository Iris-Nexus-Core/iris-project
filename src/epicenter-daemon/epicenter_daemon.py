#!/usr/bin/env python3
"""Epicenter daemon: keeps ai-memory/hot/epicenter.md current during a live voice call.

No model, no API, no network, stdlib only. It tails the voice monitor's live capture
(/workspace/voice-monitor/live-capture/day-YYYY-MM-DD.jsonl, opened read-only; the voice
monitor writes a relayed request and the agent's spoken reply within seconds) and applies
each new item to the epicenter buffer through the epicenter.py functions, under the same
lock and with the same trim/redact/evict/cap rules as `epicenter.py turn`.

Call id: the live capture does not carry one. Order of preference:
  1. state/call_id.json (set with `set-call <8hex>`), accepted if set during this call;
  2. a provisional id `p<seq>` until the call ends;
  3. at the `The call ended` item, the voice-calls call-*.json whose endedAtMs matches is
     used to learn the real id; the buffer is renamed to it and then closed.
Close happens at that end item (before the close-out runs build_digest.py).

Never logs request or reply text, passes, or tokens: the log has ids, counts and times.

Usage: epicenter_daemon.py run | start | stop | status | once | set-call <8hex>
"""
from __future__ import annotations

import argparse
import fcntl
import glob
import json
import os
import re
import signal
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ROOT = next(d for d in HERE.parents if (d / "paths.py").is_file() and (d / "ai-memory").is_dir())
sys.path.insert(0, str(ROOT / "core"))
import epicenter as ep  # noqa: E402

TZ = ZoneInfo("America/Phoenix")
AGENT = "4a5feda3-26ab-4de7-a6a1-eb5d6b17fe82"


def cfg():
    voice = os.environ.get("EPICD_VOICE_DIRS") or ":".join([
        f"/home/box/agent-data/agents/{AGENT}/voice-calls",
        f"/home/box/sand-data/agents/{AGENT}/voice-calls"])
    return {
        "capture": Path(os.environ.get("EPICD_CAPTURE_DIR", "/workspace/voice-monitor/live-capture")),
        "state": Path(os.environ.get("EPICD_STATE_DIR", HERE / "state")),
        "logs": Path(os.environ.get("EPICD_LOG_DIR", HERE / "logs")),
        "voice": [Path(x) for x in voice.split(":") if x],
        "poll": float(os.environ.get("EPICD_POLL", "2")),
        "seed": int(os.environ.get("EPICD_SEED", "20")),  # 10 exchanges since the 2026-11-28 load-in redesign (was 12)
        "gap_s": float(os.environ.get("EPICD_GAP_S", str(45 * 60))),
        "end_wait_s": float(os.environ.get("EPICD_END_WAIT_S", "360")),
        "idle_end_s": float(os.environ.get("EPICD_IDLE_END_S", "900")),
        "keepalive_s": float(os.environ.get("EPICD_KEEPALIVE_S", "300")),
        "drop_dir": Path(os.environ.get("EPICD_DROP_DIR",
                                        str(ROOT / "jobs" / "call-start-watcher" / "drop"))),
        "closed_dir": Path(os.environ["EPICD_CLOSED_DIR"]) if os.environ.get("EPICD_CLOSED_DIR") else None,
    }


def parse_time(s):
    try:
        return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ).timestamp()
    except Exception:  # noqa: BLE001
        return None


def stamp_of(ts):
    return ep.label(datetime.fromtimestamp(ts, TZ))


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text if text.endswith("\n") else text + "\n"
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return data


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def clip(s, n):
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


class ClosedCopyMissing(Exception):
    """New segment must wait: the previous buffer's closed copy is not on disk yet."""


class Daemon:
    def __init__(self, c=None):
        self.c = c or cfg()
        self.c["state"].mkdir(parents=True, exist_ok=True)
        self.c["logs"].mkdir(parents=True, exist_ok=True)
        self.sf = self.c["state"] / "state.json"
        self.st = read_json(self.sf, None) or {"file": None, "offset": 0, "seen": [], "pending": [], "seg": None,
                                                "auto_focus": None, "last_closed": None}
        self.dirty = False

    # ----- infra -----
    def log(self, msg):
        line = f"{ep.label(ep.now())} {msg}\n"
        with open(self.c["logs"] / "daemon.log", "a", encoding="utf-8") as f:
            f.write(line)

    def save(self):
        if self.dirty:
            self.st["seen"] = self.st["seen"][-400:]
            atomic_json(self.sf, self.st)
            self.dirty = False

    def cid(self):
        s = self.st["seg"]
        return (s.get("call8") or s["prov"]) if s else None

    # ----- capture reading -----
    def day_files(self):
        return sorted(glob.glob(str(self.c["capture"] / "day-*.jsonl")))

    def read_new(self):
        """Complete new lines since the cursor, as (rows, first_run). Moves on to the next day's file
        once the old one is drained."""
        names = [Path(x).name for x in self.day_files()]
        if not names:
            return [], False
        first = self.st["file"] is None
        if first:
            self.st["file"], self.st["offset"] = names[-1], 0
        out = []
        for _ in range(4):
            cur = self.st["file"]
            try:
                data = (self.c["capture"] / cur).read_bytes()
            except OSError:
                data = b""
            off = self.st["offset"] if len(data) >= self.st["offset"] else 0
            end = data.rfind(b"\n") + 1
            chunk = data[off:end] if end > off else b""
            if chunk:
                self.st["offset"] = end
                for line in chunk.decode("utf-8", "replace").splitlines():
                    try:
                        out.append(json.loads(line))
                    except Exception:  # noqa: BLE001
                        continue
                break
            later = [n for n in names if n > cur]
            if not later:
                break
            self.st["file"], self.st["offset"] = later[0], 0
        self.dirty = True
        return out, first

    # ----- buffer ops -----
    def derive_focus(self, b, raw_in):
        ds = [e for e in b["entries"] if e["speaker"] == "Drayden" and e["text"] not in ("", ep.SEE)]
        cnt = Counter()
        for e in ds[-3:]:
            for w in ep.content_words(e["text"]):
                cnt[w] += 1
        words = [w for w, _ in sorted(cnt.items(), key=lambda kv: (-kv[1], -len(kv[0]), kv[0]))[:4]]
        last = b["entries"][-1] if b["entries"] else None
        ask = ""
        seg = self.st.get("seg") or {}
        if raw_in:
            ask = re.split(r"(?<=[.!?:])\s+", re.sub(r"\s+", " ", ep.redact(raw_in)).strip())[0]
            seg["last_ask"] = clip(ask, 120)
        else:
            ask = seg.get("last_ask") or (ds[-1]["text"] if ds else "")
        f = {
            "topic": clip(", ".join(words) or "(auto) live call", 80),
            "open": clip(f"Latest ask: {ask}" if ask else "(none seen)", 120),
            "waiting": clip("Iris's answer to the latest ask" if last and last["speaker"] == "Drayden"
                            else "Drayden's next ask", 120),
            "owed": clip("spoken answer" if last and last["speaker"] == "Drayden" else "none", 80),
        }
        return f

    def set_focus(self, b, raw_in):
        cur = b.get("focus")
        if cur and cur != self.st.get("auto_focus"):
            return  # Iris set the focus by hand for this call: never overwrite it
        f = self.derive_focus(b, raw_in)
        b["focus"] = f
        self.st["auto_focus"] = dict(f)

    def apply(self, row):
        """Apply one live item (relay or reply) to the buffer, under the epicenter lock."""
        seg = self.st["seg"]
        cid = self.cid()
        P = ep.paths()
        ts = parse_time(row.get("time", "")) or time.time()
        text = row.get("text") or ""
        th = row.get("thread") or row.get("entry_id", "")[:5]
        with ep.Lock(P["buf"]):
            b = ep.load(P)
            if b["call"] != cid:
                if (b["call"] not in ("none", "") or b.get("entries")) and not self.ensure_closed_copy(b, P):
                    raise ClosedCopyMissing(b["call"])
                b = ep.start_call(b, cid, P, "live-capture")
                self.st["auto_focus"] = None
            b["src"] = "live-capture"
            ep.commit_pending(b, "spoken")
            raw_in = None
            if row["kind"] == "relay":
                e = ep.add_incoming(b, text, P, speaker="Drayden", stamp=stamp_of(ts),
                                    anchor=f"live-{cid}#{row.get('entry_id', th)} h={ep.h6(text)}",
                                    ptrs=None, tag=f"relay {th}")
                if e is not None:
                    e["ptrs"] = ep.auto_ptrs(text, P["cmap"])
                    raw_in = text
            else:
                th_state = seg.setdefault("threads", {})
                last = b["entries"][-1] if b["entries"] else None
                if last and last["speaker"] == "Iris" and last["tag"] == f"reply {th}" and th in th_state:
                    full = (th_state[th] + " " + text).strip()[-4000:]
                    last["text"] = ep.trim(ep.redact(full), "Iris")
                    last["anchor"] = re.sub(r"h=[0-9a-f]{6}", f"h={ep.h6(full)}", last["anchor"])
                    last["state"] = "spoken"
                    th_state[th] = full
                else:
                    full = text[-4000:]
                    e = ep.add_iris(b, text, P, stamp=stamp_of(ts), state="spoken",
                                    anchor=f"live-{cid}#{th}s h={ep.h6(text)}", ptrs=[])
                    e["tag"] = f"reply {th}"
                    e["ptrs"] = ep.auto_ptrs(text, P["cmap"])
                    th_state[th] = full
                for k in list(th_state)[:-8]:
                    th_state.pop(k, None)
            b["state"] = "live"
            self.set_focus(b, raw_in)
            ep.evict_and_cap(b, P)
            for e in b["entries"]:
                e.pop("_full", None)
            ep.save(b, P)

    def rename(self, old, new):
        P = ep.paths()
        with ep.Lock(P["buf"]):
            b = ep.load(P)
            if b["call"] != old:
                return False
            b["call"] = new
            for e in b["entries"]:
                e["id"] = e["id"].replace(f"E{old}-", f"E{new}-")
                e["anchor"] = e["anchor"].replace(old, new)
            if b.get("cur") and old in b["cur"]:
                b["cur"] = b["cur"].replace(old, new)
            ep.save(b, P)
        self.log(f"renamed buffer {old} -> {new}")
        return True

    def closed_dir(self):
        if self.c.get("closed_dir"):
            return Path(self.c["closed_dir"])
        return ep.paths()["buf"].parent / "epicenter_closed"

    def closed_copies(self, cid):
        d = self.closed_dir()
        if not cid or not d.is_dir():
            return []
        return sorted(p for p in d.glob(f"{cid}_*.md") if p.is_file())

    def closed_copy_for(self, cid):
        hits = self.closed_copies(cid)
        return hits[-1] if hits else None

    def write_closed_copy(self, cid, text):
        """Atomically write a never-overwritten dated copy, plus latest.md and a LATEST pointer.

        Returns the dated path, or None on failure. An existing dated file is never rewritten;
        a byte-identical copy is reused; a later restamp of the same call gets a new dated name.
        """
        if not cid or cid in ("none", "") or not text:
            return None
        body = text if text.endswith("\n") else text + "\n"
        d = self.closed_dir()
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.log(f"closed-copy dir failed: {e}")
            return None
        for p in self.closed_copies(cid):
            try:
                if p.read_text(encoding="utf-8") == body:
                    self._write_latest_pointer(cid, p, body)
                    return p
            except OSError:
                continue
        up = None
        m = re.search(r"updated ([^|]+?) \|", body.splitlines()[0] if body else "")
        if m:
            up = ep.parse_stamp(m.group(1).strip())
        slug = (up or ep.now()).strftime("%Y-%m-%d-%H%M%S")
        path = d / f"{cid}_{slug}.md"
        n = 2
        while path.exists():
            path = d / f"{cid}_{slug}_{n}.md"
            n += 1
        try:
            written = atomic_text(path, body)
            # never-overwritten: if a race replaced us with different bytes, leave it and write a sibling
            if path.read_text(encoding="utf-8") != written:
                path = d / f"{cid}_{slug}_{os.getpid()}.md"
                atomic_text(path, body)
            self._write_latest_pointer(cid, path, body)
        except OSError as e:
            self.log(f"closed-copy write failed for {cid}: {e}")
            return None
        self.log(f"saved closed copy {path.name}")
        return path

    def _write_latest_pointer(self, cid, path, body):
        d = self.closed_dir()
        atomic_text(d / "latest.md", body)
        sha = __import__("hashlib").sha256(body.encode("utf-8")).hexdigest()
        pointer = (
            f"call: {cid}\n"
            f"path: {path}\n"
            f"name: {path.name}\n"
            f"bytes: {len(body.encode('utf-8'))}\n"
            f"sha256: {sha}\n"
            f"closed_at: {stamp_of(time.time())}\n"
        )
        atomic_text(d / "LATEST", pointer)

    def ensure_closed_copy(self, b=None, P=None, text=None):
        """Write a closed copy for the buffer still on disk if one is not already there."""
        P = P or ep.paths()
        if b is None:
            b = ep.load(P)
        prev = b.get("call")
        if prev in ("none", "", None) and not b.get("entries"):
            return True
        if self.closed_copy_for(prev):
            return True
        try:
            text = text if text is not None else P["buf"].read_text(encoding="utf-8")
        except OSError:
            return False
        if not text.startswith("# EPICENTER"):
            return False
        return bool(self.write_closed_copy(prev, text))

    def ready_for_new_segment(self):
        P = ep.paths()
        with ep.Lock(P["buf"]):
            return self.ensure_closed_copy(P=P)

    def close_buffer(self, cid):
        """Close the live buffer and persist a dated closed copy before the lock is released."""
        P = ep.paths()
        path = None
        with ep.Lock(P["buf"]):
            b = ep.load(P)
            if b["call"] != cid:
                self.log(f"close skipped: buffer is for {b['call']}, not {cid}")
                return None
            ep.commit_pending(b, "spoken")
            b["state"] = "closed"
            ep.save(b, P)
            try:
                txt = P["buf"].read_text(encoding="utf-8")
            except OSError as e:
                self.log(f"closed buffer for {cid} but could not reread it: {e}")
                return None
            path = self.write_closed_copy(cid, txt)
        if not path:
            self.log(f"closed buffer for {cid} but closed copy is not on disk; holding")
            return None
        self.log(f"closed buffer for {cid}; copy {path.name}")
        return path

    # ----- call id -----
    def set_call(self, call8):
        call8 = call8.strip().lower()[:8]
        if not re.fullmatch(r"[0-9a-f]{8}", call8):
            raise SystemExit("refused: call id must be 8 hex characters")
        atomic_json(self.c["state"] / "call_id.json", {"call8": call8, "set_at": time.time()})
        self.notify_watcher(call8)

    def notify_watcher(self, call8):
        """Tell the call-start watcher the 8-hex id mid-call (it cannot see one on its own)."""
        if not call8 or self.st.get("notified_call8") == call8:
            return
        drop = Path(self.c["drop_dir"])
        try:
            drop.mkdir(parents=True, exist_ok=True)
            atomic_json(drop / call8, {"call8": call8, "notified_at": stamp_of(time.time()),
                                       "source": "epicenter-set-call"})
        except OSError as e:
            self.log(f"call-start notify failed for {call8}: {e}")
            return
        self.st["notified_call8"] = call8
        self.dirty = True
        self.log(f"notified call-start watcher of {call8}")

    def adopt_override(self):
        seg = self.st["seg"]
        o = read_json(self.c["state"] / "call_id.json")
        if not seg or not o or seg.get("ended") and seg.get("call8"):
            return
        c8 = str(o.get("call8", ""))
        if not re.fullmatch(r"[0-9a-f]{8}", c8) or seg.get("call8") == c8:
            if c8 and seg and seg.get("call8") == c8:
                self.notify_watcher(c8)
            return
        last_end = (self.st.get("last_closed") or {}).get("end_ts") or 0
        if o.get("set_at", 0) < seg["first_ts"] - 180 or o.get("set_at", 0) <= last_end:
            return
        old = self.cid()
        seg["call8"] = c8
        self.dirty = True
        self.rename(old, c8)
        self.notify_watcher(c8)

    def lookup_call8(self, seg):
        """Real id from a voice-calls JSON that covers this segment and has ended.

        A call file is written at hangup (often within a second of the 'The call ended'
        notice). Matching uses the file's startedAtMs/endedAtMs, not just closeness to a
        notice, so a missed end notice can still close the buffer when the file appears.
        Files whose mtime is more than 10 minutes before the segment's end are skipped
        (stale leftovers). A still-open call has no endedAtMs and will not match.
        """
        end = seg.get("end_ts") or seg["last_ts"]
        first = seg["first_ts"]
        now = time.time()
        best = None
        for d in self.c["voice"]:
            for p in glob.glob(str(d / "call-*.json")):
                try:
                    if os.path.getmtime(p) < end - 600:
                        continue
                    j = read_json(p) or {}
                    if not j.get("endedAtMs"):
                        continue
                    e = float(j.get("endedAtMs", 0)) / 1000
                    st = float(j.get("startedAtMs", 0)) / 1000
                except Exception:  # noqa: BLE001
                    continue
                if st <= first + 120 and e >= first and e >= end - 180 and e <= now + 60:
                    cid = str(j.get("callId", ""))
                    cid = cid[5:] if cid.startswith("call-") else cid
                    score = abs(e - end)
                    if re.fullmatch(r"[0-9a-f]{8}", cid[:8]) and (best is None or score < best[0]):
                        best = (score, cid[:8], e)
        if best:
            return best[1], best[2]
        return None, None

    # ----- segment lifecycle -----
    def new_seg(self, row):
        ts = parse_time(row.get("time", "")) or time.time()
        seq = re.sub(r"\D", "", str(row.get("seq") or "")) or "0"
        self.st["seg"] = {"prov": f"p{int(seq) % 10**7:07d}", "call8": None, "first_ts": ts, "last_ts": ts,
                          "ended": False, "end_ts": None, "threads": {}, "n": 0, "last_write": time.time()}
        self.st["auto_focus"] = None
        self.dirty = True
        self.log(f"new call segment {self.st['seg']['prov']} at {stamp_of(ts)}")

    def mark_ended(self, reason, end_ts=None):
        seg = self.st["seg"]
        if not seg or seg.get("ended"):
            return False
        seg["ended"] = True
        seg["end_ts"] = end_ts if end_ts is not None else (seg.get("end_ts") or seg["last_ts"])
        seg["end_seen_at"] = time.time()
        seg["end_reason"] = reason
        self.dirty = True
        self.log(f"call end ({reason}) at {stamp_of(seg['end_ts'])} for {self.cid()}")
        return True

    def maybe_end_from_call_file(self):
        """Fallback: the voice-calls JSON appears at hangup even if the end notice never arrives."""
        seg = self.st["seg"]
        if not seg or seg.get("ended"):
            return
        real, ended_at = self.lookup_call8(seg)
        if not real:
            return
        self.mark_ended("call-file", ended_at)

    def maybe_end_from_idle(self):
        """Fallback: no new live-capture item for idle_end_s (default 15 min)."""
        seg = self.st["seg"]
        if not seg or seg.get("ended"):
            return
        idle = time.time() - (seg.get("last_ts") or 0)
        if idle < self.c["idle_end_s"]:
            return
        self.mark_ended("idle-timeout", seg["last_ts"])

    def record_close(self, rec):
        self.st["last_closed"] = rec
        try:
            atomic_json(self.c["state"] / "last_close.json", rec)
        except OSError:
            pass

    def finalize(self, force=False):
        seg = self.st["seg"]
        if not seg or not seg.get("ended"):
            return
        real, ended_at = self.lookup_call8(seg)
        waited = time.time() - (seg.get("end_seen_at") or time.time())
        if real is None and not force and not seg.get("call8") and waited < self.c["end_wait_s"]:
            return
        old = self.cid()
        renamed_from = None
        if real and real != seg.get("call8"):
            if seg.get("call8") and seg["call8"] != real:
                self.log(f"call id mismatch: override {seg['call8']} vs call file {real}; using the call file")
            renamed_from = old
            seg["call8"] = real
            self.rename(old, real)
        elif not real:
            self.log(f"call file not found for {old}; closing under {old}")
        cid = self.cid()
        copy = self.close_buffer(cid)
        if not copy:
            self.log(f"finalize: closed copy for {cid} not on disk; holding the segment")
            return
        rec = {
            "call": cid, "end_ts": seg.get("end_ts"), "n": seg["n"],
            "reason": seg.get("end_reason") or "end",
            "closed_at": stamp_of(time.time()),
            "renamed_from": renamed_from,
            "ended_at_file": ended_at,
            "copy": str(copy),
        }
        self.record_close(rec)
        self.log(f"closed buffer for {cid} reason={rec['reason']} copy={copy.name}"
                 + (f" renamed_from={renamed_from}" if renamed_from else ""))
        self.st["seg"] = None
        self.st["auto_focus"] = None
        self.st["notified_call8"] = None
        self.dirty = True
        try:
            (self.c["state"] / "call_id.json").unlink()
        except OSError:
            pass

    def defer_row(self, row, reason):
        """Put a row back so the next tick retries it (the capture cursor has already moved past it)."""
        eid = row.get("entry_id") or ""
        if self.st["seen"] and self.st["seen"][-1] == eid:
            self.st["seen"].pop()
        pending = self.st.setdefault("pending", [])
        if not any((p.get("entry_id") or "") == eid and eid for p in pending):
            pending.append(row)
        self.dirty = True
        self.log(reason)

    def handle(self, row, seeding=False):
        k = row.get("kind")
        if row.get("type") != "item" or k not in ("relay", "reply", "end"):
            return
        eid = row.get("entry_id") or f"{k}-{row.get('time')}"
        if eid in self.st["seen"]:
            return
        self.st["seen"].append(eid)
        self.dirty = True
        ts = parse_time(row.get("time", "")) or time.time()
        seg = self.st["seg"]
        if k == "end":
            if seg and not seg["ended"]:
                self.mark_ended("end-notice", ts)
            return
        if seg and seg["ended"]:
            self.finalize(force=True)
            seg = self.st["seg"]
            if seg and seg.get("ended"):
                self.defer_row(row, "waiting: previous call is ended but its closed copy is not on disk yet")
                return
        if seg and ts - seg["last_ts"] > self.c["gap_s"]:
            self.mark_ended("idle-gap", seg["last_ts"])
            self.finalize(force=True)
            seg = self.st["seg"]
        if not seg:
            if not self.ready_for_new_segment():
                self.defer_row(row, "waiting to start a new segment: closed copy of the previous buffer is not on disk yet")
                return
            self.new_seg(row)
            seg = self.st["seg"]
        seg["last_ts"], seg["n"] = ts, seg["n"] + 1
        self.adopt_override()
        try:
            self.apply(row)
        except ClosedCopyMissing as e:
            seg["n"] = max(0, seg["n"] - 1)
            self.defer_row(row, f"waiting to apply: closed copy of {e} is not on disk yet")
            return
        seg["last_write"] = time.time()
        self.log(f"applied {k} {eid} -> {self.cid()} (seg items {seg['n']})")

    def keepalive(self):
        """While a call is live and the voice monitor is still capturing, a quiet spell must not make the
        buffer read as stale: re-save it unchanged every few minutes."""
        seg = self.st["seg"]
        if not seg or seg["ended"] or time.time() - seg.get("last_write", 0) < self.c["keepalive_s"]:
            return
        fresh = any(time.time() - os.path.getmtime(p) < 120
                    for p in glob.glob(str(self.c["capture"] / "capture-state-*.json")))
        if not fresh:
            return
        P = ep.paths()
        with ep.Lock(P["buf"]):
            b = ep.load(P)
            if b["call"] == self.cid() and b["state"] == "live":
                ep.save(b, P)
        seg["last_write"] = time.time()
        self.dirty = True

    # ----- loop -----
    def tick(self):
        rows, first = self.read_new()
        if first and rows:
            rows = self.seed_filter(rows)
        pending = self.st.pop("pending", []) or []
        self.st["pending"] = []
        if pending:
            self.dirty = True
        rows = pending + rows
        for r in rows:
            try:
                self.handle(r)
            except SystemExit as e:
                self.log(f"item refused by epicenter: {e}")
            except Exception as e:  # noqa: BLE001
                self.log(f"item error {type(e).__name__}: {str(e)[:120]}")
        self.adopt_override()
        self.maybe_end_from_call_file()
        self.maybe_end_from_idle()
        self.finalize()
        self.keepalive()
        self.save()

    def seed_filter(self, rows):
        """First run: only the last few items of the current call (after the last `end`) are replayed;
        the segment still starts at the call's first item."""
        items = [r for r in rows if r.get("type") == "item" and r.get("kind") in ("relay", "reply", "end")]
        cut = 0
        for i, r in enumerate(items):
            if r["kind"] == "end":
                cut = i + 1
        cur = items[cut:]
        if not cur:
            return []
        head, tail = cur[0], cur[-self.c["seed"]:]
        # register the call start without replaying the whole call
        self.new_seg(head)
        self.st["seg"]["n"] = max(0, len(cur) - len(tail))
        prev = cur[len(cur) - len(tail) - 1] if len(cur) > len(tail) else head
        self.st["seg"]["last_ts"] = parse_time(prev.get("time", "")) or self.st["seg"]["last_ts"]
        for r in cur[: len(cur) - len(tail)]:
            self.st["seen"].append(r.get("entry_id") or "")
        return tail

    def _ensure_peers(self):
        """Non-invasive: ask box-keepalive to start missing peers, throttled there."""
        if os.environ.get("EPICD_NO_ENSURE") == "1":
            return
        path = ROOT / "jobs" / "box-keepalive" / "ensure_daemons.py"
        if not path.is_file():
            return
        env = dict(os.environ)
        env["BOX_KEEPALIVE_SOURCE"] = "epicenter-daemon"
        subprocess.Popen([sys.executable, "-B", str(path), "once"], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True, env=env)

    def run(self):

        lock = open(self.c["state"] / ".daemon.lock", "a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("epicenter daemon already running", file=sys.stderr)
            return 1
        (self.c["state"] / "daemon.pid").write_text(str(os.getpid()))
        stop = {"v": False}
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda *_: stop.__setitem__("v", True))
        self.log(f"daemon start pid {os.getpid()}")
        stop_file = self.c["state"] / "DAEMON_STOP"
        while not stop["v"]:
            if stop_file.exists():
                self.log("DAEMON_STOP present; exiting")
                break
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001
                self.log(f"tick error {type(e).__name__}: {str(e)[:120]}")
            try:
                self._ensure_peers()
            except Exception as e:  # noqa: BLE001
                self.log(f"keepalive hook error {type(e).__name__}: {str(e)[:80]}")
            atomic_json(self.c["state"] / "heartbeat.json", {"t": time.time(), "label": ep.label(ep.now()),
                                                            "call": self.cid(), "pid": os.getpid()})
            time.sleep(self.c["poll"])
        self.log("daemon stop")
        return 0


def pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "start", "stop", "status", "once", "set-call", "last-close"])
    ap.add_argument("arg", nargs="?")
    a = ap.parse_args(argv)
    c = cfg()
    pidf = c["state"] / "daemon.pid"
    if a.cmd == "run":
        return Daemon(c).run()
    if a.cmd == "once":
        Daemon(c).tick()
        return 0
    if a.cmd == "set-call":
        Daemon(c).set_call(a.arg or "")
        print("ok")
        return 0
    pid = None
    try:
        pid = int(pidf.read_text().strip())
    except Exception:  # noqa: BLE001
        pass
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
        c["logs"].mkdir(parents=True, exist_ok=True)
        out = open(c["logs"] / "daemon.out", "a")
        p = subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "run"], stdout=out, stderr=out,
                             stdin=subprocess.DEVNULL, start_new_session=True)
        time.sleep(1)
        print(f"started pid {p.pid}")
        return 0
    if a.cmd == "stop":
        (c["state"] / "DAEMON_STOP").write_text("stop\n")
        if pid and pid_alive(pid):
            os.kill(pid, signal.SIGTERM)
            print(f"stopped pid {pid}")
        else:
            print("not running")
        return 0
    if a.cmd == "last-close":
        rec = read_json(c["state"] / "last_close.json", {}) or {}
        print(json.dumps(rec, indent=2))
        return 0 if rec else 1
    hb = read_json(c["state"] / "heartbeat.json", {}) or {}
    st = read_json(c["state"] / "state.json", {}) or {}
    seg = st.get("seg") or {}
    last = read_json(c["state"] / "last_close.json") or st.get("last_closed")
    print(json.dumps({"running": bool(pid and pid_alive(pid)), "pid": pid, "heartbeat_age_s":
                      round(time.time() - hb["t"], 1) if hb.get("t") else None, "call": seg.get("call8") or seg.get("prov"),
                      "seg_items": seg.get("n"), "ended": bool(seg.get("ended")), "file": st.get("file"),
                      "last_closed": last,
                      "close_hint": "after hangup: python3 .../epicenter_daemon.py last-close  (or status.last_closed); log line 'closed buffer for <id> reason='"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
