#!/usr/bin/env python3
"""Shadow pipeline watcher: the fast in-call packager on real call turns, SHADOW ONLY.

Directed by Drayden, Saturday, November 28, 2026, 3:11 PM MST, call bc8fb9dd: build everything up to, but not
including, the pipe into the Grok bot. Every live call turn gets a real packet from the deterministic packager
(context_packager.levers.build_packet) plus a fast-lane section (hot-cache search, no model). Packets are
logged for review against what Iris actually had. Nothing is sent anywhere: no transport is imported or called,
the Qwen llama-server is never contacted, and the packet is never placed in the live view.

Triggers (both, each labelled in the log as input_source):
  raw_asr  Drayden's own words from the box streaming recognizer (/dev/shm/iris-audio/words.jsonl, PC mic
           channel, read-only). A turn ends when no new non-empty final has arrived for TURN_GAP_S and at
           least one empty final followed it, or when Iris's speaker channel (words_iris.jsonl) produces
           words after his last word. Preferred: the call relay paraphrases.
  relay    Each new relayed request in the voice-monitor live capture (the same feed the epicenter daemon
           reads; read-only). Paraphrased; kept as the comparison of what the Grok Bot side was handed.
Live gate: the audio supervisor's published status (/dev/shm/iris-audio/audio_supervisor_status.json,
call_live, fresh). Pauses while GUEST_HERE is set. Runs at nice 19, ionice idle.

Usage: shadow_watcher.py run | start | stop | status | once [--backfill]
Stop file: logs/shadow_pipeline/WATCHER_STOP (respected; never removed by this program).
"""
from __future__ import annotations

import argparse
import copy
import fcntl
import hashlib
import importlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
VO = HERE.parent
sys.path.insert(0, str(VO.parent))          # /workspace/iris/jobs -> import voice-ownership package by path below
sys.path.insert(0, str(VO))
import context_packager                      # noqa: E402
from context_packager import levers as LV    # noqa: E402
from context_packager import Piece, est_tokens, FORMATTERS, sha256_text  # noqa: E402
from context_packager import echo_guard as EG   # noqa: E402  TTS-echo suppression (2026-12-01)
from context_packager import live_context as LC   # noqa: E402  live tail / current-call turns / epicenter freshness (2026-12-01)
from context_packager import mic_source as MS     # noqa: E402  2026-12-03: ONE mic words file (box ASR default, or PC text)
from shadow_pipeline import fast_lane         # noqa: E402
sys.path.insert(0, str(VO.parent.parent / "core"))
import briefing_builder as BB                 # noqa: E402  one builder, full mode (2026-11-28, call f509a432)

TZ = ZoneInfo("America/Phoenix")
ROOT = Path("/workspace/iris")
SHM = Path(os.environ.get("SHADOW_SHM", "/dev/shm/iris-audio"))
WORDS_BOX = SHM / "words.jsonl"            # 2026-12-03: was WORDS; WORDS is now resolved per use (mic_words / __getattr__)
WORDS_PC = SHM / "words_pc.jsonl"          # PC text channel (jobs/audio-cortex/text-channel); used only when the flag says so
WORDS_IRIS = SHM / "words_iris.jsonl"


def mic_words(watcher: bool = False) -> Path:
    """Drayden's words file. Default (flag off / any error) is words.jsonl, exactly as before 2026-12-03."""
    try:
        return MS.path(SHM, MS.watcher_source() if watcher else MS.consumer_source())
    except Exception:
        return WORDS_BOX


def __getattr__(name):            # keeps W.WORDS working for voice_loop.py without editing it
    if name == "WORDS":
        return mic_words()
    raise AttributeError(name)
SUP_STATUS = SHM / "audio_supervisor_status.json"
LIVE_CAPTURE = Path("/workspace/voice-monitor/live-capture")
EPI_HEART = ROOT / "jobs/epicenter-daemon/state/heartbeat.json"
CLOSEOUT_CUR = ROOT / "ai-memory/closeout-buffer/_auto/current.json"
HOT_START = ROOT / "ai-memory/hot/HOT_START.txt"
EPICENTER = ROOT / "ai-memory/hot/epicenter.md"
HOT_RECENT_RAW = ROOT / "ai-memory/hot/recent_raw.md"
LOGDIR = Path(os.environ.get("SHADOW_LOGDIR", VO / "logs/shadow_pipeline"))
LOG = LOGDIR / "shadow_turns.jsonl"
PACKETS = LOGDIR / "packets"
STATE = LOGDIR / "watcher_state.json"
HEALTH = LOGDIR / "health.json"
PIDF = LOGDIR / "watcher.pid"
LOCKF = LOGDIR / "watcher.lock"
STOPF = LOGDIR / "WATCHER_STOP"
CALL_OVERRIDE = LOGDIR / "call_override.json"

TURN_GAP_S = 2.0          # default end-of-turn silence (s). Live value: launcher/config.json "turn_end_silence_s" (2026-12-01, t3385u)
LAUNCHER_CFG = VO / "launcher" / "config.json"
MAX_TURN_S = 60.0
MIN_TURN_WORDS = 3
POLL_S = 0.5
IDLE_POLL_S = 2.0
SUP_FRESH_S = 15.0
PIPELINE_VERSION = 2     # v1 (first 28 turns, 3:16 PM MST) did not reserve the message tokens under the cap
SHADOW_ONLY = True       # hard flag; nothing in this module reads a transport


def now_mst(t: float | None = None) -> str:
    return datetime.fromtimestamp(t if t is not None else time.time(), TZ).strftime("%Y-%m-%d %I:%M:%S %p MST")


def _json(p: Path, default=None):
    try:
        return json.loads(p.read_text())
    except Exception:
        return default


def _sha_file(p: Path) -> tuple[str | None, int]:
    try:
        b = p.read_bytes()
        return hashlib.sha256(b).hexdigest(), len(b)
    except OSError:
        return None, 0


def turn_gap_s() -> float:
    """End-of-turn silence knob, re-read each call so tuning needs no restart: launcher/config.json turn_end_silence_s."""
    try:
        v = float((_json(LAUNCHER_CFG, {}) or {}).get("turn_end_silence_s"))
        return v if 0.5 <= v <= 15 else TURN_GAP_S
    except (TypeError, ValueError):
        return TURN_GAP_S


def last_user_activity(now: float | None = None, lookback_s: float = 30.0, near_iris_s: float = 1.5) -> float:
    """Unix time of the newest sign that Drayden is still talking: any non-empty mic partial or final, ignoring
    ones that fall within near_iris_s of any Iris-channel (speaker) record, which is TTS echo. 0.0 if none."""
    now = time.time() if now is None else now

    def times(path: Path) -> list[tuple[str, float, str]]:
        out = []
        try:
            txt = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return out
        for ln in txt.splitlines()[-400:]:
            try:
                r = json.loads(ln)
            except json.JSONDecodeError:
                continue
            t = float(r.get("box_unix_s") or 0)
            if t >= now - lookback_s and (r.get("text") or "").strip():
                out.append((r.get("kind"), t, r["text"]))
        return out

    iris_t = [t for _, t, _ in times(WORDS_IRIS)]
    best = 0.0
    for _, t, _txt in times(mic_words()):
        if any(abs(t - it) <= near_iris_s for it in iris_t):
            continue
        best = max(best, t)
    return best


def guest_here() -> bool:
    c = _json(ROOT / "config/thinking_box.json", {}) or {}
    return bool(c.get("guest_here")) or (ROOT / "jobs/audio-enrich/GUEST_HERE").is_file()


def _loop_running() -> bool:
    import subprocess as _sp
    r = _sp.run(["pgrep", "-f", "voice-ownership/launcher/voice_loop.py run"], capture_output=True, text=True)
    return bool(r.stdout.strip())


def call_live(now: float) -> tuple[bool, str]:
    # 2026-12-01 (t3339u): our own box loop is the call now; there is no Grok Bot voice call to detect
    if _loop_running():
        return True, "iris box loop running"
    s = _json(SUP_STATUS)
    if not s:
        return False, "no supervisor status"
    age = now - SUP_STATUS.stat().st_mtime
    if age > SUP_FRESH_S:
        return False, f"supervisor status stale {age:.0f}s"
    return bool(s.get("call_live")), "supervisor call_live"


def call_ids() -> dict:
    """Best call identifiers visible on the box (read-only peers). The 8-hex app id is not on disk until the
    call ends; call_override.json (written by the parent from the relay channel) binds it to the PC session."""
    hb = _json(EPI_HEART, {}) or {}
    cur = _json(CLOSEOUT_CUR, {}) or {}
    sess = (cur.get("live_sessions") or [{}])[-1].get("session") if cur.get("live_sessions") else None
    out = {"epicenter_call": hb.get("call"), "pc_session": sess, "call8": None, "call8_source": None}
    ov = _json(CALL_OVERRIDE, {}) or {}
    if ov.get("call8") and (not ov.get("pc_session") or ov.get("pc_session") == sess):
        out["call8"], out["call8_source"] = ov["call8"], ov.get("source", "override")
    return out


# ---------------- raw ASR turns ----------------
def read_finals(path: Path) -> list[dict]:
    out = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for ln in lines:
        try:
            r = json.loads(ln)
        except json.JSONDecodeError:
            continue           # the recognizer may be mid-rewrite (it trims the file in place)
        if r.get("kind") == "final":
            out.append(r)
    return out


def segment_turns(finals: list[dict], iris_finals: list[dict], after: float, now: float,
                  gap: float | None = None, max_len: float = MAX_TURN_S, flush: bool = False,
                  activity_t: float = 0.0) -> list[dict]:
    """Group non-empty mic finals newer than `after` into closed turns. Returns turns in order, each
    {text, first_box_s, last_box_s, word_end, words, closed_by}. The open (still-speaking) tail is not returned
    unless flush=True. 2026-12-01 (t3385u): `gap` is the end-of-turn silence knob (turn_gap_s()); Iris speaking no
    longer closes a turn by itself (it cut Drayden's sentences into fragments), and a turn stays open while
    `activity_t` (newest non-echo mic partial/final) is newer than gap ago."""
    gap = turn_gap_s() if gap is None else gap
    rows = sorted((f for f in finals if f.get("box_unix_s", 0) > after), key=lambda f: f["box_unix_s"])
    iris_t = sorted(f["box_unix_s"] for f in iris_finals if (f.get("text") or "").strip())
    turns, cur = [], []

    def close(by):
        if cur:
            words = [w for f in cur for w in f.get("words") or []]
            turns.append({"text": " ".join(f["text"].strip() for f in cur).strip(),
                          "first_box_s": cur[0]["box_unix_s"], "last_box_s": cur[-1]["box_unix_s"],
                          "word_end": max((w.get("end") or 0) for w in words) if words else None,
                          "n_words": sum(len(f["text"].split()) for f in cur), "closed_by": by})
    empties_after = 0
    for f in rows:
        nonempty = bool((f.get("text") or "").strip())
        if nonempty:
            if cur:
                last = cur[-1]["box_unix_s"]
                if f["box_unix_s"] - last >= gap or f["box_unix_s"] - cur[0]["box_unix_s"] > max_len:
                    close("gap" if f["box_unix_s"] - last >= gap else "max_len")
                    cur = []
            cur.append(f)
            empties_after = 0
        else:
            empties_after += 1
    if cur:
        last = cur[-1]["box_unix_s"]
        quiet_since = max(last, activity_t)
        if now - quiet_since >= gap and (empties_after >= 1 or now - quiet_since >= gap + 1.5):
            close("gap")
        elif flush:
            close("flush")
    return turns


# ---------------- relay items ----------------
def relay_items(after_seq: int) -> list[dict]:
    day = datetime.now(TZ).strftime("%Y-%m-%d")
    p = LIVE_CAPTURE / f"day-{day}.jsonl"
    out = []
    try:
        for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if r.get("type") == "item" and r.get("kind") == "relay" and int(r.get("seq") or 0) > after_seq:
                out.append(r)
    except OSError:
        pass
    return out


# ---------------- packet ----------------
_LEV = {"mtime": None}


def _levers_module():
    """Reload levers.py if another worker changed it (e.g. the where_we_are-always rule)."""
    global LV
    mt = Path(LV.__file__).stat().st_mtime
    if _LEV["mtime"] is not None and mt != _LEV["mtime"]:
        LV = importlib.reload(LV)
    _LEV["mtime"] = mt
    return LV


def build_shadow_packet(user_text: str, query_text: str | None = None, sources: dict | None = None,
                        levers: dict | None = None, segdir: Path | None = None,
                        live: dict | None = None) -> tuple[object, dict]:
    """Deterministic packet + fast-lane section. The fast lane is reserved off the total cap first, so the
    packet stays within total_cap_tokens. The levers packager always keeps where_we_are (source-order head)
    and trims TRIM_FOR_WWA (pinned first) if needed; locked load-time slices are never touched.
    build_packet is called with monitor=False so flags go only into this report / shadow_turns.jsonl.
    Returns (PackagedContext, report)."""
    t0 = time.perf_counter()
    lv = _levers_module()
    base = levers or getattr(lv, "active_levers", lv.baseline)()   # v2 profile (load-in redesign, 2026-11-28)
    cap = base.get("total_cap_tokens") or 8000
    fl = fast_lane.search(query_text if query_text is not None else user_text, segdir=segdir,
                          before_unix=(live or {}).get("fast_before"), now_unix=(live or {}).get("ask_t"))
    t1 = time.perf_counter()
    sources = dict(sources) if sources is not None else BB.load_sources()
    lc_rep = _apply_live_context(base, sources, live)
    fl_text = fast_lane.render(fl)
    fl_tok = est_tokens(fl_text) if fl_text else 0
    lev2 = copy.deepcopy(base)
    # reserve the fast lane and the message itself, so the whole packet (message included) stays within the cap
    lev2["total_cap_tokens"] = max(0, cap - fl_tok - est_tokens(user_text))
    pkt = BB.build("full", user_text, levers=lev2, sources=sources, monitor=False)
    pieces = list(pkt.pieces)
    if fl_text:
        n_lt = sum(1 for p in pieces if p.load_time)
        pieces.insert(n_lt, Piece("fast_lane", fl_text, 1, "context", fl_tok, truncated=False))
    payload = FORMATTERS["chat_window"](pieces, user_text)
    total = est_tokens(user_text) + sum(p.tokens for p in pieces)
    pkt.pieces, pkt.payload, pkt.est_tokens = pieces, payload, total
    t2 = time.perf_counter()
    secs = {p.name: {"tokens": p.tokens, "chars": len(p.text), "trimmed": bool(p.truncated)} for p in pieces}
    wwa_src = (sources.get("where_we_are") or "").strip()
    g_ok = pkt.meta.get("guardrails_sha256") == sha256_text(sources.get("guardrails", ""))
    flags = []
    if base.get("layout") == "v2":   # v2 has no where_we_are; the carried-forward MAIN THREAD must be present instead
        if "main_thread" not in secs:
            flags.append("main_thread_missing")
    elif "where_we_are" not in secs:
        flags.append("where_we_are_dropped" if wwa_src else "where_we_are_source_empty")
    elif secs["where_we_are"]["trimmed"]:
        flags.append("where_we_are_trimmed")
    if total > cap:
        flags.append("over_cap")
    if pkt.dropped:
        flags.append("sections_dropped")
    if any(v["trimmed"] for v in secs.values()):
        flags.append("sections_trimmed")
    if fl.miss_reason:
        flags.append(f"fast_lane_miss:{fl.miss_reason}")
    if not g_ok:
        flags.append("guardrails_hash_mismatch")
    report = {
        "packet_sha256": sha256_text(payload), "packet_tokens": total, "cap_tokens": cap,
        "headroom_tokens": cap - total, "user_tokens": est_tokens(user_text),
        "sections": secs, "dropped": list(pkt.dropped),
        "monitor": {"where_we_are_present": "where_we_are" in secs,
                    "where_we_are_tokens": secs.get("where_we_are", {}).get("tokens", 0),
                    "where_we_are_source_tokens": est_tokens(wwa_src),
                    "within_cap": total <= cap, "guardrails_ok": g_ok, "flags": flags,
                    "cap_report": pkt.meta.get("cap_report") or {}},
        "fast_lane": fl.summary() | {"section_tokens": fl_tok},
        "timing_ms": {"fast_lane": round((t1 - t0) * 1000, 2), "package": round((t2 - t1) * 1000, 2),
                      "total": round((t2 - t0) * 1000, 2)},
        "levers_mtime": _LEV["mtime"],
    }
    if lc_rep:
        report["live_context"] = lc_rep
    return pkt, report


def _apply_live_context(base: dict, sources: dict, live: dict | None) -> dict | None:
    """v2 only (2026-12-01, Drayden t3307s). Mutates `sources` (a copy): live_tail, recent_raw (this call's own raw
    turns), epicenter (stubs resolved, newer relays/replies appended). Returns a small report for the log."""
    if base.get("layout") != "v2" or live is None:
        return None
    cfg = base.get("live_context") or {}
    if not cfg.get("enabled", True):
        return {"enabled": False}
    sp, ask_t, cs = live.get("speech") or [], live["ask_t"], live.get("call_start")
    raw_log = LC.single_raw_log_enabled()
    if raw_log:
        sp = LC.conversation_speech(sp, ask_t=ask_t, since=cs or 0)
    rep = {"enabled": True, "ask_t": round(ask_t, 1), "speech_lines": len(sp), "call_start": cs,
           "single_raw_log": raw_log}
    if base.get("active_turn_extras", {}).get("live_tail", {}).get("include", False):
        sources["live_tail"] = LC.live_tail_text(sp, ask_t, cfg)
        rep["live_tail_tokens"] = est_tokens(sources["live_tail"]) if sources["live_tail"] else 0
    prev = sources.get("recent_raw", "")
    try:                  # 2026-12-01: a previous-call file older than this call is stale; do not carry it in as "continuity"
        if cs and (HOT_RECENT_RAW.stat().st_mtime < cs - 3600):
            prev = ""
    except OSError:
        pass
    if raw_log:
        prev = ""
    cur = LC.current_call_text(sp, ask_t, cs, prev, cfg)
    if cur.strip():
        sources["recent_raw"] = cur
    elif not prev.strip():
        sources["recent_raw"] = ""
    rep["recent_raw_source"] = "current_call" if cur.strip() else ("none_yet" if not prev.strip() else "previous_call_file")
    if sources.get("main_thread"):
        sources["main_thread"] = LC.label_main_thread(sources["main_thread"], ask_t)
    epi0 = sources.get("epicenter", "")
    if raw_log:
        loop_epi = LC.epicenter_from_conversation(epi0, sp, cs, ask_t, cfg)
    else:
        loop_epi = LC.epicenter_from_loop(epi0, live.get("loop_ex") or [], cs, cfg)
    rep["epicenter_source"] = "loop_call" if loop_epi is not None else "file"
    if loop_epi is not None:
        sources["epicenter"] = loop_epi
        rep["epicenter_loop_entries"] = loop_epi.count("\nEp-loop-")
        return rep
    sources["epicenter"] = LC.resolve_epicenter(epi0, live.get("items") or [], ask_t, cs, exclude_from=ask_t, cfg=cfg)
    rep["stubs_resolved"] = epi0.count('"[see anchor]"') - sources["epicenter"].count('"[see anchor]"')
    rep["epicenter_live_entries"] = sources["epicenter"].count("\nEp-live-")
    return rep


def iris_context_snapshot() -> dict:
    """What Iris actually had on the live path at this moment (hashes and sizes only)."""
    hs, hn = _sha_file(HOT_START)
    es, en = _sha_file(EPICENTER)
    head = ""
    try:
        head = EPICENTER.read_text(errors="replace").splitlines()[0][:200]
    except (OSError, IndexError):
        pass
    return {"hot_start_sha256": hs, "hot_start_bytes": hn, "hot_start_tokens_est": (hn + 3) // 4,
            "epicenter_sha256": es, "epicenter_bytes": en, "epicenter_head": head,
            "note": "live path = Grok Bot app memory + HOT_START + epicenter; app-side context is not visible on the box"}


class Watcher:
    def __init__(self):
        LOGDIR.mkdir(parents=True, exist_ok=True)
        PACKETS.mkdir(parents=True, exist_ok=True)
        self.st = _json(STATE, {}) or {}
        self.st.setdefault("asr_after", 0.0)
        self.st.setdefault("relay_seq", None)
        self.st.setdefault("turns", 0)
        self.health = {"pid": os.getpid(), "started": now_mst(), "shadow_only": SHADOW_ONLY,
                       "transport_used": None, "turns_logged": 0, "skipped_short": 0, "errors": 0}
        self.raw = LC.RawSpeechLog(LOGDIR / "raw_speech.jsonl")       # verbatim ASR finals, whole call (2026-12-01)
        self._raw_trim_at = 0.0

    def live_ctx(self, source: str, extra: dict) -> dict:
        ask_t = extra.get("first_box_s") or _mst_to_unix(extra.get("relay_time")) or time.time()
        cs = self.st.get("call_started")
        days = sorted({datetime.fromtimestamp(t, TZ).strftime("%Y-%m-%d") for t in (ask_t - 86400, ask_t, time.time())})
        lo = max(cs or 0, ask_t - 3 * 3600)
        return {"ask_t": ask_t, "call_start": cs, "speech": self.raw.lines(lo, ask_t),
                "items": LC.load_live_items(days),
                "loop_ex": LC.loop_exchanges(cs or (ask_t - 3 * 3600), ask_t)}

    def save(self):
        tmp = STATE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.st, indent=1))
        tmp.replace(STATE)

    def write_health(self, **kw):
        self.health.update(kw, at=now_mst(), at_unix=time.time())
        tmp = HEALTH.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.health, indent=1))
        tmp.replace(HEALTH)

    def log_turn(self, source: str, user_text: str, query_text: str, extra: dict, backfill: bool):
        t_start = time.time()
        try:
            live = self.live_ctx(source, extra)
        except Exception as e:      # live context must never fail a packet
            live = None
            self.health["live_ctx_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        pkt, rep = build_shadow_packet(user_text, query_text, live=live)
        self.st["turns"] += 1
        ids = call_ids()
        tag = ids.get("call8") or ids.get("epicenter_call") or "nocall"
        turn_id = f"{tag}#{source}#{self.st['turns']:04d}"
        pfile = PACKETS / f"{datetime.now(TZ):%Y%m%d-%H%M%S}_{turn_id.replace('#', '_')}.txt"
        pfile.write_text(pkt.payload, encoding="utf-8")
        rec = {"v": PIPELINE_VERSION, "turn_id": turn_id, "time_mst": now_mst(t_start), "unix": round(t_start, 3),
               "shadow_only": True, "used_live": False, "transport": None, "backfill": backfill,
               "input_source": source, "call": ids, "turn_text": user_text, "query_text": query_text,
               **extra, **rep, "packet_file": str(pfile),
               "iris_actual": iris_context_snapshot()}
        if extra.get("last_box_s"):
            rec["latency_s"] = {"detect_after_last_final": round(t_start - extra["last_box_s"], 3),
                                "packet_ready_after_last_final": round(time.time() - extra["last_box_s"], 3)}
            if extra.get("word_end"):
                rec["latency_s"]["packet_ready_after_word_end"] = round(time.time() - extra["word_end"], 3)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.health["turns_logged"] += 1
        self.health["last_turn"] = {"turn_id": turn_id, "time_mst": rec["time_mst"], "source": source,
                                    "packet_tokens": rep["packet_tokens"], "flags": rep["monitor"]["flags"],
                                    "build_ms": rep["timing_ms"]["total"]}
        return rec

    def step(self, now: float, backfill: bool = False, flush: bool = False) -> int:
        n = 0
        mic = mic_words(watcher=True)        # one file for this whole step
        try:
            self.raw.ingest(mic, WORDS_IRIS)
            if now - self._raw_trim_at > 600:
                self._raw_trim_at = now
                self.raw.trim(now)
        except Exception as e:
            self.health["raw_log_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        finals = read_finals(mic)
        iris = read_finals(WORDS_IRIS)
        finals = EG.filter_finals(finals, iris)      # 2026-12-01: drop TTS echo (mic hearing Iris) before turn segmentation
        for t in segment_turns(finals, iris, self.st["asr_after"], now, flush=flush,
                               activity_t=last_user_activity(now)):
            self.st["asr_after"] = t["last_box_s"]
            if t["n_words"] < MIN_TURN_WORDS:
                self.health["skipped_short"] += 1
                continue
            self.log_turn("raw_asr", t["text"], t["text"],
                          {"last_box_s": t["last_box_s"], "first_box_s": t["first_box_s"],
                           "word_end": t["word_end"], "n_words": t["n_words"], "closed_by": t["closed_by"]},
                          backfill)
            n += 1
        items = relay_items(self.st["relay_seq"] if self.st["relay_seq"] is not None else -1)
        if self.st["relay_seq"] is None and not backfill:
            # first run: start at the newest item (do not replay the whole day)
            self.st["relay_seq"] = max([int(i.get("seq") or 0) for i in items], default=0)
            items = []
        seen_ids = set()
        for it in items:
            if it.get("entry_id") in seen_ids:      # the capture can repeat an item
                continue
            seen_ids.add(it.get("entry_id"))
            self.st["relay_seq"] = max(self.st["relay_seq"] or 0, int(it.get("seq") or 0))
            if backfill and time.time() - _mst_to_unix(it.get("time")) > 1800:
                continue
            txt = it.get("text") or ""
            self.log_turn("relay", txt, txt,
                          {"relay_entry_id": it.get("entry_id"), "relay_time": it.get("time"),
                           "relay_sha256": sha256_text(txt)}, backfill)
            n += 1
        self.save()
        return n

    def run(self):
        os.nice(19) if os.nice(0) < 19 else None
        subprocess.run(["ionice", "-c3", "-p", str(os.getpid())], capture_output=True)
        PIDF.write_text(str(os.getpid()))
        live_prev = None
        first = not self.st.get("asr_after")      # fresh state: what is already in the buffers is backfill
        while not STOPF.exists():
            now = time.time()
            try:
                live, why = call_live(now)
                if guest_here():
                    self.write_health(state="paused_guest_here", call_live=live)
                    time.sleep(IDLE_POLL_S)
                    continue
                if live:
                    if not live_prev:       # call just started: remember when (live context uses it as the call's start)
                        ph = _json(HEALTH, {}) or {}
                        same_call = (ph.get("state") in ("live", "stopped") and time.time() - float(ph.get("at_unix") or 0) < 60
                                     and self.st.get("call_started"))      # 2026-12-01: a watcher reload mid-call keeps the call's start
                        if not same_call:
                            self.st["call_started"] = now
                        # leftover words.jsonl can sit unchanged for days when the pipe is dry;
                        # never treat that buffer as new speech on a restart or going-live (2026-12-01, t3342u/t3343u)
                        self.st["asr_after"] = max(float(self.st.get("asr_after") or 0), now - 5.0)
                        self.save()
                    n = self.step(now, backfill=first)
                    first = False
                    self.write_health(state="live", call_live=True, live_reason=why, new_turns=n)
                    time.sleep(POLL_S)
                else:
                    if live_prev:     # call just ended: close the open tail
                        self.step(now, flush=True)
                    self.write_health(state="idle", call_live=False, live_reason=why)
                    time.sleep(IDLE_POLL_S)
                live_prev = live
            except Exception as e:
                self.health["errors"] += 1
                self.write_health(state="error", last_error=f"{type(e).__name__}: {str(e)[:200]}")
                time.sleep(IDLE_POLL_S)
        self.write_health(state="stopped")


def _mst_to_unix(s: str | None) -> float:
    try:
        return datetime.strptime(s.replace(" MST", ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ).timestamp()
    except Exception:
        return 0.0


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return Path(f"/proc/{pid}/cmdline").read_bytes().find(b"shadow_watcher.py") >= 0
    except (OSError, ValueError):
        return False


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["run", "start", "stop", "status", "once"])
    ap.add_argument("--backfill", action="store_true", help="once: also process turns already in the buffers")
    a = ap.parse_args(argv)
    LOGDIR.mkdir(parents=True, exist_ok=True)
    if a.cmd == "status":
        pid = int(PIDF.read_text()) if PIDF.exists() else 0
        print(json.dumps({"pid": pid, "alive": _pid_alive(pid) if pid else False,
                          "stop_file": STOPF.exists(), "health": _json(HEALTH)}, indent=1))
        return 0
    if a.cmd == "stop":
        STOPF.write_text(f"stop requested {now_mst()}\n")
        print("stop file written:", STOPF)
        return 0
    if a.cmd == "start":
        if STOPF.exists():
            print("WATCHER_STOP present; not starting"); return 1
        if PIDF.exists() and _pid_alive(int(PIDF.read_text() or 0)):
            print("already running", PIDF.read_text()); return 0
        p = subprocess.Popen(["nice", "-n", "19", sys.executable, "-B", str(Path(__file__).resolve()), "run"],
                             stdout=open(LOGDIR / "watcher_stdout.log", "a"), stderr=subprocess.STDOUT,
                             start_new_session=True, cwd=str(VO))
        print("started", p.pid); return 0
    lk = open(LOCKF, "w")
    try:
        fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another watcher holds the lock"); return 1
    w = Watcher()
    if a.cmd == "once":
        n = w.step(time.time(), backfill=a.backfill, flush=a.backfill)
        print(json.dumps({"turns": n, "health": w.health}, indent=1, default=str))
        return 0
    w.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
