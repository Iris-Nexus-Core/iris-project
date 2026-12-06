#!/usr/bin/env python3
"""Everyday memory search for Iris (lexical BM25, no metered API).

Replaces the old title-overlap lookup (context_map.py find + topics_index.py find)
when config/memory_search.json has enabled=true. Roll back by setting enabled to
false; the previous topics_index.py is kept as a dated backup.

What it searches (read-only; no raw audio, no writes to memory files):
  topics_index.json (topic, key, gist, alts, pointers)
  context_map hot + archive (topic, alts, moment, anchor, file)
  markdown section bodies under ai-memory/ identity, hot, and warm notes
  pointers, memory_weights (topic/gist only), server_calls, tool_patterns
  SUMMARIES.md decision/open-thread bullets (already in the topics index)
  pinned notes (hot/pinned.md + warm/rolling/pinned_all.jsonl), epicenter (live + closed copies),
  journals (Iris_Pivotal_Exchange_Journal.md, contemplation/journal.md), design docs (ai-memory/design,
  jobs/voice-ownership/design) -- added 2026-11-28, call f509a432
  research/ text files (.md/.txt, folder and file names and cited URLs searchable) and the typed-chat archive
  (ai-memory/chat_archive/stretches/*.jsonl, one doc per message + stretch summaries) -- added 2026-12-05, call
  88d947f4, generic indexing with a 0.75 area prior so curated rows still lead. Roll back with index_research /
  index_chat_archive = false in config/memory_search.json. `recall.py` (same folder) is the everyday front door.

Query features: Porter stemming, a small alias/nickname table, date-phrase
parsing, and a same-call / recent-call boost when the question is a
"where were we" resume with almost no content words.

Commands:
  memory_search.py find <words> [-n 8] [--call call-YYYY-MM-DD-NN.txt] [--at TIME]
  memory_search.py old-find <words> [-n 8]   # the previous overlap method
  memory_search.py status

Owner: Drayden; built 2026-11-27 after the run-3 real-question miss (3/30).
"""
from __future__ import annotations

import argparse
import json
import os
import math
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import continuity_common as cc

TZ = ZoneInfo("America/Phoenix")
PROJECT_ROOT = cc.PROJECT_ROOT
CONFIG_PATH = PROJECT_ROOT / "config" / "memory_search.json"

# Okapi BM25 defaults (classic; not fitted on the 30-question set).
K1 = 1.5
B = 0.75
TITLE_DUP = 3  # title/topic tokens are counted this many times in the doc
ALTS_DUP = 2

RESUME_RE = re.compile(
    r"\b("
    r"back on track|get me back|get us back|where were we|"
    r"where is your context|your context|"
    r"what we were talking about|what you were talking about|"
    r"what we were working on|what i(?:'m| am) talking about|"
    r"forgot what (?:you|we) were talking about|"
    r"back to what we|prior to this|before (?:this|that|the)|"
    r"that context|the context of why|context of what i|"
    r"why we were talking about this|talking about this"
    r")\b",
    re.I,
)

# Event/time anchors: they place the ask in the call, they are not the subject.
ANCHOR_RE = re.compile(
    r"\b("
    r"this update|that update|the update|"
    r"this bug|that bug|the bug|"
    r"that audio|audio interrupted|"
    r"high[- ]priority interruption|an interruption|the interruption|interruption|"
    r"the flow of the|hold on to it|for one second|"
    r"right before you gave me|gave me that update|"
    r"earlier today|earlier this (?:call|morning|afternoon|evening)|"
    r"last call|previous call|the last call|the previous call|"
    r"last night|the other night|yesterday|this morning"
    r")\b",
    re.I,
)

LAST_CALL_RE = re.compile(r"\b(?:the\s+)?(?:last|previous)\s+call\b", re.I)
EARLIER_TODAY_RE = re.compile(
    r"\b(earlier today|this morning|this afternoon|this evening|earlier this (?:morning|afternoon|evening))\b",
    re.I,
)
EARLIER_IN_CALL_RE = re.compile(
    r"\b(earlier in (?:this|the) call|earlier this call|before (?:this|that) (?:update|bug|audio|interruption)|"
    r"right before you gave me|prior to this)\b",
    re.I,
)
LAST_NIGHT_RE = re.compile(r"\b(last night|the other night)\b", re.I)
BODY_TOKEN_CAP = 80  # long section bodies otherwise drown titles (standard length cap)

STOP = set(
    """
    a an the and or of to in on for with at by from is was be it its this that as
    into not no so than then too very just only also can could would should will
    if than but about up out over after before again still now here there
    his her she he they them we our you your i my me i'm ive i've id i'd im
    do does did doing done don't dont didn't
    what when where who whom whose which why how
    okay ok yeah yes no nah well like kind kinda something things thing
    remember recall remind talk talking talked talks telling told say said
    know knew knowing go going went gone get got getting gotcha
    were was are been being have has had having
    us 's 're 've 'd 'll
    drayden iris call
    """.split()
)

# Bidirectional synonym groups: names, nicknames, and project short names.
# Built from standing memory vocabulary, not from individual eval answers.
ALIAS_GROUPS = [
    # Person alias groups are site-specific data and were removed from this export.
    # Load them from config in a deployment (see config/README.md).
    {"drayden", "owner"},
    {"presence window", "presence-window", "observer presence", "presencewindow"},
    {"portable self", "portable_self", "portable-self"},
    {"usage", "usage logger", "usage-logger", "usage monitor", "usage-monitor",
     "token usage", "usage check", "usage analysis"},
    {"context map", "context-map", "dual-axis map", "dual context map",
     "dual-axis context map"},
    {"learning values", "values learned", "values learnt", "teaching you",
     "what i'm teaching you", "what i am teaching you"},
    {"halo", "halo thread", "halo glasses", "camera glasses", "camera view"},
    {"wish list", "wishlist", "wish-list"},
    {"belief layer", "core beliefs", "beliefs of mine"},
    {"covenant", "covenant of standing"},
    {"iriscall", "iris call"},
    {"core gate", "core-file", "core files"},
    {"hot start", "hot_start", "hot-start"},
    {"perception", "audio perception", "perception exchange"},
]

SECRET_RE = re.compile(
    r"\b(api[_-]?key|password|passwd|secret|credential|auth[_-]?token|bearer)\b",
    re.I,
)
AUDIO_SUFFIX = {".wav", ".mp3", ".ogg", ".flac", ".m4a", ".webm", ".aac"}
SKIP_HEADING_RE = re.compile(
    r"^(raw transcript excerpts|verbatim|sources:|last written|previous call ended)\b",
    re.I,
)
HEADING_RE = re.compile(r"^(#{1,3})\s+(.*\S)\s*$")
CALL_RE = re.compile(r"call-(\d{4}-\d{2}-\d{2})-(\d{2})")
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}
WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
    "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3,
    "fri": 4, "sat": 5, "sun": 6,
}


# --------------- Porter stemmer (standard English rules) ---------------

def _porter(word: str) -> str:
    w = word.lower()
    if len(w) <= 2 or not w.isalpha():
        return w
    if w.endswith("sses"):
        w = w[:-2]
    elif w.endswith("ies") and len(w) > 4:
        w = w[:-2]
    elif w.endswith("ss"):
        pass
    elif w.endswith("s") and len(w) > 3 and w[-2] not in "us":
        w = w[:-1]
    # past / progressive, conservative
    if w.endswith("ing") and len(w) > 5:
        stem = w[:-3]
        if stem.endswith("at") or stem.endswith("bl") or stem.endswith("iz"):
            w = stem + "e"
        elif len(stem) >= 2 and stem[-1] == stem[-2] and stem[-1] not in "aeioulsz":
            w = stem[:-1]
        elif len(stem) >= 3:
            w = stem
    elif w.endswith("ed") and len(w) > 4 and w[-3] not in "aeiou":
        stem = w[:-2]
        if stem.endswith("at") or stem.endswith("bl") or stem.endswith("iz"):
            w = stem + "e"
        elif len(stem) >= 3:
            w = stem
    if w.endswith("ational"):
        w = w[:-7] + "ate"
    elif w.endswith("ization"):
        w = w[:-7] + "ize"
    elif w.endswith("iveness"):
        w = w[:-7] + "ive"
    elif w.endswith("fulness"):
        w = w[:-7] + "ful"
    elif w.endswith("ousness"):
        w = w[:-7] + "ous"
    elif w.endswith("aliti"):
        w = w[:-5] + "al"
    elif w.endswith("iviti"):
        w = w[:-5] + "ive"
    elif w.endswith("biliti"):
        w = w[:-6] + "ble"
    if w.endswith("icate"):
        w = w[:-5] + "ic"
    elif w.endswith("ative") and len(w) > 7:
        w = w[:-5]
    elif w.endswith("alize"):
        w = w[:-5] + "al"
    elif w.endswith("iciti"):
        w = w[:-5] + "ic"
    elif w.endswith("ical"):
        w = w[:-4] + "ic"
    elif w.endswith("ness") and len(w) > 6:
        w = w[:-4]
    elif w.endswith("ful") and len(w) > 5:
        w = w[:-3]
    if w.endswith("ance") and len(w) > 6:
        w = w[:-4]
    elif w.endswith("ence") and len(w) > 6:
        w = w[:-4]
    elif w.endswith("able") and len(w) > 6:
        w = w[:-4]
    elif w.endswith("ible") and len(w) > 6:
        w = w[:-4]
    elif w.endswith("ment") and len(w) > 6:
        w = w[:-4]
    elif w.endswith("ment".replace("m", "n")):
        pass
    return w


def stem(word: str) -> str:
    return _porter(word)


# --------------- tokenize / aliases ---------------

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def raw_tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower().replace("’", "'"))


def content_stems(text: str) -> list[str]:
    out = []
    for t in raw_tokens(text):
        t = t.replace("'", "")
        if t in STOP or len(t) <= 1:
            continue
        out.append(stem(t))
    return out


def _build_alias_map():
    # phrase (as token string) -> group
    phrases = []
    for g in ALIAS_GROUPS:
        group = tuple(sorted(g, key=len, reverse=True))
        for p in g:
            phrases.append((_norm(p), group))
    phrases.sort(key=lambda x: -len(x[0]))
    return phrases


_ALIAS_PHRASES = _build_alias_map()


def expand_query(text: str) -> str:
    """Append alias expansions for any phrase or token found in the query."""
    q = _norm(text)
    added = []
    used = set()
    for phrase, group in _ALIAS_PHRASES:
        if phrase and phrase in q and phrase not in used:
            used.add(phrase)
            for p in group:
                if p != phrase:
                    added.append(p)
    if added:
        q = q + " " + " ".join(added)
    return q


# --------------- dates ---------------

def parse_now(now_time: str | datetime | None) -> datetime:
    if isinstance(now_time, datetime):
        return now_time if now_time.tzinfo else now_time.replace(tzinfo=TZ)
    if not now_time:
        return datetime.now(TZ)
    s = str(now_time).strip()
    s = re.sub(r"\s*(MST|MDT|America/Phoenix)\s*$", "", s, flags=re.I)
    for fmt in ("%Y-%m-%d %I:%M:%S %p", "%Y-%m-%d %I:%M %p", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=TZ)
        except ValueError:
            continue
    return datetime.now(TZ)


def call_date(name: str | None):
    if not name:
        return None
    m = CALL_RE.search(str(name))
    if not m:
        return None
    y, mo, d = [int(x) for x in m.group(1).split("-")]
    return datetime(y, mo, d, tzinfo=TZ).date()


def call_sort_key(name: str | None):
    if not name:
        return ("", 0)
    m = CALL_RE.search(str(name))
    if not m:
        return (str(name), 0)
    return (m.group(1), int(m.group(2)))


def parse_date_mentions(query: str, now: datetime) -> list[tuple]:
    """Return inclusive (start_date, end_date) windows mentioned in the query."""
    q = _norm(query)
    out = []
    today = now.date()
    # ISO or YYYY-MM-DD
    for m in re.finditer(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", q):
        try:
            d = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=TZ).date()
            out.append((d, d))
        except ValueError:
            pass
    # Month name + day, optional year
    for m in re.finditer(
        r"\b(january|february|march|april|may|june|july|august|september|october|"
        r"november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)"
        r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(20\d{2}))?\b",
        q,
    ):
        month = MONTHS[m.group(1)]
        day = int(m.group(2))
        year = int(m.group(3)) if m.group(3) else now.year
        try:
            d = datetime(year, month, day, tzinfo=TZ).date()
            out.append((d, d))
        except ValueError:
            pass
    # "the 11th" / "on the 11th"
    for m in re.finditer(r"\b(?:on\s+)?(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)\b", q):
        day = int(m.group(1))
        if 1 <= day <= 31:
            year, month = now.year, now.month
            try:
                d = datetime(year, month, day, tzinfo=TZ).date()
            except ValueError:
                continue
            # if the day is more than a week in the future, it's probably last month
            if d > today + timedelta(days=1):
                month -= 1
                if month == 0:
                    month, year = 12, year - 1
                try:
                    d = datetime(year, month, day, tzinfo=TZ).date()
                except ValueError:
                    pass
            out.append((d, d))
    # last week / this week / yesterday / today
    if re.search(r"\blast week\b", q):
        start = today - timedelta(days=today.weekday() + 7)
        out.append((start, start + timedelta(days=6)))
    if re.search(r"\bthis week\b", q):
        start = today - timedelta(days=today.weekday())
        out.append((start, today))
    if re.search(r"\byesterday\b", q):
        out.append((today - timedelta(days=1), today - timedelta(days=1)))
    if re.search(r"\btoday\b", q) or EARLIER_TODAY_RE.search(q):
        out.append((today, today))
    if LAST_NIGHT_RE.search(q):
        out.append((today - timedelta(days=1), today))
    # last Tuesday / Tuesday
    for m in re.finditer(r"\b(last\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)\b", q):
        wd = WEEKDAYS[m.group(2)]
        delta = (today.weekday() - wd) % 7
        if m.group(1) or delta == 0:
            if m.group(1):
                delta = delta if delta != 0 else 7
                if delta == 0:
                    delta = 7
            elif delta == 0:
                # bare weekday: most recent including today
                pass
        if not m.group(1) and delta == 0:
            d = today
        else:
            if not m.group(1) and delta == 0:
                d = today
            else:
                d = today - timedelta(days=delta if delta != 0 else 7)
        if m.group(1) and (today - d).days < 7 and d == today:
            d = today - timedelta(days=7)
        out.append((d, d))
    # unique
    uniq = []
    seen = set()
    for w in out:
        if w not in seen:
            seen.add(w)
            uniq.append(w)
    return uniq


def date_in_windows(d, windows) -> bool:
    if not d or not windows:
        return False
    return any(a <= d <= b for a, b in windows)


# --------------- config ---------------

def default_config() -> dict:
    return {
        "enabled": True,
        "backend": "lexical_v1",
        "k1": K1,
        "b": B,
        "title_dup": TITLE_DUP,
        "alts_dup": ALTS_DUP,
        "note": "Set enabled to false to roll back to the old topics_index word-overlap find.",
    }


def load_config() -> dict:
    cfg = default_config()
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update(data)
        except (OSError, json.JSONDecodeError):
            pass
    return cfg


def is_enabled() -> bool:
    cfg = load_config()
    return bool(cfg.get("enabled", True)) and str(cfg.get("backend", "lexical_v1")) != "legacy"


# --------------- BM25 ---------------

class BM25:
    def __init__(self, docs: list[dict], k1=K1, b=B):
        self.k1 = k1
        self.b = b
        self.docs = docs
        self.N = len(docs)
        self.doc_len = []
        self.tfs = []
        df = defaultdict(int)
        for d in docs:
            tf = defaultdict(int)
            for t in d["tokens"]:
                tf[t] += 1
            self.tfs.append(tf)
            self.doc_len.append(sum(tf.values()) or 1)
            for t in tf:
                df[t] += 1
        self.avgdl = (sum(self.doc_len) / self.N) if self.N else 1.0
        self.idf = {
            t: math.log(1 + (self.N - n + 0.5) / (n + 0.5))
            for t, n in df.items()
        }

    def scores(self, q_tokens: list[str]) -> list[float]:
        if not q_tokens or not self.N:
            return [0.0] * self.N
        out = [0.0] * self.N
        uniq = []
        seen = set()
        for t in q_tokens:
            if t not in seen:
                seen.add(t)
                uniq.append(t)
        for i, tf in enumerate(self.tfs):
            dl = self.doc_len[i]
            s = 0.0
            for t in uniq:
                f = tf.get(t)
                if not f:
                    continue
                idf = self.idf.get(t, 0.0)
                denom = f + self.k1 * (1 - self.b + self.b * dl / self.avgdl)
                s += idf * (f * (self.k1 + 1)) / denom
            out[i] = s
        return out


# --------------- body / document building ---------------

def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (title or "").lower()).strip("_")[:80] or "heading"


def _is_audio(path: Path) -> bool:
    if path.suffix.lower() in AUDIO_SUFFIX:
        return True
    parts = {p.lower() for p in path.parts}
    if "audio" in parts and any(x in parts for x in ("raw", "recordings", "captures", "wav")):
        return True
    return False


def _scrub(text: str) -> str:
    t = text or ""
    if SECRET_RE.search(t):
        # drop only the sensitive line(s)
        keep = []
        for ln in t.splitlines():
            if not SECRET_RE.search(ln):
                keep.append(ln)
        t = "\n".join(keep)
    return t


def iter_sections(path: Path):
    if not path.exists() or _is_audio(path):
        return
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    title, buf = None, []
    for ln in text.splitlines():
        m = HEADING_RE.match(ln)
        if m:
            if title is not None:
                yield title, "\n".join(buf)
            title = re.sub(r"\s+", " ", m.group(2)).strip()
            buf = []
        else:
            buf.append(ln)
    if title is not None:
        yield title, "\n".join(buf)


def _json_load(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def load_context_map_entries() -> list[dict]:
    entries = []
    hot = _json_load(cc.HOT / "context_map.json") or {}
    entries.extend(hot.get("entries") or [])
    arch = cc.HOT / "context_map_archive.jsonl"
    if arch.exists():
        for line in arch.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.strip():
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return entries


def load_topics_entries() -> list[dict]:
    data = _json_load(cc.TOPICS) or {}
    return list(data.get("entries") or [])


def _doc(loc_id, area, file, entry, title, body="", alts=None, calls=None, date=None, pointer=None, extra="", call_ids=None):
    title = title or entry or ""
    alts = [a for a in (alts or []) if a]
    parts_title = content_stems(title)
    parts_alts = content_stems(" ".join(alts))
    # Cap body length so a long identity or portable-self section cannot
    # outrank a short title that actually names the thing being asked for.
    parts_body = content_stems(_scrub(body) + " " + (extra or ""))[:BODY_TOKEN_CAP]
    tokens = parts_title * TITLE_DUP + parts_alts * ALTS_DUP + parts_body
    # also keep the loc_id / file tokens once so distinctive path words can match
    tokens += content_stems(f"{file} {entry}")
    return {
        "loc_id": loc_id,
        "area": area,
        "file": file,
        "entry": entry,
        "title": title,
        "body": _scrub(body),
        "alts": alts,
        "calls": [c for c in (calls or []) if c],
        "date": date,
        "pointer": pointer,
        "call_ids": [c for c in (call_ids or []) if c],
        "tokens": tokens,
    }


def _first_call(calls):
    calls = [c for c in (calls or []) if c]
    if not calls:
        return None
    return sorted(calls, key=call_sort_key)[0]


def _last_call(calls):
    calls = [c for c in (calls or []) if c]
    if not calls:
        return None
    return sorted(calls, key=call_sort_key)[-1]


def build_live_documents() -> list[dict]:
    """Build searchable documents from the live memory tree (CONTINUITY_ROOT)."""
    docs = []
    seen = set()

    def add(d):
        if not d["loc_id"] or d["loc_id"] in seen:
            return
        seen.add(d["loc_id"])
        docs.append(d)

    # topics index
    for e in load_topics_entries():
        key = (e.get("key") or "").strip()
        if not key:
            continue
        pointer = ((e.get("pointers") or [None])[0] or e.get("pointer") or "topics_index.json")
        calls = list(e.get("calls") or [])
        if e.get("call") and e["call"] not in calls:
            calls.append(e["call"])
        # pointer often names a call
        m = CALL_RE.search(str(pointer))
        if m:
            cname = f"call-{m.group(1)}-{m.group(2)}.txt"
            if cname not in calls:
                calls.append(cname)
        body = " ".join([
            e.get("topic") or "",
            e.get("gist") or "",
            " ".join(e.get("alts") or []),
            " ".join(e.get("pointers") or []),
        ])
        add(_doc(
            loc_id=f"topics|{pointer}|{key}",
            area="topics",
            file=pointer,
            entry=key,
            title=e.get("topic") or key,
            body=body,
            alts=e.get("alts") or [],
            calls=calls,
            date=call_date(_last_call(calls)),
            pointer=pointer,
            call_ids=list(e.get("call_ids") or []),
        ))

    # context map
    for e in load_context_map_entries():
        cid = str(e.get("id") or "").strip()
        f = str(e.get("file") or "").strip()
        if not cid or not f:
            continue
        body = " ".join(str(x) for x in (
            e.get("moment"), e.get("topic"), " ".join(e.get("alts") or []),
            e.get("anchor") or "", f,
        ) if x)
        add(_doc(
            loc_id=f"context_map|{f}|{cid}",
            area="context_map",
            file=f,
            entry=cid,
            title=e.get("topic") or cid,
            body=body,
            alts=e.get("alts") or [],
            calls=[f],
            date=call_date(f),
        ))

    # markdown notes (identity / hot / warm)
    md_files = [
        ("identity", "Iris_Core_Identity_v1.md", cc.MEM / "Iris_Core_Identity_v1.md"),
        ("identity", "HOLISM_PRINCIPLE.md", cc.MEM / "HOLISM_PRINCIPLE.md"),
        ("identity", "IDENTITY_CORE.md", cc.MEM / "IDENTITY_CORE.md"),
        ("identity", "BELIEF_LAYER.md", cc.MEM / "BELIEF_LAYER.md"),
        ("identity", "BEHAVIORAL_LAYER.md", cc.MEM / "BEHAVIORAL_LAYER.md"),
        ("identity", "Values_Learned_from_Drayden.md", cc.MEM / "Values_Learned_from_Drayden.md"),
        ("identity", "Values_Observations_Archive.md", cc.MEM / "Values_Observations_Archive.md"),
        ("identity", "AI_User_Profile.md", cc.MEM / "AI_User_Profile.md"),
        ("identity", "AI_Learned_Facts.md", cc.MEM / "AI_Learned_Facts.md"),
        ("hot", "hot/HOT_START.txt", cc.HOT / "HOT_START.txt"),
        ("hot", "hot/where_we_are.md", cc.HOT / "where_we_are.md"),
        ("hot", "hot/present_shape.md", cc.HOT / "present_shape.md"),
        ("hot", "hot/standing_goals.md", cc.HOT / "standing_goals.md"),
        ("hot", "hot/portable_self.md", cc.HOT / "portable_self.md"),
        ("hot", "hot/memory_focus.md", cc.HOT / "memory_focus.md"),
        ("warm", "warm/README.md", cc.MEM / "warm" / "README.md"),
        ("hot", "hot/rolling_summary.md", cc.HOT / "rolling_summary.md"),  # 2026-11-28: was warm/ (stale); same file the packager reads
    ]
    for area, rel, path in md_files:
        if not path.exists() or _is_audio(path):
            continue
        for title, body in iter_sections(path):
            if SKIP_HEADING_RE.search(title or ""):
                continue
            entry = slug(title)
            # skip raw-transcript excerpt sections already caught; also skip very empty
            add(_doc(
                loc_id=f"{area}|{rel}|{entry}",
                area=area,
                file=rel,
                entry=entry,
                title=title,
                body=body,
                date=call_date(title) or call_date(body[:200]),
            ))
            # List items under a heading are often the real memory (e.g. standing goals).
            for raw in re.findall(r"(?m)^\s*[-*]\s+(.+\S)\s*$", body or ""):
                item = re.sub(r"\s+", " ", raw).strip()
                if len(item) < 24 or SKIP_HEADING_RE.search(item):
                    continue
                lead = re.split(r"[.;:]\s+", item, maxsplit=1)[0].strip(" .,;:")
                if len(lead) > 80:
                    lead = lead[:80].rstrip()
                add(_doc(
                    loc_id=f"{area}|{rel}|{slug(lead)}",
                    area=area,
                    file=rel,
                    entry=slug(lead),
                    title=lead,
                    body=item,
                    date=call_date(item[:200]),
                ))

    # pointers
    for name in ("pointers.json", "pointers.ext.json"):
        data = _json_load(cc.HOT / name) or {}
        for e in data.get("entries") or []:
            n = (e.get("n") or "").strip()
            if not n:
                continue
            v = e.get("v") or ""
            kind = e.get("kind") or ""
            body = f"{n.replace('_', ' ')} {kind}"
            if kind == "path" and v and len(str(v)) <= 200 and not SECRET_RE.search(str(v)):
                body += " " + str(v)
            elif v and len(str(v)) <= 120 and not SECRET_RE.search(str(v)):
                body += " " + str(v)
            add(_doc(
                loc_id=f"hot|hot/{name}|{n}",
                area="hot",
                file=f"hot/{name}",
                entry=n,
                title=n.replace("_", " "),
                body=body,
            ))

    # memory weights (topic + gist only; skip verbatim 'text' which can be spoken words)
    weights = _json_load(cc.WEIGHTS) or {}
    for e in weights.get("entries") or []:
        eid = (e.get("id") or "").strip()
        if not eid:
            continue
        pointer = e.get("pointer") or "memory_weights.json"
        body = " ".join(x for x in (e.get("topic"), e.get("gist"), pointer) if x)
        add(_doc(
            loc_id=f"weights|{pointer}|{eid}",
            area="weights",
            file=pointer,
            entry=eid,
            title=e.get("topic") or eid.replace("_", " "),
            body=body,
            calls=[e.get("call")] if e.get("call") else [],
            date=call_date(e.get("call")),
            pointer=pointer,
        ))

    # hot JSON tables
    for table, fname in (("server_calls", "server_calls.json"), ("tool_patterns", "tool_patterns.json")):
        data = _json_load(cc.HOT / fname) or {}
        rows = data.get("entries") or data.get("rows") or data.get(table) or []
        if isinstance(data, dict) and not rows:
            # maybe a name -> record map, or list under another key
            for key in ("items", "calls", "patterns"):
                if isinstance(data.get(key), list):
                    rows = data[key]
                    break
        if isinstance(rows, dict):
            rows = [{"name": k, **(v if isinstance(v, dict) else {"value": v})} for k, v in rows.items()]
        for e in rows or []:
            if not isinstance(e, dict):
                continue
            n = str(e.get("name") or e.get("n") or e.get("id") or "").strip()
            if not n:
                continue
            bits = [n.replace("_", " ")]
            for k, v in e.items():
                if k in {"name", "n", "id"}:
                    continue
                if SECRET_RE.search(str(v)):
                    continue
                bits.append(str(v))
            add(_doc(
                loc_id=f"hot|hot/{fname}|{n}",
                area="hot",
                file=f"hot/{fname}",
                entry=n,
                title=n.replace("_", " "),
                body=" ".join(bits),
            ))

    # warm labels (always present as structural targets)
    for title, rel, entry in (
        ("last turns", "warm/last_turns.md", "last_turns"),
        ("warm memory", "warm/README.md", "warm_folder"),
    ):
        add(_doc(
            loc_id=f"warm|{rel}|{entry}",
            area="warm",
            file=rel,
            entry=entry,
            title=title,
            body=title,
        ))
    # 2026-11-28: rolling summary label retagged hot (path, area, id consistent)
    add(_doc(
        loc_id="hot|hot/rolling_summary.md|rolling_summary",
        area="hot",
        file="hot/rolling_summary.md",
        entry="rolling_summary",
        title="rolling summary",
        body="rolling summary",
    ))

    # 2026-11-28 (Drayden, call f509a432): fact index reaches pinned notes, the epicenter,
    # the journals and the design docs. Added last, so no existing loc_id is displaced
    # (add() keeps the first doc for a loc_id). Read-only; conversation search unchanged.
    for d in _extra_fact_documents():
        add(d)

    return docs


PIN_TAG_RE = re.compile(r"<([0-9a-z]{8}) #(\d+) ([0-9:]+ [AP]M)>\s*$")
EP_LINE_RE = re.compile(r"^(E[0-9a-z]+-\d+)\s+(\S+)\s+(\d{1,2}:\d{2}:\d{2} [AP]M)\s+(.*)$")
JOURNAL_FILES = (
    "Iris_Pivotal_Exchange_Journal.md",
    "contemplation/journal.md",
)
DESIGN_DIRS = (
    ("design", lambda: cc.MEM / "design", "design"),
    ("design", lambda: cc.ROOT / "jobs" / "voice-ownership" / "design", "../jobs/voice-ownership/design"),
)


def _section_docs(area: str, rel: str, path: Path) -> list[dict]:
    """One doc per heading section; repeated headings in one file get -2, -3 ... so none is lost."""
    out, used = [], {}
    if not path.is_file() or _is_audio(path):
        return out
    for title, body in iter_sections(path):
        if SKIP_HEADING_RE.search(title or "") or not (body or "").strip():
            continue
        base = slug(title) or "section"
        used[base] = used.get(base, 0) + 1
        entry = base if used[base] == 1 else f"{base}-{used[base]}"
        out.append(_doc(
            loc_id=f"{area}|{rel}|{entry}",
            area=area,
            file=rel,
            entry=entry,
            title=title,
            body=body,
            date=call_date(title) or call_date(body[:200]),
        ))
    return out


def _extra_fact_documents() -> list[dict]:
    docs = []
    # pinned notes: hot/pinned.md (what loads), then the full list warm/rolling/pinned_all.jsonl
    seen_pin = set()
    pin = cc.HOT / "pinned.md"
    if pin.is_file():
        for ln in pin.read_text(encoding="utf-8", errors="replace").splitlines():
            if not ln.startswith("- "):
                continue
            item = ln[2:].strip()
            m = PIN_TAG_RE.search(item)
            key = f"{m.group(1)}-{m.group(2)}" if m else slug(item[:60])
            if key in seen_pin:
                continue
            seen_pin.add(key)
            speaker = item.split(":", 1)[0].strip() if ":" in item[:20] else ""
            quote = re.sub(r"^[^:]{1,20}:\s*", "", item)
            quote = PIN_TAG_RE.sub("", quote).strip().strip('"')
            docs.append(_doc(
                loc_id=f"pinned|hot/pinned.md|{key}",
                area="pinned",
                file="hot/pinned.md",
                entry=key,
                title=f"pinned note {speaker} {m.group(1) if m else ''}".strip(),
                body=item,
                extra=f"pinned {m.group(1) if m else ''}",
                call_ids=[m.group(1)] if m else [],
            ))
    pall = cc.MEM / "warm" / "rolling" / "pinned_all.jsonl"
    if pall.is_file():
        for ln in pall.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                e = json.loads(ln)
            except json.JSONDecodeError:
                continue
            src = e.get("src") or {}
            key = f"{src.get('call')}-{src.get('idx')}" if src.get("call") else str(e.get("id") or "")
            if not key or key in seen_pin:
                continue
            seen_pin.add(key)
            text = str(e.get("text") or "")
            spk = str(e.get("speaker") or "")
            docs.append(_doc(
                loc_id=f"pinned|warm/rolling/pinned_all.jsonl|{key}",
                area="pinned",
                file="warm/rolling/pinned_all.jsonl",
                entry=key,
                title=f"pinned note {spk} {src.get('call') or ''}".strip(),
                body=f"{spk}: {text} <{src.get('call')} #{src.get('idx')} {src.get('stamp')}>",
                extra=f"pinned {e.get('id') or ''}",
                call_ids=[src["call"]] if src.get("call") else [],
            ))
    # epicenter: live buffer first, then closed copies (latest, then newest dated first)
    seen_ep = set()
    ep_files = [("hot/epicenter.md", cc.HOT / "epicenter.md")]
    closed = cc.HOT / "epicenter_closed"
    if closed.is_dir():
        ep_files.append(("hot/epicenter_closed/latest.md", closed / "latest.md"))
        dated = sorted((p for p in closed.glob("*.md") if p.name != "latest.md"),
                       key=lambda p: p.name.split("_", 1)[-1], reverse=True)
        ep_files += [(f"hot/epicenter_closed/{p.name}", p) for p in dated]
    for rel, path in ep_files:
        if not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        head = lines[0] if lines else ""
        mcall = re.search(r"\(call (\S+)", head)
        callid = mcall.group(1) if mcall else ""
        for ln in lines:
            if ln.startswith("FOCUS "):
                key = f"focus-{callid or slug(rel)}"
                if key in seen_ep:
                    continue
                seen_ep.add(key)
                docs.append(_doc(loc_id=f"epicenter|{rel}|{key}", area="epicenter", file=rel, entry=key,
                                 title=f"epicenter focus {callid}".strip(), body=ln[6:],
                                 call_ids=[callid] if callid else []))
                continue
            m = EP_LINE_RE.match(ln)
            if not m or m.group(1) in seen_ep:
                continue
            seen_ep.add(m.group(1))
            body = m.group(4)
            docs.append(_doc(loc_id=f"epicenter|{rel}|{m.group(1)}", area="epicenter", file=rel, entry=m.group(1),
                             title=f"epicenter {m.group(2)} {m.group(3)} {callid}".strip(),
                             body=body, call_ids=[callid] if callid else []))
    # journals
    for rel in JOURNAL_FILES:
        docs += _section_docs("journal", rel, cc.MEM / rel)
    # design docs
    for area, dirf, relbase in DESIGN_DIRS:
        d = dirf()
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.md")):
            if ".backup" in p.name or ".bak" in p.name:
                continue
            docs += _section_docs(area, f"{relbase}/{p.name}", p)
    # research files and typed-chat archive (added 2026-12-05, call 88d947f4: generic "where memory items live"
    # indexing; no per-item rules). Roll back with "index_research": false / "index_chat_archive": false in
    # config/memory_search.json.
    cfg = load_config()
    if cfg.get("index_research", True):
        docs += _research_documents()
    if cfg.get("index_chat_archive", True):
        docs += _chat_archive_documents()
    return docs


AREA_PRIOR = {"research": 0.75, "chat": 0.75}
RESEARCH_SKIP_DIRS = {"videos", "video-transcripts", "frames", "clips", "audio", "raw", "__pycache__", "node_modules", ".git",
                      "source-video", "ai-interviewer-clips", "voice", "voice_samples"}
RESEARCH_SUFFIX = {".md", ".txt"}
RESEARCH_MAX_BYTES = 400_000
RESEARCH_MAX_FILES = 1500
URL_RE = re.compile(r"https?://[^\s)>\]\"'`]+", re.I)


def _url_words(text: str) -> list[str]:
    """Host and path words of URLs in text, so a query that names a URL or site reaches the files that
    mention it (the generic request-to-output link: a request cites a page; the work filed about that page
    cites the same page)."""
    out = []
    for u in list(dict.fromkeys(URL_RE.findall(text or "")))[:12]:
        out.append(re.sub(r"^https?://(www\.)?", "", u).rstrip("/.,;"))
    return out


def _research_documents() -> list[dict]:
    """One doc per research text file (folder + file names and cited URLs go in alts, so where a file lives is
    searchable) plus one per heading section of longer files."""
    root = cc.ROOT / "research"
    docs, count = [], 0
    if not root.is_dir():
        return docs
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d.lower() not in RESEARCH_SKIP_DIRS and not d.startswith("."))
        for fn in sorted(fns):
            p = Path(dp) / fn
            low = fn.lower()
            if p.suffix.lower() not in RESEARCH_SUFFIX or ".backup" in low or ".bak" in low or low.endswith("~"):
                continue
            try:
                if p.stat().st_size > RESEARCH_MAX_BYTES or _is_audio(p):
                    continue
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            count += 1
            if count > RESEARCH_MAX_FILES:
                return docs
            rel = "research/" + p.relative_to(root).as_posix()
            mh = re.search(r"^#{1,3}\s+(.*\S)\s*$", text, re.M)
            title = (mh.group(1).strip() if mh else p.stem.replace("_", " ").replace("-", " "))
            place = rel.replace("/", " ").replace("_", " ").replace("-", " ").replace(".", " ")
            docs.append(_doc(
                loc_id=f"research|{rel}|file", area="research", file=rel, entry="file",
                title=f"{title} ({rel})", body=text, alts=[place] + _url_words(text[:20000]),
                date=call_date(fn) or _date_from_name(fn) or _mtime_date(p),
            ))
            if len(text) > 3000:
                docs += _section_docs("research", rel, p)
    return docs


DATE_NAME_RE = re.compile(r"(20\d{2})-(\d{2})-(\d{2})")


def _date_from_name(name: str):
    m = DATE_NAME_RE.search(name or "")
    if not m:
        return None
    try:
        return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
    except ValueError:
        return None


def _mtime_date(p: Path):
    try:
        return datetime.fromtimestamp(p.stat().st_mtime, TZ).date()
    except OSError:
        return None


def _chat_archive_documents() -> list[dict]:
    """Typed-chat archive stretches (both sides verbatim): one doc per message, one per stretch summary."""
    d = cc.MEM / "chat_archive" / "stretches"
    docs = []
    if not d.is_dir():
        return docs
    for p in sorted(d.glob("*.jsonl")):
        rel = f"chat_archive/stretches/{p.name}"
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for i, ln in enumerate(lines):
            try:
                m = json.loads(ln)
            except json.JSONDecodeError:
                continue    # torn or partial line
            text = str(m.get("text") or "").strip()
            if not text:
                continue
            when = str(m.get("time") or "")
            spk = str(m.get("speaker") or "")
            docs.append(_doc(
                loc_id=f"chat|{rel}|{when}-{spk}-{i}", area="chat", file=rel, entry=f"{when}-{spk}-{i}",
                title=f"chat {spk} {when[:16].replace('T', ' ')}: {text[:100]}", body=text,
                alts=_url_words(text), date=_date_from_name(when),
            ))
        meta = p.with_suffix(".meta.json")
        mj = _json_load(meta) if meta.exists() else None
        if isinstance(mj, dict):
            hl = mj.get("highlights") or {}
            summ = str(hl.get("summary") or "")
            items = " ".join(str(h.get("text") or h.get("note") or "") for h in (hl.get("highlights") or []) if isinstance(h, dict))
            if summ or items:
                docs.append(_doc(
                    loc_id=f"chat|{rel}|summary", area="chat", file=rel, entry="summary",
                    title=f"chat stretch summary {p.stem}", body=summ + " " + items,
                    date=_date_from_name(str((mj.get("first") or {}).get("time") or "")),
                ))
    return docs


def attach_catalog(catalog: list[dict], live_docs: list[dict] | None = None) -> list[dict]:
    """Keep the 694 catalog loc_ids as the retrieval universe for scoring.

    Live bodies are attached when loc_id (or file+entry, or title) matches.
    Catalog title/entry always remain, so a renamed heading is still searchable.
    """
    live_docs = live_docs if live_docs is not None else build_live_documents()
    by_id = {d["loc_id"]: d for d in live_docs}
    by_fe = {}
    by_title = defaultdict(list)
    for d in live_docs:
        by_fe[(d["area"], d["file"], d["entry"])] = d
        by_title[_norm(d["title"])].append(d)

    docs = []
    for c in catalog:
        loc = c["loc_id"]
        live = by_id.get(loc) or by_fe.get((c["area"], c["file"], c["entry"]))
        if not live:
            tn = _norm(c.get("title") or "")
            cands = by_title.get(tn) or []
            live = cands[0] if len(cands) == 1 else None
        if not live:
            tn = _norm(c.get("title") or "")
            if len(tn) >= 16:
                for d0 in live_docs:
                    blob = _norm((d0.get("title") or "") + " " + (d0.get("body") or ""))
                    if tn in blob and d0.get("file") == c.get("file"):
                        live = d0
                        break
        title = c.get("title") or (live or {}).get("title") or c["entry"]
        body = (live or {}).get("body") or ""
        alts = (live or {}).get("alts") or []
        calls = list((live or {}).get("calls") or [])
        # recover a call from the catalog file pointer
        m = CALL_RE.search(c.get("file") or "")
        if m:
            cname = f"call-{m.group(1)}-{m.group(2)}.txt"
            if cname not in calls:
                calls.append(cname)
        date = (live or {}).get("date") or call_date(_last_call(calls)) or call_date(c.get("file"))
        d = _doc(
            loc_id=loc,
            area=c["area"],
            file=c["file"],
            entry=c["entry"],
            title=title,
            body=body,
            alts=alts,
            calls=calls,
            date=date,
            pointer=(live or {}).get("pointer"),
            extra=f"{c.get('source') or ''} {c.get('entry')}",
        )
        docs.append(d)
    return docs


# --------------- ranking ---------------

def is_thin_query(query: str) -> bool:
    """True when the ask is mostly 'where were we' and the subject is time/context.

    Time-anchor words (this update, that audio, last call) are stripped so they
    are not mistaken for a topic. Used to turn on recency / last-N-call ranking.
    """
    stripped = ANCHOR_RE.sub(" ", query)
    stripped = RESUME_RE.sub(" ", stripped)
    stripped = re.sub(
        r"\b(okay|ok|so|now|alright|please|just|move forward|"
        r"can you|do you|would you|could you|i want you to|go back to|"
        r"the context of|the context|your context|that context|"
        r"and then we(?:'ll| will) get back|get back)\b",
        " ",
        stripped,
        flags=re.I,
    )
    stems = [s for s in content_stems(stripped) if s not in {
        "want", "back", "context", "track", "realli", "really", "wasnt", "wasn",
        "go", "give", "gave", "hold", "second", "forward", "move", "bug",
        "updat", "update", "audio",
    }]
    has_anaphora = bool(RESUME_RE.search(query) or ANCHOR_RE.search(query)
                        or re.search(r"\b(where were we|back on track|what I(?:'m| am) talking about)\b", query, re.I))
    return has_anaphora and len(stems) <= 2


def is_resume_query(query: str) -> bool:
    """Back-compatible name for is_thin_query."""
    return is_thin_query(query)


def time_flags(query: str) -> dict:
    return {
        "last_call": bool(LAST_CALL_RE.search(query)),
        "earlier_today": bool(EARLIER_TODAY_RE.search(query)),
        "earlier_in_call": bool(EARLIER_IN_CALL_RE.search(query)),
        "last_night": bool(LAST_NIGHT_RE.search(query)),
        "thin": is_thin_query(query),
    }



_CALL_META = None
BLOCK_RE = re.compile(r"(?m)^## (call-\d{4}-\d{2}-\d{2}-\d{2}\.txt)\b")
INTENT_RE = re.compile(r"\*\*Intent:\*\*\s*(.+?)(?=\n\*\*|\n---+|\Z)", re.S)
DECISIONS_RE = re.compile(r"\*\*Decisions:\*\*\s*(.+?)(?=\n\*\*|\n---+|\Z)", re.S)
TIME_IN_TEXT = re.compile(
    r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)\b",
    re.I,
)


def _parse_clock(stamp: str, on_date):
    m = TIME_IN_TEXT.search(stamp or "")
    if not m or not on_date:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    ss = int(m.group(3) or 0)
    ap = m.group(4).upper()
    if ap == "PM" and hh != 12:
        hh += 12
    if ap == "AM" and hh == 12:
        hh = 0
    try:
        return datetime(on_date.year, on_date.month, on_date.day, hh, mm, ss, tzinfo=TZ)
    except ValueError:
        return None


def load_call_meta() -> dict:
    """Intent line and decision order from SUMMARIES.md, for last-N-call context."""
    global _CALL_META
    if _CALL_META is not None:
        return _CALL_META
    meta = {}
    path = cc.SUMMARIES
    if not path.exists():
        _CALL_META = meta
        return meta
    text = path.read_text(encoding="utf-8", errors="replace")
    marks = list(BLOCK_RE.finditer(text))
    for i, m in enumerate(marks):
        name = m.group(1)
        block = text[m.start(): marks[i + 1].start() if i + 1 < len(marks) else len(text)]
        intent_m = INTENT_RE.search(block)
        intent = re.sub(r"\s+", " ", (intent_m.group(1) if intent_m else "")).strip()
        dec_m = DECISIONS_RE.search(block)
        bullets = []
        if dec_m:
            raw = dec_m.group(1)
            for item in re.split(r"(?:^|\n)\s*-\s+", raw):
                item = re.sub(r"\s+", " ", item).strip(" -")
                if len(item) > 8:
                    lead = re.split(r"(?<=\w)[:.]\s+", item, maxsplit=1)[0].strip()
                    bullets.append(lead[:120] if lead else item[:120])
        meta[name] = {"intent": intent, "decisions": bullets, "block": block[:4000]}
    _CALL_META = meta
    return meta


def event_stems(query: str) -> set[str]:
    """Content stems of event-anchor phrases actually present in the query."""
    found = []
    for m in ANCHOR_RE.finditer(query):
        found.append(m.group(0))
    return set(content_stems(" ".join(found)))


def collect_calls(docs: list[dict]) -> list[str]:

    names = []
    for d in docs:
        for c in d.get("calls") or []:
            if CALL_RE.search(c):
                names.append(c if c.endswith(".txt") else c)
        m = CALL_RE.search(d.get("file") or "")
        if m:
            names.append(f"call-{m.group(1)}-{m.group(2)}.txt")
    return sorted(set(names), key=call_sort_key)


def last_n_calls(now_call: str, all_calls: list[str], n: int = 3) -> list[str]:
    """The current call and the n-1 calls immediately before it."""
    if not now_call:
        return []
    ordered = sorted(set(list(all_calls) + [now_call]), key=call_sort_key)
    key = call_sort_key(now_call)
    prior = [c for c in ordered if call_sort_key(c) <= key]
    return prior[-n:] if prior else [now_call]


def previous_call(now_call: str, all_calls: list[str]) -> str | None:
    if not now_call or not all_calls:
        return None
    ordered = sorted(set(all_calls), key=call_sort_key)
    if now_call in ordered:
        i = ordered.index(now_call)
        return ordered[i - 1] if i > 0 else None
    # insert by sort key
    key = call_sort_key(now_call)
    prior = [c for c in ordered if call_sort_key(c) < key]
    return prior[-1] if prior else None



# --------------- prior turns and earlier-call context (phase 2) ---------------

LINE_RE = re.compile(
    r"^(20\d{2}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M) MST\s+(You|Bot):\s*(.*)$"
)
OTHER_SPEAKER_RE = re.compile(r"^\s*(Guest|PersonB|PersonC|Pilot)\s*:", re.I)
# Words that usually mark a mid-call interruption, status update, or audio glitch
# rather than the topic the speaker wants to return to.
META_CONTEXT_WORDS = {
    "audio", "interrupt", "interrupted", "interruption", "lag", "clip", "clipped",
    "cutting", "cutoff", "buffer", "hello", "logging", "watcher", "status",
    "approval", "card", "resend", "resending", "mic", "stream", "opus",
    "preempt", "preemption",
}
META_STEMS = {stem(w) for w in META_CONTEXT_WORDS}
PRIOR_TURNS = 12
PRIOR_STEM_CAP = 24
PREV_CALLS_FALLBACK = 3


def _raw_call_path(name: str) -> Path | None:
    if not name:
        return None
    raw = cc.TRANSCRIPTS / "raw"
    pth = raw / name
    if pth.exists() and not _is_audio(pth):
        return pth
    return None


def _load_turns(call_name: str) -> list[tuple]:
    """Spoken text turns from a call-*.txt log. No audio files are read."""
    path = _raw_call_path(call_name)
    if not path:
        return []
    out = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    for ln in text.splitlines():
        if ln.startswith("#"):
            continue
        m = LINE_RE.match(ln)
        if not m:
            continue
        who, body = m.group(2), (m.group(3) or "").strip()
        if not body or OTHER_SPEAKER_RE.match(body):
            continue
        try:
            when = parse_now(m.group(1))
        except Exception:
            continue
        out.append((when, who, body))
    return out


def _dedupe_playback(turns: list[tuple]) -> list[tuple]:
    """Drop a You-line that is just the Bot line played back on the microphone."""
    kept = []
    for when, who, body in turns:
        if who == "You" and kept:
            prev_t, prev_who, prev_body = kept[-1]
            if prev_who == "Bot" and abs((when - prev_t).total_seconds()) <= 8:
                a, b = _norm(body), _norm(prev_body)
                if a and (a in b or b in a):
                    continue
        kept.append((when, who, body))
    return kept


def _is_meta_or_event(text: str, event: set[str]) -> bool:
    st = set(content_stems(text))
    if not st:
        return True
    if event and (st & event):
        return True
    if st & META_STEMS and (len(st & META_STEMS) / max(len(st), 1) >= 0.3 or len(st) <= 6):
        return True
    if re.search(r"\bhello\?\b", text or "", re.I):
        return True
    return False


def _drop_trailing_event(turns: list[tuple], event: set[str]) -> list[tuple]:
    """Strip a trailing interruption/update cluster so 'this' can resolve earlier."""
    if not turns:
        return turns
    i = len(turns)
    while i > 0 and _is_meta_or_event(turns[i - 1][2], event):
        i -= 1
    if 0 < i < len(turns):
        return turns[:i]
    if i == 0:
        return []
    return turns


def _calls_on_disk_up_to(now_call: str) -> list[str]:
    raw = cc.TRANSCRIPTS / "raw"
    names = []
    if raw.exists():
        for pth in raw.glob("call-*.txt"):
            if any(s in pth.name for s in (".partial", ".prev", "variant")):
                continue
            if CALL_RE.search(pth.name) and not _is_audio(pth):
                names.append(pth.name)
    if now_call and now_call not in names:
        names.append(now_call)
    key = call_sort_key(now_call) if now_call else ("9999", 99)
    names = [n for n in names if call_sort_key(n) <= key]
    return sorted(set(names), key=call_sort_key)


def prior_turn_context(query: str, now_call: str | None, now_time) -> str:
    """Content words from prior turns, used to resolve 'this' / 'that' / 'where were we'.

    Uses the current call first, skipping a trailing interruption or 'update' cluster.
    If that leaves too little, walks earlier call logs newest-first (up to three),
    plus the previous call's intent line. Never reads turns at or after now_time,
    and never reads a later call than now_call.
    """
    if not now_call:
        return ""
    now = parse_now(now_time)
    event = event_stems(query)
    if re.search(r"\bbefore\b|\bprior to\b", query or "", re.I) is None:
        # still skip generic trailing meta, but don't treat every event stem as a wall
        event = event  # keep; harmless if empty
    def turns_before(name, until):
        rows = _dedupe_playback(_load_turns(name))
        return [r for r in rows if r[0] < until and len(r[2]) >= 8]

    core = _drop_trailing_event(turns_before(now_call, now), event)
    blobs = [r[2] for r in core[-PRIOR_TURNS:]]

    def stem_count(parts: list[str]) -> int:
        return len({s for s in content_stems(" ".join(parts)) if s not in META_STEMS})

    if stem_count(blobs) < 6:
        earlier = _calls_on_disk_up_to(now_call)
        earlier = [c for c in earlier if c != now_call]
        # newest first
        for name in reversed(earlier[-PREV_CALLS_FALLBACK:]):
            # completed earlier call: take its last topical turns
            end = parse_now("2099-01-01 12:00:00 PM")
            rows = _drop_trailing_event(turns_before(name, end), event)
            extra = [r[2] for r in rows[-PRIOR_TURNS:]]
            blobs = extra + blobs
            meta = (load_call_meta() or {}).get(name) or {}
            if meta.get("intent"):
                blobs.append(meta["intent"])
            for lead in (meta.get("decisions") or [])[:3]:
                blobs.append(lead)
            if stem_count(blobs) >= 6:
                break

    if re.search(r"\bbefore\b|\bprior to\b", query or "", re.I):
        mid_turns = _drop_trailing_event(turns_before(now_call, now - timedelta(minutes=3)), event)
        mid = [r[2] for r in mid_turns[-PRIOR_TURNS:]]
        if mid:
            blobs = mid + blobs

    ev = event_stems(query) | META_STEMS
    # Keep original words (not stems) so alias phrases like "presence window"
    # and "context map" can still fire in expand_query.
    words = []
    seen = set()
    for blob in blobs:
        for w in raw_tokens(blob):
            if w in STOP or len(w) <= 1:
                continue
            if stem(w) in ev:
                continue
            if w in seen:
                continue
            seen.add(w)
            words.append(w)
            if len(words) >= PRIOR_STEM_CAP:
                break
        if len(words) >= PRIOR_STEM_CAP:
            break
    return " ".join(words)


def calls_back(name: str, now_call: str, ordered: list[str]) -> int | None:
    """How many completed calls sit between this row and the current call (0 = this call).

    Later calls than now_call are ignored (no looking into the future).
    """
    if not name or not now_call or not CALL_RE.search(name):
        return None
    if not name.endswith(".txt"):
        m = CALL_RE.search(name)
        if m:
            name = f"call-{m.group(1)}-{m.group(2)}.txt"
    if call_sort_key(name) > call_sort_key(now_call):
        return None
    if name == now_call:
        return 0
    if now_call in ordered and name in ordered:
        return ordered.index(now_call) - ordered.index(name)
    # fall back to position among names up to now
    upto = [c for c in ordered if call_sort_key(c) <= call_sort_key(now_call)]
    if name not in upto:
        upto = sorted(set(upto + [name, now_call]), key=call_sort_key)
    if now_call not in upto or name not in upto:
        return None
    return upto.index(now_call) - upto.index(name)


def rank(
    query: str,
    docs: list[dict] | None = None,
    index: BM25 | None = None,
    k: int = 8,
    now_call: str | None = None,
    now_time=None,
) -> list[dict]:
    if docs is None:
        docs = build_live_documents()
    if index is None:
        cfg = load_config()
        index = BM25(docs, k1=float(cfg.get("k1", K1)), b=float(cfg.get("b", B)))

    now = parse_now(now_time)
    now_time_dt = now
    windows = parse_date_mentions(query, now)
    flags = time_flags(query)
    thin = flags["thin"]
    lexical = query
    prior_stems = ""
    if thin:
        lexical = ANCHOR_RE.sub(" ", query)
        lexical = RESUME_RE.sub(" ", lexical)
        prior_stems = prior_turn_context(query, now_call, now_time)
        if prior_stems:
            lexical = (lexical + " " + prior_stems).strip()
    expanded = expand_query(lexical)
    q_tokens = content_stems(expanded)
    raw_scores = index.scores(q_tokens)
    peak = max(raw_scores) if raw_scores else 0.0
    scale = peak if peak else 1.0
    call_meta = load_call_meta()
    has_prior = thin and len([s for s in content_stems(prior_stems) if s]) >= 2

    all_calls = collect_calls(docs)
    # Include on-disk call logs so recency can see earlier calls even if a
    # catalog row has no call stamp.
    for n in _calls_on_disk_up_to(now_call or ""):
        if n not in all_calls:
            all_calls.append(n)
    all_calls = sorted(set(all_calls), key=call_sort_key)
    prev = previous_call(now_call, all_calls) if now_call else None
    recent = last_n_calls(now_call, all_calls, n=8) if now_call else []
    now_date = call_date(now_call) if now_call else now.date()
    now_key = call_sort_key(now_call) if now_call else None
    ordered_upto = [c for c in all_calls if now_call and call_sort_key(c) <= call_sort_key(now_call)]

    def recency_of(calls: set[str]) -> float:
        """Decay across earlier calls, not only within the current one.

        1.0 = this call; about 0.65 one call back; still some weight ~8 calls back.
        Later calls than now_call contribute nothing.
        """
        if not now_call:
            return 0.0
        best = None
        for c in calls:
            if not CALL_RE.search(c):
                continue
            name = c if str(c).endswith(".txt") else (
                f"call-{CALL_RE.search(c).group(1)}-{CALL_RE.search(c).group(2)}.txt"
            )
            back = calls_back(name, now_call, ordered_upto or all_calls)
            if back is None or back < 0:
                continue
            if best is None or back < best:
                best = back
        if best is None:
            return 0.0
        if best > 10:
            return 0.0
        return 1.0 / (1.0 + 0.55 * best)

    ranked = []
    for d, s in zip(docs, raw_scores):
        score = float(s)
        calls = set(d.get("calls") or [])
        m = CALL_RE.search(d.get("file") or "")
        if m:
            calls.add(f"call-{m.group(1)}-{m.group(2)}.txt")
        rec = recency_of(calls)
        # Explicit date phrases (the 11th, last week, earlier today, last night, Tuesday).
        if windows and date_in_windows(d.get("date") or call_date(d.get("file")), windows):
            score += 0.35 * scale
        # "last call" as a phrase, even on a contentful question.
        if flags["last_call"] and prev and prev in calls:
            score += 0.50 * scale
        if flags["earlier_today"] and rec >= 0.45 and rec < 1.0:
            score += 0.30 * scale
        if flags["earlier_in_call"] and rec >= 1.0:
            score += 0.40 * scale
        # Thin "where were we" asks.
        # If prior turns resolved a subject, BM25 on that subject leads, and
        # recency across recent earlier calls is only a tie-break.
        # If there is still no subject, recency across the last several calls leads.
        if thin and now_call:
            if has_prior:
                score = score + 0.22 * scale * rec
                if rec >= 0.5 and d.get("area") in {"topics", "context_map"}:
                    score += 0.08 * scale
                # If prior turns named a two-word phrase that is also in the
                # title, that is the resolved "this" and should outrank a
                # same-call row that only shares recency.
                pw = raw_tokens(prior_stems)
                tw = raw_tokens(d.get("title") or "")
                if len(pw) >= 2 and len(tw) >= 2:
                    pbi = {" ".join(pw[i:i+2]) for i in range(len(pw)-1)}
                    tbi = {" ".join(tw[i:i+2]) for i in range(len(tw)-1)}
                    hit = pbi & tbi
                    if hit:
                        score += 0.40 * scale * min(len(hit), 2)
            else:
                score = 0.15 * score + rec * scale
                if rec >= 0.45 and d.get("area") in {"topics", "context_map"}:
                    score += 0.20 * scale
            # Exclusive to this call ranks above a row that merely also lists it.
            if rec >= 1.0 and calls and all(
                (c == now_call or call_sort_key(c) == now_key or not CALL_RE.search(c))
                for c in calls
            ):
                score += 0.08 * scale
            # Call intent (the SUMMARIES "what this call was about" line) and
            # earlier decisions are last-N-call context, not a hardcoded answer.
            meta = call_meta.get(now_call) or {}
            if rec >= 0.45:
                intent_stems = set(content_stems(meta.get("intent") or ""))
                title_stems = set(content_stems(d.get("title") or ""))
                overlap = intent_stems & title_stems
                if overlap:
                    score += 0.25 * scale * min(len(overlap), 3) / 3
                decisions = meta.get("decisions") or []
                for i, lead in enumerate(decisions):
                    if _norm(lead)[:40] and (
                        _norm(lead)[:40] in _norm(d.get("title") or "")
                        or _norm(d.get("title") or "")[:40] in _norm(lead)
                    ):
                        # Earlier decisions are a slightly better "where were we"
                        # guess than later housekeeping bullets.
                        score += 0.12 * scale * (1.0 - i / max(len(decisions), 1))
                        break
            # "Before that audio / this update / this bug": do not return the
            # interrupting event itself; return what sat before it.
            ev = event_stems(query)
            if ev and re.search(r"\bbefore\b|\bprior to\b", query, re.I):
                if ev & set(content_stems(d.get("title") or "")):
                    score -= 0.55 * scale
            # If the row itself carries a clock time, prefer the last one
            # still before "now" (last-turn context).
            when = _parse_clock(
                (d.get("title") or "") + " " + (d.get("body") or "")[:200],
                now_date,
            )
            if when and now_time_dt:
                if when <= now_time_dt:
                    delta_m = (now_time_dt - when).total_seconds() / 60.0
                    # peak at "just before now", fade after two hours
                    score += 0.18 * scale * max(0.0, 1.0 - delta_m / 120.0)
                else:
                    score -= 0.08 * scale
        elif now_call and rec:
            # Slight recency tie-break on ordinary questions; BM25 still leads.
            score += 0.05 * rec * scale
        # Newly indexed bulk areas (research files, typed-chat messages) rank a little below curated rows
        # (topics, identity, hot, pinned) on an equal word match, so adding them does not bury the curated index.
        score *= AREA_PRIOR.get(d.get("area"), 1.0)
        if score <= 0:
            continue
        item = dict(d)
        item["score"] = score
        item["recency"] = rec
        ranked.append(item)
    ranked.sort(key=lambda x: (-x["score"], x["loc_id"]))
    return ranked[:k]


# --------------- legacy overlap find (rollback path) ---------------

_LEGACY_STOP = set(
    "a an the and or of to in on for with at by from is was be it its this that as into not no "
    "his her she he they them we our you your i my me drayden iris call".split()
)


def _legacy_words(s):
    return [w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in _LEGACY_STOP and len(w) > 1]


def legacy_topics_find(q, n=8):
    """The previous topics_index.py find (word overlap + last_call)."""
    qw = set(_legacy_words(q))
    scored = []
    for e in load_topics_entries():
        hay = _legacy_words(" ".join([e.get("topic") or "", e.get("gist") or "", " ".join(e.get("alts") or [])]))
        tw = set(_legacy_words(e.get("topic") or ""))
        s = len(qw & set(hay)) + 2 * len(qw & tw)
        if s:
            scored.append((s, e.get("last_call") or "", e))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [e for _, _, e in scored[:n]]


# --------------- presentation / CLI ---------------

def as_topic_rows(hits: list[dict]) -> list[dict]:
    """Shape unified hits like topics_index entries so the old printer still works."""
    rows = []
    for h in hits:
        calls = list(h.get("calls") or [])
        pointer = h.get("pointer") or h.get("file") or ""
        gist = (h.get("body") or h.get("title") or "").replace("\n", " ")
        gist = re.sub(r"\s+", " ", gist).strip()
        if len(gist) > 180:
            gist = gist[:179].rstrip() + "…"
        rows.append({
            "topic": h.get("title") or h.get("entry"),
            "first_call": _first_call(calls),
            "last_call": _last_call(calls),
            "call_ids": list(h.get("call_ids") or []),
            "gist": gist,
            "pointers": [pointer] if pointer else [h["loc_id"]],
            "loc_id": h["loc_id"],
            "area": h.get("area"),
            "score": h.get("score"),
            "file": h.get("file"),
            "entry": h.get("entry"),
        })
    return rows


def format_hits(hits: list[dict]) -> str:
    if not hits:
        return "no topic hit (try context_map.py find, or search SUMMARIES.md / the raw logs)\n"
    lines = []
    rows = as_topic_rows(hits)
    for e in rows:
        ids = ",".join(e.get("call_ids") or []) or "-"
        ptrs = "; ".join((e.get("pointers") or [])[:3])
        area = e.get("area") or ""
        loc = e.get("loc_id") or ""
        extra = f" | {area} | {loc}" if loc else ""
        lines.append(
            f"- {e['topic']} | first {e['first_call']} | last {e['last_call']} | ids {ids}{extra}\n"
            f"    {e['gist']}\n"
            f"    -> {ptrs}"
        )
    return "\n".join(lines) + "\n"


def find(query: str, n=8, now_call=None, now_time=None, docs=None, index=None) -> list[dict]:
    return rank(query, docs=docs, index=index, k=n, now_call=now_call, now_time=now_time)


def infer_now_call() -> str | None:
    """Best guess at the current/latest call from the live tree."""
    names = []
    if cc.SUMMARIES.exists():
        for m in CALL_RE.finditer(cc.SUMMARIES.read_text(encoding="utf-8", errors="replace")[:20000]):
            names.append(f"call-{m.group(1)}-{m.group(2)}.txt")
    raw = cc.TRANSCRIPTS / "raw"
    if raw.exists():
        for p in raw.glob("call-*.txt"):
            if ".partial" in p.name or ".prev" in p.name or "variant" in p.name.lower():
                continue
            if CALL_RE.search(p.name):
                names.append(p.name)
    if not names:
        return None
    return sorted(set(names), key=call_sort_key)[-1]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("find")
    s.add_argument("q", nargs="+")
    s.add_argument("-n", type=int, default=8)
    s.add_argument("--call", dest="call", default=None, help="current call filename, e.g. call-2026-11-27-01.txt")
    s.add_argument("--at", dest="at", default=None, help="current time, for relative dates")
    s.add_argument("--json", action="store_true")
    s = sub.add_parser("old-find")
    s.add_argument("q", nargs="+")
    s.add_argument("-n", type=int, default=8)
    sub.add_parser("status")
    a = ap.parse_args(argv)
    if a.cmd == "status":
        cfg = load_config()
        print(f"enabled={cfg.get('enabled')} backend={cfg.get('backend')} config={CONFIG_PATH}")
        print(f"memory={cc.MEM}")
        return 0
    if a.cmd == "old-find":
        hits = legacy_topics_find(" ".join(a.q), a.n)
        if not hits:
            print("no topic hit (try context_map.py find, or search SUMMARIES.md / the raw logs)")
            return 0
        for e in hits:
            ids = ",".join(e.get("call_ids") or []) or "-"
            print(
                f"- {e['topic']} | first {e.get('first_call')} | last {e.get('last_call')} | ids {ids}\n"
                f"    {e.get('gist')}\n"
                f"    -> " + "; ".join((e.get("pointers") or [])[:3])
            )
        return 0
    now_call = a.call or infer_now_call()
    hits = find(" ".join(a.q), n=a.n, now_call=now_call, now_time=a.at)
    if a.json:
        slim = []
        for h in hits:
            slim.append({k: h[k] for k in (
                "loc_id", "area", "file", "entry", "title", "score", "calls", "date"
            ) if k in h})
            if h.get("date"):
                slim[-1]["date"] = str(h["date"])
        print(json.dumps(slim, ensure_ascii=False, indent=2, default=str))
        return 0
    sys.stdout.write(hot_cache_first(" ".join(a.q)) + format_hits(hits))
    return 0


def _hot_cache_two_pass_enabled() -> bool:
    """Conversation/transcript path only. Fact lookups do not use this. Revert with HOT_CACHE_TWO_PASS=0 or two_pass.json enabled=false."""
    env = os.environ.get("HOT_CACHE_TWO_PASS")
    if env == "0":
        return False
    if env == "1":
        return True
    cfg = PROJECT_ROOT / "hot_cache" / "two_pass.json"
    if cfg.is_file():
        try:
            return bool(json.loads(cfg.read_text(encoding="utf-8")).get("enabled", True))
        except (OSError, json.JSONDecodeError):
            return True
    return True


def hot_cache_first(q: str, n: int = 5) -> str:
    """Recall-first (2026-11-28): full verbatim call transcripts from the hot cache come BEFORE the summary/index hits.
    Conversation path uses two-pass search (find2) when enabled; fact find()/rank() is unchanged.
    Never raises; returns '' when the cache is missing or has no hit."""
    try:
        import subprocess
        hc = PROJECT_ROOT / "hot_cache" / "hot_cache.py"
        if not hc.is_file():
            return ""
        two = _hot_cache_two_pass_enabled()
        cmd = [sys.executable, str(hc), "find2" if two else "recall", "-n", str(n), *q.split()]
        cp = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        if not cp.stdout.strip():
            return ""
        if two:
            hint = "two-pass: hot_cache/hc find2 <topic>; exact AND: hot_cache/hc find --one-pass <words>"
        else:
            hint = "exact search: hot_cache/hc find --one-pass <words>; two-pass disabled"
        return ("== HOT CACHE: full transcripts, verbatim (searched first; " + hint + "; "
                "context: hot_cache/hc show <id> -g <regex>) ==\n" + cp.stdout + "== index/summary hits ==\n")
    except Exception:
        return ""


if __name__ == "__main__":
    sys.exit(main())
