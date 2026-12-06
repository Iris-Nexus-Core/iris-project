#!/usr/bin/env python3
"""Slow-lane pointer notes for Iris's context cortex (design doc v0.4, section 11, "slow lane").

A note points at ONE raw line that already exists on disk; it never copies or rewrites the line:
  {"v":1, "note_id", "call", "call_kind", "time_mst", "src" (hot-cache segment name, or a live-capture path),
   "off", "len" (byte range of the line in src), "sha" (sha256[:16] of those bytes), "speaker",
   "reason" (closed reason code), "imp" {level, kinds} (core/importance.py fixed rules, Iris's inference),
   "tone" (fixed word rules, Iris's inference), "topics" (key words, no model), "score", "pass", "created"}
Model refinements (learning queue, Qwen) go to refinements.jsonl keyed by note_id and are merged at read time;
they never overwrite a note, a rule tag, or a raw line.

Store (append-only except the two derived tables, which are rebuilt from the jsonl files and can be regenerated):
  /workspace/iris/cortex_notes/notes.jsonl        rule notes (append-only)
  /workspace/iris/cortex_notes/refinements.jsonl  model refinements (append-only)
  /workspace/iris/cortex_notes/ledger.jsonl       which call/record/pass was processed (append-only)
  /workspace/iris/cortex_notes/topics.json        derived: topic table (word -> calls, top note ids)
  /workspace/iris/cortex_notes/rank.json          derived: global ranking (top notes), per-call top notes
No model, no network in this module. Stdlib only.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Phoenix")
ROOT = Path("/workspace/iris")
NOTES_DIR = Path(os.environ.get("CORTEX_NOTES_DIR", ROOT / "cortex_notes"))
HOT_CACHE = Path(os.environ.get("CORTEX_HOT_CACHE", ROOT / "hot_cache"))
LABEL = "Iris's inference"
REASONS = ("recent_decision", "matches_open_ask", "correction", "standing_preference", "repeat_emphasis",
           "topic_support", "continuity_from_last_call", "low_relevance")
KIND_TO_REASON = {"decision": "recent_decision", "open_ask": "matches_open_ask", "correction": "correction",
                  "personal": "standing_preference", "repeat": "repeat_emphasis"}
# primary record per call: the app transcript has real speaker labels; raw PC capture next; relay is a paraphrase
PRIMARY_PREF = ("app-render", "raw-final", "raw-variant", "raw-pc", "relay", "epicenter-closed")

_imp_mod = None


def importance():
    global _imp_mod
    if _imp_mod is None:
        s = importlib.util.spec_from_file_location("iris_importance_lc", ROOT / "core" / "importance.py")
        m = importlib.util.module_from_spec(s)
        s.loader.exec_module(m)
        _imp_mod = m
    return _imp_mod


def paths(d: Path | None = None) -> dict[str, Path]:
    d = Path(d or NOTES_DIR)
    return {"dir": d, "notes": d / "notes.jsonl", "ref": d / "refinements.jsonl", "ledger": d / "ledger.jsonl",
            "topics": d / "topics.json", "rank": d / "rank.json"}


def now_mst() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d %I:%M:%S %p MST")


# ---------------- fixed rules: tone, topics ----------------
_TONE = [  # first match wins; every tone is Iris's inference from fixed word rules
    ("frustrated", re.compile(r"(?i)\b(annoying|annoyed|frustrat\w*|ridiculous|again\?|still not|why (is|does|did|are)"
                              r" (it|this|you)|come on|seriously|wtf|damn|hell|sick of|tired of|not working)\b")),
    ("urgent", re.compile(r"(?i)\b(right now|immediately|asap|urgent|quick(ly)?|hurry|before (the )?call ends)\b")),
    ("excited", re.compile(r"(?i)\b(awesome|amazing|love (it|this|that)|excited|perfect|beautiful|nailed it|"
                           r"that'?s great|wow|fantastic|incredible)\b|!{2,}")),
    ("uncertain", re.compile(r"(?i)\b(i'?m not sure|not sure|maybe|i don'?t know|i guess|probably|wondering|"
                             r"confused|unclear)\b")),
    ("warm", re.compile(r"(?i)\b(thank you|thanks|appreciate|proud of you|good job|well done|love you|"
                        r"i'?m glad|glad you)\b")),
    ("firm", re.compile(r"(?i)\b(must|never|always|do not|don'?t|no more|stop|i said|make sure|required?)\b")),
]


def tone(text: str) -> str:
    for name, rx in _TONE:
        if rx.search(text or ""):
            return name
    return "neutral"


_WORD = re.compile(r"[a-z0-9][a-z0-9'\-]*[a-z0-9]")
STOP = set("""the and for that this with have from your about what when where were was are you not but all can will
just they them then than there their these those into also because been being could would should which while who
whose does doing done did dont don't its it's i'm im ive i've youre you're we're weve we've going gonna wanna yeah
okay yes like really right well know think thing things something anything everything nothing some more most much
very only even still here over under again want need make made take back come came give gave said says tell told look
looks good great sure maybe kind sort little way ways actually basically literally probably let's lets that's thats
what's whats it'll i'll you'll we'll he's she's they're isn't aren't wasn't didn't doesn't can't cant won't wont get
got gets getting see seen saw put puts one two three now today iris drayden okay alright um uh hmm mhm""".split())


def topics(text: str, k: int = 6) -> list[str]:
    seen, out = set(), []
    for w in _WORD.findall((text or "").lower()):
        w = w.strip("'-")
        if len(w) < 4 or w in STOP or w.isdigit() or w in seen:
            continue
        seen.add(w)
        out.append(w)
    out.sort(key=len, reverse=True)
    return out[:k]


# ---------------- raw line parsing ----------------
_LINE = re.compile(rb"^(?:(\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}:\d{2} [AP]M MST)\s+)?([A-Z][A-Za-z ()\-]{0,40}?):\s?(.*)$")


def iter_lines(data: bytes, base_off: int = 0):
    """Yield (off, length, stamp, speaker, text) for each speaker line in data; off is absolute (base_off + pos)."""
    pos = 0
    for raw in data.split(b"\n"):
        ln = len(raw)
        s = raw.rstrip(b"\r")
        if s and not s.startswith(b"#"):
            m = _LINE.match(s)
            if m:
                spk = m.group(2).decode("utf-8", "replace").strip()
                txt = m.group(3).decode("utf-8", "replace").strip()
                if txt:
                    yield base_off + pos, len(s), (m.group(1) or b"").decode(), spk, txt
        pos += ln + 1


def speaker_norm(spk: str) -> str:
    s = spk.lower()
    if s.startswith("drayden") or s in ("user", "caller", "the call", "you"):
        return "Drayden"
    if s.startswith("iris") or s in ("assistant", "agent"):
        return "Iris"
    return spk


def reason_for(kinds: list[str]) -> str:
    for k in ("decision", "correction", "open_ask", "personal", "repeat"):
        if k in kinds:
            return KIND_TO_REASON[k]
    return "topic_support"


def base_score(level: str | None, weight: int, age_days: float, recurrence: int = 0) -> float:
    """Ranking (decay = ranking, never deletion): importance first, recurrence across calls, then recency."""
    rec = 1.0 if age_days <= 7 else (0.5 if age_days <= 30 else 0.2)
    return round(weight * 2.0 + min(recurrence, 5) * 0.6 + rec, 3)


def _age_days(stamp: str) -> float:
    try:
        t = datetime.strptime(stamp.replace(" MST", ""), "%Y-%m-%d %I:%M:%S %p").replace(tzinfo=TZ)
        return max(0.0, (datetime.now(TZ) - t).total_seconds() / 86400)
    except Exception:
        return 999.0


def notes_from_bytes(call: str, call_kind: str, src: str, data: bytes, base_off: int, pass_no: int = 1,
                     history_n: int = 12) -> list[dict]:
    """Rule pass over one record's bytes. Only Drayden's lines with a rule importance level become notes
    (Iris's own words are not evidence of his importance). Pure function."""
    imp = importance()
    hist: list[str] = []
    out = []
    created = now_mst()
    for off, ln, stamp, spk, txt in iter_lines(data, base_off):
        who = speaker_norm(spk)
        if who != "Drayden":
            continue
        s = imp.score(txt, "Drayden", hist[-history_n:])
        hist.append(txt)
        if not s.get("level"):
            continue
        sha = hashlib.sha256(data[off - base_off: off - base_off + ln]).hexdigest()[:16]
        out.append({"v": 1, "note_id": f"{call}:{src.rsplit('/', 1)[-1]}:{off}", "call": call, "call_kind": call_kind,
                    "time_mst": stamp, "src": src, "off": off, "len": ln, "sha": sha, "speaker": "Drayden",
                    "reason": reason_for(s["kinds"]), "imp": {"level": s["level"], "kinds": s["kinds"]},
                    "weight": s["weight"], "tone": tone(txt), "topics": topics(txt),
                    "score": base_score(s["level"], s["weight"], _age_days(stamp)), "pass": pass_no,
                    "label": LABEL, "created": created})
    return out


# ---------------- store ----------------
def append_jsonl(p: Path, rows: list[dict]) -> int:
    if not rows:
        return 0
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return len(rows)


def read_jsonl(p: Path) -> list[dict]:
    out = []
    try:
        with p.open("r", encoding="utf-8", errors="replace") as fh:
            for ln in fh:
                try:
                    out.append(json.loads(ln))
                except json.JSONDecodeError:
                    continue
    except OSError:
        pass
    return out


def atomic_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def load_pointers(hc_dir: Path | None = None) -> list[dict]:
    return read_jsonl(Path(hc_dir or HOT_CACHE) / "pointers.jsonl")


def primary_records(ptrs: list[dict]) -> list[dict]:
    """One record per call id (best kind per PRIMARY_PREF), newest start first."""
    best: dict[str, dict] = {}
    for p in ptrs:
        k = PRIMARY_PREF.index(p["kind"]) if p.get("kind") in PRIMARY_PREF else 99
        cur = best.get(p["id"])
        if cur is None or k < (PRIMARY_PREF.index(cur["kind"]) if cur.get("kind") in PRIMARY_PREF else 99):
            best[p["id"]] = p
    return sorted(best.values(), key=lambda p: p.get("appended", ""), reverse=True)


def merged_notes(d: Path | None = None) -> list[dict]:
    """Notes with the newest model refinement (if any) attached under 'refined'. Never mutates files."""
    P = paths(d)
    notes = {n["note_id"]: n for n in read_jsonl(P["notes"])}
    for r in read_jsonl(P["ref"]):
        n = notes.get(r.get("note_id"))
        if n is not None:
            n["refined"] = r
    return list(notes.values())


REF_WEIGHT = {"high": 3, "medium": 2, "low": 0}


def effective_weight(n: dict) -> int:
    r = n.get("refined")
    if r and r.get("importance") in REF_WEIGHT:
        return REF_WEIGHT[r["importance"]]
    return int(n.get("weight") or 0)


def rebuild_tables(d: Path | None = None, top_global: int = 200, top_per_call: int = 12) -> dict:
    """Recompute topic table and ranking from all notes + refinements (repeat pulls: every new call changes the
    recurrence of every older topic, so older notes are re-ranked too). Writes topics.json and rank.json."""
    P = paths(d)
    notes = merged_notes(d)
    calls_per_topic: dict[str, set] = {}
    for n in notes:
        tps = list(n.get("topics") or [])
        if n.get("refined", {}).get("topic"):
            tps += topics(n["refined"]["topic"], 3)
        n["_tps"] = tps
        for t in tps:
            calls_per_topic.setdefault(t, set()).add(n["call"])
    for n in notes:
        rec = max((len(calls_per_topic.get(t, ())) - 1 for t in n["_tps"]), default=0)
        n["_score"] = base_score(None, effective_weight(n), _age_days(n.get("time_mst") or ""), rec)
    notes.sort(key=lambda n: n["_score"], reverse=True)
    table = {}
    for t, cs in calls_per_topic.items():
        if len(cs) < 2:
            continue
        ids = [n["note_id"] for n in notes if t in n["_tps"]][:8]
        table[t] = {"calls": len(cs), "notes": ids}
    per_call: dict[str, list] = {}
    for n in notes:
        lst = per_call.setdefault(n["call"], [])
        if len(lst) < top_per_call:
            lst.append(n["note_id"])
    stamp = now_mst()
    atomic_json(P["topics"], {"built": stamp, "label": LABEL, "n_notes": len(notes), "topics": table})
    atomic_json(P["rank"], {"built": stamp, "label": LABEL,
                            "global": [{"note_id": n["note_id"], "score": n["_score"]} for n in notes[:top_global]],
                            "per_call": per_call})
    return {"notes": len(notes), "topics": len(table), "calls": len(per_call)}


def read_line(n: dict, hc_dir: Path | None = None) -> str:
    """The raw line a note points at, read by byte range; '' if the bytes no longer match the note's sha."""
    src = n.get("src") or ""
    p = Path(src) if src.startswith("/") else Path(hc_dir or HOT_CACHE) / "segments" / src
    try:
        with p.open("rb") as fh:
            fh.seek(int(n["off"]))
            b = fh.read(int(n["len"]))
    except (OSError, KeyError, ValueError):
        return ""
    if hashlib.sha256(b).hexdigest()[:16] != n.get("sha"):
        return ""
    return b.decode("utf-8", "replace")


# ---------------- index for the live assembler ----------------
class NotesIndex:
    """In-memory word index over notes (+ refinements, + rank.json scores), reloaded when any file changes.
    query() is pure dict work: microseconds to a few ms for tens of thousands of notes."""

    def __init__(self, d: Path | None = None, hc_dir: Path | None = None):
        self.P = paths(d)
        self.hc_dir = hc_dir
        self.sig = None
        self.notes: dict[str, dict] = {}
        self.by_word: dict[str, list[str]] = {}
        self.score: dict[str, float] = {}
        self.load_ms = 0.0

    def _sig(self):
        out = []
        for k in ("notes", "ref", "rank"):
            try:
                st = self.P[k].stat()
                out.append((st.st_size, st.st_mtime_ns))
            except OSError:
                out.append(None)
        return tuple(out)

    def refresh(self) -> bool:
        sig = self._sig()
        if sig == self.sig:
            return False
        t0 = time.perf_counter()
        notes = {n["note_id"]: n for n in merged_notes(self.P["dir"])}
        by_word: dict[str, list[str]] = {}
        for nid, n in notes.items():
            ws = set(n.get("topics") or [])
            if n.get("refined", {}).get("topic"):
                ws |= set(topics(n["refined"]["topic"], 3))
            for w in ws:
                by_word.setdefault(w, []).append(nid)
        score = {}
        try:
            rk = json.loads(self.P["rank"].read_text())
            score = {r["note_id"]: r["score"] for r in rk.get("global", [])}
        except Exception:
            pass
        self.notes, self.by_word, self.score, self.sig = notes, by_word, score, sig
        self.load_ms = round((time.perf_counter() - t0) * 1000, 2)
        return True

    def query(self, words: list[str], k: int = 4, exclude_lines: set[str] | None = None,
              exclude_calls: set[str] | None = None) -> list[dict]:
        self.refresh()
        hits: dict[str, int] = {}
        for w in words:
            for nid in self.by_word.get(w, ()):
                hits[nid] = hits.get(nid, 0) + 1
        need = 1 if len(words) <= 2 else 2
        cand = []
        for nid, ov in hits.items():
            if ov < need:
                continue
            n = self.notes[nid]
            if exclude_calls and n.get("call") in exclude_calls:
                continue
            s = self.score.get(nid, n.get("score") or 0)
            cand.append((ov, effective_weight(n), s, n.get("time_mst") or "", nid))
        cand.sort(reverse=True)
        out, seen = [], set(exclude_lines or ())
        for ov, w, s, _, nid in cand:
            n = self.notes[nid]
            line = read_line(n, self.hc_dir)
            if not line:
                continue
            key = re.sub(r"^\S+ \S+ [AP]M MST\s+", "", line).strip().lower()
            if key in seen:
                continue
            seen.add(key)
            out.append({"note": n, "line": line, "overlap": ov, "weight": w, "score": s})
            if len(out) >= k:
                break
        return out


def render_section(hits: list[dict], max_chars: int = 300) -> str:
    if not hits:
        return ""
    lines = ["## CORTEX NOTES (slow lane: pointers to raw lines Iris ranked between calls; tags are Iris's inference,"
             " the quoted line is the raw record)"]
    for h in hits:
        n = h["note"]
        r = n.get("refined") or {}
        imp = r.get("importance") or n["imp"]["level"]
        tn = r.get("tone") or n.get("tone")
        src = n["src"].rsplit("/", 1)[-1]
        body = h["line"].strip()
        if len(body) > max_chars:
            body = body[:max_chars - 3].rstrip() + "..."
        by = "qwen" if r else "rules"
        lines.append(f"- [{n['call']} {n.get('time_mst') or ''} {src}@{n['off']}+{n['len']} reason={n['reason']} "
                     f"imp={imp} tone={tn} by={by}] {body}")
    return "\n".join(lines)
