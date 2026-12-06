"""F14 automatic candidate memories and F22 topic hits, Iris side (staging output only).

F14: from a secured call log (read-only), every turn becomes a candidate memory at importance 0.2
(the base memory.py capture default) with a pointer back to its turn. The candidates go to a
staging file; nothing is written into ai-memory/memory_weights.json.
F22: for each of Drayden's turns, the topics-index hits (jobs/continuity/topics_index.find,
imported read-only) that a turn-time lookup would have surfaced.
"""
import hashlib
import importlib
import sys

from ._base import JOBS, content_words

CANDIDATE_IMPORTANCE = 0.2


def candidates(turns: list[dict], call_id: str, min_words: int = 4) -> list[dict]:
    out = []
    for i, t in enumerate(sorted(turns, key=lambda x: x["start"]), 1):
        if len(content_words(t["text"])) < min_words:
            continue
        out.append({"pointer": f"{call_id}#t{i}", "clock": t.get("clock"), "speaker": t["speaker"],
                    "importance": CANDIDATE_IMPORTANCE, "gist_words": content_words(t["text"])[:8],
                    "text_sha256": hashlib.sha256(t["text"].encode("utf-8")).hexdigest(),
                    "origin": "auto-capture (staging)", "needs": "close-out review before it enters memory"})
    return out


def _topics_module():
    p = str(JOBS / "continuity")
    if p not in sys.path:
        sys.path.insert(0, p)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        return importlib.import_module("topics_index")
    finally:
        sys.dont_write_bytecode = old


def topic_hits(turns: list[dict], n: int = 3, finder=None, min_words: int = 5) -> list[dict]:
    find = finder or _topics_module().find
    rows = []
    for t in sorted(turns, key=lambda x: x["start"]):
        if t["speaker"] != "user" or len(content_words(t["text"])) < min_words:
            continue
        hits = find(t["text"], n)
        if hits:
            rows.append({"clock": t.get("clock"), "hits": [h.get("topic") for h in hits],
                         "last_calls": [h.get("last_call") for h in hits]})
    return rows
