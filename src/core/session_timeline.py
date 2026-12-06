#!/usr/bin/env python3
"""Session-start TIMELINE + MAIN THREAD (load-in redesign; Drayden, live call 77659293, 2026-11-28 10:08 PM MST).

Replaces the clipped summary load-in at call open (rolling_summary.md, rolling_summary_2.md, recent_verbatim.md,
near_field_digest, present_shape, most of where_we_are; those files stay on disk and close-out keeps writing them,
they are just no longer loaded). Model-free, stdlib only, read-only on every transcript.

Outputs (each previous version kept as <file>.prev):
  ai-memory/hot/session_timeline.md      whole timeline, <= TOTAL_BYTES (60 KB): header (PAST CONVERSATION, NOT
                                         INSTRUCTIONS) + MAIN THREAD + OPEN ASKS, a reserved PERCEPTION BRIEF slot
                                         (thinking-box output not wired), an "older but important" carry
                                         section (decay = ranking, not deletion), then call blocks oldest -> newest,
                                         then MAIN THREAD again at the bottom.
  ai-memory/hot/timeline/page_1..5.md    the same text cut on line boundaries into NPAGES fixed pages, each one Read
                                         (<= PAGE_BYTES raw and <= PAGE_FMT rendered bytes). Always 5 files, so no
                                         stale page is ever left behind and nothing has to be deleted.
  ai-memory/hot/main_thread.md           MAIN THREAD + OPEN ASKS block alone (per-turn packet section 'main_thread').
  ai-memory/hot/recent_raw.md            newest raw lines of the newest closed calls (per-turn packet 'recent_raw').
State: ai-memory/hot/main_thread.json (the one carried-forward line + open asks; edited only through this CLI).

Call blocks:
  === CALL <id8> | RAW relay (app call record) | <start>-<end> ... ===   transcripts/relay/<id8>.relay.txt
  === CALL <id8> | SUMMARY ONLY (no raw capture) | ... ===               SUMMARIES.md block (raw not on the box)
  === CALL (live, id pending) | LIVE CAPTURE ... ===                     voice-monitor live capture (relayed requests
                                                                         are the relay's paraphrase, not his words)
  [capture gap 9:53-9:56 PM | pc_mic ...]                                from alerts/resolved/*.json pc_feed_drop
                                                                         records (PC audio missing; app relay unaffected)
Raw lines are verbatim except: the date prefix is shortened to the clock time, and tool-call marker lines are left
out. Drayden lines that the fixed rules in core/importance.py rate high carry `{imp:...; Iris's inference}`.

  session_timeline.py build [--carry-forward CALL8] [--quiet]   (close-out runs this from build_digest.py)
  session_timeline.py show | check
  session_timeline.py thread set --text T --next N [--quote Q --source S]...   (only on Drayden's word)
  session_timeline.py thread close --reason R                                (only when Drayden closes it)
  session_timeline.py ask add --item I --next N [--source S] | ask done ID --reason R | ask next ID --next N
"""
from __future__ import annotations

import argparse
import glob
import importlib.util as _ilu
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

_PR = next(_d for _d in Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
ROOT = Path(os.environ.get("TIMELINE_ROOT") or _PR)
MEM = ROOT / "ai-memory"
HOT = MEM / "hot"
RELAY_DIR = MEM / "transcripts" / "relay"
SUMMARIES = MEM / "transcripts" / "summaries" / "SUMMARIES.md"
ALERTS = ROOT / "alerts" / "resolved"
LIVE_CAPTURE = Path(os.environ.get("TIMELINE_LIVE_CAPTURE", "/workspace/voice-monitor/live-capture"))
STATE = HOT / "main_thread.json"
OUT = HOT / "session_timeline.md"
PAGE_DIR = HOT / "timeline"
MAIN_MD = HOT / "main_thread.md"
RECENT_RAW = HOT / "recent_raw.md"

TOTAL_BYTES = 61440          # 60 KB
NPAGES = 5
PAGE_BYTES = 12288           # 5 x 12,288 = 61,440
PAGE_FMT = 13600             # one Read shows a file whole up to ~13,800 rendered bytes (hot_tables READ_FMT_LIMIT)
CARRY_BYTES = 3000           # "older but important" section
# Current-phase decision from call 77659293, 11:21 PM MST 2026-11-28, not a standing rule:
# reserve 800 B after MAIN THREAD for a compact perception brief; thinking-box output is not wired.
PERCEPTION_BYTES = 800
PERCEPTION_PLACEHOLDER = (
    "=== PERCEPTION BRIEF (thinking box / awareness bubble; slot reserved, output NOT wired) ===\n"
    "# Compact brief will be filled from the thinking box only after Drayden approves wiring. "
    "Nothing below is live perception. Not his words.\n"
    "- box: (empty)\n"
    "- live anchor: (empty)\n"
    "- latest drift: (empty)\n"
    "- top triage: (empty)\n"
    "- snapshot: jobs/thinking-box/handoff/perception_snapshot.json (not copied here)"
)
CARRY_DAYS = 7
SUMMARY_BLOCK_BYTES = 3500
RECENT_RAW_BYTES = 9000
TZ_LABEL = "MST"

_sp = _ilu.spec_from_file_location("iris_importance", Path(__file__).resolve().parent / "importance.py")
IMP = _ilu.module_from_spec(_sp); _sp.loader.exec_module(IMP)

STAMP_RX = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{1,2}:\d{2}:\d{2} [AP]M)(?: MST)?\s+([^:]{1,40}?):\s?(.*)$")
HEAD_START = re.compile(r"^# Started (\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M)")
HEAD_END = re.compile(r"^# Ended (\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M)")
SUM_HEAD = re.compile(r"^## (relay-([0-9a-f]{8})|call-[0-9-]+\.txt) \| (.+?) to (.+?)$")


def now():
    return datetime.now()


def stamp_now():
    return now().strftime("%Y-%m-%d %-I:%M %p ") + TZ_LABEL


def pdt(s):
    if not s:
        return None
    s = s.replace(" MST", "").strip()
    for f in ("%Y-%m-%d %I:%M:%S %p", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, f)
        except ValueError:
            pass
    return None


def clock(d, secs=False):
    return d.strftime("%-I:%M:%S %p" if secs else "%-I:%M %p") if d else "?"


def fmt_bytes(text):
    return sum(len(f"{i:6d}|".encode()) + len(l.encode()) + 1 for i, l in enumerate(text.splitlines(), 1))


def _write(p: Path, text: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        p.with_name(p.name + ".prev").write_bytes(p.read_bytes())
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)


# ---------------- main thread state ----------------
def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {"main_thread": None, "open_asks": [], "closed": []}


def save_state(st):
    _write(STATE, json.dumps(st, indent=1, ensure_ascii=False) + "\n")


def render_main(st, short=False, max_quotes=None):
    mt = st.get("main_thread")
    out = []
    if not mt or mt.get("status") != "open":
        out.append(">>> MAIN THREAD: none open (set one with core/session_timeline.py thread set, on Drayden's word)")
    else:
        cf = mt.get("carried_forward") or []
        out.append(f">>> MAIN THREAD (open since {mt.get('set_at')}, {mt.get('set_where', '')}; carried forward at every "
                   f"close-out until Drayden closes it{'; last carried ' + cf[-1]['at'] + ' at close-out of ' + cf[-1]['call'] if cf else ''})")
        out.append(f"Main thread: {mt['text']}")
        if not short:
            for q in (mt.get("drayden_words") or [])[:max_quotes]:
                out.append(f'In Drayden\'s words: "{q["quote"]}" ({q["source"]})')
        out.append(f"Next: {mt['next']} [{mt.get('next_label', IMP.LABEL)}]")
    if not short:
        asks = [a for a in st.get("open_asks") or [] if a.get("status", "open") == "open"]
        out.append("OPEN ASKS (paused work is NOT done; each has a next step):")
        out += [f"- {a['id']} {a['item']} -> next: {a['next']}" + (f" ({a['source']})" if a.get("source") else "")
                for a in asks] or ["- (none)"]
    return "\n".join(out)


# ---------------- sources ----------------
def relay_calls():
    out = []
    for f in sorted(RELAY_DIR.glob("*.relay.txt")):
        cid = f.name.split(".")[0]
        try:
            head = f.read_text(encoding="utf-8", errors="replace").splitlines()[:8]
        except OSError:
            continue
        st = en = None
        for l in head:
            m = HEAD_START.match(l); st = st or (pdt(m.group(1)) if m else None)
            m = HEAD_END.match(l); en = en or (pdt(m.group(1)) if m else None)
        if st is None:   # older dumps: take the first stamped line
            for l in f.read_text(encoding="utf-8", errors="replace").splitlines():
                m = STAMP_RX.match(l)
                if m:
                    st = pdt(m.group(1) + " " + m.group(2)); break
        if st:
            out.append({"id": cid, "kind": "raw", "start": st, "end": en or st, "path": f})
    return out


_MEMO = {}


def relay_lines(path):
    """[(datetime, speaker, text)] verbatim, tool markers left out. Memoized per file mtime (one build)."""
    key = ("rl", str(path), path.stat().st_mtime)
    if key in _MEMO:
        return _MEMO[key]
    _MEMO[key] = _relay_lines(path)
    return _MEMO[key]


def _relay_lines(path):
    out = []
    for l in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = STAMP_RX.match(l)
        if not m:
            continue
        who = m.group(3).strip()
        if who.lower() in ("tool", "system"):
            continue
        out.append((pdt(m.group(1) + " " + m.group(2)), who, m.group(4).rstrip()))
    return out


def summary_blocks():
    """{key: (start, end, text)} for SUMMARIES.md blocks; key = id8 for relay blocks, log name otherwise."""
    try:
        key = ("sum", SUMMARIES.stat().st_mtime)
    except OSError:
        return {}
    if key not in _MEMO:
        _MEMO[key] = _summary_blocks()
    return _MEMO[key]


def _summary_blocks():
    out = {}
    try:
        txt = SUMMARIES.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    parts = re.split(r"(?m)^(?=## )", txt)
    for p in parts:
        first = p.split("\n", 1)[0]
        m = SUM_HEAD.match(first)
        if not m:
            continue
        key = m.group(2) or m.group(1)
        out[key] = (pdt(m.group(3)), pdt(m.group(4)), p.strip())
    return out


def capture_gaps():
    gaps = []
    for f in glob.glob(str(ALERTS / "*.json")):
        try:
            d = json.loads(Path(f).read_text())
        except Exception:
            continue
        if d.get("kind") != "pc_feed_drop" or not d.get("call_live"):
            continue
        op = pdt(d.get("opened_at")); rs = pdt(d.get("resolved_at")) or op
        m = re.search(r"stalled ([\d.]+)s", d.get("reason") or "")
        st = op - timedelta(seconds=float(m.group(1))) if (op and m) else op
        if st:
            gaps.append({"start": st, "end": rs or st, "component": d.get("component") or "?"})
    gaps.sort(key=lambda g: g["start"])
    merged = []
    for g in gaps:   # merge mic/speaker records of the same drop
        if merged and g["start"] <= merged[-1]["end"] + timedelta(seconds=30):
            merged[-1]["end"] = max(merged[-1]["end"], g["end"])
            if g["component"] not in merged[-1]["component"]:
                merged[-1]["component"] += "+" + g["component"]
        else:
            merged.append(dict(g))
    return merged


def gap_line(g):
    return (f"[capture gap {clock(g['start'])}-{clock(g['end'])} | {g['component']} PC audio feed stalled "
            f"(connected but silent); PC audio capture is missing here; the app relay text is not affected]")


def live_items(after):
    """Live-capture relay/reply items newer than `after` (newest closed relay end), split into call segments at
    'end' items. Returns [[(dt, who, text)], ...]; the last segment is the live call if no end item closed it."""
    segs, cur = [], []
    days = sorted({(after or now()).date(), now().date()})
    for day in days:
        p = LIVE_CAPTURE / f"day-{day.isoformat()}.jsonl"
        try:
            rows = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for ln in rows:
            try:
                d = json.loads(ln)
            except json.JSONDecodeError:
                continue
            t = pdt((d.get("time") or "").replace(" MST", ""))
            if not t or (after and t <= after):
                continue
            k = d.get("kind")
            if k == "end":
                if cur:
                    segs.append(cur); cur = []
                continue
            if k not in ("relay", "reply") or "in_main_chat=0" not in (d.get("source") or ""):
                continue
            who = "Drayden (via relay, paraphrased)" if k == "relay" else "Iris (reply)"
            cur.append((t, who, re.sub(r"\s+", " ", d.get("text") or "").strip()))
    if cur:
        segs.append(cur)
    return segs


# ---------------- rendering ----------------
def _is_iris_speaker(who):
    return who.startswith("Iris") or who == "Iris (reply)"


def _iris_sentence_ends(text):
    """Indices just after sentence-ending . ! ? ; ellipses are not sentence ends."""
    ends, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "." and i + 1 < n and text[i + 1] == ".":
            while i < n and text[i] == ".":
                i += 1
            continue
        if ch in ".!?" and (i + 1 == n or text[i + 1] in " \"'\n"):
            ends.append(i + 1)
        i += 1
    return ends


def _clip_iris_text(text, min_n=180, max_n=220):
    """Short first-sentence / ~180-220 char clip. Does not invent text.

    Current-phase decision from call 77659293, 11:21 PM MST 2026-11-28, not a standing rule.
    """
    t = text.strip()
    if len(t) <= max_n:
        return t, False
    ends = _iris_sentence_ends(t)
    in_band = [e for e in ends if 80 <= e <= max_n]
    if in_band:
        return t[:in_band[-1]].rstrip(), True
    window = t[:max_n]
    cut = window.rfind(" ", min_n - 1, max_n)
    if cut < 80:
        cut = window.rfind(" ")
    if cut < 80:
        cut = max_n
    return t[:cut].rstrip(), True


def render_lines(lines, gaps, start, end, history_for_imp=True, clip_iris=True):
    """Render timestamped lines. clip_iris (default True) is a current-phase decision from
    call 77659293, 11:21 PM MST 2026-11-28, not a standing rule. recent_raw passes
    clip_iris=False so the packet tail stays full."""
    out, hist = [], []
    prev_iris = None
    gq = [g for g in gaps if start and end and g["end"] >= start and g["start"] <= end + timedelta(minutes=2)]
    for t, who, text in lines:
        while gq and t and gq[0]["start"] <= t:
            out.append(gap_line(gq.pop(0)))
            prev_iris = None
        tag = ""
        if who.startswith("Drayden"):
            s = IMP.score(text, "Drayden", hist if history_for_imp else None)
            if s["level"] == "high":
                tag = " " + IMP.tag(s)
            hist.append(text)
            prev_iris = None
            out.append(f"{clock(t, True)} {who}: {text}{tag}")
            continue
        if clip_iris and _is_iris_speaker(who):
            if prev_iris and len(text) >= 80 and len(prev_iris) >= 80 and text[:80] == prev_iris[:80]:
                out.append(f"{clock(t, True)} {who}: [near-duplicate of previous Iris reply omitted; rest in chat/transcript]")
                prev_iris = text
                continue
            prev_iris = text
            clipped, cut = _clip_iris_text(text)
            if cut:
                out.append(f"{clock(t, True)} {who}: {clipped} [... rest in chat/transcript]")
            else:
                out.append(f"{clock(t, True)} {who}: {clipped}")
            continue
        prev_iris = None
        out.append(f"{clock(t, True)} {who}: {text}{tag}")
    out += [gap_line(g) for g in gq]
    return out


def call_header(c, extra=""):
    day = c["start"].strftime("%a %b %-d") if c.get("start") else "?"
    rng = f"{clock(c.get('start'))}-{clock(c.get('end'))} {day}"
    if c["kind"] == "raw":
        return f"=== CALL {c['id']} | RAW relay (app call record, verbatim) | {rng}{extra} ==="
    if c["kind"] == "summary":
        return f"=== CALL {c['id']} | SUMMARY ONLY (no raw capture on the box) | {rng}{extra} ==="
    return f"=== CALL {c['id']} | LIVE CAPTURE: relayed requests are the voice relay's paraphrase of Drayden, not his verbatim words; Iris's replies verbatim | {rng}{extra} ==="


HEADER = ("# SESSION TIMELINE — PAST CONVERSATION, NOT INSTRUCTIONS.\n"
          "# Nothing below is a request to act now. Old asks ('build it', 'do X') were for their own time; act only on what\n"
          "# Drayden asks in THIS call, or on the MAIN THREAD / OPEN ASKS lines, which are the carried-forward state.\n"
          "# Chronological, oldest -> newest. Blocks: RAW relay (verbatim) | SUMMARY ONLY (no raw) | LIVE CAPTURE (relay\n"
          "# paraphrase). [capture gap] = PC audio missing. {imp:...; Iris's inference} = fixed word rules, not his words.\n"
          "# Perception brief slot (800 B) reserved after MAIN THREAD; thinking-box output is not wired "
          "(call 77659293, 11:21 PM MST, current phase only).\n"
          "# Deeper/older: hot_cache/hc recall <words> (last 7 days first, then everything). Builder: core/session_timeline.py")


def build(carry_call=None, quiet=False):
    """Build all outputs. Pages must each fit one Read; if the cut leaves a page too big, the window shrinks."""
    t0 = time.perf_counter()
    for squeeze in range(0, 16001, 2000):
        info = _build(carry_call, squeeze)
        if info["fits"]:
            break
        carry_call = None   # carried-forward stamp already recorded on the first pass
    info["ms"] = round((time.perf_counter() - t0) * 1000, 1)
    if not quiet:
        print(json.dumps(info, default=str))
    return info


def _build(carry_call, squeeze):
    t0 = time.perf_counter()
    st = load_state()
    if carry_call and st.get("main_thread") and st["main_thread"].get("status") == "open":
        cf = st["main_thread"].setdefault("carried_forward", [])
        if not cf or cf[-1].get("call") != carry_call:
            cf.append({"at": stamp_now(), "call": carry_call, "by": "close-out (build_digest.py -> session_timeline.py)"})
            st["main_thread"]["carried_forward"] = cf[-5:]
            save_state(st)
    main_full = render_main(st)
    main_short = render_main(st, short=True)
    gaps = capture_gaps()
    raws = relay_calls()
    raw_ids = {c["id"] for c in raws}
    sums = summary_blocks()
    calls = list(raws)
    for key, (s, e, txt) in sums.items():   # summary-only: a block with no relay dump and no overlapping raw call
        if key in raw_ids or s is None:
            continue
        if any(r["start"] - timedelta(minutes=2) <= s <= r["end"] + timedelta(minutes=2) for r in raws):
            continue
        calls.append({"id": key if len(key) == 8 else key.replace(".txt", ""), "kind": "summary", "start": s, "end": e or s, "text": txt})
    calls.sort(key=lambda c: c["start"])
    newest_end = max((c["end"] for c in raws), default=None)
    segs = live_items(newest_end)
    for i, seg in enumerate(segs):
        calls.append({"id": "(live, id pending)" if i == len(segs) - 1 else f"(unclosed #{i + 1})", "kind": "live",
                      "start": seg[0][0], "end": seg[-1][0], "lines": seg})

    fixed = len(HEADER) + len(main_full) + len(main_short) + 200
    budget = TOTAL_BYTES - fixed - CARRY_BYTES - PERCEPTION_BYTES - NPAGES * 120 - squeeze   # page headers; squeeze: page-fit retry; PERCEPTION_BYTES reserved like CARRY_BYTES (call 77659293, 11:21 PM MST, current phase only)
    blocks, used, in_window, cut_call = [], 0, [], None
    for c in reversed(calls):
        if c["kind"] == "raw":
            body = render_lines(relay_lines(c["path"]), gaps, c["start"], c["end"])
        elif c["kind"] == "live":
            body = render_lines(c["lines"], gaps, c["start"], c["end"])
        else:
            txt = "\n".join(l for l in c["text"].splitlines()[1:]
                            if not l.startswith(("- Last written", "- Source:", "- Summary appended")))
            if len(txt.encode()) > SUMMARY_BLOCK_BYTES:
                txt = txt.encode()[:SUMMARY_BLOCK_BYTES].decode("utf-8", "ignore").rsplit("\n", 1)[0] + "\n[... rest of this summary: SUMMARIES.md]"
            body = txt.splitlines()
        head = call_header(c)
        size = len(head) + 1 + sum(len(l.encode()) + 1 for l in body) + 1
        if used + size <= budget:
            blocks.append([head] + body + [""]); used += size; in_window.append(c)
            continue
        room = budget - used - len(head) - 200
        if room > 1500 and c["kind"] != "summary":   # newest part of this call that fits
            keep, s = [], 0
            for l in reversed(body):
                n = len(l.encode()) + 1
                if s + n > room:
                    break
                keep.insert(0, l); s += n
            # Current-phase (call 77659293, 11:21 PM MST): if the cut would drop high-imp
            # Drayden from the earlier part, keep those lines over clipped Iris in this block.
            dropped = body[:len(body) - len(keep)]
            _imp_rx = re.compile(r"^\d{1,2}:\d{2}:\d{2} [AP]M (Drayden[^:]*): ")
            _iris_rx = re.compile(r"^\d{1,2}:\d{2}:\d{2} [AP]M (Iris[^:]*): ")
            pulled = []
            for extra in (l for l in dropped if "{imp:" in l and _imp_rx.match(l)):
                need = len(extra.encode()) + 1
                if s + need > room:
                    new_keep = list(keep)
                    while new_keep and s + need > room:
                        idx = next((i for i, x in enumerate(new_keep) if _iris_rx.match(x)), None)
                        if idx is None:
                            break
                        s -= len(new_keep[idx].encode()) + 1
                        del new_keep[idx]
                    if s + need > room:
                        continue
                    keep = new_keep
                pulled.append(extra)
                s += need
            keep = pulled + keep
            note = f"[... earlier part of call {c['id']} is outside the 60 KB window: hot_cache/hc show {c['id']}]"
            blocks.append([call_header(c, " | NEWEST PART ONLY"), note] + keep + [""])
            in_window.append(c); cut_call = c["id"]
        break
    blocks.reverse()
    oldest_in = min((c["start"] for c in in_window), default=now())

    # decay = ranking, not deletion: important Drayden lines from raw calls just outside the window (<= 7 days)
    # Plus any high-imp Drayden from a newest-part-only in-window call that still did not fit in the block.
    carry, cs = [], 0
    cands = []
    # lines already placed in call blocks (so carry does not repeat them)
    placed = set()
    for b in blocks:
        placed.update(b)
    for c in raws:
        if c["start"] < now() - timedelta(days=CARRY_DAYS):
            continue
        if c not in in_window:
            if c["start"] >= oldest_in:
                continue
            cands += _carry_cands(c)
            continue
        if cut_call and c["id"] == cut_call:
            for item in _carry_cands(c):
                if not any(item[3] in l for l in placed):
                    cands.append(item)
    cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
    for w, t, cid, text, tg in cands:
        if len(text) > 360:
            text = text[:360] + " [...]"
        l = f"- {cid} {t.strftime('%a %-I:%M %p')} Drayden: {text} {tg}"
        if cs + len(l.encode()) + 1 > CARRY_BYTES:
            break
        carry.append((t, l)); cs += len(l.encode()) + 1
    carry.sort()

    def assemble(blocks):
        parts = [HEADER, f"# Built {stamp_now()}; window: {len(in_window)} call blocks"
                 f" ({sum(1 for c in in_window if c['kind'] == 'raw')} raw, {sum(1 for c in in_window if c['kind'] == 'summary')} summary-only,"
                 f" {sum(1 for c in in_window if c['kind'] == 'live')} live-capture); capture gaps marked from alerts/resolved.", "",
                 main_full, ""]
        # Perception slot: placeholder only; thinking-box output is not wired
        # (call 77659293, 11:21 PM MST 2026-11-28, current phase only).
        parts.append(PERCEPTION_PLACEHOLDER)
        parts.append("")
        parts.append("=== OLDER BUT IMPORTANT (calls just outside the window, last 7 days; Drayden lines the fixed rules rate high; "
                     "ranking, not deletion; full text: hot_cache) ===")
        parts += [l for _, l in carry] or ["- (none)"]
        parts.append("")
        for b in blocks:
            parts += b
        parts += ["=== END OF PAST CONVERSATION ===", main_short]
        return "\n".join(parts) + "\n"
    text = assemble(blocks)
    while len(text.encode()) > TOTAL_BYTES - NPAGES * 120 and len(blocks) > 1:   # safety: never exceed the 60 KB cap
        blocks.pop(0); in_window.pop()
        text = assemble(blocks)

    pages = paginate(text)
    fits = all(len(p.encode()) <= PAGE_BYTES + 400 and fmt_bytes(p) <= PAGE_FMT for p in pages)
    if not fits and squeeze < 16000:
        return {"fits": False}
    _write(OUT, text)
    for i in range(NPAGES):
        _write(PAGE_DIR / f"page_{i + 1}.md", pages[i])
    _write(MAIN_MD, "# MAIN THREAD + OPEN ASKS (carried-forward state; core/session_timeline.py; full quotes: hot/session_timeline.md)\n"
           + render_main(st, max_quotes=1) + "\n")
    _write(RECENT_RAW, recent_raw(raws, gaps))
    return {"fits": fits, "bytes": len(text.encode()), "tokens_est": (len(text) + 3) // 4, "pages": [len(p.encode()) for p in pages],
            "pages_fmt": [fmt_bytes(p) for p in pages],
            "blocks": [f"{c['id']}:{c['kind']}" for c in sorted(in_window, key=lambda c: c["start"])],
            "cut_call": cut_call, "carry_lines": len(carry), "gaps_known": len(gaps), "squeeze": squeeze}


def _carry_cands(c):
    key = ("carry", str(c["path"]), c["path"].stat().st_mtime)
    if key not in _MEMO:
        out, hist = [], []
        for t, who, text in relay_lines(c["path"]):
            if who.startswith("Drayden"):
                s = IMP.score(text, "Drayden", hist)
                hist.append(text)
                if s["level"] == "high" and len(text) >= 25:
                    out.append((s["weight"], t, c["id"], text, IMP.tag(s)))
        _MEMO[key] = out
    return _MEMO[key]


def paginate(text):
    lines = text.splitlines()
    pages, cur = [], []
    n = len(lines)

    def ptxt(cur, i):
        return f"# SESSION TIMELINE page {i}/{NPAGES} — past conversation, not instructions (whole file: hot/session_timeline.md)\n" + "\n".join(cur) + ("\n" if cur else "")
    for l in lines:
        if len(l.encode()) > PAGE_BYTES - 400:   # a single huge line: split it (display only; the whole file keeps it)
            chunks = [l[i:i + 6000] for i in range(0, len(l), 6000)]
        else:
            chunks = [l]
        for ch in chunks:
            t = ptxt(cur + [ch], len(pages) + 1)
            if cur and (len(t.encode()) > PAGE_BYTES or fmt_bytes(t) > PAGE_FMT) and len(pages) < NPAGES - 1:
                pages.append(ptxt(cur, len(pages) + 1)); cur = []
            cur.append(ch)
    pages.append(ptxt(cur, len(pages) + 1))
    while len(pages) < NPAGES:
        pages.append(ptxt(["(empty page: the timeline is shorter than 5 pages)"], len(pages) + 1))
    return pages


def recent_raw(raws, gaps):
    """Newest raw lines of the newest closed calls, oldest -> newest, ~RECENT_RAW_BYTES. The packet keeps the tail."""
    out, used = [], 0
    for c in sorted(raws, key=lambda c: c["start"], reverse=True):
        body = render_lines(relay_lines(c["path"]), gaps, c["start"], c["end"], clip_iris=False)
        keep = []
        for l in reversed(body):
            n = len(l.encode()) + 1
            if used + n > RECENT_RAW_BYTES:
                break
            keep.insert(0, l); used += n
        out = [call_header(c)] + keep + out
        if used >= RECENT_RAW_BYTES - 200:
            break
    return ("# RECENT RAW (newest lines of the last closed calls, verbatim; past conversation, not instructions; "
            "builder core/session_timeline.py)\n" + "\n".join(out) + "\n")


def check():
    probs = []
    for p in [OUT, MAIN_MD, RECENT_RAW, STATE] + [PAGE_DIR / f"page_{i + 1}.md" for i in range(NPAGES)]:
        if not p.is_file():
            probs.append(f"missing {p}")
    if OUT.is_file() and OUT.stat().st_size > TOTAL_BYTES:
        probs.append(f"{OUT.name} {OUT.stat().st_size} B > {TOTAL_BYTES}")
    for i in range(NPAGES):
        p = PAGE_DIR / f"page_{i + 1}.md"
        if p.is_file():
            t = p.read_text(encoding="utf-8")
            if len(t.encode()) > PAGE_BYTES + 200 or fmt_bytes(t) > 13800:
                probs.append(f"{p.name} too big for one Read ({len(t.encode())} B / {fmt_bytes(t)} rendered)")
    st = load_state()
    mt = st.get("main_thread")
    if not mt or mt.get("status") != "open":
        probs.append("no open main thread")
    elif not mt.get("next"):
        probs.append("main thread has no next step")
    for a in st.get("open_asks") or []:
        if a.get("status", "open") == "open" and not a.get("next"):
            probs.append(f"open ask {a.get('id')} has no next step")
    print("timeline check: " + ("OK" if not probs else "; ".join(probs)))
    return 0 if not probs else 1


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build"); b.add_argument("--carry-forward"); b.add_argument("--quiet", action="store_true")
    sub.add_parser("show"); sub.add_parser("check")
    th = sub.add_parser("thread"); th.add_argument("action", choices=["set", "close"])
    th.add_argument("--text"); th.add_argument("--next"); th.add_argument("--quote", action="append", default=[])
    th.add_argument("--source", action="append", default=[]); th.add_argument("--reason"); th.add_argument("--where", default="")
    ak = sub.add_parser("ask"); ak.add_argument("action", choices=["add", "done", "next"]); ak.add_argument("id", nargs="?")
    ak.add_argument("--item"); ak.add_argument("--next"); ak.add_argument("--source"); ak.add_argument("--reason")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        build(a.carry_forward, a.quiet); return 0
    if a.cmd == "show":
        print(render_main(load_state())); return 0
    if a.cmd == "check":
        return check()
    st = load_state()
    if a.cmd == "thread":
        if a.action == "set":
            if not (a.text and a.next):
                raise SystemExit("thread set needs --text and --next")
            if st.get("main_thread"):
                st.setdefault("closed", []).append(dict(st["main_thread"], status="replaced", replaced_at=stamp_now()))
            st["main_thread"] = {"text": a.text, "next": a.next, "next_label": IMP.LABEL, "status": "open",
                                 "set_at": stamp_now(), "set_where": a.where, "set_by": "session_timeline.py thread set",
                                 "drayden_words": [{"quote": q, "source": s} for q, s in zip(a.quote, a.source)],
                                 "carried_forward": []}
        else:
            if not st.get("main_thread"):
                raise SystemExit("no main thread")
            st.setdefault("closed", []).append(dict(st["main_thread"], status="closed", closed_at=stamp_now(), reason=a.reason or ""))
            st["main_thread"] = None
    else:
        asks = st.setdefault("open_asks", [])
        if a.action == "add":
            if not (a.item and a.next):
                raise SystemExit("ask add needs --item and --next")
            nid = "A%d" % (1 + max([int(x["id"][1:]) for x in asks if x["id"][1:].isdigit()] or [0]))
            asks.append({"id": nid, "item": a.item, "next": a.next, "source": a.source or "", "since": stamp_now(), "status": "open"})
        else:
            x = next((x for x in asks if x["id"] == a.id), None)
            if not x:
                raise SystemExit(f"no ask {a.id}")
            if a.action == "done":
                x.update(status="done", done_at=stamp_now(), reason=a.reason or "")
            else:
                if not a.next:
                    raise SystemExit("ask next needs --next")
                x["next"] = a.next
    save_state(st)
    print(render_main(st))
    return 0


if __name__ == "__main__":
    sys.exit(main())
