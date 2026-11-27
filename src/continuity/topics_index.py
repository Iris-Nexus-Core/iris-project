#!/usr/bin/env python3
"""Topics index that survives across calls (Discoveries item 2, direction 1).

Purpose: let Iris know what has been covered even when the replay does not reach it.
The index is rebuilt from the record (read-only sources) and never replaces the record:
every entry points back to the SUMMARIES block or the exact transcript lines.

Sources (read only): ai-memory/transcripts/summaries/SUMMARIES.md (Decisions and Open
threads bullets of each call block), ai-memory/hot/context_map.json and
ai-memory/hot/context_map_archive.jsonl (anchored moments).
Output: ai-memory/topics_index.json (cap 512 KB; refuses larger).
  entry: {key, topic, first_call, last_call, calls[], call_ids[], gist, pointers[], source}

Commands:
  topics_index.py build                 rebuild from the sources (manual entries are kept)
  topics_index.py find <words> [-n 8]   ranked lookup (memory_search.py when enabled;
                                      set config/memory_search.json enabled=false to roll back);
                                      open the pointer before answering
  topics_index.py add "<topic>" --gist "..." [--call call-...txt] [--pointer ...]   curated entry
  topics_index.py stats
"""
import argparse, json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import continuity_common as cc

CAP = 512 * 1024
STOP = set("a an the and or of to in on for with at by from is was be it its this that as into not no "
           "his her she he they them we our you your i my me drayden iris call".split())
LABEL_RE = re.compile(r"\*\*([A-Za-z/ -]+):\*\*")
LEAD_RE = re.compile(r"^(.{3,72}?)(?:,\s*\(?\d{1,2}:\d{2}|\s\(\d{1,2}:\d{2}|:\s|\s[-–—]\s)")
WANT = ("decisions", "open threads")


def words(s):
    return [w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP and len(w) > 1]


def key_of(topic):
    w = words(topic)
    return " ".join(w[:6]) if w else None


def clip(s, n):
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def bullets(block_text):
    """Decisions and Open threads items of one SUMMARIES block."""
    out = []
    marks = list(LABEL_RE.finditer(block_text))
    for i, m in enumerate(marks):
        label = m.group(1).strip().lower()
        if label not in WANT:
            continue
        end = marks[i + 1].start() if i + 1 < len(marks) else len(block_text)
        body = block_text[m.end():end].split("\n---")[0]
        items = re.split(r"(?:^|\n)\s*-\s+|\s+-\s+(?=[A-Z\"(])", body)
        out += [(label, it.strip()) for it in items if len(it.strip()) > 8]
    return out


def topic_of(item):
    t = re.sub(r"^(Drayden|Iris|Guest)\s*(\([^)]*\))?\s*[:,]\s*", "", item)
    t = t.lstrip("*\"' ")
    m = LEAD_RE.match(t)
    lead = m.group(1) if m else " ".join(t.split()[:8])
    return clip(lead.strip(" .,;:\"'"), 72)


def from_summaries():
    out = []
    for b in cc.summary_blocks():
        for label, item in bullets(b["text"]):
            topic = topic_of(item)
            k = key_of(topic)
            if not k:
                continue
            out.append({"key": k, "topic": topic, "call": b["name"], "call_id": b["call_id"],
                        "gist": clip(item, 180), "pointer": f"SUMMARIES.md ## {b['name']} ({label})", "source": "summaries"})
    return out


def from_context_map(ids):
    rows = []
    hot = cc.HOT / "context_map.json"
    if hot.exists():
        rows += json.loads(hot.read_text(encoding="utf-8")).get("entries", [])
    arc = cc.HOT / "context_map_archive.jsonl"
    if arc.exists():
        rows += [json.loads(l) for l in arc.read_text(encoding="utf-8").splitlines() if l.strip()]
    out = []
    for e in rows:
        topic = e.get("topic") or ""
        k = key_of(topic)
        if not k:
            continue
        lines = e.get("lines") or []
        loc = f"{e.get('file')}:{lines[0]}-{lines[-1]}" if lines else str(e.get("file"))
        out.append({"key": k, "topic": clip(topic, 72), "call": e.get("file"), "call_id": ids.get(e.get("file")),
                    "gist": clip(f"{e.get('moment')}: {e.get('anchor') or ''}", 180),
                    "pointer": f"context_map {e.get('id')} -> transcripts/raw/{loc}", "alts": e.get("alts") or [],
                    "source": "context_map"})
    return out


def merge(rows, keep=()):
    idx = {e["key"]: dict(e) for e in keep}
    for r in rows:
        e = idx.get(r["key"])
        if e is None:
            e = idx[r["key"]] = {"key": r["key"], "topic": r["topic"], "calls": [], "call_ids": [], "pointers": [],
                                 "alts": [], "gist": r["gist"], "source": r["source"]}
        if r.get("call") and r["call"] not in e["calls"]:
            e["calls"].append(r["call"])
        if r.get("call_id") and r["call_id"] not in e["call_ids"]:
            e["call_ids"].append(r["call_id"])
        if r["pointer"] not in e["pointers"] and len(e["pointers"]) < 6:
            e["pointers"].append(r["pointer"])
        for a in r.get("alts", []):
            if a not in e["alts"]:
                e["alts"].append(a)
        if r["source"] not in e["source"]:
            e["source"] += "+" + r["source"]
        e["calls"].sort()
        if r.get("call") and r["call"] == e["calls"][-1]:
            e["gist"] = r["gist"]  # the latest call's line is the current gist
    for e in idx.values():
        e["first_call"] = e["calls"][0] if e["calls"] else None
        e["last_call"] = e["calls"][-1] if e["calls"] else None
    return sorted(idx.values(), key=lambda e: (e["last_call"] or "", e["key"]), reverse=True)


def load():
    return json.loads(cc.TOPICS.read_text(encoding="utf-8")) if cc.TOPICS.exists() else {"entries": []}


def save(entries, note):
    doc = {"table": "topics_index", "owner": "Drayden; maintained by Iris (continuity layer, call 752fb9e4)",
           "updated": cc.iso(), "note": note, "count": len(entries), "entries": entries}
    return cc.safe_write(cc.TOPICS, json.dumps(doc, ensure_ascii=False, indent=0) + "\n", CAP)


def build():
    ids = {b["name"]: b["call_id"] for b in cc.summary_blocks()}
    manual = [e for e in load().get("entries", []) if "manual" in e.get("source", "")]
    entries = merge(from_summaries() + from_context_map(ids), keep=manual)
    n = save(entries, "rebuilt from SUMMARIES.md + context_map (read-only); manual entries kept")
    return len(entries), n


def find_legacy(q, n=8):
    """Original word-overlap finder (used when memory_search.json enabled=false)."""
    qw = set(words(q))
    scored = []
    for e in load().get("entries", []):
        hay = words(" ".join([e["topic"], e.get("gist", ""), " ".join(e.get("alts", []))]))
        tw = set(words(e["topic"]))
        s = len(qw & set(hay)) + 2 * len(qw & tw)
        if s:
            scored.append((s, e.get("last_call") or "", e))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [e for _, _, e in scored[:n]]


def find(q, n=8, now_call=None, now_time=None):
    """Everyday recall lookup. BM25 memory_search when enabled; else word overlap."""
    try:
        import memory_search as ms
        if ms.is_enabled():
            hits = ms.find(q, n=n, now_call=now_call or ms.infer_now_call(), now_time=now_time)
            return ms.as_topic_rows(hits)
    except Exception:
        pass
    return find_legacy(q, n)


def add(topic, gist, call=None, pointer=None):
    k = key_of(topic)
    if not k:
        raise cc.Refused("REFUSED: topic has no content words")
    row = {"key": k, "topic": clip(topic, 72), "call": call, "call_id": None, "gist": clip(gist, 180),
           "pointer": pointer or "added by hand", "source": "manual"}
    entries = merge([row], keep=load().get("entries", []))
    return save(entries, "manual entry added")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build"); sub.add_parser("stats")
    s = sub.add_parser("find"); s.add_argument("q", nargs="+"); s.add_argument("-n", type=int, default=8)
    s = sub.add_parser("add"); s.add_argument("topic"); s.add_argument("--gist", required=True)
    s.add_argument("--call"); s.add_argument("--pointer")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        k, n = build(); print(f"topics_index: {k} topics ({n} bytes) -> {cc.TOPICS}")
    elif a.cmd == "find":
        hits = find(" ".join(a.q), a.n)
        if not hits:
            print("no topic hit (try context_map.py find, or search SUMMARIES.md / the raw logs)")
        for e in hits:
            ids = ",".join(e.get("call_ids") or []) or "-"
            print(f"- {e['topic']} | first {e['first_call']} | last {e['last_call']} | ids {ids}\n    {e['gist']}\n    -> " + "; ".join(e["pointers"][:3]))
    elif a.cmd == "add":
        print(f"added ({add(a.topic, a.gist, a.call, a.pointer)} bytes)")
    else:
        d = load(); print(f"{d.get('count', 0)} topics, updated {d.get('updated')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
