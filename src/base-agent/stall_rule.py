#!/usr/bin/env python3
"""Stall rule: detect a model-side stall from silence-gate hold events.

Build item 1 of the agreed sequence ("Product research note: stall rule",
jobs/base-agent/BUILD_NOTES.md; wish list "Stall detection and fallback
trigger (CRITICAL)"). Approved to build on voice call 902b72aa at 10:25 PM
MST, 2026-11-16 (America/Phoenix).

What it reads (read-only)
-------------------------
- logs/<stem>.holds.jsonl from the silence threshold (silence_gate/1).
  `mutual_silence_start` with awaiting="bot" (caller spoke last) is a stall
  CANDIDATE; awaiting="caller" is the caller's silence and never fires.
  The gate's own label is used as written; this module adds an echo
  re-check on top and never changes the gate or its files.
- logs/<stem>.turns.jsonl (optional, same folder). The text of the caller's
  last turn decides how much a reply is owed:
    high     a question, a request, or Iris's name  -> fires at 20 s
    neutral  an ordinary statement                  -> fires at 30 s
    unknown  no turn text available yet             -> fires at 30 s
    low      a short acknowledgement or closing ("thank you", "okay",
             "cool", "I'll be right back", "stop talking")
             -> never fires; it re-arms when the caller speaks again
  Reason (call-2026-11-16-10): 221.6 s of silence after "Thank you." at
  10:18:26 PM was Drayden's silence (watching YouTube), not a stall; the
  61.5 s after "Iris are you there?" at 10:22:26 PM was a real stall.
  "Caller spoke last" alone is not enough.

Detection (one fire per stall episode)
--------------------------------------
- The clock starts at the mutual silence start (the end of the caller's
  last speech). It fires when the silence passes the threshold for the
  caller's last turn, while the call is live.
- Episode key = the bot's last speech time (last_remote_speech). Several
  awaiting="bot" silences broken only by caller speech are ONE episode:
  once it has fired, it does not fire again until Iris speaks. Iris's speech
  (Bot hold_end speech_resumed, or mutual end resumed_by Bot, or a newer
  last_remote_speech) re-arms. Caller speech re-arms the classification
  (a new last turn is judged again) but not an episode that already fired.
- Echo: the PC mic hears Iris. An awaiting="bot" start whose
  last_remote_speech is within echo_window_s of last_caller_speech is
  treated as Iris speaking last (no fire). A mutual end "resumed_by You"
  followed within echo_window_s by Bot speech is recorded as ended by Iris.
  Caller turns that overlap a Bot turn by more than half are echo and are
  skipped when choosing the caller's last turn.
- End of call: gate_stop or reason "capture_stopped" ends the episode
  without firing (unless the threshold had already passed while live).
  Live mode also refuses to fire if the holds file has been idle longer
  than max_idle_s (capture probably gone), or if the watcher has been told
  the call ended.
- Batch replay fires only when a later event proves the silence was still
  going at the deadline (no guessing past the end of the file).

Fallback (what it can and cannot do)
------------------------------------
It writes a stall record to ai-memory/stall_events.jsonl and composes ONE
plain status line, with the cause always "unknown". It cannot make the
Grok Bot voice service speak; nothing is played aloud. See STALL_RULE_NOTES
in BUILD_NOTES.md for what would need the Grok Bot app or xAI to change.

Subcommands
-----------
  scan HOLDS [--turns T] [--write]   batch replay; prints episodes; --write
                                     appends detections to the ledger
  watch HOLDS [--turns T]            live tail; appends to the ledger and an
                                     optional --event-file / --status-log
  candidates                         stall records not yet in the
                                     interruption_pass ledger (read-only),
                                     with the suggested pending `record` cmd
  status                             ledger summary
  template                           print the status line

Env overrides for tests: STALL_LEDGER, INTERRUPTION_PASS_LEDGER (read-only).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

# Anti-interruption scaffold master switch (anti_interruption_scaffold.enabled).
try:
    import scaffold_toggle  # noqa: E402
except ImportError:  # run from another folder
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import scaffold_toggle  # noqa: E402

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("America/Phoenix")
except Exception:  # pragma: no cover
    from datetime import timezone
    TZ = timezone(timedelta(hours=-7), "MST")

HERE = Path(__file__).resolve().parent
SCHEMA = "stall_rule/1"
def _iris_project_root():
    """Project root from paths.py (2026-11-24, code review Stage 2). Returns None when this copy
    runs outside the project or paths.py cannot be loaded; the line below then falls back to this
    module's own folder or config search, so a copied module keeps working."""
    try:
        import importlib.util as _ilu, pathlib as _pl
        for _d in _pl.Path(__file__).resolve().parents:
            if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir():
                _s = _ilu.spec_from_file_location("iris_paths", _d / "paths.py")
                _m = _ilu.module_from_spec(_s)
                _s.loader.exec_module(_m)
                return _pl.Path(_m.PROJECT_ROOT)
    except Exception:  # noqa: BLE001
        pass
    return None


PROJECT_ROOT = _iris_project_root()
LEDGER_DEFAULT = (PROJECT_ROOT / "ai-memory" / "stall_events.jsonl") if PROJECT_ROOT else Path(__file__).resolve().parent / "stall_events.jsonl"  # outside the project: beside this file
SILENCE_SRC = Path("/workspace/silence-threshold/src")

# --- silence gate readers: import read-only (no .pyc written there), else copies
def _load_gate_readers():
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        for p in (HERE, SILENCE_SRC):
            if (p / "silence_gate.py").exists() and str(p) not in sys.path:
                sys.path.insert(0, str(p))
        import silence_gate as sg  # type: ignore
        return sg.read_holds, sg.hold_intervals, sg.classify_silence, "imported"
    except Exception:
        return _copy_read_holds, _copy_hold_intervals, _copy_classify_silence, "copied"
    finally:
        sys.dont_write_bytecode = old


def _copy_read_holds(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def _copy_hold_intervals(events, track=None, mutual=False):
    starts, out = {}, []
    s_ev, e_ev = ("mutual_silence_start", "mutual_silence_end") if mutual else ("hold_start", "hold_end")
    for ev in events:
        if mutual or track is None or ev.get("track") == track:
            key = "mutual" if mutual else ev.get("track")
            if ev.get("event") == s_ev:
                starts[key] = ev
            elif ev.get("event") == e_ev and key in starts:
                st = starts.pop(key)
                out.append((datetime.fromisoformat(st["t"]), datetime.fromisoformat(ev["t"]), st))
    for st in starts.values():
        out.append((datetime.fromisoformat(st["t"]), None, st))
    out.sort(key=lambda x: x[0])
    return out


def _copy_classify_silence(events, at):
    for start, end, rec in _copy_hold_intervals(events, mutual=True):
        if start <= at and (end is None or at < end):
            return {"bot": "model_stall_candidate", "caller": "caller_hold"}.get(rec.get("awaiting"), "unknown")
    return None


read_holds, hold_intervals, classify_silence, READERS = _load_gate_readers()

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
DEFAULTS = {
    "threshold_high_s": 20.0,      # question / request / "Iris"
    "threshold_neutral_s": 30.0,   # ordinary statement
    "threshold_unknown_s": 30.0,   # no turn text available
    "threshold_low_s": None,       # acknowledgement / closing: never fires
    "echo_window_s": 1.0,          # same as the gate's default
    "turn_join_gap_s": 1.5,        # caller fragments closer than this are one utterance
    "max_idle_s": 45.0,            # live: holds file idle longer than this -> do not fire
}

STATUS_LINE = "I've stalled on my side; the cause isn't known yet; it's logged and I'm standing by."
BANNED_FALLBACK = ["don't worry", "dont worry", "hang tight", "still here", "i'm still here",
                   "almost there", "bear with me", "no problem at all", "everything is fine",
                   "rest assured"]

# ---------------------------------------------------------------------------
# Expectation of a reply, from the caller's last utterance
# ---------------------------------------------------------------------------
LOW_EXACT = {
    "thank you", "thanks", "thank you so much", "thanks so much", "okay", "ok", "cool", "alright",
    "all right", "mm", "mmm", "mhm", "hmm", "uh huh", "yeah", "yep", "yes", "nice", "got it",
    "good", "great", "perfect", "sounds good", "see you", "see you then", "see you later", "bye",
    "goodbye", "later", "awesome", "sure", "right", "no worries", "good night", "night",
}
LOW_WORDS = {"okay", "ok", "cool", "alright", "thanks", "thank", "you", "yeah", "nice", "mm",
             "good", "great", "so", "um", "uh", "well", "right", "sounds", "perfect", "awesome"}
LOW_PHRASES = ("i'll be right back", "be right back", "take this call", "hold on", "hang on",
               "give me a sec", "give me a minute", "one sec", "stop talking", "brb",
               "i'll call you back", "talk to you later")
HIGH_RE = re.compile(
    r"\b(iris|can you|could you|would you|will you|please|tell me|let me know|look into|check|"
    r"what|why|how|when|where|who|which|do you|are you|did you|is it|is that|have you|should|"
    r"wanna|want you|go ahead|explain|remind me)\b")


def _words(text: str) -> list[str]:
    return re.sub(r"[^a-z' ]+", " ", text.lower()).split()


def expectation(text: str | None) -> str:
    """'high' | 'neutral' | 'low' | 'unknown' for the caller's last utterance."""
    if not text or not text.strip():
        return "unknown"
    w = _words(text)
    j = " ".join(w)
    if "?" in text or re.search(r"\biris\b", j):
        return "high"
    if any(p in j for p in LOW_PHRASES):
        return "low"
    if j in LOW_EXACT or (0 < len(w) <= 3 and all(x in LOW_WORDS for x in w)):
        return "low"
    if HIGH_RE.search(j):
        return "high"
    return "neutral"


def threshold_for(cls: str, cfg: dict) -> float | None:
    return cfg.get(f"threshold_{cls}_s", cfg["threshold_unknown_s"])


# ---------------------------------------------------------------------------
# Turns sidecar (read-only)
# ---------------------------------------------------------------------------
def _dt(v) -> datetime | None:
    if not isinstance(v, str):
        return None
    try:
        d = datetime.fromisoformat(v)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=TZ)


def turns_path_for(holds_path: Path) -> Path:
    name = holds_path.name
    if name.endswith(".holds.jsonl"):
        return holds_path.with_name(name[: -len(".holds.jsonl")] + ".turns.jsonl")
    return holds_path.with_suffix(".turns.jsonl")


def read_turns(path: Path | None) -> list[dict]:
    out = []
    if not path:
        return out
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(r, dict):
                    continue
                s = _dt(r.get("start"))
                try:
                    d = float(r.get("duration_s") or 0)
                except (TypeError, ValueError):
                    continue
                if s is None or r.get("speaker") not in ("You", "Bot"):
                    continue
                out.append({"speaker": r["speaker"], "start": s, "end": s + timedelta(seconds=d),
                            "text": str(r.get("text") or ""), "index": r.get("index")})
    except OSError:
        pass
    out.sort(key=lambda r: r["start"])
    return out


def caller_last_utterance(turns: list[dict], at: datetime, cfg: dict) -> dict | None:
    """The caller's last non-echo utterance that started at or before `at`
    (fragments closer than turn_join_gap_s are joined)."""
    bots = [t for t in turns if t["speaker"] == "Bot"]

    def is_echo(t):
        dur = max((t["end"] - t["start"]).total_seconds(), 0.01)
        for b in bots:
            ov = (min(t["end"], b["end"]) - max(t["start"], b["start"])).total_seconds()
            if ov > 0.5 * dur:
                return True
        return False

    you = [t for t in turns if t["speaker"] == "You" and t["start"] <= at + timedelta(seconds=0.5)
           and not is_echo(t)]
    if not you:
        return None
    group = [you[-1]]
    for t in reversed(you[:-1]):
        if (group[0]["start"] - t["end"]).total_seconds() <= cfg["turn_join_gap_s"]:
            group.insert(0, t)
        else:
            break
    return {"text": " ".join(g["text"] for g in group).strip(), "last_fragment": group[-1]["text"],
            "start": group[0]["start"], "end": group[-1]["end"], "index": group[-1]["index"]}


def utterance_expectation(utt: dict | None) -> str:
    """A closing fragment at the very end ("... Thank you.") wins: the caller
    signed off. Otherwise the joined utterance is judged (so "Iris" + "are
    you there" still counts as high)."""
    if not utt:
        return "unknown"
    if expectation(utt.get("last_fragment")) == "low":
        return "low"
    return expectation(utt.get("text"))


# ---------------------------------------------------------------------------
# Detector
# ---------------------------------------------------------------------------
def label(dt: datetime) -> str:
    return dt.astimezone(TZ).strftime("%Y-%m-%d %-I:%M:%S %p MST")


def written_at(ev: dict) -> datetime | None:
    """When the gate wrote the event (start events are back-dated in `t`)."""
    return _dt(ev.get("flagged_at")) or _dt(ev.get("t"))


class StallDetector:
    """Feed holds events in file order; call tick(now) for the live clock.
    on_fire(record) is called once per stall episode."""

    def __init__(self, cfg: dict | None = None, turns_provider: Callable[[], list[dict]] | None = None,
                 call_id: str = "", source: str = "", mode: str = "replay",
                 on_fire: Callable[[dict], None] | None = None,
                 on_close: Callable[[dict], None] | None = None):
        self.cfg = dict(DEFAULTS, **(cfg or {}))
        self.turns_provider = turns_provider or (lambda: [])
        self.call_id, self.source, self.mode = call_id, source, mode
        self.on_fire, self.on_close = on_fire, on_close
        self.fires: list[dict] = []
        self.closes: list[dict] = []
        self.candidates: list[dict] = []   # every awaiting=bot silence, with its verdict
        self.skipped: dict[str, int] = {}
        self.malformed = 0
        self.ended = False
        self.started = False
        self.pending: dict | None = None    # the open awaiting=bot mutual silence
        self.fired_key: str | None = None   # episode already fired (until Iris speaks)
        self.fired_rec: dict | None = None
        self.last_write: datetime | None = None
        self.last_mutual_end: dict | None = None

    # ---- helpers
    def _skip(self, why):
        self.skipped[why] = self.skipped.get(why, 0) + 1

    def _bot_spoke(self, at: datetime, how: str):
        """Iris spoke: close a fired episode and re-arm."""
        if self.fired_rec is not None:
            self._close(at, ended_by=f"Iris ({how})")
        self.fired_key = None
        self.fired_rec = None
        if self.pending is not None:
            self.candidates[-1]["verdict"] = self.candidates[-1].get("verdict") or "ended_by_iris"
            self.pending = None

    def _close(self, at: datetime, ended_by: str):
        rec = self.fired_rec
        if rec is None:
            return
        last_bot = _dt(rec.get("last_remote_speech"))
        start = _dt(rec["start"])
        c = {
            "schema": SCHEMA, "kind": "stall_closed", "stall_id": rec.get("id"),
            "call_id": self.call_id, "episode_key": rec["episode_key"],
            "end": at.isoformat(), "end_label": label(at),
            "duration_s": round((at - start).total_seconds(), 3),
            "model_silence_s": round((at - last_bot).total_seconds(), 3) if last_bot else None,
            "ended_by": ended_by, "mode": self.mode,
        }
        self.closes.append(c)
        if self.on_close:
            self.on_close(c)
        self.fired_rec = None

    # ---- clock
    def tick(self, now: datetime, live: bool = False) -> dict | None:
        p = self.pending
        if p is None or self.ended or p.get("fired") or p.get("suppressed"):
            return None
        turns = self.turns_provider()
        utt = caller_last_utterance(turns, p["start"], self.cfg) if turns else None
        cls = utterance_expectation(utt)
        th = threshold_for(cls, self.cfg)
        p["class"], p["utterance"], p["threshold_s"] = cls, utt, th
        if self.candidates:
            self.candidates[-1].update(expectation=cls, threshold_s=th,
                                       caller_last_turn=utt["text"] if utt else None)
        if th is None:
            return None
        deadline = p["start"] + timedelta(seconds=th)
        if now < deadline:
            return None
        if live and self.last_write and (now - self.last_write).total_seconds() > self.cfg["max_idle_s"]:
            self._skip("idle_stream_no_fire")
            p["suppressed"] = True
            return None
        return self._fire(deadline if not live else now, deadline)

    def _fire(self, detected: datetime, deadline: datetime) -> dict:
        p = self.pending
        p["fired"] = True
        self.fired_key = p["key"]
        # cross-check with the gate's own reader
        gate_view = classify_silence(p["events"], p["start"] + timedelta(seconds=0.001))
        utt = p.get("utterance")
        last_bot = _dt(p["ev"].get("last_remote_speech"))
        rec = {
            "schema": SCHEMA, "kind": "stall_detected", "status": "pending",
            "call_id": self.call_id, "source": self.source, "mode": self.mode,
            "episode_key": p["key"],
            "start": p["start"].isoformat(), "start_label": label(p["start"]),
            "detected_at": detected.isoformat(), "detected_label": label(detected),
            "duration_at_detection_s": round((detected - p["start"]).total_seconds(), 3),
            "threshold_s": p["threshold_s"], "expectation": p["class"],
            "caller_last_turn": utt["text"] if utt else None,
            "caller_last_turn_index": utt["index"] if utt else None,
            "awaiting": "bot", "gate_classification": gate_view,
            "last_caller_speech": p["ev"].get("last_caller_speech"),
            "last_remote_speech": p["ev"].get("last_remote_speech"),
            "model_silence_at_detection_s": round((detected - last_bot).total_seconds(), 3) if last_bot else None,
            "cause": "unknown",
            "status_line": STATUS_LINE,
            "statement": compose_statement(round((detected - p["start"]).total_seconds())),
            "delivered_aloud": False,
            "interruption_pass": "miss candidate; pending until Drayden confirms (not written to that ledger)",
        }
        self.candidates[-1]["verdict"] = "fired"
        self.fired_rec = rec
        self.fires.append(rec)
        if self.on_fire:
            self.on_fire(rec)
        return rec

    # ---- events
    def feed(self, ev: Any, live: bool = False) -> dict | None:
        if not isinstance(ev, dict) or not isinstance(ev.get("event"), str):
            self.malformed += 1
            return None
        kind = ev["event"]
        w = written_at(ev)
        t = _dt(ev.get("t"))
        if t is None or w is None:
            self.malformed += 1
            return None
        fired = None
        # the clock runs up to this event before the event is applied (batch)
        if not live:
            fired = self.tick(w if kind.endswith("_start") else t)
        self.last_write = w
        if kind == "gate_start":
            if self.started:   # a second call in one stream: start clean
                self.pending, self.fired_key, self.fired_rec = None, None, None
                self.ended, self.last_mutual_end = False, None
            self.started = True
            cfg = ev.get("config") or {}
            if isinstance(cfg.get("echo_window_s"), (int, float)):
                self.cfg["echo_window_s"] = float(cfg["echo_window_s"])
            return fired
        if self.ended:
            self._skip("after_call_end")
            return fired
        reason = ev.get("reason")
        if kind == "gate_stop" or reason == "capture_stopped":
            if self.pending is not None and not self.pending.get("fired"):
                self.candidates[-1]["verdict"] = self.candidates[-1].get("verdict") or "call_ended"
            if self.fired_rec is not None:
                self._close(t, ended_by="call ended (capture stopped)")
            self.pending = None
            self.ended = True
            return fired
        if kind == "mutual_silence_start":
            return self._on_mutual_start(ev, t) or fired
        if kind == "mutual_silence_progress":
            return fired
        if kind == "mutual_silence_end":
            self.last_mutual_end = ev
            by = ev.get("resumed_by")
            if by == "Bot":
                self._bot_spoke(t, "mutual silence ended by Bot")
            else:
                if self.pending is not None and not self.pending.get("fired"):
                    self.candidates[-1]["verdict"] = self.candidates[-1].get("verdict") or "caller_spoke_first"
                    self.candidates[-1]["ended"] = t.isoformat()
                self.pending = None
            return fired
        if kind == "hold_end" and ev.get("track") == "Bot" and reason == "speech_resumed":
            lme = self.last_mutual_end
            lme_t = _dt(lme.get("t")) if lme else None
            echo_adj = bool(lme and lme.get("resumed_by") == "You" and lme_t is not None
                            and abs((t - lme_t).total_seconds()) <= self.cfg["echo_window_s"])
            if echo_adj and self.candidates and self.candidates[-1].get("verdict") == "caller_spoke_first":
                self.candidates[-1]["verdict"] = "ended_by_iris (echo-adjusted: mic heard Iris first)"
            self._bot_spoke(t, "speech resumed" + (", echo-adjusted" if echo_adj else ""))
            return fired
        if kind == "hold_start" and ev.get("track") == "Bot":
            # Bot silence began at t, so Iris spoke just before it.
            if self.fired_key is not None and _dt(self.fired_key) and t > _dt(self.fired_key) + timedelta(seconds=0.5):
                self._bot_spoke(t, "new Bot silence after speech")
            return fired
        return fired

    def _on_mutual_start(self, ev: dict, t: datetime) -> dict | None:
        aw = ev.get("awaiting")
        if aw != "bot":
            self._skip("caller_silence" if aw == "caller" else f"awaiting_{aw}")
            return None
        lc, lr = _dt(ev.get("last_caller_speech")), _dt(ev.get("last_remote_speech"))
        if lc is not None and lr is not None and lr >= lc - timedelta(seconds=self.cfg["echo_window_s"]):
            self._skip("echo_guard")
            return None
        key = ev.get("last_remote_speech") or "no-bot-speech-yet"
        if self.fired_key is not None and key != self.fired_key:
            # Iris spoke since the fired episode (newer last_remote_speech)
            self._bot_spoke(t, "newer last_remote_speech")
        cand = {"start": t.isoformat(), "start_label": label(t), "key": key, "verdict": None}
        self.candidates.append(cand)
        if self.fired_key is not None and key == self.fired_key:
            cand["verdict"] = "same_episode_already_fired"
            self._skip("debounced_same_episode")
            self.pending = None
            return None
        self.pending = {"start": t, "key": key, "ev": ev, "events": [ev]}
        return None

    def finish(self):
        """Batch end: an open silence with no later event is not fired."""
        if self.pending is not None and not self.pending.get("fired"):
            self.candidates[-1]["verdict"] = self.candidates[-1].get("verdict") or "no_later_event"
        for c in self.candidates:
            if c["verdict"] is None:
                c["verdict"] = "below_threshold"
        # annotate class/threshold for the report
        return self


def compose_statement(seconds: int) -> str:
    """One structured statement via the base agent's StallRule (read-only
    import); falls back to the same format if the package is unavailable."""
    state = f"I've stalled on my side; no reply from me for {seconds} seconds after your last words"
    actions = ["logged as a stall event"]
    standby = "standing by to answer in context"
    try:
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        if str(HERE) not in sys.path:
            sys.path.insert(0, str(HERE))
        from base_agent.traits import StallRule  # type: ignore
        cfg = json.loads((HERE / "config" / "default.json").read_text(encoding="utf-8"))
        msg = StallRule(cfg).compose("stall", state, actions, standby)
        sys.dont_write_bytecode = old
        if msg:
            return msg
    except Exception:
        pass
    msg = f"State: {state}. Cause: unknown. Corrective actions: {actions[0]}. Stand-by: {standby}."
    check_no_loop(msg)
    return msg


def check_no_loop(text: str) -> None:
    low = text.lower()
    for b in BANNED_FALLBACK:
        if b in low:
            raise ValueError(f"looping reassurance: {b!r}")


check_no_loop(STATUS_LINE)

# ---------------------------------------------------------------------------
# Ledger
# ---------------------------------------------------------------------------
def ledger_path() -> Path:
    return Path(os.environ.get("STALL_LEDGER", str(LEDGER_DEFAULT)))


def load_ledger(path: Path | None = None) -> list[dict]:
    p = path or ledger_path()
    rows = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                rows.append(r)
    return rows


def append_ledger(rec: dict, path: Path | None = None) -> dict | None:
    """Append-only. Refuses a duplicate detection (same call + episode)."""
    p = path or ledger_path()
    rows = load_ledger(p)
    if rec["kind"] == "stall_detected":
        for r in rows:
            if r.get("kind") == "stall_detected" and r.get("call_id") == rec.get("call_id") \
                    and r.get("episode_key") == rec.get("episode_key"):
                rec["id"] = r.get("id")
                return None
        day = _dt(rec["start"]).astimezone(TZ).strftime("%Y%m%d")
        n = 1 + sum(1 for r in rows if r.get("kind") == "stall_detected" and str(r.get("id", "")).startswith(f"ST-{day}-"))
        rec["id"] = f"ST-{day}-{n:03d}"
        rec["recorded_at"] = label(datetime.now(TZ))
    else:
        for r in rows:
            if r.get("kind") == "stall_closed" and r.get("call_id") == rec.get("call_id") \
                    and r.get("episode_key") == rec.get("episode_key"):
                return None
        if not rec.get("stall_id"):
            for r in rows:
                if r.get("kind") == "stall_detected" and r.get("call_id") == rec.get("call_id") \
                        and r.get("episode_key") == rec.get("episode_key"):
                    rec["stall_id"] = r.get("id")
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


# ---------------------------------------------------------------------------
# Batch and live drivers
# ---------------------------------------------------------------------------
def call_id_for(path: Path) -> str:
    n = path.name
    return n[: -len(".holds.jsonl")] if n.endswith(".holds.jsonl") else path.stem


def scan(holds: Path, turns: Path | None = None, cfg: dict | None = None, write: bool = False,
         ledger: Path | None = None, events: list | None = None) -> StallDetector:
    tp = turns if turns is not None else turns_path_for(holds)
    turn_rows = read_turns(tp) if tp and Path(tp).exists() else []
    on_fire = (lambda r: append_ledger(r, ledger)) if write else None
    on_close = (lambda r: append_ledger(r, ledger)) if write else None
    det = StallDetector(cfg, lambda: turn_rows, call_id_for(holds), str(holds), "replay", on_fire, on_close)
    if not scaffold_toggle.enabled():
        return det.finish()  # scaffold off: nothing is fed, nothing fires or is written
    if events is None:
        events = _raw_events(holds)
    for ev in events:
        det.feed(ev)
    return det.finish()


def _raw_events(path: Path) -> list:
    """Like read_holds, but keeps non-object JSON so it is counted as malformed."""
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    out.append(None)
    except OSError:
        pass
    return out


class Tail:
    """Incremental reader that never returns a half-written line."""

    def __init__(self, path: Path, from_start: bool = True):
        self.path, self.pos, self.buf = path, 0, ""
        if not from_start and path.exists():
            self.pos = path.stat().st_size

    def read(self) -> list:
        try:
            with open(self.path, encoding="utf-8") as f:
                f.seek(self.pos)
                chunk = f.read()
                self.pos = f.tell()
        except OSError:
            return []
        self.buf += chunk
        lines = self.buf.split("\n")
        self.buf = lines.pop()
        out = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                out.append(None)
        return out


def watch(holds: Path, turns: Path | None = None, cfg: dict | None = None, ledger: Path | None = None,
          event_file: Path | None = None, status_log: Path | None = None, poll_s: float = 1.0,
          clock: Callable[[], datetime] | None = None, stop: Callable[[], bool] | None = None,
          max_loops: int | None = None, notify: Callable[[str], None] | None = None) -> StallDetector:
    clock = clock or (lambda: datetime.now(TZ))
    tp = turns if turns is not None else turns_path_for(holds)

    def emit(rec):
        out = append_ledger(rec, ledger)
        line = f"{label(clock())} STALL {rec.get('call_id')}: {rec['status_line']}"
        for p in (event_file,):
            if p:
                with open(p, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if status_log:
            with open(status_log, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        if notify:
            try:
                notify(rec["status_line"])
            except Exception:
                pass
        return out

    def close(rec):
        append_ledger(rec, ledger)
        if event_file:
            with open(event_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    det = StallDetector(cfg, lambda: read_turns(tp) if tp else [], call_id_for(holds), str(holds),
                        "live", emit, close)
    if not scaffold_toggle.enabled():
        return det  # scaffold off: no tailing, no stall statements, no ledger rows
    tail = Tail(holds)
    loops = 0
    while True:
        for ev in tail.read():
            det.feed(ev, live=True)
        det.tick(clock(), live=True)
        loops += 1
        if det.ended or (stop and stop()) or (max_loops is not None and loops >= max_loops):
            break
        time.sleep(poll_s)
    return det


# ---------------------------------------------------------------------------
# interruption_pass integration (read-only)
# ---------------------------------------------------------------------------
def candidates(ledger: Path | None = None) -> list[dict]:
    rows = load_ledger(ledger)
    ip_rows: list[dict] = []
    try:
        old = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        if str(HERE) not in sys.path:
            sys.path.insert(0, str(HERE))
        import interruption_pass as ip  # type: ignore
        sys.dont_write_bytecode = old
        ip_rows = ip.load_entries(ip.paths()["ledger"])
    except Exception:
        ip_rows = []
    closes = {r.get("stall_id"): r for r in rows if r.get("kind") == "stall_closed"}
    out = []
    for r in rows:
        if r.get("kind") != "stall_detected":
            continue
        sid = r.get("id")
        if any(sid and sid in json.dumps(x) for x in ip_rows):
            continue
        c = closes.get(sid)
        end = c.get("end_label") if c else None
        cmd = ("python3 /workspace/iris/jobs/base-agent/interruption_pass.py record --type iris_result "
               f"--call-id {r.get('call_id')} --start-time \"{r.get('start_label')}\""
               + (f" --end-time \"{end}\"" if end else "")
               + f" --reason \"model-side stall {sid} (cause unknown)\" --notes \"from stall ledger {sid}; "
               "type to be confirmed by Drayden\" --log-source " + str(r.get("source")))
        out.append({"stall_id": sid, "call_id": r.get("call_id"), "start": r.get("start_label"),
                    "end": end, "status": "pending", "suggested_command": cmd})
    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _report(det: StallDetector) -> str:
    lines = [f"call {det.call_id}  readers: silence_gate {READERS}"]
    for c in det.candidates:
        lines.append(f"  awaiting=bot silence {c['start_label']}  [{c.get('expectation', '-')}, threshold "
                     f"{c.get('threshold_s', '-')} s]  verdict: {c['verdict']}  last caller turn: "
                     f"{c.get('caller_last_turn')!r}")
    for f in det.fires:
        lines.append(f"  FIRE {f.get('id', '(not written)')} start {f['start_label']} detected "
                     f"{f['detected_label']} after {f['duration_at_detection_s']} s "
                     f"[{f['expectation']}, threshold {f['threshold_s']} s] last caller turn: "
                     f"{f['caller_last_turn']!r}")
    for c in det.closes:
        lines.append(f"  CLOSED {c['end_label']} duration {c['duration_s']} s, model silence "
                     f"{c['model_silence_s']} s, ended by {c['ended_by']}")
    lines.append(f"  fires: {len(det.fires)}  skipped: {det.skipped}  malformed lines: {det.malformed}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("scan", "watch"):
        s = sub.add_parser(name)
        s.add_argument("holds")
        s.add_argument("--turns")
        s.add_argument("--threshold-high", type=float)
        s.add_argument("--threshold-neutral", type=float)
        s.add_argument("--ledger")
        if name == "scan":
            s.add_argument("--write", action="store_true")
            s.add_argument("--json", action="store_true")
        else:
            s.add_argument("--event-file")
            s.add_argument("--status-log")
            s.add_argument("--poll", type=float, default=1.0)
    sub.add_parser("candidates")
    sub.add_parser("status")
    sub.add_parser("template")
    a = ap.parse_args(argv)
    if a.cmd in ("scan", "watch") and not scaffold_toggle.enabled():
        print(f"{scaffold_toggle.DISABLED_MESSAGE}; '{a.cmd}' skipped (candidates, status and template still work)")
        return 0
    if a.cmd in ("scan", "watch"):
        cfg = {}
        if a.threshold_high:
            cfg["threshold_high_s"] = a.threshold_high
        if a.threshold_neutral:
            cfg["threshold_neutral_s"] = a.threshold_neutral
            cfg["threshold_unknown_s"] = a.threshold_neutral
        led = Path(a.ledger) if a.ledger else None
        turns = Path(a.turns) if a.turns else None
        if a.cmd == "scan":
            det = scan(Path(a.holds), turns, cfg, a.write, led)
            if a.json:
                print(json.dumps({"fires": det.fires, "closes": det.closes, "candidates": det.candidates,
                                  "skipped": det.skipped, "malformed": det.malformed}, indent=2, default=str))
            else:
                print(_report(det))
            return 0
        det = watch(Path(a.holds), turns, cfg, led, Path(a.event_file) if a.event_file else None,
                    Path(a.status_log) if a.status_log else None, a.poll)
        print(_report(det))
        return 0
    if a.cmd == "candidates":
        for c in candidates():
            print(json.dumps(c, ensure_ascii=False))
        return 0
    if a.cmd == "status":
        rows = load_ledger()
        d = [r for r in rows if r.get("kind") == "stall_detected"]
        print(f"ledger: {ledger_path()}  detections: {len(d)}  closed: "
              f"{sum(1 for r in rows if r.get('kind') == 'stall_closed')}")
        for r in d:
            print(f"  {r.get('id')} {r.get('call_id')} {r.get('start_label')} +{r.get('duration_at_detection_s')}s "
                  f"[{r.get('expectation')}] {r.get('status')}")
        return 0
    if a.cmd == "template":
        print(STATUS_LINE)
        print(compose_statement(20))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
