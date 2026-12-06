"""Echo suppression on the box (2026-12-01, Drayden t3361u). The PC mic hears Iris's TTS from the speakers, so the mic
ASR emits near-copies of what she just said. Such a segment is dropped from his turn text and from the live tail /
recent_raw when BOTH hold:
  1 timing   it lands inside a playback window (+1 s before, +3 s after, since a final lags the audio) or within 3 s
             of a speaker-channel (Iris) ASR final;
  2 text     it fuzzy-matches what was spoken: >= 60% of its words (>= 100% when it has 1-2 words) appear, allowing
             a close spelling (difflib >= 0.8), in the spoken text (reply file text) or the speaker-channel finals
             near it.
Playback windows come from launcher/logs/voice_loop.log (stage=read reply_id, then stage=return ms) and the reply file,
so voice_loop needs no change or restart. Raw speech logs stay verbatim; drops are logged to
logs/shadow_pipeline/echo_dropped.jsonl. Read-only on everything else. Never raises (a failure keeps the segment)."""
from __future__ import annotations

import difflib
import json
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Phoenix")
VO = Path(__file__).resolve().parents[1]
LOOP_LOG = VO / "launcher" / "logs" / "voice_loop.log"
REPLY_INBOX = VO / "launcher" / "reply_inbox"
DROPPED = VO / "logs" / "shadow_pipeline" / "echo_dropped.jsonl"
PAD_BEFORE_S, PAD_AFTER_S, IRIS_NEAR_S = 1.0, 3.0, 3.0
MATCH, MATCH_SHORT, SPELL = 0.6, 1.0, 0.8
MATCH_IN_PLAYBACK = 0.5   # 2026-12-01 3:26 PM: echo 'I'm here, Drake. I can't marry you.' scored 0.57 inside playback and slipped through
_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [AP]M) MST stage=(\w+) ms=(\d+) (\{.*)$")
_cache = {"key": None, "wins": []}
_logged: set = set()


def words(t: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (t or "").lower())


def _in(w: str, vocab: set) -> bool:
    if w in vocab:
        return True
    return len(w) > 3 and any(abs(len(w) - len(v)) <= 3 and difflib.SequenceMatcher(None, w, v).ratio() >= SPELL
                              for v in vocab if len(v) > 3)


def match_fraction(text: str, vocab: set) -> float:
    ws = words(text)
    return (sum(1 for w in ws if _in(w, vocab)) / len(ws)) if ws else 0.0


def playback_windows(log: Path = LOOP_LOG, inbox: Path = REPLY_INBOX, max_bytes: int = 200_000) -> list[tuple]:
    """[(start, end, text)] for each return stage in the tail of voice_loop.log. Cached on the log's mtime/size."""
    try:
        st = log.stat()
        key = (st.st_mtime_ns, st.st_size)
        if _cache["key"] == key:
            return _cache["wins"]
        with log.open("rb") as fh:
            fh.seek(max(0, st.st_size - max_bytes))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    wins, rid = [], None
    for ln in lines:
        m = _LINE.match(ln)
        if not m:
            continue
        stamp, stage, ms, rest = m.group(1), m.group(2), int(m.group(3)), m.group(4)
        if stage == "read":
            mm = re.search(r'"reply_id": "([^"]+)"', rest)
            rid = mm.group(1) if mm else None
        elif stage == "return" and "played" in rest:
            try:
                end = datetime.strptime(stamp, "%Y-%m-%d %I:%M:%S %p").replace(tzinfo=TZ).timestamp()
            except ValueError:
                continue
            text = ""
            if rid:
                try:
                    text = (inbox / f"{rid}.txt").read_text(encoding="utf-8", errors="replace")
                except OSError:
                    pass
            wins.append((end - ms / 1000.0, end, text))
            rid = None
    _cache.update(key=key, wins=wins)
    return wins


def is_echo(t: float, text: str, iris: list[tuple], wins: list[tuple]) -> bool:
    """iris: [(t, text)] speaker-channel finals; wins: playback_windows()."""
    ws = words(text)
    if not ws:
        return False
    vocab: set = set()
    timed = False
    in_play = False
    for a, b, txt in wins:
        if a - PAD_BEFORE_S <= t <= b + PAD_AFTER_S:
            timed = in_play = True
            vocab.update(words(txt))
    for it, txt in iris:
        if abs(it - t) <= IRIS_NEAR_S + 2.0:
            timed = timed or abs(it - t) <= IRIS_NEAR_S
            vocab.update(words(txt))
    if not timed or not vocab:
        return False
    need = MATCH_SHORT if len(ws) <= 2 else (MATCH_IN_PLAYBACK if in_play and len(ws) >= 4 else MATCH)
    return match_fraction(text, vocab) >= need


def filter_finals(mic_finals: list[dict], iris_finals: list[dict], wins: list[tuple] | None = None) -> list[dict]:
    """Watcher input: returns the mic finals with echo segments blanked (text "" and no words) so turn segmentation
    ignores them. Logs each drop once."""
    try:
        wins = playback_windows() if wins is None else wins
        iris = [(float(f.get("box_unix_s") or 0), f.get("text") or "") for f in iris_finals if (f.get("text") or "").strip()]
        out = []
        for f in mic_finals:
            txt = (f.get("text") or "").strip()
            t = float(f.get("box_unix_s") or 0)
            if txt and is_echo(t, txt, iris, wins):
                key = (round(t, 2), txt)
                if key not in _logged:
                    _logged.add(key)
                    try:
                        with DROPPED.open("a", encoding="utf-8") as fh:
                            fh.write(json.dumps({"t": round(t, 3), "at": time.strftime("%I:%M:%S %p"), "text": txt}) + "\n")
                    except OSError:
                        pass
                out.append({**f, "text": "", "words": []})
            else:
                out.append(f)
        return out
    except Exception:
        return mic_finals
