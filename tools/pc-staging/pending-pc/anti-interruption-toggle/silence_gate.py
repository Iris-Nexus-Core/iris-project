#!/usr/bin/env python3
"""Silence threshold for buffered call audio: trim caps and hold events.

Owner: the owner; Prepared by: Iris, at the direction of Drayden.
Built 2026-11-16 (Monday), approved 9:13 PM MST on voice call 26046414.
Build sequence item: "silence threshold for buffered audio" (just before the
stall rule). Related: "harden the pass condition", point 4 (long mutes are a
separate case).

What it does
------------
1. Trim cap (per turn clip). Before a clip is handed to the speech model,
   silence longer than a cap is cut down to a short pad:
     - leading silence  > max_lead_silence_s     -> keep lead_pad_s
     - internal silence > max_internal_silence_s -> keep internal_keep_s
     - trailing silence > max_trail_silence_s    -> keep trail_pad_s
   Every cut is recorded (source offset, duration) so a time inside the
   trimmed clip maps back to the exact source sample. Nothing about the
   clip's start time or source duration changes: duration_s in the turn
   sidecar stays the SOURCE duration, so Opus slicing stays aligned.

2. Hold events (per track, plus both tracks together). When a track has had
   no speech energy for hold_flag_s, a "hold_start" event is written,
   back-dated to where the silence began. "hold_progress" repeats every
   hold_progress_every_s while it lasts, and "hold_end" closes it with the
   total duration. When BOTH tracks are silent for hold_flag_s, a
   "mutual_silence_start" event says who is owed the next word:
     awaiting="bot"    -> the caller spoke last; silence is on the model side
                          (stall candidate)
     awaiting="caller" -> the bot spoke last; this is the caller's silence
                          (hold / mute / thinking), not a model stall
   Events go to logs\\<stem>.holds.jsonl (one JSON object per line, new
   file; the .txt log and .turns.jsonl are never touched).

Clocks: event times are wall-clock ISO-8601 with microseconds in
America/Phoenix, the same clock as turns.jsonl "start" and the Opus sidecar
"timeline_start", so  sample = (t - timeline_start) * rate  on either track.

Configuration: optional silence_threshold.json next to capture_call.py.
Missing or unreadable file -> defaults below. {"enabled": false} turns the
whole thing off. This module never raises into capture: every public entry
point used by capture is wrapped by the caller in try/except as well.
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
    PHOENIX = ZoneInfo("America/Phoenix")
except Exception:  # pragma: no cover
    PHOENIX = timezone(timedelta(hours=-7), "MST")

SCHEMA = "silence_gate/1"
CONFIG_NAME = "silence_threshold.json"

# Anti-interruption scaffold master switch. If the helper cannot be loaded the
# gate behaves as before (enabled); this module still never raises into capture.
try:
    import scaffold_toggle as _scaffold_toggle
except Exception:  # noqa: BLE001
    try:
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parent))
        import scaffold_toggle as _scaffold_toggle
    except Exception:  # noqa: BLE001
        _scaffold_toggle = None


def scaffold_enabled():
    try:
        return True if _scaffold_toggle is None else bool(_scaffold_toggle.enabled())
    except Exception:  # noqa: BLE001
        return True


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
@dataclass
class SilenceConfig:
    enabled: bool = True
    # Same energy test as capture_call.py's VAD so "silence" means the same
    # thing to the turn splitter and to the hold flag.
    vad_threshold: float = 0.015
    block_seconds: float = 0.03
    # --- hold events ---
    hold_flag_s: float = 10.0
    hold_progress_every_s: float = 30.0
    # Bot speech that ends within this window of the caller's last speech is
    # treated as the last word (the Brio mic hears the bot's voice too).
    echo_window_s: float = 1.0
    # --- trim caps (seconds) ---
    trim_enabled: bool = True
    max_lead_silence_s: float = 0.5
    lead_pad_s: float = 0.25
    max_internal_silence_s: float = 1.5
    internal_keep_s: float = 0.5
    max_trail_silence_s: float = 1.0
    trail_pad_s: float = 0.5

    def validate(self):
        problems = []
        for k in ("vad_threshold", "block_seconds", "hold_flag_s", "hold_progress_every_s"):
            if getattr(self, k) <= 0:
                problems.append(f"{k} must be > 0")
        if self.lead_pad_s > self.max_lead_silence_s:
            problems.append("lead_pad_s must be <= max_lead_silence_s")
        if self.internal_keep_s > self.max_internal_silence_s:
            problems.append("internal_keep_s must be <= max_internal_silence_s")
        if self.trail_pad_s > self.max_trail_silence_s:
            problems.append("trail_pad_s must be <= max_trail_silence_s")
        for k in ("lead_pad_s", "internal_keep_s", "trail_pad_s", "echo_window_s"):
            if getattr(self, k) < 0:
                problems.append(f"{k} must be >= 0")
        return problems


def load_config(app_dir=None, status=None):
    """Read silence_threshold.json if present. Never raises."""
    cfg = SilenceConfig()
    if not scaffold_enabled():
        return SilenceConfig(enabled=False, trim_enabled=False), "anti_interruption_scaffold.enabled=false"
    path = Path(app_dir) / CONFIG_NAME if app_dir else None
    if path is None or not path.exists():
        return cfg, "defaults"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        known = set(asdict(cfg).keys())
        unknown = []
        for k, v in (data or {}).items():
            if k.startswith("_"):
                continue  # comments
            if k in known:
                cur = getattr(cfg, k)
                setattr(cfg, k, bool(v) if isinstance(cur, bool) else type(cur)(v))
            else:
                unknown.append(k)
        problems = cfg.validate()
        if problems:
            if status:
                status(f"Silence gate config rejected ({'; '.join(problems)}); using defaults")
            return SilenceConfig(), "defaults (config rejected)"
        if unknown and status:
            status(f"Silence gate config: ignored unknown keys {unknown}")
        return cfg, str(path)
    except Exception as e:
        if status:
            status(f"Silence gate config unreadable ({e!r}); using defaults")
        return SilenceConfig(), "defaults (config unreadable)"


def iso(dt):
    return dt.isoformat(timespec="microseconds")


def now():
    return datetime.now(PHOENIX)


# ---------------------------------------------------------------------------
# 1. Trim cap with an alignment map
# ---------------------------------------------------------------------------
def block_activity(audio, rate, cfg: SilenceConfig):
    """Return a list of booleans, one per block: True = speech energy."""
    import numpy as np
    a = np.asarray(audio, dtype="float32")
    n = max(1, int(round(rate * cfg.block_seconds)))
    out = []
    for i in range(0, len(a), n):
        b = a[i:i + n]
        if len(b) == 0:
            break
        rms = float(np.sqrt(np.mean(np.square(b), dtype=np.float64)))
        out.append(rms >= cfg.vad_threshold)
    return out, n


def silence_runs(activity):
    """[(first_block, n_blocks), ...] for runs of silent blocks."""
    runs = []
    start = None
    for i, sp in enumerate(activity):
        if not sp and start is None:
            start = i
        elif sp and start is not None:
            runs.append((start, i - start))
            start = None
    if start is not None:
        runs.append((start, len(activity) - start))
    return runs


def trim_clip(audio, rate, cfg: SilenceConfig):
    """Cap silence in a clip. Returns (trimmed_audio, meta).

    meta = {
      "source_samples": int, "kept_samples": int, "trimmed_s": float,
      "cuts": [{"src_start": sample, "samples": n, "where": lead|internal|trail}],
      "segments": [[src_start, dst_start, length], ...]   # kept pieces
    }
    Map a trimmed-clip sample back to source with map_to_source(meta, i).
    If nothing is cut, meta["cuts"] is [] and audio is returned unchanged.
    """
    import numpy as np
    a = np.asarray(audio, dtype="float32")
    total = int(len(a))
    meta = {"source_samples": total, "kept_samples": total, "trimmed_s": 0.0,
            "rate_hz": int(rate), "cuts": [], "segments": [[0, 0, total]]}
    if total == 0 or not cfg.trim_enabled or not scaffold_enabled():
        return a, meta
    act, n = block_activity(a, rate, cfg)
    if not any(act):
        # All silence: nothing to align to. Keep a short pad only.
        keep = min(total, int(round(cfg.lead_pad_s * rate)))
        meta.update(kept_samples=keep, trimmed_s=round((total - keep) / rate, 3),
                    cuts=[{"src_start": keep, "samples": total - keep, "where": "all_silent"}] if total > keep else [],
                    segments=[[0, 0, keep]])
        return a[:keep].copy(), meta
    cuts = []  # (src_start, n_samples, where)
    for first, length in silence_runs(act):
        s0 = first * n
        s1 = min(total, (first + length) * n)
        dur = (s1 - s0) / rate
        if first == 0:
            if dur > cfg.max_lead_silence_s:
                keep = int(round(cfg.lead_pad_s * rate))
                # cut the EARLY part, keep the pad right before speech
                cuts.append((s0, (s1 - s0) - keep, "lead"))
        elif s1 >= total:
            if dur > cfg.max_trail_silence_s:
                keep = int(round(cfg.trail_pad_s * rate))
                cuts.append((s0 + keep, (s1 - s0) - keep, "trail"))
        else:
            if dur > cfg.max_internal_silence_s:
                keep = int(round(cfg.internal_keep_s * rate))
                half = keep // 2
                # keep half the pad after the last word and half before the next
                cuts.append((s0 + half, (s1 - s0) - keep, "internal"))
    cuts = [c for c in cuts if c[1] > 0]
    if not cuts:
        return a, meta
    pieces, segments = [], []
    src = dst = 0
    for c0, cn, _w in cuts:
        if c0 > src:
            pieces.append(a[src:c0])
            segments.append([src, dst, c0 - src])
            dst += c0 - src
        src = c0 + cn
    if src < total:
        pieces.append(a[src:total])
        segments.append([src, dst, total - src])
        dst += total - src
    out = np.concatenate(pieces) if pieces else a[:0]
    meta.update(
        kept_samples=int(len(out)),
        trimmed_s=round((total - len(out)) / rate, 3),
        cuts=[{"src_start": int(c0), "samples": int(cn), "where": w} for c0, cn, w in cuts],
        segments=[[int(x) for x in s] for s in segments],
    )
    return out, meta


def map_to_source(meta, i):
    """Map a sample index in the trimmed clip to its source sample index."""
    for src, dst, length in meta["segments"]:
        if dst <= i < dst + length:
            return src + (i - dst)
    if meta["segments"]:
        src, dst, length = meta["segments"][-1]
        if i == dst + length:
            return src + length
    raise IndexError(i)


def map_to_trimmed(meta, s):
    """Map a source sample to the trimmed clip, or None if it was cut."""
    for src, dst, length in meta["segments"]:
        if src <= s < src + length:
            return dst + (s - src)
    return None


def compact_trim_meta(meta, started=None):
    """Seconds-based summary for the turns sidecar (only when cuts happened)."""
    r = meta["rate_hz"]
    out = {
        "schema": SCHEMA,
        "source_s": round(meta["source_samples"] / r, 3),
        "kept_s": round(meta["kept_samples"] / r, 3),
        "trimmed_s": meta["trimmed_s"],
        "cuts": [[c["where"], round(c["src_start"] / r, 3), round(c["samples"] / r, 3)] for c in meta["cuts"]],
        "segments": meta["segments"],
    }
    if started is not None:
        out["note"] = "cuts are [where, offset_s from start, duration_s]; segments are [src, dst, len] samples at rate_hz"
    return out


# ---------------------------------------------------------------------------
# 2. Hold events
# ---------------------------------------------------------------------------
class HoldLog:
    """Append-only JSONL writer for hold events. Thread-safe, never raises."""

    def __init__(self, path, status=None):
        self.path = Path(path) if path else None
        self.status = status
        self._lock = threading.Lock()
        self.count = 0
        self.failed = False
        self.memory = []  # last events, for tests and the heartbeat

    def write(self, rec):
        if not scaffold_enabled():
            return  # scaffold off: no hold events are written
        rec = dict(rec)
        rec.setdefault("schema", SCHEMA)
        with self._lock:
            self.count += 1
            rec["seq"] = self.count
            self.memory.append(rec)
            if len(self.memory) > 200:
                del self.memory[:100]
            if self.path is None:
                return rec
            try:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass
            except OSError as e:
                if not self.failed and self.status:
                    self.status(f"Hold log write failed (capture continues): {e}")
                self.failed = True
        return rec


class TrackState:
    def __init__(self, name, t0):
        self.name = name
        self.samples = 0               # samples received on this track
        self.blocks = 0
        self.last_speech_end = None    # wall time
        self.ever_spoke = False
        self.silence_since = t0        # wall time the current silence began
        self.hold_open = False
        self.hold_start = None
        self.last_progress = None
        self.holds = 0
        self.hold_total_s = 0.0


class HoldTracker:
    """Track silence on the caller ("You") and remote ("Bot") tracks.

    Feed it with block(track, is_speech, wall_time) from the VAD and call
    tick(wall_time) about every 0.2 s from the capture loop (the loopback can
    deliver no packets at all while the app is quiet, so silence must also be
    measured on the wall clock, not only by counting samples).
    """

    CALLER = "You"

    def __init__(self, cfg: SilenceConfig, log: HoldLog, t0=None, remote="Bot",
                 status=None):
        self.cfg = cfg
        self.log = log
        self.status = status
        self.t0 = t0 or now()
        self.remote = remote
        self.tracks = {self.CALLER: TrackState(self.CALLER, self.t0),
                       remote: TrackState(remote, self.t0)}
        self.mutual_open = False
        self.mutual_start = None
        self.mutual_awaiting = None
        self.mutual_last_progress = None
        self._lock = threading.Lock()
        self.log.write({"event": "gate_start", "t": iso(self.t0),
                        "tracks": [self.CALLER, remote],
                        "config": asdict(cfg)})

    # -- helpers --------------------------------------------------------
    def _off(self, t):
        return round((t - self.t0).total_seconds(), 3)

    def _track(self, name):
        tr = self.tracks.get(name)
        if tr is None:  # a renamed remote label
            tr = self.tracks[name] = TrackState(name, self.t0)
        return tr

    def _base(self, event, t, track=None):
        rec = {"event": event, "t": iso(t), "t_offset_s": self._off(t)}
        if track is not None:
            rec["track"] = track
        return rec

    def awaiting(self):
        """Who owes the next word, judged from who spoke last."""
        you = self.tracks[self.CALLER].last_speech_end
        bot = None
        for n, tr in self.tracks.items():
            if n != self.CALLER and tr.last_speech_end and (bot is None or tr.last_speech_end > bot):
                bot = tr.last_speech_end
        if you is None and bot is None:
            return "unknown", None, None
        if bot is not None and (you is None or bot >= you - timedelta(seconds=self.cfg.echo_window_s)):
            return "caller", you, bot   # bot spoke last (mic echo allowed for)
        return "bot", you, bot          # caller spoke last

    # -- inputs ---------------------------------------------------------
    def block(self, track, is_speech, t=None, n_samples=0):
        t = t or now()
        with self._lock:
            tr = self._track(track)
            tr.blocks += 1
            tr.samples += int(n_samples)
            if is_speech:
                if tr.hold_open:
                    self._close_hold(tr, t)
                tr.last_speech_end = t
                tr.ever_spoke = True
                tr.silence_since = None
                if self.mutual_open:
                    self._close_mutual(t, resumed_by=track)
            else:
                if tr.silence_since is None:
                    tr.silence_since = t
            self._check(t)

    def tick(self, t=None):
        t = t or now()
        with self._lock:
            for tr in self.tracks.values():
                # No packets at all also counts as silence on the wall clock.
                if tr.silence_since is None and tr.last_speech_end is not None:
                    if (t - tr.last_speech_end).total_seconds() > max(0.5, 3 * self.cfg.block_seconds):
                        tr.silence_since = tr.last_speech_end
            self._check(t)

    def close(self, t=None):
        t = t or now()
        with self._lock:
            for tr in self.tracks.values():
                if tr.hold_open:
                    self._close_hold(tr, t, reason="capture_stopped")
            if self.mutual_open:
                self._close_mutual(t, resumed_by=None, reason="capture_stopped")
            summary = {n: {"holds": tr.holds, "hold_total_s": round(tr.hold_total_s, 3),
                           "samples": tr.samples} for n, tr in self.tracks.items()}
            self.log.write(dict(self._base("gate_stop", t), summary=summary))

    # -- state machine --------------------------------------------------
    def _check(self, t):
        flag = self.cfg.hold_flag_s
        every = self.cfg.hold_progress_every_s
        for tr in self.tracks.values():
            if tr.silence_since is None:
                continue
            silent_for = (t - tr.silence_since).total_seconds()
            if not tr.hold_open and silent_for >= flag:
                tr.hold_open = True
                tr.hold_start = tr.silence_since
                tr.last_progress = t
                aw, you, bot = self.awaiting()
                rec = self._base("hold_start", tr.hold_start, tr.name)
                rec.update(flagged_at=iso(t), flagged_after_s=round(silent_for, 3),
                           threshold_s=flag, awaiting=aw,
                           kind="caller_silence" if tr.name == self.CALLER else "remote_silence")
                self.log.write(rec)  # per-track: sidecar only, keeps capture_status.log quiet
            elif tr.hold_open and (t - tr.last_progress).total_seconds() >= every:
                tr.last_progress = t
                rec = self._base("hold_progress", t, tr.name)
                rec.update(hold_start=iso(tr.hold_start),
                           held_s=round((t - tr.hold_start).total_seconds(), 3))
                self.log.write(rec)
        # both tracks silent?
        all_silent = all(tr.silence_since is not None for tr in self.tracks.values())
        if all_silent and not self.mutual_open:
            since = max(tr.silence_since for tr in self.tracks.values())
            silent_for = (t - since).total_seconds()
            if silent_for >= flag:
                aw, you, bot = self.awaiting()
                self.mutual_open = True
                self.mutual_start = since
                self.mutual_awaiting = aw
                self.mutual_last_progress = t
                rec = self._base("mutual_silence_start", since)
                rec.update(flagged_at=iso(t), flagged_after_s=round(silent_for, 3),
                           threshold_s=flag, awaiting=aw,
                           last_caller_speech=iso(you) if you else None,
                           last_remote_speech=iso(bot) if bot else None,
                           meaning=("caller spoke last; silence is on the model side (stall candidate)"
                                    if aw == "bot" else
                                    "remote spoke last; this is the caller's silence, not a model stall"
                                    if aw == "caller" else "no speech yet on either track"))
                self.log.write(rec)
                if self.status:
                    self.status(f"HOLD both tracks silent {silent_for:.1f}s, awaiting {aw}")
        elif self.mutual_open and (t - self.mutual_last_progress).total_seconds() >= every:
            self.mutual_last_progress = t
            rec = self._base("mutual_silence_progress", t)
            rec.update(start=iso(self.mutual_start), awaiting=self.mutual_awaiting,
                       held_s=round((t - self.mutual_start).total_seconds(), 3))
            self.log.write(rec)

    def _close_hold(self, tr, t, reason="speech_resumed"):
        held = (t - tr.hold_start).total_seconds()
        rec = self._base("hold_end", t, tr.name)
        rec.update(hold_start=iso(tr.hold_start), held_s=round(held, 3), reason=reason,
                   start_offset_s=self._off(tr.hold_start))
        self.log.write(rec)
        tr.holds += 1
        tr.hold_total_s += held
        tr.hold_open = False
        tr.hold_start = None

    def _close_mutual(self, t, resumed_by, reason="speech_resumed"):
        held = (t - self.mutual_start).total_seconds()
        rec = self._base("mutual_silence_end", t)
        rec.update(start=iso(self.mutual_start), held_s=round(held, 3),
                   awaiting=self.mutual_awaiting, resumed_by=resumed_by, reason=reason)
        self.log.write(rec)
        if self.status:
            self.status(f"HOLD both tracks ended after {held:.1f}s (awaiting {self.mutual_awaiting}, "
                        f"resumed by {resumed_by or '-'}; {reason})")
        self.mutual_open = False
        self.mutual_start = None
        self.mutual_awaiting = None


# ---------------------------------------------------------------------------
# Reader for downstream code (stall detection, pass-condition scoring)
# ---------------------------------------------------------------------------
def holds_path_for(log_path):
    p = Path(log_path)
    return p.with_name(p.stem + ".holds.jsonl")


def read_holds(path):
    """Return the list of events in a holds.jsonl file (bad lines skipped)."""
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


def hold_intervals(events, track=None, mutual=False):
    """[(start_dt, end_dt_or_None, record)] for closed and still-open holds."""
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


def classify_silence(events, at):
    """Who owns the silence at wall time `at`?

    Returns "caller_hold" (remote spoke last, caller is quiet: not a stall),
    "model_stall_candidate" (caller spoke last, remote is quiet), or None if
    no mutual silence of at least the threshold covers `at`.
    """
    for start, end, rec in hold_intervals(events, mutual=True):
        if start <= at and (end is None or at < end):
            return {"bot": "model_stall_candidate", "caller": "caller_hold"}.get(rec.get("awaiting"), "unknown")
    return None
