#!/usr/bin/env python3
"""Relevance triage for the thinking box (Drayden, call 8d6121ae, 2026-11-24 10:49 PM MST).

After the file check, score what is in the perception window (latest turns plus summary sections)
against what the most recent conversation is about, so a reply could start warmer. No model calls:
  * thread focus = the newest turns (focus_turns, default 6), recency-weighted, giving thread_terms
    (top IDF-weighted content words; stop words removed; 8-hex call ids kept as terms),
  * keyword overlap: sum of IDF x focus weight over shared terms, length-normalised,
  * ACT-R spreading activation from the focus (the pure cues/fan/strength functions of
    jobs/cognitive-arch/activation.py, imported read-only; its own toggle is not touched),
  * recency decay, separate for turns and summary sections (knobs; defaults: turns half-life 6 h with a
    0.35 floor; summaries half-life 2 h with a 0.10 floor, i.e. older notes fade much faster). A summary
    section's age comes from its write stamp (core/write_stamp.py: "Section last written:", a block's
    "Last written:", or a whole-file "Last written:"); content written before the stamps existed falls
    back to the file mtime, labelled as such (2026-11-24 11:06 PM MST, stale-summary fix),
  * supersede rule: a summary section older than the newest turns that share at least
    triage_supersede_min_terms thread terms with it is multiplied by triage_supersede_factor and ranks
    below every such scored turn,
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


def _load_write_stamp():
    try:
        spec = importlib.util.spec_from_file_location("tbox_write_stamp", ROOT / "core" / "write_stamp.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # pure: re/datetime only
        return mod
    except Exception:
        return None


WS = _load_write_stamp()


def _stamp(line):
    if WS is None:
        return None
    try:
        return WS.parse(line)
    except Exception:
        return None


def summary_sections_aged(entry, max_sections=40):
    """Split a summary excerpt into sections by markdown headers, with each section's write time.
    Returns dicts {header, body, written (epoch or None), src}. Stamp lines are not headers and are
    not part of the body. A section's own stamp (section / block / non-partial file stamp inside it)
    wins; else a whole-file stamp anywhere in the excerpt; else written=None (caller uses mtime)."""
    text = entry.get("excerpt") or ""
    out, header, buf, own = [], entry.get("name", ""), [], []
    whole, partial = [], False

    def flush():
        if "".join(buf).strip():
            out.append({"header": header, "body": "\n".join(buf), "own": list(own)})
    for line in text.splitlines():
        st = _stamp(line)
        if st:
            kind, t, rest = st
            if kind == "file" and "partial" in rest:
                partial = True
            else:
                own.append((t, kind))
                if kind == "file":
                    whole.append(t)
            continue
        if line.startswith("#"):
            flush()
            header, buf, own = line.lstrip("#").strip() or header, [], []
        else:
            buf.append(line)
    flush()
    file_t = max(whole) if whole else None
    for sec in out:
        if sec["own"]:
            t, kind = max(sec["own"])
            sec["written"], sec["src"] = t, f"{kind} stamp"
        elif file_t is not None:
            sec["written"], sec["src"] = file_t, "file stamp"
        else:
            sec["written"] = None
            sec["src"] = "file mtime, section may be older" if partial else "file mtime (no stamp)"
        del sec["own"]
    return out[-max_sections:]


def summary_sections(entry, max_sections=40):
    """Split a summary excerpt into (header, body) sections by markdown headers."""
    return [(s["header"], s["body"]) for s in summary_sections_aged(entry, max_sections)]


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
                          "written": t["t"], "age_src": "turn time",
                          "call": (t.get("call_id") or "")[5:13] if (t.get("call_id") or "").startswith("call-") else "",
                          "label": f'{t.get("time")} {t.get("side")} {t.get("kind")}'})
        for path, e in state["summaries"].items():
            if e.get("missing"):
                continue
            mt = (e.get("mtime_ns") or 0) / 1e9
            for i, sec in enumerate(summary_sections_aged(e)):
                step()
                hdr, body = sec["header"], sec["body"]
                ref = f'sum:{e.get("name")}#{i}'
                c = self._tok(ref, body, hdr)
                texts[ref] = (hdr + "\n" + body).strip()
                written = sec["written"] if sec["written"] is not None else mt
                items.append({"ref": ref, "kind": "summary", "c": c, "age": max(0.0, now - written), "written": written,
                              "age_src": sec["src"], "call": "", "label": f'{e.get("name")} § {hdr[:80]}'})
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
        k_turn = cfg.get("triage_turn_half_life_hours", 6.0) * 3600.0
        k_sum = cfg.get("triage_summary_half_life_hours", 2.0) * 3600.0
        f_turn = cfg.get("triage_turn_age_floor", 0.35)
        f_sum = cfg.get("triage_summary_age_floor", 0.10)
        sup_terms = int(cfg.get("triage_supersede_min_terms", 2))
        sup_factor = cfg.get("triage_supersede_factor", 0.5)
        turn_terms = [(it, fset & it["c"][2]) for it in items if it["kind"] == "turn"]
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
            is_turn = it["kind"] == "turn"
            rec = 0.5 ** (it["age"] / (k_turn if is_turn else k_sum))
            floor = f_turn if is_turn else f_sum
            call_bonus = 0.5 if (it["call"] and it["call"] in focus_calls) or (focus_calls & cset) else 0.0
            score = (overlap + spread + call_bonus) * (floor + (1.0 - floor) * rec)
            if score <= 0:
                continue
            newer = []
            if not is_turn and sup_terms > 0:
                newer = [t for t, tt in turn_terms if t["written"] > it["written"] and len(tt & shared) >= sup_terms]
                if newer:
                    score *= sup_factor
            why = []
            if shared:
                why.append("terms: " + ", ".join(sorted(shared, key=lambda w: -fw.get(w, 0))[:5]))
            if hset & shared:
                why.append("header match")
            if call_bonus:
                why.append("same call " + ",".join(sorted(focus_calls & ({it["call"]} | cset)))[:40])
            if spread:
                why.append(f"spread {spread:.2f}")
            if newer:
                why.append(f"superseded by {len(newer)} newer turn(s)")
            why.append(f"age {_age(it['age'])} ({it['age_src']})")
            scored.append({"ref": it["ref"], "kind": it["kind"], "label": it["label"], "score": score,
                           "why": "; ".join(why), "age_s": round(it["age"], 1), "age_src": it["age_src"],
                           "_newer": {t["ref"] for t in newer}})
        # supersede: a superseded summary ranks below every newer matching turn that was scored
        tscore = {r["ref"]: r["score"] for r in scored if r["kind"] == "turn"}
        for r in scored:
            below = [tscore[x] for x in r.pop("_newer") if x in tscore]
            if below and r["score"] >= min(below):
                r["score"] = min(below) * 0.99
            r["score"] = round(r["score"], 4)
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
