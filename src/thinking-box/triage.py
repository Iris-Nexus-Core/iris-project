#!/usr/bin/env python3
"""Relevance triage for the thinking box (Drayden, call 8d6121ae, 2026-11-24 10:49 PM MST).

After the file check, score what is in the perception window (latest turns plus summary sections)
against what the most recent conversation is about, so a reply could start warmer. No model calls:
  * thread focus = the newest turns (focus_turns, default 6), recency-weighted, giving thread_terms
    (top IDF-weighted content words; stop words removed; 8-hex call ids kept as terms),
  * keyword overlap: sum of IDF x focus weight over shared terms, length-normalised,
  * ACT-R spreading activation from the focus (the pure cues/fan/strength functions of
    jobs/cognitive-arch/activation.py, imported read-only; its own toggle is not touched),
  * recency decay (turns: half-life 6 h; summary sections: by file mtime, half-life 3 days),
  * summary structure: section headers count double, and a matching call id adds a bonus.
Cheap: a token cache keyed by ref + text hash (only new or changed items are tokenised), a dirty
signature (recompute only when the window or the summaries change), and a time budget per run
that aborts on a Drayden trigger (guard.check) or when the budget runs out (cache kept; retried).
"""
import hashlib
import importlib.util
import math
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_ACT = ROOT / "jobs" / "cognitive-arch" / "activation.py"


def _load_activation():
    try:
        spec = importlib.util.spec_from_file_location("tbox_cogarch_activation", _ACT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # pure module: math/re only, no toggle read, no I/O
        return mod
    except Exception:
        return None


ACT = _load_activation()
_EXTRA_STOP = set("""about above after again against all also am any are as because been before being below between
both but can could did do does doing down during each few further had has have having here how if just
more most much must need now off once only other ought out over own same should so some such than
then there these those through too under until up very what when where which while who whom why will
would yes yeah okay ok um uh like get got going go want make made say said says let lets know think
one two three thing things way really right well still even back one's it's i'm that's don't
can't didn't won't you're we're they're i've i'll you'll he's she's there's what's either neither
whether every many another since without within onto upon per via etc gonna wanna kind sort maybe
actually basically probably something anything everything nothing someone anyone everyone""".split())
STOP = (set(ACT.STOP) if ACT else set()) | _EXTRA_STOP
CALL8_RE = re.compile(r"\b([0-9a-f]{8})\b")
WORD_RE = re.compile(r"[a-z][a-z0-9']+|[0-9a-f]{8}")


class Aborted(Exception):
    pass


def tokens(text):
    t = (text or "").lower()
    out = []
    for w in WORD_RE.findall(t):
        w = w.strip("'")
        if len(w) > 2 and w not in STOP:
            out.append(w)
    return out


def item_cues(toks):
    if ACT:
        return ACT.cues(" ".join(toks))
    return set(toks)


def summary_sections(entry, max_sections=40):
    """Split a summary excerpt into (header, body) sections by markdown headers."""
    text = entry.get("excerpt") or ""
    out, header, buf = [], entry.get("name", ""), []
    for line in text.splitlines():
        if line.startswith("#"):
            if "".join(buf).strip():
                out.append((header, "\n".join(buf)))
            header, buf = line.lstrip("#").strip() or header, []
        else:
            buf.append(line)
    if "".join(buf).strip():
        out.append((header, "\n".join(buf)))
    return out[-max_sections:]


class Triage:
    def __init__(self):
        self.cache = {}       # ref -> (hash, toks, set, header_set)
        self.sig = None
        self.result = None
        self.runs = 0
        self.aborts = 0
        self.texts = {}       # ref -> text of the marked items (kept in memory for the THOUGHT prompt)

    @staticmethod
    def signature(state):
        w = state["window"]["turns"]
        return (tuple(t["key"] for t in w),
                tuple(sorted((k, v.get("sha256")) for k, v in state["summaries"].items())))

    def dirty(self, state):
        return self.signature(state) != self.sig

    def _tok(self, ref, text, header=""):
        h = hashlib.blake2b((header + "\0" + text).encode("utf-8", "replace"), digest_size=8).hexdigest()
        c = self.cache.get(ref)
        if c and c[0] == h:
            return c
        toks = tokens(text)
        htoks = set(tokens(header))
        c = (h, toks, item_cues(toks) | htoks, htoks)
        self.cache[ref] = c
        return c

    def run(self, state, cfg, guard=None, now=None, clock=time.monotonic):
        """Score the window. Returns the result dict, or raises Aborted (cache kept, still dirty)."""
        t0 = clock()
        budget = cfg["triage_budget_ms"] / 1000.0
        now = time.time() if now is None else now

        def step():
            if guard is not None:
                try:
                    guard.check()
                except Exception as e:
                    raise Aborted(f"preempted: {e}")
            if clock() - t0 > budget:
                raise Aborted("budget")

        sig = self.signature(state)
        turns = state["window"]["turns"]  # newest first
        items = []  # (ref, kind, text-ish meta, cache entry, age_s, call_id)
        texts = {}
        for t in turns:
            step()
            c = self._tok("turn:" + t["key"], t["text"])
            texts["turn:" + t["key"]] = t["text"]
            items.append({"ref": "turn:" + t["key"], "kind": "turn", "c": c, "age": max(0.0, now - t["t"]),
                          "call": (t.get("call_id") or "")[5:13] if (t.get("call_id") or "").startswith("call-") else "",
                          "label": f'{t.get("time")} {t.get("side")} {t.get("kind")}'})
        for path, e in state["summaries"].items():
            if e.get("missing"):
                continue
            mt = (e.get("mtime_ns") or 0) / 1e9
            for i, (hdr, body) in enumerate(summary_sections(e)):
                step()
                ref = f'sum:{e.get("name")}#{i}'
                c = self._tok(ref, body, hdr)
                texts[ref] = (hdr + "\n" + body).strip()
                items.append({"ref": ref, "kind": "summary", "c": c, "age": max(0.0, now - mt), "call": "",
                              "label": f'{e.get("name")} § {hdr[:80]}'})
        live = {it["ref"] for it in items}
        for k in [k for k in self.cache if k not in live]:
            del self.cache[k]
        n_focus = min(cfg["triage_focus_turns"], len(turns))
        focus = items[:n_focus]
        rest = items[n_focus:]
        # document frequency over all items -> IDF
        df = {}
        for it in items:
            for w in it["c"][2]:
                df[w] = df.get(w, 0) + 1
        N = max(1, len(items))
        idf = {w: math.log(1.0 + N / d) for w, d in df.items()}
        step()
        fw = {}
        for rank, it in enumerate(focus):
            rw = 0.5 ** rank  # the newest turn counts most
            tf = {}
            for w in it["c"][1]:
                tf[w] = tf.get(w, 0) + 1
            for w, n in tf.items():
                if df.get(w, 0) < 2:
                    continue  # a word found nowhere else cannot link the thread to anything
                fw[w] = fw.get(w, 0.0) + rw * (1.0 + math.log(n)) * idf.get(w, 0.0)
        focus_calls = {it["call"] for it in focus if it["call"]}
        for it in focus:
            focus_calls |= set(CALL8_RE.findall(" ".join(it["c"][1])))
        thread = sorted(fw.items(), key=lambda kv: (-kv[1], kv[0]))[: cfg["triage_thread_terms"]]
        thread_terms = [w for w, _ in thread]
        fset = set(thread_terms)
        mass = sum(fw[w] for w in fset) or 1.0
        fan = ACT.fan_counts({it["ref"]: it["c"][2] for it in items}) if ACT else {}
        scored = []
        for it in rest:
            step()
            toks, cset, hset = it["c"][1], it["c"][2], it["c"][3]
            shared = fset & cset
            if not shared and not (it["call"] and it["call"] in focus_calls):
                continue
            # share of the thread's weight this item covers (headers count double), more for several terms
            overlap = sum(fw.get(w, 0.0) * (2.0 if w in hset else 1.0) for w in shared) / mass
            overlap *= 1.0 + math.log(len(shared)) if shared else 1.0
            if len(toks) < 5:
                overlap *= 0.5  # a two-word line is weak evidence
            spread = ACT.spreading(fset, cset, fan) if ACT else 0.0
            half = 6 * 3600.0 if it["kind"] == "turn" else 3 * 86400.0
            rec = 0.5 ** (it["age"] / half)
            call_bonus = 0.5 if (it["call"] and it["call"] in focus_calls) or (focus_calls & cset) else 0.0
            score = (overlap + spread + call_bonus) * (0.35 + 0.65 * rec)
            if score <= 0:
                continue
            why = []
            if shared:
                why.append("terms: " + ", ".join(sorted(shared, key=lambda w: -fw.get(w, 0))[:5]))
            if hset & shared:
                why.append("header match")
            if call_bonus:
                why.append("same call " + ",".join(sorted(focus_calls & ({it["call"]} | cset)))[:40])
            if spread:
                why.append(f"spread {spread:.2f}")
            why.append(f"age {_age(it['age'])}")
            scored.append({"ref": it["ref"], "kind": it["kind"], "label": it["label"], "score": round(score, 4),
                           "why": "; ".join(why)})
        scored.sort(key=lambda r: (-r["score"], r["ref"]))
        ms = (clock() - t0) * 1000.0
        self.result = {"relevant": scored[: cfg["triage_top_n"]], "thread_terms": thread_terms,
                       "focus_refs": [it["ref"] for it in focus], "scored_at": _fmt(now), "ms": round(ms, 2),
                       "items_scored": len(rest), "items_matched": len(scored), "cache_size": len(self.cache),
                       "spreading_from": "jobs/cognitive-arch/activation.py" if ACT else "local fallback"}
        self.texts = {r["ref"]: texts.get(r["ref"], "") for r in self.result["relevant"]}
        self.sig = sig
        self.runs += 1
        return self.result


def _age(s):
    return f"{s / 60:.0f}m" if s < 7200 else (f"{s / 3600:.1f}h" if s < 172800 else f"{s / 86400:.1f}d")


def _fmt(t):
    from datetime import datetime, timedelta, timezone
    return datetime.fromtimestamp(t, timezone(timedelta(hours=-7), "MST")).strftime("%Y-%m-%d %H:%M:%S MST")
