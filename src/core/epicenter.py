#!/usr/bin/env python3
"""Epicenter buffer (phase 1, box and relay only). Stdlib only, text only, no network, no key.

Design: /workspace/iris/ai-memory/design/Epicenter_Buffer_Design_2026-11-19.md
Built 2026-11-19 at Drayden's go (voice call efafef42, about 1:40 PM MST).
Usage notes: /workspace/iris/core/epicenter_README.md

A small resident file of the last 10 exchanges (20 entries, 4,800 B cap; Drayden's turns up to 500 chars,
Iris's first + last sentence up to 320) plus a four-field focus header that only Iris writes. Enlarged from
3 exchanges / 2,048 B / 280 chars on 2026-11-28 10:20 PM MST (load-in redesign, Drayden, call 77659293); the
packet's separate recent_turns section is folded into it. Drayden's entries carry a rule-based importance tag
(` imp:high:decision` inside the [tag] brackets; core/importance.py) that is Iris's inference, never his words. The script never writes prose: it
copies turn text, redacts, trims, anchors, and points at depth by id. It never copies depth.

Files (defaults; override with env vars for tests):
  buffer  /workspace/iris/ai-memory/hot/epicenter.md        (EPICENTER_PATH)   + .prev
  ledger  /workspace/iris/ai-memory/warm/epicenter_ledger.jsonl (EPICENTER_LEDGER) append-only, no text
  closed  /workspace/iris/ai-memory/hot/last_call_closed.json (EPICENTER_CLOSED)  read-only
  relays  /workspace/iris/ai-memory/transcripts/relay/       (EPICENTER_RELAY_DIR) read-only
  cmap    /workspace/iris/ai-memory/hot/context_map.json     (EPICENTER_CONTEXT_MAP) read-only

Commands:
  turn   add the incoming turn (--in TEXT, or every new turn in --relay FILE), commit the
         pending Iris reply (--prev-reply TEXT), optionally set focus, evict, cap, write, print.
  reply  stage Iris's reply as a pending entry (state pending/spoken/cut).
  focus  set the focus header (Iris's own words; topic/open/waiting/owed).
  read   print the buffer if fresh; skip with exit 1 if its call is closed, the call id does not
         match --call, or it is older than 10 minutes.
  init   write a clean, empty buffer (old one kept as .prev).
  close  stamp state closed (not part of the close-out order; Drayden decides that).
  open   start a live buffer for --call without adding a turn (idempotent if already live).

Turn parsing reuses post_interaction_capture.parse_turns and atomic_write, imported unchanged.
Echo filtering reuses perception/perception_flag.echo_lines (PC-format logs), imported unchanged.
"""
from __future__ import annotations
import importlib.util as _ilu, pathlib as _pl  # Iris project root from paths.py (2026-11-24, code review Stage 2)
_PR = next(_d for _d in _pl.Path(__file__).resolve().parents if (_d / "paths.py").is_file() and (_d / "ai-memory").is_dir())
_SP = _ilu.spec_from_file_location("iris_paths", _PR / "paths.py"); _PM = _ilu.module_from_spec(_SP); _SP.loader.exec_module(_PM)
PROJECT_ROOT = _PM.PROJECT_ROOT

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
for _d in (HERE, HERE / "perception", PROJECT_ROOT / "perception"):  # Stage 7: core/ sits one level below perception/
    if str(_d) not in sys.path:
        sys.path.insert(0, str(_d))
import post_interaction_capture as pic  # noqa: E402  (parse_turns, atomic_write, perception switch)

try:
    import perception_flag as _pf  # noqa: E402
except Exception:  # noqa: BLE001
    _pf = None

TZ = ZoneInfo("America/Phoenix")
MEM = Path(f"{PROJECT_ROOT}/ai-memory")
# 2026-11-28 10:20 PM MST (load-in redesign, call 77659293): 3 exchanges / 2,048 B / 280 chars -> 10 exchanges.
MAX_ENTRIES = 20           # 10 exchanges
MAX_BYTES = 20000          # whole file; 4,800 -> 16,000 (2:55 AM) -> 20,000 (Iris's sizing, Drayden gave her authority, call 7e816537, 2026-12-05 ~3:26 AM MST) so 10 full exchanges fit
ENTRY_CHARS = 500          # unused for Drayden storage as of 2026-12-05 uncap (call f9cb641a); kept as a named constant
IRIS_CHARS = 320           # Iris: first + last sentence held to this (only when IRIS_FULL is False)
HEAD_KEEP, TAIL_KEEP = 120, 370          # unused for Drayden storage as of 2026-12-05 uncap; was first 120 + [cut] + last 370
IRIS_HEAD, IRIS_TAIL = 120, 190
IRIS_FULL = True          # False restores the old first+last-sentence trim (320 chars)
IMP_LEGEND = "# imp:<level>:<kinds> inside [ ] = Iris's inference from fixed word rules (core/importance.py), never Drayden's words"
FOCUS_LIMITS = (("topic", 80), ("open", 120), ("waiting", 120), ("owed", 80))
FRESH_MIN = 10
ECHO_WINDOW_S = 10
PC_LAG_S = 90
MAX_PTRS = 3
CUT = " [cut] "
SEE = "[see anchor]"
OTHER = "Other (not stored)"


def paths():
    return {
        "buf": Path(os.environ.get("EPICENTER_PATH", MEM / "hot" / "epicenter.md")),
        "ledger": Path(os.environ.get("EPICENTER_LEDGER", MEM / "warm" / "epicenter_ledger.jsonl")),
        "closed": Path(os.environ.get("EPICENTER_CLOSED", MEM / "hot" / "last_call_closed.json")),
        "relays": Path(os.environ.get("EPICENTER_RELAY_DIR", MEM / "transcripts" / "relay")),
        "cmap": Path(os.environ.get("EPICENTER_CONTEXT_MAP", MEM / "hot" / "context_map.json")),
    }


# ---------- time ----------
def now():
    return datetime.now(TZ)


def label(d):
    return d.strftime("%Y-%m-%d ") + d.strftime("%I:%M:%S %p").lstrip("0") + " MST"


def tlabel(d):
    return d.strftime("%I:%M:%S %p").lstrip("0")


STAMP_RX = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{1,2}:\d{2}:\d{2} [AP]M)")


def parse_stamp(s):
    m = STAMP_RX.search(s or "")
    if not m:
        return None
    return datetime.strptime(m.group(1) + " " + m.group(2), "%Y-%m-%d %I:%M:%S %p").replace(tzinfo=TZ)


# ---------- text rules ----------
_RED = [
    re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),                                   # email
    re.compile(r"\b\d{3}[- ]\d{2}[- ]\d{4}\b"),                                      # SSN pattern
]
_ACCT_PHRASE = re.compile(r"(?i)\b((?:account|acct|routing|card|member|policy)(?:\s+(?:number|no\.?|num|#))?(?:\s+(?:is|was))?\s*[:#]?\s*)([\dXx*][\dXx* -]{3,}\d)")
_LONG_DIGITS = re.compile(r"(?<![\d-])\d(?:[ -]?\d){8,}(?![\d-])")                  # 9+ digits
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PW = re.compile(r"(?i)\b(pass(?:word|code|phrase)s?|pin(?: number)?)('s|\s+is|\s+was|\s*[:=])\s*(\"[^\"]*\"|'[^']*'|\S+)")


def redact(s):
    if not s:
        return s
    for rx in _RED:
        s = rx.sub("[redacted]", s)
    s = _PW.sub(lambda m: m.group(1) + m.group(2) + " [redacted]", s)
    s = _ACCT_PHRASE.sub(lambda m: m.group(1) + "[redacted]", s)
    s = _LONG_DIGITS.sub(lambda m: m.group(0) if _DATE.match(m.group(0)) else "[redacted]", s)
    return s


_SENT = re.compile(r"(?<=[.!?])\s+")


def trim(text, speaker):
    """Iris: verbatim when IRIS_FULL (default), else first and last sentences joined by [cut], held to 320.
    Drayden (and Other): verbatim, no character cap (2026-12-05, Drayden, call f9cb641a). Whitespace is still
    collapsed; that is normalization, not a cap."""
    text = re.sub(r"\s+", " ", text).strip()
    if speaker == "Iris":
        if IRIS_FULL:  # Drayden, call 7e816537, 2026-12-05 ~2:55 AM MST: carry Iris's full turns, no first+last trim
            return text
        if len(text) <= IRIS_CHARS:
            return text
        sents = [x for x in _SENT.split(text) if x]
        if len(sents) >= 2:
            first, last = sents[0], sents[-1]
            if len(first) + len(CUT) + len(last) <= IRIS_CHARS:
                return first + CUT + last
            return first[:IRIS_HEAD].rstrip() + CUT + last[-IRIS_TAIL:].lstrip()
        return text[:IRIS_HEAD].rstrip() + CUT + text[-IRIS_TAIL:].lstrip()
    return text


_IMP = None


def _importance():
    """core/importance.py (rule-based, no model); None if missing, so the buffer never fails over a tag."""
    global _IMP
    if _IMP is None:
        try:
            _s = _ilu.spec_from_file_location("iris_importance", HERE / "importance.py")
            _IMP = _ilu.module_from_spec(_s); _s.loader.exec_module(_IMP)
        except Exception:  # noqa: BLE001
            _IMP = False
    return _IMP or None


IMP_IN_TAG = re.compile(r" imp:(high|medium):([a-z_+]+)$")


def set_importance(b, e, full_text=None):
    """Tag a Drayden entry from its full text (repeat check against his earlier entries). Iris's inference."""
    m = _importance()
    if not m or e["speaker"] != "Drayden":
        e["imp"] = None
        return
    hist = [x.get("_full") or x["text"] for x in b["entries"] if x is not e and x["speaker"] == "Drayden"]
    s = m.score(full_text or e.get("_full") or e["text"], "Drayden", hist)
    e["imp"] = f"{s['level']}:{'+'.join(s['kinds'])}" if s["level"] else None


def norm(s):
    return re.sub(r"[^a-z0-9 ]", "", (s or "").lower()).split()


def is_echo_of(d_text, i_text):
    a, b = norm(d_text), norm(i_text)
    if not a or not b:
        return False
    if a == b:
        return True
    ja, jb = " ".join(a), " ".join(b)
    if min(len(ja), len(jb)) > 12 and (ja in jb):
        return True
    if len(a) >= 3:
        bs = set(b)
        return sum(1 for w in a if w in bs) / len(a) >= 0.8
    return False


def h6(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:6]


PTR_RX = re.compile(r"^[A-Za-z0-9_.:\-]{1,48}$")
_STOP = set("that this with from have what your about there their they them then than were when will would could should just like okay yeah really thing things going want know think right into make made been being also only some more very much here does dont didnt cant wont".split())


def content_words(s):
    return {w for w in norm(s) if len(w) >= 4 and w not in _STOP}


def auto_ptrs(text, cmap_path):
    """Depth pointers by id only: context_map moments whose topic/alt words the turn shares."""
    try:
        entries = json.loads(Path(cmap_path).read_text(encoding="utf-8")).get("entries", [])
    except Exception:  # noqa: BLE001
        return []
    tw = content_words(text)
    if not tw:
        return []
    scored = []
    for e in entries:
        best = 0.0
        for phrase in [e.get("topic", "")] + list(e.get("alts", [])):
            pw = content_words(phrase)
            if len(pw) < 2:
                continue
            hit = len(pw & tw)
            if hit >= 2 and hit / len(pw) >= 0.6:
                best = max(best, hit / len(pw))
        if best:
            scored.append((best, e.get("id")))
    scored.sort(key=lambda x: -x[0])
    return [i for _, i in scored[:MAX_PTRS] if i]


# ---------- source parsing ----------
RELAY_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M)(?: \w+)?\s+([^:\[]{1,60}?)(?:\s*\[[^\]]*\])?:\s?(.*)$")
PC_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M \w+)\s+(You|Bot|Them|System):\s?(.*)$")
SKIP_LABELS = ("tool", "system", "call")


def map_speaker(lbl):
    l = lbl.strip()
    low = l.lower()
    if low in ("drayden", "you"):
        return "Drayden"
    if low in ("iris", "bot", "them") or low.startswith("iris ("):
        return "Iris"
    if low.startswith(SKIP_LABELS):
        return None  # tool calls, system notes, harness/relay metadata: not conversation turns
    return "Other"


def load_source(path):
    """Read a relay text or PC capture log read-only. Returns (kind, call8, closed, lines[])
    where lines are dicts with lineno, speaker, stamp, text (metadata lines dropped)."""
    p = Path(path)
    raw = pic.read_source(p).decode("utf-8", errors="replace")
    kind = "pc" if any(PC_LINE.match(l) for l in raw.splitlines()[:400]) else "relay"
    if kind == "pc" and pic.perception_split_on() and _pf is not None:
        try:
            echo = set(_pf.echo_lines(raw))
        except Exception:  # noqa: BLE001
            echo = set()
    else:
        echo = set()
    call8 = None
    m = re.search(r"call ([0-9a-f]{8})", raw[:400]) or re.match(r"([0-9a-f]{8})", p.name)
    if m:
        call8 = m.group(1)
    closed = bool(re.search(r"^# Ended ", raw, re.M))
    out = []
    for i, line in enumerate(raw.splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        mm = PC_LINE.match(line) if kind == "pc" else RELAY_LINE.match(line)
        if not mm:
            if out and out[-1] is not None:
                out[-1]["text"] += " " + line.strip()
                out[-1]["lines"].append(i)
                out[-1]["src"].append(line)
            continue
        if i in echo:
            out.append(None)  # echo row: never stored
            continue
        spk = map_speaker(mm.group(2))
        if spk is None:
            out.append(None)
            continue
        out.append({"lineno": i, "lines": [i], "speaker": spk, "stamp": mm.group(1),
                    "text": mm.group(3).strip(), "src": [line]})
    return kind, call8, closed, [x for x in out if x is not None]


def drop_relay_echo(lines):
    """A Drayden line whose normalized text matches an Iris line within 10 s is an echo."""
    keep = []
    for ln in lines:
        if ln["speaker"] == "Drayden":
            t = parse_stamp(ln["stamp"])
            echo = False
            for o in lines:
                if o["speaker"] != "Iris":
                    continue
                to = parse_stamp(o["stamp"])
                if t and to and abs((t - to).total_seconds()) <= ECHO_WINDOW_S and is_echo_of(ln["text"], o["text"]):
                    echo = True
                    break
            if echo:
                continue
        keep.append(ln)
    return keep


def merge_turns(lines):
    """Merge consecutive same-speaker fragments into turns with pic.parse_turns (unchanged).
    Lines are rebuilt in a canonical 'stamp  Speaker: text' form so the metadata rows that were
    dropped do not split a turn; each line keeps its source line numbers by order."""
    canon = []
    for ln in lines:
        name = "Other" if ln["speaker"] == "Other" else ln["speaker"]
        txt = ln["text"].replace("\n", " ")
        canon.append(f"{ln['stamp']} MST  {name}: {txt}" if not ln["stamp"].endswith("MST") else f"{ln['stamp']}  {name}: {txt}")
    turns = pic.parse_turns("\n".join(canon))
    out, k = [], 0
    for t in turns:
        group = lines[k:k + len(t["lines"])]
        k += len(t["lines"])
        out.append({
            "speaker": group[0]["speaker"],
            "stamp": group[0]["stamp"],
            "end": group[-1]["stamp"],
            "lines": [n for g in group for n in g["lines"]],
            "text": " ".join(g["text"] for g in group if g["text"]),
            "src": "\n".join(s for g in group for s in g["src"]),
        })
    # order by start time; log order breaks ties (stable sort); mark overlaps
    for i, t in enumerate(out):
        t["_ord"] = i
    out.sort(key=lambda t: ((parse_stamp(t["stamp"]) or datetime.min.replace(tzinfo=TZ)), t["_ord"]))
    for a, b in zip(out, out[1:]):
        ea, sb = parse_stamp(a["end"]), parse_stamp(b["stamp"])
        if ea and sb and sb < ea and a["speaker"] != b["speaker"]:
            b["overlap"] = True
    return out


# ---------- buffer model ----------
ENTRY_RX = re.compile(
    r'^(E[0-9a-zA-Z]{1,8}-\d+) (Drayden|Iris|Other \(not stored\)) (\d{1,2}:\d{2}:\d{2} [AP]M) \[([^\]]+)\]'
    r'(?: (spoken|cut|pending))?(?: ("(?:[^"\\]|\\.)*"))? <([^>]+)>((?: ->\S+)*)( overlap)?$')
HEAD_RX = re.compile(r"^# EPICENTER \((.*)\)$")


def empty():
    return {"call": "none", "updated": None, "src": "none", "state": "idle", "seq": 0, "cur": "-",
            "focus": None, "tail": None, "entries": [],
            "cycle": None, "chain": None, "packet_at": None}


def parse_buffer(text):
    b = empty()
    lines = text.splitlines()
    if not lines or not HEAD_RX.match(lines[0]):
        return b
    for part in HEAD_RX.match(lines[0]).group(1).split(" | "):
        k, _, v = part.partition(" ")
        if k in ("call", "src", "state", "cur"):
            b[k] = v
        elif k == "updated":
            b["updated"] = v
        elif k == "seq":
            b["seq"] = int(v)
        elif k == "cycle":
            try:
                b["cycle"] = int(v)
            except ValueError:
                b["cycle"] = v
        elif k == "chain":
            b["chain"] = None if v in ("", "-") else v
        elif k == "packet_at":
            b["packet_at"] = None if v in ("", "-") else v
    day = (parse_stamp(b["updated"] or "") or now()).strftime("%Y-%m-%d")
    for line in lines[1:]:
        if line.startswith("FOCUS "):
            body = line[6:]
            if body.strip() != "(not set)":
                f = {}
                for chunk in body.split(" | "):
                    k, _, v = chunk.partition(": ")
                    f[k.strip()] = v.strip()
                b["focus"] = f
            continue
        if line.startswith("TAIL "):
            b["tail"] = line[5:]
            continue
        m = ENTRY_RX.match(line)
        if not m:
            continue
        spk = "Other" if m.group(2).startswith("Other") else m.group(2)
        tg, imp = m.group(4), None
        mi = IMP_IN_TAG.search(tg)
        if mi:
            tg, imp = tg[:mi.start()], f"{mi.group(1)}:{mi.group(2)}"
        b["entries"].append({
            "id": m.group(1), "speaker": spk, "stamp": f"{day} {m.group(3)}", "tag": tg, "imp": imp,
            "state": m.group(5), "text": json.loads(m.group(6)) if m.group(6) else "",
            "anchor": m.group(7), "ptrs": [p for p in m.group(8).split(" ->") if p.strip()],
            "overlap": bool(m.group(9)),
        })
    return b


def render_entry(e):
    st = parse_stamp(e["stamp"])
    t = tlabel(st) if st else "0:00:00 AM"
    who = OTHER if e["speaker"] == "Other" else e["speaker"]
    s = f"{e['id']} {who} {t} [{e['tag']}{' imp:' + e['imp'] if e.get('imp') else ''}]"
    if e["speaker"] == "Iris" and e.get("state"):
        s += " " + e["state"]
    if e["speaker"] != "Other":
        s += " " + json.dumps(e["text"], ensure_ascii=False)
    s += f" <{e['anchor']}>"
    s += "".join(" ->" + p for p in e.get("ptrs", []))
    if e.get("overlap"):
        s += " overlap"
    return s


def _write_stamp():
    """core/write_stamp.py, next to this file (stamps: real MST time at write, never backdated)."""
    import importlib.util as _u
    _f = Path(__file__).resolve().parent / "write_stamp.py"
    _s = _u.spec_from_file_location("iris_write_stamp", _f); _m = _u.module_from_spec(_s); _s.loader.exec_module(_m)
    return _m


def _linkage_head(b):
    """Optional back-pointer fields (cycle, chain=prev packet sha, packet_at=shared stamp). Omitted when unset."""
    parts = []
    if b.get("cycle") is not None:
        parts.append(f"cycle {b['cycle']}")
    if b.get("chain"):
        parts.append(f"chain {b['chain']}")
    if b.get("packet_at"):
        parts.append(f"packet_at {b['packet_at']}")
    return (" | " + " | ".join(parts)) if parts else ""


def render(b):
    now_for_stamp = None
    if b.get("packet_at"):
        try:
            body = str(b["packet_at"]).replace(" MST", "").strip()
            now_for_stamp = datetime.strptime(body, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
        except Exception:  # noqa: BLE001
            now_for_stamp = None
    stamp = _write_stamp().file_stamp("core/epicenter.py", prefix="# ", now=now_for_stamp)

    def build(nbytes):
        head = (f"# EPICENTER (call {b['call']} | updated {b['updated'] or '-'} | "
                f"{len(b['entries'])}/{MAX_ENTRIES} entries | {nbytes:,} B | src {b['src']} | "
                f"state {b['state']} | seq {b['seq']} | cur {b['cur']}"
                f"{_linkage_head(b)})")
        f = b.get("focus")
        if f:
            focus = "FOCUS " + " | ".join(f"{k}: {f.get(k, '')}" for k, _ in FOCUS_LIMITS)
        else:
            focus = "FOCUS (not set)"
        out = [head, stamp, focus]  # stamp: real MST time of this render; save() writes it at once
        if any(e.get("imp") for e in b["entries"]):
            out.append(IMP_LEGEND)
        if b.get("tail"):
            out.append("TAIL " + b["tail"])
        out += [render_entry(e) for e in b["entries"]]
        return "\n".join(out) + "\n"
    n = 0
    for _ in range(4):
        txt = build(n)
        m = len(txt.encode("utf-8"))
        if m == n:
            break
        n = m
    return build(len(build(n).encode("utf-8")))


def ledger_row(b, e, reason):
    return json.dumps({"at": now().isoformat(timespec="seconds"), "call": b["call"], "id": e["id"],
                       "time": e["stamp"] if e["stamp"].endswith("MST") else e["stamp"] + " MST", "speaker": OTHER if e["speaker"] == "Other" else e["speaker"],
                       "src": e["tag"], "anchor": e["anchor"], "ptrs": e.get("ptrs", []), "reason": reason},
                      ensure_ascii=False)


def evict_and_cap(b, P):
    """Evict past MAX_ENTRIES (20) entries to the ledger (pointer only), then hold the MAX_BYTES (20,000 B) cap.
    Drayden's text is never replaced with [see anchor] (2026-12-05 uncap, call f9cb641a: his words stay verbatim;
    whole oldest entries are dropped to fit). Iris entries may still be cut to [see anchor] first. The newest
    exchange (last 2) is never cut or evicted below the trim rule; only then are more of the oldest evicted."""
    rows = []
    while len(b["entries"]) > MAX_ENTRIES:
        rows.append(ledger_row(b, b["entries"].pop(0), "evicted"))
    protect = 2
    while len(render(b).encode("utf-8")) > MAX_BYTES:
        cand = [e for e in b["entries"][:-protect] if e["speaker"] == "Iris" and e["text"] != SEE]
        if cand:
            cand[0]["text"] = SEE
            continue
        if len(b["entries"]) > protect:
            rows.append(ledger_row(b, b["entries"].pop(0), "byte-cap"))
            continue
        break
    for r in rows:
        pic.append_line(P["ledger"], r)
    return len(rows)


def new_entry(b, speaker, stamp, tag, text, anchor, ptrs, state=None, overlap=False):
    b["seq"] += 1
    cid = (b["call"] or "none")[:8]
    e = {"id": f"E{cid}-{b['seq']:02d}", "speaker": speaker, "stamp": stamp, "tag": tag,
         "state": state if speaker == "Iris" else None, "anchor": anchor,
         "ptrs": ptrs[:MAX_PTRS], "overlap": overlap,
         "text": "" if speaker == "Other" else trim(redact(text), speaker), "imp": None}
    b["entries"].append(e)
    if speaker == "Drayden":
        set_importance(b, e, redact(text))
    return e


def clean_ptrs(ptrs):
    out = []
    for p in ptrs or []:
        p = p.strip().lstrip("->")
        if not PTR_RX.match(p):
            raise SystemExit(f"refused: depth pointer {p!r} is not an id (letters, digits, _.:- only, 48 max)")
        if p not in out:
            out.append(p)
    return out[:MAX_PTRS]


def parse_focus(args):
    f = None
    if getattr(args, "focus", None):
        parts = [x.strip() for x in args.focus.split("|")]
        if len(parts) != 4:
            raise SystemExit('refused: --focus needs four fields: "topic | open | waiting | owed"')
        f = dict(zip([k for k, _ in FOCUS_LIMITS], parts))
    for k, _ in FOCUS_LIMITS:
        v = getattr(args, k, None)
        if v is not None:
            f = f or {}
            f[k] = v.strip()
    if f is None:
        return None
    for k, lim in FOCUS_LIMITS:
        v = redact(f.get(k, "").replace("|", "/"))
        if len(v) > lim:
            raise SystemExit(f"refused: focus {k} is {len(v)} chars; the limit is {lim}. Shorten it (the script never trims Iris's prose).")
        f[k] = v
    return f


# ---------- freshness ----------
def closed_calls(P):
    out = set()
    try:
        out.add(json.loads(P["closed"].read_text(encoding="utf-8")).get("call_id", "")[:8])
    except Exception:  # noqa: BLE001
        pass
    return out


def relay_closed(P, call8):
    p = P["relays"] / f"{call8}.relay.txt"
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            return bool(re.search(r"^# Ended ", f.read(2000), re.M))
    except OSError:
        return False


def freshness(b, P, call=None, max_age_min=FRESH_MIN):
    """Returns (ok, reason). Skip if the buffer belongs to a closed call, a different call, or
    was last updated more than 10 minutes ago."""
    if b["call"] in ("none", "") or not b["entries"] and not b.get("focus"):
        return False, "empty buffer"
    if call and b["call"] != call[:8]:
        return False, f"buffer is for call {b['call']}, not {call[:8]}"
    if b["state"] == "closed":
        return False, f"call {b['call']} is closed (state closed)"
    if b["call"] in closed_calls(P) or relay_closed(P, b["call"]):
        return False, f"call {b['call']} has already ended"
    up = parse_stamp(b["updated"] or "")
    if not up:
        return False, "no updated stamp"
    age = (now() - up).total_seconds() / 60
    if age > max_age_min:
        return False, f"last updated {age:.0f} min ago (limit {max_age_min})"
    return True, f"fresh ({age:.1f} min old)"


# ---------- io ----------
class Lock:
    def __init__(self, buf):
        self.p = buf.with_name("." + buf.name + ".lock")

    def __enter__(self):
        self.p.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.p, "a")
        fcntl.flock(self.f, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def load(P):
    try:
        return parse_buffer(P["buf"].read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty()


def save(b, P, updated=None):
    b["updated"] = updated or label(now())
    txt = render(b)
    pic.atomic_write(P["buf"], txt, backup=True)   # temp + fsync + os.replace, one .prev
    return txt


def start_call(b, call8, P, src):
    """A different call id starts a fresh buffer; old entries go to the ledger as pointers."""
    if b["call"] == call8:
        return b
    for e in b["entries"]:
        pic.append_line(P["ledger"], ledger_row(b, e, "new-call"))
    nb = empty()
    nb["call"], nb["state"], nb["src"] = call8, "live", src
    return nb


def commit_pending(b, state="spoken"):
    for e in b["entries"]:
        if e["speaker"] == "Iris" and e.get("state") == "pending":
            e["state"] = state


def add_iris(b, text, P, stamp=None, state="spoken", anchor=None, ptrs=None):
    stamp = stamp or label(now())
    anchor = anchor or f"reply-{b['call']}#s{b['seq'] + 1} h={h6(text)}"
    ptrs = clean_ptrs(ptrs) or auto_ptrs(text, P["cmap"])
    # echo guard in the other direction is not needed: Iris text comes from Iris
    return new_entry(b, "Iris", stamp, "reply", text, anchor, ptrs, state=state)


def add_incoming(b, text, P, speaker="Drayden", stamp=None, anchor=None, ptrs=None, tag="relay"):
    stamp = stamp or label(now())
    t = parse_stamp(stamp)
    if speaker == "Drayden":
        for e in b["entries"]:
            if e["speaker"] == "Iris" and e["text"] not in ("", SEE):
                te = parse_stamp(e["stamp"])
                if t and te and abs((t - te).total_seconds()) <= ECHO_WINDOW_S and is_echo_of(text, e["text"]):
                    return None  # echo of Iris's own words: never stored
    anchor = anchor or f"inbound-{b['call']}#t{b['seq'] + 1} h={h6(text)}"
    ptrs = clean_ptrs(ptrs) or ([] if speaker == "Other" else auto_ptrs(text, P["cmap"]))
    last = b["entries"][-1] if b["entries"] else None
    if last and last["speaker"] == speaker and speaker != "Other" and last.get("tag") == tag:
        # consecutive same-speaker fragment: merge into the open turn (re-trimmed from both texts)
        prior = last.get("_full") or last["text"]
        full = (prior + " " + text).strip()
        last["_full"] = full
        last["text"] = trim(redact(full), speaker)
        last["anchor"] = re.sub(r"h=[0-9a-f]{6}", f"h={h6(full)}", last["anchor"])
        last["ptrs"] = clean_ptrs(last["ptrs"] + ptrs)
        if speaker == "Drayden":
            set_importance(b, last, redact(full))
        return last
    e = new_entry(b, speaker, stamp, tag, text, anchor, ptrs)
    e["_full"] = text
    return e


def ingest_relay(b, path, P, call=None):
    kind, call8, closed, lines = load_source(path)
    call8 = (call or call8 or "unknown")[:8]
    b = start_call(b, call8, P, kind)
    b["src"] = kind
    cur = 0
    m = re.match(r".*:L(\d+)$", b.get("cur") or "")
    if m and b["cur"].startswith(f"{kind}-{call8}:"):
        cur = int(m.group(1))
    new = [l for l in lines if max(l["lines"]) > cur]
    last = b["entries"][-1] if b["entries"] else None
    if new and last and last["tag"].startswith(kind + " L") and new[0]["speaker"] == last["speaker"] \
            and last["speaker"] != "Other":
        # the open turn is still going: rebuild it from its first source line (same id, no ledger row)
        lo = int(re.match(r"\w+ L(\d+)", last["tag"]).group(1))
        b["entries"].pop()
        b["seq"] -= 1
        new = [l for l in lines if max(l["lines"]) >= lo]
    lines = new
    if kind == "relay":
        lines = drop_relay_echo(lines)
    turns = merge_turns(lines)
    # A turn whose first line is at or before the cursor continues an entry already held
    turns = turns[-MAX_ENTRIES:]
    rel = Path(path).name
    for t in turns:
        lo, hi = min(t["lines"]), max(t["lines"])
        rng = f"L{lo}" if lo == hi else f"L{lo}-{hi}"
        anchor = f"{kind}-{call8}#{rng} h={h6(t['src'])}" if kind == "relay" else f"{rel}#{rng} h={h6(t['src'])}"
        tag = f"{kind} {rng}"
        ptrs = [] if t["speaker"] == "Other" else auto_ptrs(t["text"], P["cmap"])
        state = "spoken" if t["speaker"] == "Iris" else None
        new_entry(b, t["speaker"], t["stamp"], tag, t["text"], anchor, ptrs, state=state, overlap=bool(t.get("overlap")))
    if lines:
        b["cur"] = f"{kind}-{call8}:L{max(max(l['lines']) for l in lines)}"
    b["tail"] = None
    if kind == "pc" and b["entries"]:
        st = parse_stamp(b["entries"][-1]["stamp"])
        if st and (now() - st).total_seconds() > PC_LAG_S:
            b["tail"] = "may be missing (newest PC line is over 90 s old)"
    if closed and b["state"] == "live":
        b["tail"] = b["tail"] or "source shows # Ended"
    return b


def show(txt, b, P, call=None):
    ok, why = freshness(b, P, call)
    sys.stdout.write(txt)
    print(f"-- {'FRESH' if ok else 'STALE'}: {why}" + ("" if ok else "; the digest is the authority"))


# ---------- commands ----------
def cmd_turn(a):
    P = paths()
    with Lock(P["buf"]):
        b = load(P)
        if a.relay:
            if a.prev_reply:
                raise SystemExit("refused: --relay already carries Iris's lines; drop --prev-reply")
            b = ingest_relay(b, a.relay, P, a.call)
        else:
            if not a.call:
                raise SystemExit("refused: --call is required with --in")
            b = start_call(b, a.call[:8], P, "relay")
            if a.prev_reply:
                commit_pending(b, "spoken")
                add_iris(b, a.prev_reply, P, state=a.prev_state)
            else:
                commit_pending(b, "spoken")
            if a.incoming is not None:
                spk = a.speaker
                add_incoming(b, a.incoming, P, speaker=spk, stamp=a.at, anchor=a.anchor, ptrs=a.ptr)
        f = parse_focus(a)
        if f:
            b["focus"] = f
        b["state"] = "live"
        evict_and_cap(b, P)
        for e in b["entries"]:
            e.pop("_full", None)
        txt = save(b, P)
    if not a.quiet:
        show(txt, b, P, a.call)
    return 0


def cmd_reply(a):
    P = paths()
    with Lock(P["buf"]):
        b = load(P)
        b = start_call(b, a.call[:8], P, "relay")
        commit_pending(b, "spoken")
        add_iris(b, a.text, P, stamp=a.at, state=a.state, anchor=a.anchor, ptrs=a.ptr)
        b["state"] = "live"
        evict_and_cap(b, P)
        txt = save(b, P)
    if not a.quiet:
        show(txt, b, P, a.call)
    return 0


def cmd_focus(a):
    P = paths()
    with Lock(P["buf"]):
        b = load(P)
        if a.call:
            b = start_call(b, a.call[:8], P, "relay")
        f = parse_focus(a)
        if not f:
            raise SystemExit("refused: give --focus or --topic/--open/--waiting/--owed")
        b["focus"] = {**(b.get("focus") or {}), **f}
        evict_and_cap(b, P)
        txt = save(b, P)
    if not a.quiet:
        show(txt, b, P, a.call)
    return 0


def cmd_read(a):
    P = paths()
    b = load(P)
    ok, why = freshness(b, P, a.call, a.max_age_min)
    if ok or a.show:
        try:
            sys.stdout.write(P["buf"].read_text(encoding="utf-8"))
        except FileNotFoundError:
            pass
    print(f"-- {'FRESH' if ok else 'STALE'}: {why}" + ("" if ok else "; skipped, the digest is the authority"))
    return 0 if ok else 1


def cmd_init(a):
    P = paths()
    with Lock(P["buf"]):
        txt = save(empty(), P)
    if not a.quiet:
        sys.stdout.write(txt)
    return 0


def cmd_close(a):
    P = paths()
    with Lock(P["buf"]):
        b = load(P)
        if a.call and b["call"] != a.call[:8]:
            raise SystemExit(f"refused: buffer is for call {b['call']}, not {a.call[:8]}")
        commit_pending(b, "spoken")
        b["state"] = "closed"
        b["tail"] = "unconfirmed until the PC log is secured" if b["src"] == "pc" else b.get("tail")
        txt = save(b, P)
    if not a.quiet:
        sys.stdout.write(txt)
    return 0


def cmd_open(a):
    """Open the live buffer for this call without adding a turn.

    If the buffer is already live for this call, leave it as it is (idempotent;
    no rewrite). If the buffer is for a different call, start_call ledger-points
    the old entries and writes a fresh live buffer. If the buffer is already
    this call but not live (for example, closed), set state live and keep the
    existing entries.
    """
    P = paths()
    call8 = (a.call or "")[:8]
    if not call8:
        raise SystemExit("refused: --call is required")
    with Lock(P["buf"]):
        b = load(P)
        if b["call"] == call8 and b["state"] == "live":
            txt = P["buf"].read_text(encoding="utf-8") if P["buf"].is_file() else render(b)
            if not a.quiet:
                sys.stdout.write(txt if txt.endswith("\n") else txt + "\n")
            return 0
        b = start_call(b, call8, P, "call-start")
        if b["call"] == call8:
            b["state"] = "live"
            if not b.get("src") or b["src"] == "none":
                b["src"] = "call-start"
        txt = save(b, P)
    if not a.quiet:
        sys.stdout.write(txt)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Epicenter buffer (phase 1, box only).")
    sp = ap.add_subparsers(dest="cmd", required=True)

    def focus_args(p):
        p.add_argument("--focus", help='"topic | open | waiting | owed" (Iris\'s own words)')
        for k, lim in FOCUS_LIMITS:
            p.add_argument(f"--{k}", help=f"<= {lim} chars")

    t = sp.add_parser("turn")
    t.add_argument("--call")
    t.add_argument("--relay", help="relay text or PC log (read-only); ingests turns after the cursor")
    t.add_argument("--in", dest="incoming", help="incoming relayed turn text")
    t.add_argument("--speaker", default="Drayden", choices=["Drayden", "Other"])
    t.add_argument("--at", help="source stamp 'YYYY-MM-DD h:mm:ss AM MST' (default now)")
    t.add_argument("--anchor")
    t.add_argument("--ptr", action="append", default=[])
    t.add_argument("--prev-reply", help="what Iris said last turn (commits as spoken)")
    t.add_argument("--prev-state", default="spoken", choices=["spoken", "cut", "pending"])
    t.add_argument("--quiet", action="store_true")
    focus_args(t)
    t.set_defaults(fn=cmd_turn)

    r = sp.add_parser("reply")
    r.add_argument("--call", required=True)
    r.add_argument("--text", required=True)
    r.add_argument("--state", default="pending", choices=["spoken", "cut", "pending"])
    r.add_argument("--at")
    r.add_argument("--anchor")
    r.add_argument("--ptr", action="append", default=[])
    r.add_argument("--quiet", action="store_true")
    r.set_defaults(fn=cmd_reply)

    f = sp.add_parser("focus")
    f.add_argument("--call")
    f.add_argument("--quiet", action="store_true")
    focus_args(f)
    f.set_defaults(fn=cmd_focus)

    rd = sp.add_parser("read")
    rd.add_argument("--call")
    rd.add_argument("--max-age-min", type=float, default=FRESH_MIN)
    rd.add_argument("--show", action="store_true", help="print even when stale (flagged)")
    rd.set_defaults(fn=cmd_read)

    i = sp.add_parser("init")
    i.add_argument("--quiet", action="store_true")
    i.set_defaults(fn=cmd_init)

    c = sp.add_parser("close")
    c.add_argument("--call")
    c.add_argument("--quiet", action="store_true")
    c.set_defaults(fn=cmd_close)

    o = sp.add_parser("open")
    o.add_argument("--call", required=True)
    o.add_argument("--quiet", action="store_true")
    o.set_defaults(fn=cmd_open)

    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
