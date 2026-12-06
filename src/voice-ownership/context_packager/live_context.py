"""Live context for the v2 shadow packet (package fixes 1 to 3; Iris, 2026-12-01, Drayden t3307s approval).

Pure functions plus one small append-only log. Read-only on everything except `RawSpeechLog`'s own file.

1. live tail      the last ~120 s of raw speech (mic ASR verbatim for Drayden, speaker-channel ASR for Iris) before the
                  turn the packet is built for. Fixes: the packet lagged the conversation by the age of the newest
                  relayed request (median 110 s, 35% over 180 s).
2. current call   `recent_raw` carries THIS call's own raw turns (older than the live tail) instead of only the end of
                  the previous call. The previous call's end is kept only as continuity when the call is young.
3. epicenter      "[see anchor]" stubs are resolved from the live capture by entry id, and relayed requests and replies
                  newer than the newest epicenter entry are appended (so a stopped epicenter loop does not freeze the
                  section). Capped at 20 entries (ten exchanges).
When launcher/config.json single_raw_log_enabled is true (2026-12-01 3:43 PM), the live tail and recent_raw are one chronological raw back-and-forth (Drayden = mic ASR, Iris = played/heard text; speaker ASR is fallback only). The epicenter is kept as a condensed view of that same log, not a re-injection of reply-file or processed reply text.
Nothing here sends anything anywhere. Tests: tests/test_live_context.py.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import est_tokens

TZ = ZoneInfo("America/Phoenix")
SHM = Path("/dev/shm/iris-audio")
WORDS_MIC = SHM / "words.jsonl"
WORDS_IRIS = SHM / "words_iris.jsonl"
LIVE_CAPTURE = Path("/workspace/voice-monitor/live-capture")

DEFAULTS = {"enabled": True, "tail_window_s": 120, "tail_cap_tokens": 300, "line_chars": 360,
            "current_call_min_span_s": 90, "continuity_tokens": 250, "epicenter_max_entries": 20,
            "epicenter_text_chars": 420, "fresh_entries": True, "resolve_anchors": True}
_STOP = set("the and for that this with have from your about what when where were was are you not but all can will just "
            "they them then than there their these those into also because been being could would should which while "
            "yeah okay yes like really right well know think thing some more very only even still here over".split())


@dataclass
class Speech:
    t: float
    who: str        # "Drayden" | "Iris"
    text: str


def fmt_clock(t: float) -> str:
    return datetime.fromtimestamp(t, TZ).strftime("%-I:%M:%S %p")


def _cw(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if len(w) > 3 and w not in _STOP}


# ----------------------------------------------------------------- raw speech
def read_finals(path: Path, who: str, since: float = 0.0) -> list[Speech]:
    out = []
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return out
    for ln in lines:
        try:
            r = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if r.get("kind") != "final":
            continue
        txt = (r.get("text") or "").strip()
        t = float(r.get("box_unix_s") or 0)
        if txt and t > since:
            out.append(Speech(t, who, txt))
    return out


class RawSpeechLog:
    """Append-only verbatim log of non-empty ASR finals (both channels). The recognizer keeps only the last 300 s on
    tmpfs; this log keeps the whole call. Each channel is appended once (by box time)."""

    def __init__(self, path: Path, keep_s: float = 6 * 3600):
        self.path, self.keep_s = Path(path), keep_s
        self._last = {"Drayden": 0.0, "Iris": 0.0}
        for s in self.lines(0, 9e12):
            self._last[s.who] = max(self._last[s.who], s.t)

    def ingest(self, mic: Path = WORDS_MIC, iris: Path = WORDS_IRIS) -> int:
        new = []
        for who, p in (("Drayden", mic), ("Iris", iris)):
            for s in read_finals(p, who, self._last[who]):
                new.append(s)
                self._last[who] = max(self._last[who], s.t)
        if new:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                for s in sorted(new, key=lambda s: s.t):
                    fh.write(json.dumps({"t": round(s.t, 3), "who": s.who, "text": s.text}) + "\n")
        return len(new)

    def lines(self, since: float, until: float) -> list[Speech]:
        out = []
        try:
            for ln in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    r = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                if since < r["t"] <= until:
                    out.append(Speech(r["t"], r["who"], r["text"]))
        except OSError:
            pass
        return out

    def trim(self, now: float) -> None:
        keep = [s for s in self.lines(now - self.keep_s, 9e12)]
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps({"t": round(s.t, 3), "who": s.who, "text": s.text}) + "\n" for s in keep))
        tmp.replace(self.path)


def drop_echo(lines: list[Speech], window_s: float = 6.0, overlap: float = 0.7) -> list[Speech]:
    """Drayden's mic also hears Iris. Drop a Drayden final whose content words are mostly inside an Iris final within
    window_s (speaker-channel bleed)."""
    iris = [(s.t, _cw(s.text)) for s in lines if s.who == "Iris"]
    iris_txt = [(s.t, s.text) for s in lines if s.who == "Iris"]
    try:
        from . import echo_guard as EG          # 2026-12-01: playback windows + fuzzy match (echo suppression)
        wins = EG.playback_windows()
    except Exception:
        EG, wins = None, []
    out = []
    for s in lines:
        if s.who == "Drayden":
            cw = _cw(s.text)
            if len(cw) >= 3 and any(abs(t - s.t) <= window_s and len(cw & c) / len(cw) >= overlap for t, c in iris):
                continue
            if EG is not None and EG.is_echo(s.t, s.text, iris_txt, wins):
                continue
        out.append(s)
    return out


def merge_turns(lines: list[Speech], gap_s: float = 4.0, chars: int = 360) -> list[Speech]:
    """Consecutive finals by the same speaker within gap_s become one line (clipped to `chars`, keeping head and end)."""
    out: list[Speech] = []
    last_t = 0.0
    for s in sorted(lines, key=lambda s: s.t):
        if out and out[-1].who == s.who and s.t - last_t <= gap_s:
            out[-1] = Speech(out[-1].t, s.who, out[-1].text + " " + s.text)
        else:
            out.append(Speech(s.t, s.who, s.text))
        last_t = s.t
    res = []
    for s in out:
        t = s.text
        # 2026-12-05 uncap (call f9cb641a): Drayden's lines are never clipped here. Iris still uses `chars`.
        if s.who != "Drayden" and len(t) > chars:
            h = int(chars * 0.45)
            t = t[:h].rstrip() + " [cut] " + t[-(chars - h - 7):].lstrip()
        res.append(Speech(s.t, s.who, t))
    return res



VO = Path(__file__).resolve().parents[1]
LAUNCHER_CFG = VO / "launcher" / "config.json"
PLAYED_LOG = VO / "logs" / "shadow_pipeline" / "played_replies.jsonl"
PLAYED_NEAR_S = 6.0


def single_raw_log_enabled() -> bool:
    try:
        return bool(json.loads(LAUNCHER_CFG.read_text()).get("single_raw_log_enabled", True))
    except Exception:
        return True


def load_played_replies() -> list[Speech]:
    """Iris lines as actually played. Prefer played_replies.jsonl (exact TTS text logged by voice_loop).
    Fill gaps from voice_loop.log playback windows + the reply file of that played return (held-back
    replies have no return stage and are omitted). Speaker-channel ASR is not used here."""
    out: list[Speech] = []
    seen: list[tuple[float, str]] = []
    try:
        for ln in PLAYED_LOG.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                r = json.loads(ln)
            except json.JSONDecodeError:
                continue
            txt = (r.get("text") or "").strip()
            t = float(r.get("t_start") or r.get("t") or 0)
            if txt and t:
                out.append(Speech(t, "Iris", txt))
                seen.append((t, txt))
    except OSError:
        pass
    try:
        from . import echo_guard as EG
        wins = EG.playback_windows()
    except Exception:
        wins = []
    for a, _b, txt in wins:
        txt = (txt or "").strip()
        if not txt or not a:
            continue
        if any(abs(t - a) <= PLAYED_NEAR_S for t, _ in seen):
            continue
        if any(s == txt and abs(t - a) <= 30 for t, s in seen):
            continue
        out.append(Speech(a, "Iris", txt))
        seen.append((a, txt))
    out.sort(key=lambda s: s.t)
    return out


def conversation_speech(raw: list[Speech], ask_t: float | None = None, since: float = 0.0) -> list[Speech]:
    """One raw back-and-forth: Drayden = echo-filtered mic ASR; Iris = played text; speaker ASR only
    when no played line is nearby (no duplicate Iris lines). Idempotent if run on an already-prepared list."""
    until = ask_t if ask_t is not None else 9e12
    dropped = drop_echo(raw)
    drayden = [s for s in dropped if s.who == "Drayden" and since <= s.t < until]
    played = [s for s in load_played_replies() if since <= s.t < until]
    iris = list(played)
    wins = []
    try:
        from . import echo_guard as EG
        wins = [(a - EG.PAD_BEFORE_S, b + EG.PAD_AFTER_S) for a, b, _ in EG.playback_windows()]
    except Exception:
        wins = [(p.t - PLAYED_NEAR_S, p.t + 30) for p in played]
    for s in raw:
        if s.who != "Iris" or not (since <= s.t < until):
            continue
        if any(lo <= s.t <= hi for lo, hi in wins):
            continue
        if any(abs(s.t - p.t) <= PLAYED_NEAR_S for p in played):
            continue
        if any(s.text == p.text for p in played):
            continue
        iris.append(s)
    return sorted(drayden + iris, key=lambda s: s.t)


def render_lines(lines: list[Speech]) -> list[str]:
    return [f"{fmt_clock(s.t)} {s.who}: {s.text}" for s in lines]


def _newest_within(lines: list[str], cap_tokens: int) -> list[str]:
    keep, used = [], 0
    for ln in reversed(lines):
        t = est_tokens(ln + "\n")
        if used + t > cap_tokens:
            break
        keep.append(ln)
        used += t
    return list(reversed(keep))


def live_tail_text(speech: list[Speech], ask_t: float, cfg: dict | None = None) -> str:
    """The last tail_window_s seconds of raw speech before the turn (not including it), newest kept under the cap."""
    c = {**DEFAULTS, **(cfg or {})}
    if single_raw_log_enabled():
        speech = conversation_speech(speech, ask_t=ask_t)
        win = [s for s in speech if ask_t - c["tail_window_s"] <= s.t < ask_t]
        lines = render_lines(merge_turns(win, chars=c["line_chars"]))
        head = (f"[live tail: raw back-and-forth in the {int(c['tail_window_s'])} s before this turn; "
                "Drayden = mic ASR, Iris = text played through the speakers; newest last]")
    else:
        win = [s for s in speech if ask_t - c["tail_window_s"] <= s.t < ask_t]
        lines = render_lines(merge_turns(drop_echo(win), chars=c["line_chars"]))
        head = (f"[live tail: raw speech in the {int(c['tail_window_s'])} s before this turn; mic ASR, verbatim, may contain "
                "recognition errors; newest last]")
    if not lines:
        return ""
    body = _newest_within(lines, max(40, c["tail_cap_tokens"] - est_tokens(head + "\n")))
    return "\n".join([head] + body)


def current_call_text(speech: list[Speech], ask_t: float, call_start: float | None, prev_recent_raw: str = "",
                      cfg: dict | None = None) -> str:
    """recent_raw for v2: this call's own raw turns older than the live tail (newest last). When the call has less
    than current_call_min_span_s of speech before the tail, the end of the previous call (the old recent_raw file) is
    kept first, as clearly labelled continuity, capped at continuity_tokens. Under single_raw_log_enabled, prev-call
    continuity is omitted so the log is only this call's mic ASR + played text."""
    c = {**DEFAULTS, **(cfg or {})}
    hi = ask_t - c["tail_window_s"]
    lo = call_start if call_start else ask_t - 1800
    raw_flag = single_raw_log_enabled()
    if raw_flag:
        speech = conversation_speech(speech, ask_t=ask_t, since=lo)
        older = [s for s in speech if lo <= s.t < hi]
        lines = render_lines(merge_turns(older, chars=c["line_chars"]))
    else:
        older = [s for s in speech if lo <= s.t < hi]
        lines = render_lines(merge_turns(drop_echo(older), chars=c["line_chars"]))
    span = (older[-1].t - older[0].t) if older else 0.0
    parts = []
    prev = []
    if (not raw_flag) and span < c["current_call_min_span_s"] and (prev_recent_raw or "").strip():
        prev = [l for l in prev_recent_raw.splitlines() if l.strip() and not l.startswith("#")]
        prev = ["prev-call " + l for l in _newest_within(prev, c["continuity_tokens"])]
    if lines or prev:
        if raw_flag:
            parts.append("[recent raw back-and-forth of this call, older than the live tail, newest last; "
                         "Drayden = mic ASR, Iris = text played through the speakers]")
        else:
            parts.append("[recent raw speech of this call, older than the live tail, newest last"
                         + ("; lines marked prev-call are the end of the previous call, kept for continuity only]" if prev else "]"))
        parts += prev + lines
    elif raw_flag:
        # non-empty marker: levers._src_or_disk would otherwise reload hot/recent_raw.md (previous calls)
        return ("[recent raw back-and-forth of this call, older than the live tail: none yet "
                "(this call still fits in the live tail); Drayden = mic ASR, Iris = text played through the speakers]")
    return "\n".join(parts)


# ----------------------------------------------------------------- epicenter
EP_RE = re.compile(r'^(Ep[\w-]+) (Drayden|Iris) (\d{1,2}:\d\d:\d\d [AP]M) (\[[^\]]*\]) (.*?)(?: (<[^>]*>))?(?: ->\S+)*\s*$')
HDR_DATE = re.compile(r"updated (\d{4}-\d\d-\d\d)")


def load_live_items(days: list[str], root: Path = LIVE_CAPTURE) -> list[dict]:
    """Relayed requests and replies from the voice-monitor live capture: {t, who, text, entry_id, thread, kind}."""
    out = []
    for d in days:
        f = Path(root) / f"day-{d}.jsonl"
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for ln in lines:
            try:
                r = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if r.get("type") != "item" or r.get("kind") not in ("relay", "reply"):
                continue
            try:
                t = datetime.strptime(r["time"].replace(" MST", ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ).timestamp()
            except (KeyError, ValueError):
                continue
            out.append({"t": t, "who": "Drayden" if r["kind"] == "relay" else "Iris", "text": (r.get("text") or "").strip(),
                        "entry_id": r.get("entry_id") or "", "thread": r.get("thread") or "", "kind": r["kind"]})
    out.sort(key=lambda x: x["t"])
    return out


def _clip(t: str, n: int) -> str:
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= n:
        return t
    h = int(n * 0.6)
    return t[:h].rstrip() + " [cut] " + t[-(n - h - 7):].lstrip()


def _abs_time(clock: str, header_date: str | None, ref_t: float) -> float:
    """Absolute time of an epicenter entry clock string: the header's day, rolled back a day if it lands after ref_t."""
    day = header_date or datetime.fromtimestamp(ref_t, TZ).strftime("%Y-%m-%d")
    t = datetime.strptime(f"{day} {clock}", "%Y-%m-%d %I:%M:%S %p").replace(tzinfo=TZ).timestamp()
    if t > ref_t + 600:
        t -= 86400
    return t


def resolve_epicenter(epi_text: str, items: list[dict], now_t: float, call_start: float | None = None,
                      exclude_from: float | None = None, cfg: dict | None = None) -> str:
    """Return the epicenter section text with stubs resolved and fresh items appended.
    exclude_from: items at/after this time are not appended (the relay that triggered the packet is the message)."""
    c = {**DEFAULTS, **(cfg or {})}
    lines = (epi_text or "").splitlines()
    by_id = {i["entry_id"]: i for i in items if i["entry_id"]}
    hdr, body = [], []
    for ln in lines:
        (body if re.match(r"^Ep[\w-]+ (Drayden|Iris) ", ln) else hdr).append(ln)
    m = HDR_DATE.search(epi_text or "")
    hdate = m.group(1) if m else None
    newest = 0.0
    out_body = []
    for ln in body:
        mm = EP_RE.match(ln)
        if mm:
            ref = now_t
            try:
                newest = max(newest, _abs_time(mm.group(3), hdate, ref))
            except ValueError:
                pass
            if c["resolve_anchors"] and '"[see anchor]"' in ln:
                anc = mm.group(6) or ""
                am = re.search(r"#([A-Za-z0-9]+)", anc)
                key = am.group(1) if am else ""
                hit = by_id.get(key) or next((v for k, v in by_id.items() if key and k.startswith(key)), None)
                if hit:
                    txt = re.sub(r"\s+", " ", hit["text"]).strip()  # 2026-12-05: relay (his) uncapped; Iris already full
                    ln = ln.replace('"[see anchor]"', ('"' + txt + '"') if hit["kind"] == "relay" else ('spoken "' + txt + '"')).replace('spoken spoken', 'spoken')
        out_body.append(ln)
    if c["fresh_entries"]:
        lo = max(newest, call_start or 0.0, now_t - 3 * 3600)
        n = 0
        for it in items:
            if it["t"] <= lo + 0.5 or it["t"] > now_t:
                continue
            if exclude_from is not None and it["t"] >= exclude_from - 1:
                continue
            kind = "relay" if it["kind"] == "relay" else "reply"
            txt = re.sub(r"\s+", " ", it["text"]).strip()  # 2026-12-05: relay (his) uncapped; Iris already full
            n += 1
            out_body.append(f'Ep-live-{n:02d} {it["who"]} {fmt_clock(it["t"])} [{kind} {it["thread"]}] '
                            + ('"' + txt + '"' if kind == "relay" else 'spoken "' + txt + '"')
                            + f' <live-capture#{it["entry_id"]}>')
    out_body = out_body[-c["epicenter_max_entries"]:]
    note = []
    if any(l.startswith("Ep-live-") for l in out_body):
        note = ["# Ep-live entries: relayed requests and replies newer than the epicenter file, added by the packet builder from the live capture."]
    return "\n".join(hdr + note + out_body)


# ----------------------------------------------------------------- voice-loop call (2026-12-01, Drayden t3361u)
TURNS_LOG = Path("/workspace/iris/jobs/voice-ownership/logs/shadow_pipeline/shadow_turns.jsonl")
REPLY_INBOX = Path("/workspace/iris/jobs/voice-ownership/launcher/reply_inbox")
HOT_DIR = Path("/workspace/iris/ai-memory/hot")
EPI_UPDATED = re.compile(r"updated (\d{4}-\d\d-\d\d \d{1,2}:\d\d:\d\d [AP]M)")
LAST_CARRIED = re.compile(r"last carried (\d{4}-\d\d-\d\d \d{1,2}:\d\d [AP]M MST)(?: at close-out of (\w+))?")


def loop_exchanges(since: float, until: float, turns_log: Path = TURNS_LOG, inbox: Path = REPLY_INBOX,
                   max_bytes: int = 600_000) -> list[dict]:
    """This call's own exchanges on the voice loop: Drayden's closed ASR turns (echo-filtered by the watcher) from
    shadow_turns.jsonl and Iris's replies from reply_inbox/<id>.txt. [{t, who, text, turn}] oldest first. Turns whose
    speech started at/after `until` (the turn being built) are excluded."""
    out = []
    try:
        size = turns_log.stat().st_size
        with turns_log.open("rb") as fh:
            fh.seek(max(0, size - max_bytes))
            rows = fh.read().decode("utf-8", "replace").splitlines()[1:]
    except OSError:
        return out
    for ln in rows:
        try:
            r = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if r.get("input_source") != "raw_asr" or r.get("backfill"):
            continue
        t0 = float(r.get("first_box_s") or r.get("unix") or 0)
        if t0 < since or t0 >= until - 0.5:
            continue
        tid = str(r.get("turn_id") or "")
        num = tid.rsplit("#", 1)[-1]
        out.append({"t": t0, "who": "Drayden", "text": (r.get("turn_text") or "").strip(), "turn": num})
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in tid)
        try:
            for f in sorted(Path(inbox).glob(f"*-{safe}-*.txt")):
                txt = f.read_text(encoding="utf-8", errors="replace").strip()
                if txt:
                    out.append({"t": f.stat().st_mtime, "who": "Iris", "text": txt, "turn": num})
        except OSError:
            pass
    out.sort(key=lambda x: x["t"])
    return out


def epicenter_from_conversation(epi_text: str, speech: list[Speech], call_start: float | None,
                                ask_t: float, cfg: dict | None = None) -> str | None:
    """Condensed epicenter over the same raw conversation log (mic ASR + played text). Not reply-file or
    processed reply text. Returns None when there is no call_start (caller may use the file path)."""
    c = {**DEFAULTS, **(cfg or {})}
    if not call_start:
        return None
    lines = merge_turns([s for s in speech if call_start <= s.t < ask_t], gap_s=4.0, chars=c["epicenter_text_chars"])
    hdr = [f"# EPICENTER (current voice-loop call, started {fmt_clock(call_start)}; rebuilt each turn from "
           "this call's raw conversation log, condensed; his mic ASR, her played/heard text; newest last)",
           "# The saved epicenter file is left out (this is a condensed view of the same log, not a second copy of it)."]
    if not lines:
        return "\n".join(hdr + ["# No exchanges in the log yet this call."])
    ents, n, last_who = [], 0, None
    for s in lines:
        if last_who is None or (s.who == "Drayden" and last_who == "Iris"):
            n += 1
        last_who = s.who
        ents.append((n, s))
    ents = ents[-c["epicenter_max_entries"]:]
    body = []
    for n, s in ents:
        txt = s.text if s.who == "Drayden" else _clip(s.text, c["epicenter_text_chars"])
        if s.who == "Drayden":
            body.append(f'Ep-loop-{n} Drayden {fmt_clock(s.t)} [asr t{n}] "{txt}"')
        else:
            body.append(f'Ep-loop-{n} Iris {fmt_clock(s.t)} [played t{n}] "{txt}"')
    return "\n".join(hdr + body)


def epicenter_from_loop(epi_text: str, ex: list[dict], call_start: float | None, cfg: dict | None = None) -> str | None:
    """Epicenter for a voice-loop call: the saved epicenter file is only trusted when it was updated during this call
    (the epicenter daemon is running). Otherwise it is replaced by this call's own exchanges (newest 10), or, before
    the first exchange, kept but labelled stale. Returns None when the normal path applies."""
    c = {**DEFAULTS, **(cfg or {})}
    if not call_start:
        return None
    m = EPI_UPDATED.search(epi_text or "")
    upd = None
    if m:
        try:
            upd = datetime.strptime(m.group(1), "%Y-%m-%d %I:%M:%S %p").replace(tzinfo=TZ).timestamp()
        except ValueError:
            pass
    if upd is not None and upd >= call_start - 60:
        return None                                   # epicenter file is current for this call
    when = m.group(1) + " MST" if m else "an unknown time"
    call = re.search(r"EPICENTER \(call (\w+)", epi_text or "")
    if not ex:
        return ("# EPICENTER: STALE, NOT FROM THIS CALL. The saved epicenter below is from call "
                + (call.group(1) if call else "?") + f" (updated {when}); nothing from the current call yet.\n" + (epi_text or ""))
    ents = ex[-c["epicenter_max_entries"]:]
    hdr = [f"# EPICENTER (current voice-loop call, started {fmt_clock(call_start)}; rebuilt each turn by the packet builder from "
           "this call's ASR turns and Iris's replies; newest last)",
           f"# The saved epicenter file (call {call.group(1) if call else '?'}, updated {when}) is stale and left out."]
    body = []
    for e in ents:
        txt = e["text"] if e["who"] == "Drayden" else _clip(e["text"], c["epicenter_text_chars"])
        body.append(f'Ep-loop-{e["turn"]} {e["who"]} {fmt_clock(e["t"])} [' + ("asr" if e["who"] == "Drayden" else "reply")
                    + f' t{e["turn"]}] ' + ('"' + txt + '"' if e["who"] == "Drayden" else 'spoken "' + txt + '"'))
    return "\n".join(hdr + body)


def label_main_thread(mt: str, ask_t: float) -> str:
    """Prefix the carried-forward MAIN THREAD with a notice giving the date of the last close-out, so it never reads as
    current."""
    if not (mt or "").strip() or "CARRIED FORWARD" in mt[:200]:
        return mt
    m = LAST_CARRIED.search(mt)
    if m:
        try:
            t = datetime.strptime(m.group(1).replace(" MST", ""), "%Y-%m-%d %I:%M %p").replace(tzinfo=TZ).timestamp()
            age = f" ({max(0, int((ask_t - t) // 86400))} day(s) before this turn)"
        except ValueError:
            age = ""
        when = f"last carried {m.group(1)}" + (f" at close-out of call {m.group(2)}" if m.group(2) else "") + age
    else:
        when = "date of last carry unknown"
    return (f"[CARRIED FORWARD from the last close-out ({when}); NOT current. Saved state, background only; "
            "this call's own turns are in epicenter, live_tail and recent_raw.]\n" + mt)
